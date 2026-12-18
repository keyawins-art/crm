from typing import List, Dict, Any, Optional
from datetime import datetime, date, time, timedelta, timezone
from uuid import UUID
from sqlalchemy.orm import Session
from sqlalchemy import func, extract, or_
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.db.database import SessionLocal
from app.models.user import User
from app.models.account import Account
from app.models.lead import Lead, LeadStatus, LeadActivity
from app.models.opportunity import Opportunity, OpportunityStage, Quotation
from app.models.call import Call
from app.models.task import Task, TaskStatus
from app.models.audit import AuditLog
from app.models.activity import TimelineActivity
from app.core.rbac import require_permission

router = APIRouter(prefix="/crm/reports", tags=["Reports"])

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def apply_rls(query, current_user, model):
    """Apply Row-Level Security based on user role."""
    if current_user.role and current_user.role.name == "Sales Executive":
        # Assuming model has assigned_to_id or owner_id
        if hasattr(model, 'owner_id'):
            query = query.filter(model.owner_id == current_user.id)
        elif hasattr(model, 'assigned_to_id'):
            query = query.filter(model.assigned_to_id == current_user.id)
    return query

@router.get("/sales")
def get_sales_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("opportunities:read"))
):
    """Group opportunities by stage to show the active pipeline."""
    query = db.query(
        Opportunity.stage,
        func.count(Opportunity.id).label("count"),
        func.sum(Opportunity.amount).label("total_amount")
    ).filter(Opportunity.is_deleted == False)
    
    query = apply_rls(query, current_user, Opportunity)
    
    results = query.group_by(Opportunity.stage).all()
    
    return [
        {
            "stage": (result.stage.value if hasattr(result.stage, 'value') else str(result.stage)).lower(),
            "count": result.count,
            "total_amount": float(result.total_amount or 0)
        }
        for result in results
    ]

@router.get("/revenue")
def get_revenue_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("opportunities:read"))
):
    """Show CLOSED_WON revenue grouped by month for the current year."""
    current_year = datetime.now().year
    
    query = db.query(
        extract('month', Opportunity.close_date).label("month"),
        func.sum(Opportunity.amount).label("revenue")
    ).filter(
        Opportunity.is_deleted == False,
        Opportunity.stage == OpportunityStage.CLOSED_WON,
        extract('year', Opportunity.close_date) == current_year
    )
    
    query = apply_rls(query, current_user, Opportunity)
    
    results = query.group_by("month").order_by("month").all()
    months_map = {1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun", 7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec"}
    
    def parse_m(m):
        try:
            return int(str(m).split("-")[-1])
        except Exception:
            return 1

    return [
        {
            "month": months_map.get(parse_m(result.month), str(result.month)),
            "revenue": float(result.revenue or 0)
        }
        for result in results
    ]

@router.get("/leads/funnel")
def get_lead_funnel(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("leads:read"))
):
    """Group leads by status to visualize the funnel."""
    query = db.query(
        Lead.status,
        func.count(Lead.id).label("count")
    ).filter(Lead.is_deleted == False)
    
    query = apply_rls(query, current_user, Lead)
    
    results = query.group_by(Lead.status).all()
    
    return [
        {
            "status": (result.status.value if hasattr(result.status, 'value') else str(result.status)).lower(),
            "count": result.count
        }
        for result in results
    ]

@router.get("/leads/conversion")
def get_lead_conversion_rate(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("leads:read"))
):
    """Calculate the conversion rate of leads."""
    base_query = db.query(Lead).filter(Lead.is_deleted == False)
    base_query = apply_rls(base_query, current_user, Lead)
    
    total_leads = base_query.count()
    
    if total_leads == 0:
        return {"total_leads": 0, "converted_leads": 0, "conversion_rate_percentage": 0.0}
        
    converted_leads = base_query.filter(Lead.is_converted == True).count()
    
    return {
        "total_leads": total_leads,
        "converted_leads": converted_leads,
        "conversion_rate_percentage": round((converted_leads / total_leads) * 100, 2)
    }

@router.get("/performance")
def get_performance_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("opportunities:read"))
):
    """Leaderboard of Sales Executives by Closed Won Revenue."""
    query = db.query(
        User.first_name,
        User.last_name,
        func.sum(Opportunity.amount).label("total_revenue"),
        func.count(Opportunity.id).label("deals_closed")
    ).join(
        Opportunity, User.id == Opportunity.assigned_to_id
    ).filter(
        Opportunity.is_deleted == False,
        Opportunity.stage == OpportunityStage.CLOSED_WON
    )
    
    # If a Sales Exec requests this, they only see themselves. Admin sees all.
    if current_user.role and current_user.role.name == "Sales Executive":
        query = query.filter(User.id == current_user.id)
        
    results = query.group_by(User.id).order_by(func.sum(Opportunity.amount).desc()).all()
    
    return [
        {
            "sales_executive": f"{result.first_name} {result.last_name or ''}".strip(),
            "total_revenue": float(result.total_revenue or 0),
            "deals_closed": result.deals_closed
        }
        for result in results
    ]

@router.get("/leads")
def get_leads_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("leads:read"))
):
    """General report for Leads grouped by status and rating."""
    query = db.query(Lead).filter(Lead.is_deleted == False)
    query = apply_rls(query, current_user, Lead)
    
    total = query.count()
    converted = query.filter(Lead.is_converted == True).count()
    hot_leads = query.filter(Lead.rating == "hot").count()
    
    return {
        "total_leads": total,
        "converted_leads": converted,
        "hot_leads": hot_leads,
        "conversion_rate": round((converted / total * 100) if total > 0 else 0, 2)
    }

@router.get("/opportunities")
def get_opportunities_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("opportunities:read"))
):
    """General report for Opportunities showing pipeline health."""
    query = db.query(Opportunity).filter(Opportunity.is_deleted == False)
    query = apply_rls(query, current_user, Opportunity)
    
    total = query.count()
    won = query.filter(Opportunity.stage == OpportunityStage.CLOSED_WON).count()
    lost = query.filter(Opportunity.stage == OpportunityStage.CLOSED_LOST).count()
    open_opps = total - won - lost
    
    from sqlalchemy.sql import func
    total_value = db.query(func.sum(Opportunity.amount)).filter(Opportunity.is_deleted == False).scalar() or 0
    won_value = db.query(func.sum(Opportunity.amount)).filter(Opportunity.is_deleted == False, Opportunity.stage == OpportunityStage.CLOSED_WON).scalar() or 0
    
    return {
        "total_opportunities": total,
        "open_opportunities": open_opps,
        "won_opportunities": won,
        "lost_opportunities": lost,
        "total_pipeline_value": float(total_value),
        "won_revenue": float(won_value)
    }

@router.get("/users")
def get_users_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("opportunities:read"))
):
    """Report of activity and load per user."""
    from sqlalchemy.sql import func
    
    # Get active users
    users = db.query(User).filter(User.is_active == True).all()
    report = []
    
    for u in users:
        leads_count = db.query(Lead).filter(Lead.assigned_to_id == u.id, Lead.is_deleted == False).count() if hasattr(Lead, 'assigned_to_id') else 0
        opps_count = db.query(Opportunity).filter(Opportunity.assigned_to_id == u.id, Opportunity.is_deleted == False).count()
        won_revenue = db.query(func.sum(Opportunity.amount)).filter(
            Opportunity.assigned_to_id == u.id, 
            Opportunity.stage == OpportunityStage.CLOSED_WON,
            Opportunity.is_deleted == False
        ).scalar() or 0
        
        report.append({
            "user_id": u.id,
            "name": f"{u.first_name} {u.last_name or ''}".strip(),
            "role": u.role.name if u.role else "N/A",
            "active_leads": leads_count,
            "active_opportunities": opps_count,
            "won_revenue": float(won_revenue)
        })
        
    return sorted(report, key=lambda x: x["won_revenue"], reverse=True)


@router.get("/charts/lead-sources")
def get_chart_lead_sources(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("leads:read"))
):
    """Chart data for Lead Sources pie chart."""
    from app.models.lead import LeadSource
    
    query = db.query(
        LeadSource.name,
        func.count(Lead.id).label("count")
    ).outerjoin(
        Lead, Lead.source_id == LeadSource.id
    ).filter(Lead.is_deleted == False)
    
    query = apply_rls(query, current_user, Lead)
    results = query.group_by(LeadSource.name).all()
    
    return [
        {"source": result.name, "count": result.count}
        for result in results
    ]


@router.get("/charts/win-loss")
def get_chart_win_loss(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("opportunities:read"))
):
    """Chart data for Win/Loss ratio."""
    query = db.query(Opportunity).filter(Opportunity.is_deleted == False)
    query = apply_rls(query, current_user, Opportunity)
    
    won = query.filter(Opportunity.stage == OpportunityStage.CLOSED_WON).count()
    lost = query.filter(Opportunity.stage == OpportunityStage.CLOSED_LOST).count()
    
    total_closed = won + lost
    win_rate = round((won / total_closed * 100) if total_closed > 0 else 0, 2)
    loss_rate = round((lost / total_closed * 100) if total_closed > 0 else 0, 2)
    
    return {
        "won": won,
        "lost": lost,
        "win_rate_percentage": win_rate,
        "loss_rate_percentage": loss_rate
    }


def _is_admin_or_manager(user: User) -> bool:
    """Return True if the user holds an Admin or Sales Manager role."""
    if not user or not user.role or not user.role.name:
        return False
    role_lower = user.role.name.lower()
    return "admin" in role_lower or role_lower == "sales manager"


def _enum_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    return val.value if hasattr(val, "value") else str(val)


def _resolve_date_bounds(
    start_date: Optional[date],
    end_date: Optional[date],
    tz_offset_minutes: int = 0,
):
    """Convert optional local YYYY-MM-DD dates into UTC datetime bounds."""
    offset_delta = timedelta(minutes=tz_offset_minutes)
    start_dt = (
        datetime.combine(start_date, time.min, tzinfo=timezone.utc) + offset_delta
        if start_date
        else None
    )
    end_dt = (
        datetime.combine(end_date, time.max, tzinfo=timezone.utc) + offset_delta
        if end_date
        else None
    )
    return start_dt, end_dt


def _apply_date_range(query, col, start_dt: Optional[datetime], end_dt: Optional[datetime]):
    if start_dt is not None:
        query = query.filter(col >= start_dt)
    if end_dt is not None:
        query = query.filter(col <= end_dt)
    return query


def _filter_leads_in_period(
    db: Session,
    query,
    user_id,
    start_dt: Optional[datetime],
    end_dt: Optional[datetime],
):
    """Include leads created, assigned/reminded, checked, or called by user inside [start_dt, end_dt]."""
    if start_dt is None and end_dt is None:
        return query

    from sqlalchemy import and_

    def _in_bounds(col):
        clauses = []
        if start_dt is not None:
            clauses.append(col >= start_dt)
        if end_dt is not None:
            clauses.append(col <= end_dt)
        return and_(*clauses)

    called_lead_ids = [
        row[0]
        for row in _apply_date_range(
            db.query(Call.lead_id).filter(
                Call.lead_id.isnot(None),
                Call.is_deleted == False,
                Call.created_by_id == user_id,
            ),
            Call.created_at,
            start_dt,
            end_dt,
        ).all()
    ]
    act_lead_ids = [
        row[0]
        for row in _apply_date_range(
            db.query(LeadActivity.lead_id).filter(LeadActivity.user_id == user_id),
            LeadActivity.created_at,
            start_dt,
            end_dt,
        ).all()
    ]
    touched_ids = list({*called_lead_ids, *act_lead_ids})

    period_filters = [
        _in_bounds(Lead.created_at),
        _in_bounds(Lead.assigned_at),
        _in_bounds(Lead.assignment_checked_at),
    ]
    if touched_ids:
        period_filters.append(Lead.id.in_(touched_ids))

    return query.filter(or_(*period_filters))


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _compute_avg_check_minutes(leads: List[Lead]) -> Optional[float]:
    durations = []
    for lead in leads:
        assigned = _as_utc(lead.assigned_at)
        checked = _as_utc(lead.assignment_checked_at)
        if assigned and checked:
            diff_min = (checked - assigned).total_seconds() / 60.0
            if diff_min >= 0:
                durations.append(diff_min)
    if not durations:
        return None
    return round(sum(durations) / len(durations), 1)


@router.get("/executives")
def list_executives_report(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    tz_offset_minutes: int = Query(0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("accounts:read")),
):
    """Admin/Manager comparison report across all Sales Executives."""
    if not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Admin or Sales Manager can view team executive reports.",
        )

    start_dt, end_dt = _resolve_date_bounds(start_date, end_date, tz_offset_minutes)
    now_utc = datetime.now(timezone.utc)

    users = db.query(User).filter(User.is_active == True).all()
    rows = []

    for u in users:
        role_name = u.role.name if u.role else "N/A"

        leads_q = db.query(Lead).filter(
            Lead.is_deleted == False,
            or_(Lead.assigned_to_id == u.id, Lead.created_by_id == u.id),
        )
        leads_q = _filter_leads_in_period(db, leads_q, u.id, start_dt, end_dt)
        user_leads = leads_q.all()

        assigned_leads = [l for l in user_leads if l.assigned_to_id == u.id]
        leads_unchecked = sum(1 for l in assigned_leads if l.is_assignment_checked is False)
        leads_converted = sum(1 for l in user_leads if l.is_converted)
        overdue_followups = sum(
            1
            for l in assigned_leads
            if l.next_followup_date
            and _as_utc(l.next_followup_date) < now_utc
            and l.status not in (LeadStatus.CONVERTED, LeadStatus.DEAD)
        )

        calls_q = db.query(Call).filter(Call.is_deleted == False, Call.created_by_id == u.id)
        calls_q = _apply_date_range(calls_q, Call.created_at, start_dt, end_dt)
        user_calls = calls_q.all()
        total_call_seconds = sum(int(c.duration or 0) for c in user_calls)

        opps_q = db.query(Opportunity).filter(
            Opportunity.is_deleted == False,
            or_(Opportunity.assigned_to_id == u.id, Opportunity.created_by_id == u.id),
        )
        opps_q = _apply_date_range(opps_q, Opportunity.created_at, start_dt, end_dt)
        user_opps = opps_q.all()
        deals_won = sum(1 for o in user_opps if o.stage == OpportunityStage.CLOSED_WON)
        won_revenue = sum(
            float(o.amount or 0)
            for o in user_opps
            if o.stage == OpportunityStage.CLOSED_WON
        )
        pipeline_value = sum(
            float(o.amount or 0)
            for o in user_opps
            if o.stage not in (OpportunityStage.CLOSED_WON, OpportunityStage.CLOSED_LOST)
        )

        tasks_q = db.query(Task).filter(
            Task.is_deleted == False,
            or_(Task.assigned_to_id == u.id, Task.created_by_id == u.id),
        )
        tasks_q = _apply_date_range(tasks_q, Task.created_at, start_dt, end_dt)
        user_tasks = tasks_q.all()
        tasks_completed = sum(1 for t in user_tasks if t.status == TaskStatus.COMPLETED)
        tasks_overdue = sum(
            1
            for t in user_tasks
            if t.due_date
            and _as_utc(t.due_date) < now_utc
            and t.status not in (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
        )

        last_audit = _as_utc(
            db.query(func.max(AuditLog.created_at))
            .filter(AuditLog.user_id == u.id)
            .scalar()
        )
        last_call = _as_utc(
            db.query(func.max(Call.created_at))
            .filter(Call.created_by_id == u.id, Call.is_deleted == False)
            .scalar()
        )
        activity_timestamps = [ts for ts in (last_audit, last_call) if ts is not None]
        last_activity_at = max(activity_timestamps).isoformat() if activity_timestamps else None

        rows.append(
            {
                "user_id": str(u.id),
                "full_name": u.full_name,
                "email": u.email,
                "role": role_name,
                "leads_assigned": len(assigned_leads),
                "leads_total": len(user_leads),
                "leads_unchecked": leads_unchecked,
                "leads_converted": leads_converted,
                "calls_count": len(user_calls),
                "total_call_minutes": round(total_call_seconds / 60.0, 1),
                "deals_total": len(user_opps),
                "deals_won": deals_won,
                "won_revenue": round(won_revenue, 2),
                "pipeline_value": round(pipeline_value, 2),
                "tasks_completed": tasks_completed,
                "tasks_overdue": tasks_overdue,
                "overdue_followups": overdue_followups,
                "avg_check_minutes": _compute_avg_check_minutes(assigned_leads),
                "last_activity_at": last_activity_at,
            }
        )

    rows.sort(
        key=lambda r: (
            0 if "sales" in (r["role"] or "").lower() else 1,
            -r["won_revenue"],
            -r["calls_count"],
            -r["leads_assigned"],
        )
    )
    return {"executives": rows}


@router.get("/executive/{user_id}")
def get_executive_detail_report(
    user_id: UUID,
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    tz_offset_minutes: int = Query(0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("accounts:read")),
):
    """Detailed activity, calls, deals, leads, tasks, and process timeline for a Sales Executive."""
    if not _is_admin_or_manager(current_user) and current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Admin, Sales Manager, or the executive themselves can view this report.",
        )

    exec_user = db.query(User).filter(User.id == user_id).first()
    if not exec_user:
        raise HTTPException(status_code=404, detail="Sales Executive not found")

    start_dt, end_dt = _resolve_date_bounds(start_date, end_date, tz_offset_minutes)
    now_utc = datetime.now(timezone.utc)
    local_offset = timedelta(minutes=tz_offset_minutes)

    def _to_local_day(dt: Optional[datetime]) -> Optional[str]:
        utc_dt = _as_utc(dt)
        if not utc_dt:
            return None
        return (utc_dt - local_offset).date().isoformat()

    # ── Leads ────────────────────────────────────────────────────────────────
    leads_q = db.query(Lead).filter(
        Lead.is_deleted == False,
        or_(Lead.assigned_to_id == user_id, Lead.created_by_id == user_id),
    )
    leads_q = _filter_leads_in_period(db, leads_q, user_id, start_dt, end_dt)
    leads = leads_q.order_by(Lead.created_at.desc()).all()

    assigned_leads = [l for l in leads if l.assigned_to_id == user_id]
    created_leads = [l for l in leads if l.created_by_id == user_id]
    leads_checked = sum(1 for l in assigned_leads if l.is_assignment_checked)
    leads_unchecked = sum(1 for l in assigned_leads if not l.is_assignment_checked)
    leads_converted = sum(1 for l in leads if l.is_converted)
    conversion_rate = round((leads_converted / len(leads) * 100) if leads else 0.0, 1)
    avg_check_minutes = _compute_avg_check_minutes(assigned_leads)
    overdue_followups = sum(
        1
        for l in assigned_leads
        if l.next_followup_date
        and _as_utc(l.next_followup_date) < now_utc
        and l.status not in (LeadStatus.CONVERTED, LeadStatus.DEAD)
    )

    lead_status_counts: Dict[str, int] = {}
    for l in leads:
        st = _enum_str(l.status, "NEW").lower()
        lead_status_counts[st] = lead_status_counts.get(st, 0) + 1

    # ── Calls ────────────────────────────────────────────────────────────────
    calls_q = db.query(Call).filter(Call.is_deleted == False, Call.created_by_id == user_id)
    calls_q = _apply_date_range(calls_q, Call.created_at, start_dt, end_dt)
    calls = calls_q.order_by(Call.created_at.desc()).all()

    total_call_seconds = sum(int(c.duration or 0) for c in calls)
    outcome_counts: Dict[str, int] = {}
    for c in calls:
        outcome = (c.outcome or "Logged").strip() or "Logged"
        outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1

    # ── Deals (Opportunities) ────────────────────────────────────────────────
    deals_q = db.query(Opportunity).filter(
        Opportunity.is_deleted == False,
        or_(Opportunity.assigned_to_id == user_id, Opportunity.created_by_id == user_id),
    )
    deals_q = _apply_date_range(deals_q, Opportunity.created_at, start_dt, end_dt)
    deals = deals_q.order_by(Opportunity.updated_at.desc()).all()

    deals_won = sum(1 for d in deals if d.stage == OpportunityStage.CLOSED_WON)
    deals_lost = sum(1 for d in deals if d.stage == OpportunityStage.CLOSED_LOST)
    deals_open = len(deals) - deals_won - deals_lost
    won_revenue = sum(
        float(d.amount or 0) for d in deals if d.stage == OpportunityStage.CLOSED_WON
    )
    pipeline_value = sum(
        float(d.amount or 0)
        for d in deals
        if d.stage not in (OpportunityStage.CLOSED_WON, OpportunityStage.CLOSED_LOST)
    )
    closed_deals = deals_won + deals_lost
    win_rate = round((deals_won / closed_deals * 100) if closed_deals else 0.0, 1)

    stage_map: Dict[str, Dict[str, Any]] = {}
    for d in deals:
        st = _enum_str(d.stage, "PROSPECTING").lower()
        if st not in stage_map:
            stage_map[st] = {"stage": st, "count": 0, "amount": 0.0}
        stage_map[st]["count"] += 1
        stage_map[st]["amount"] += float(d.amount or 0)

    # ── Quotations ───────────────────────────────────────────────────────────
    quotes_q = db.query(Quotation).filter(
        Quotation.is_deleted == False,
        Quotation.created_by_id == user_id,
    )
    quotes_q = _apply_date_range(quotes_q, Quotation.created_at, start_dt, end_dt)
    quotations = quotes_q.order_by(Quotation.created_at.desc()).all()
    quotations_value = sum(float(q.grand_total or 0) for q in quotations)

    # ── Tasks ────────────────────────────────────────────────────────────────
    tasks_q = db.query(Task).filter(
        Task.is_deleted == False,
        or_(Task.assigned_to_id == user_id, Task.created_by_id == user_id),
    )
    tasks_q = _apply_date_range(tasks_q, Task.created_at, start_dt, end_dt)
    tasks = tasks_q.order_by(Task.created_at.desc()).all()
    tasks_completed = sum(1 for t in tasks if t.status == TaskStatus.COMPLETED)
    tasks_pending = sum(
        1 for t in tasks if t.status in (TaskStatus.PENDING, TaskStatus.IN_PROGRESS)
    )
    tasks_overdue = sum(
        1
        for t in tasks
        if t.due_date
        and _as_utc(t.due_date) < now_utc
        and t.status not in (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
    )

    # ── Process Timeline (AuditLog + Call + LeadActivity + TimelineActivity + Deal + Task) ─
    audit_q = db.query(AuditLog).filter(AuditLog.user_id == user_id)
    audit_q = _apply_date_range(audit_q, AuditLog.created_at, start_dt, end_dt)
    audit_logs = audit_q.order_by(AuditLog.created_at.desc()).limit(100).all()

    lead_acts_q = db.query(LeadActivity).filter(LeadActivity.user_id == user_id)
    lead_acts_q = _apply_date_range(lead_acts_q, LeadActivity.created_at, start_dt, end_dt)
    lead_activities = lead_acts_q.order_by(LeadActivity.created_at.desc()).limit(100).all()

    timeline_q = db.query(TimelineActivity).filter(TimelineActivity.user_id == user_id)
    timeline_q = _apply_date_range(timeline_q, TimelineActivity.created_at, start_dt, end_dt)
    timeline_activities = timeline_q.order_by(TimelineActivity.created_at.desc()).limit(100).all()

    process_events: List[Dict[str, Any]] = []

    for log in audit_logs:
        act = _enum_str(log.action, "updated")
        process_events.append(
            {
                "id": f"audit-{log.id}",
                "category": "audit",
                "action": act,
                "title": f"{act.title()} {log.entity_type}",
                "description": log.details or f"{log.entity_type} record {act}",
                "entity_type": log.entity_type,
                "entity_id": str(log.entity_id) if log.entity_id else None,
                "timestamp": log.created_at.isoformat() if log.created_at else None,
            }
        )

    for c in calls[:50]:
        ctype = _enum_str(c.call_type, "outbound")
        lead_name = c.lead.full_name if c.lead else None
        acc_name = c.account.name if c.account else None
        dur = f"{c.duration}s" if c.duration else "0s"
        process_events.append(
            {
                "id": f"call-{c.id}",
                "category": "call",
                "action": ctype,
                "title": f"{ctype.title()} Call • {c.phone_number}",
                "description": f"Outcome: {c.outcome or 'Logged'} • Duration: {dur}"
                + (f" • Customer: {acc_name}" if acc_name else "")
                + (f" • Lead: {lead_name}" if lead_name else "")
                + (f" — {c.notes}" if c.notes else ""),
                "entity_type": "Call",
                "entity_id": str(c.id),
                "timestamp": c.created_at.isoformat() if c.created_at else None,
            }
        )

    for la in lead_activities:
        ltype = _enum_str(la.type, "OTHER")
        lead_name = la.lead.full_name if la.lead else "Lead"
        process_events.append(
            {
                "id": f"leadact-{la.id}",
                "category": "lead_activity",
                "action": ltype.lower(),
                "title": f"Lead {ltype.replace('_', ' ').title()}: {la.subject}",
                "description": f"{lead_name}"
                + (f" ({_enum_str(la.outcome)})" if la.outcome else "")
                + (f" — {la.description}" if la.description else ""),
                "entity_type": "Lead",
                "entity_id": str(la.lead_id),
                "timestamp": la.created_at.isoformat() if la.created_at else None,
            }
        )

    for ta in timeline_activities:
        atype = _enum_str(ta.activity_type, "OTHER")
        process_events.append(
            {
                "id": f"timeline-{ta.id}",
                "category": "timeline",
                "action": atype.lower(),
                "title": f"{ta.entity_type.title()} {atype.replace('_', ' ').title()}",
                "description": ta.content,
                "entity_type": ta.entity_type,
                "entity_id": str(ta.entity_id),
                "timestamp": ta.created_at.isoformat() if ta.created_at else None,
            }
        )

    process_events.sort(key=lambda e: e["timestamp"] or "", reverse=True)

    # ── Daily Trend ──────────────────────────────────────────────────────────
    trend_map: Dict[str, Dict[str, Any]] = {}

    def _bump_trend(day: Optional[str], field: str):
        if not day:
            return
        if day not in trend_map:
            trend_map[day] = {"date": day, "leads": 0, "calls": 0, "deals": 0, "activities": 0}
        trend_map[day][field] += 1

    for l in leads:
        _bump_trend(_to_local_day(l.created_at), "leads")
    for c in calls:
        _bump_trend(_to_local_day(c.created_at), "calls")
    for d in deals:
        _bump_trend(_to_local_day(d.created_at), "deals")
    for ev in process_events:
        if ev["timestamp"]:
            _bump_trend(ev["timestamp"][:10], "activities")

    daily_trend = [trend_map[k] for k in sorted(trend_map.keys())][-30:]

    # ── Automated Smart Insights ─────────────────────────────────────────────
    insights: List[Dict[str, str]] = []
    if leads_unchecked > 0:
        insights.append(
            {
                "level": "warning",
                "title": f"{leads_unchecked} Assigned Number(s) Unchecked",
                "description": "Executive still has unchecked leads/callback reminders waiting in New Assigned.",
            }
        )
    if overdue_followups > 0 or tasks_overdue > 0:
        insights.append(
            {
                "level": "warning",
                "title": f"{overdue_followups} Overdue Follow-up(s) & {tasks_overdue} Overdue Task(s)",
                "description": "Pending follow-ups or tasks need immediate executive attention.",
            }
        )
    if avg_check_minutes is not None:
        insights.append(
            {
                "level": "success" if avg_check_minutes <= 15 else "info",
                "title": f"Average Assignment Response: {avg_check_minutes} min",
                "description": "Fast acknowledgment SLA (<15m)"
                if avg_check_minutes <= 15
                else "Consider faster lead acknowledgement after assignment.",
            }
        )
    if deals_won > 0:
        insights.append(
            {
                "level": "success",
                "title": f"{deals_won} Deal(s) Won (₹{won_revenue:,.0f})",
                "description": f"Current win rate across closed deals is {win_rate}%.",
            }
        )
    if not insights:
        insights.append(
            {
                "level": "info",
                "title": "No Pending Alerts",
                "description": "All assigned leads are checked and no overdue tasks were found for this period.",
            }
        )

    # ── Customer & Lead Track Record Summaries ───────────────────────────────
    calls_by_acc: Dict[str, List[Call]] = {}
    calls_by_lead: Dict[str, List[Call]] = {}
    calls_by_opp: Dict[str, List[Call]] = {}
    for c in calls:
        if c.account_id:
            calls_by_acc.setdefault(str(c.account_id), []).append(c)
        if c.lead_id:
            calls_by_lead.setdefault(str(c.lead_id), []).append(c)
        if c.opportunity_id:
            calls_by_opp.setdefault(str(c.opportunity_id), []).append(c)

    lead_acts_by_lead: Dict[str, List[LeadActivity]] = {}
    for la in lead_activities:
        lead_acts_by_lead.setdefault(str(la.lead_id), []).append(la)

    tl_by_entity: Dict[str, List[TimelineActivity]] = {}
    for ta in timeline_activities:
        tl_by_entity.setdefault(f"{ta.entity_type}:{ta.entity_id}", []).append(ta)

    pending_tasks_by_lead: Dict[str, List[Task]] = {}
    pending_tasks_by_acc: Dict[str, List[Task]] = {}
    pending_tasks_by_opp: Dict[str, List[Task]] = {}
    for t in tasks:
        if t.status in (TaskStatus.PENDING, TaskStatus.IN_PROGRESS):
            if t.lead_id:
                pending_tasks_by_lead.setdefault(str(t.lead_id), []).append(t)
            if t.account_id:
                pending_tasks_by_acc.setdefault(str(t.account_id), []).append(t)
            if t.opportunity_id:
                pending_tasks_by_opp.setdefault(str(t.opportunity_id), []).append(t)

    deals_by_acc: Dict[str, List[Opportunity]] = {}
    deals_by_lead: Dict[str, List[Opportunity]] = {}
    for d in deals:
        if d.account_id:
            deals_by_acc.setdefault(str(d.account_id), []).append(d)
        if d.lead_id:
            deals_by_lead.setdefault(str(d.lead_id), []).append(d)

    leads_by_acc: Dict[str, List[Lead]] = {}
    for l in leads:
        linked_acc_id = l.converted_account_id or l.account_id
        if linked_acc_id:
            leads_by_acc.setdefault(str(linked_acc_id), []).append(l)

    customer_track_records: List[Dict[str, Any]] = []

    # Accounts owned by or linked via deals/converted leads to this executive
    exec_accounts = (
        db.query(Account)
        .filter(Account.is_deleted == False, Account.owner_id == user_id)
        .order_by(Account.updated_at.desc())
        .limit(50)
        .all()
    )
    seen_acc_ids = {str(a.id) for a in exec_accounts}
    for d in deals:
        if d.account and str(d.account.id) not in seen_acc_ids:
            exec_accounts.append(d.account)
            seen_acc_ids.add(str(d.account.id))

    for acc in exec_accounts:
        acc_id = str(acc.id)
        acc_deals = deals_by_acc.get(acc_id, [])
        top_deal = acc_deals[0] if acc_deals else None
        acc_linked_leads = leads_by_acc.get(acc_id, [])

        # Combine calls/activities/tasks across Customer, its Deals, and its Converted Leads
        acc_tl: List[TimelineActivity] = list(tl_by_entity.get(f"accounts:{acc_id}", []))
        acc_calls: List[Call] = list(calls_by_acc.get(acc_id, []))
        acc_lead_acts: List[LeadActivity] = []
        acc_pending: List[Task] = list(pending_tasks_by_acc.get(acc_id, []))

        for d_item in acc_deals:
            acc_calls.extend(calls_by_opp.get(str(d_item.id), []))
            acc_tl.extend(tl_by_entity.get(f"opportunities:{d_item.id}", []))
            acc_pending.extend(pending_tasks_by_opp.get(str(d_item.id), []))

        for ll in acc_linked_leads:
            ll_id = str(ll.id)
            acc_calls.extend(calls_by_lead.get(ll_id, []))
            acc_lead_acts.extend(lead_acts_by_lead.get(ll_id, []))
            acc_tl.extend(tl_by_entity.get(f"leads:{ll_id}", []))
            acc_pending.extend(pending_tasks_by_lead.get(ll_id, []))

        # Deduplicate calls & pending tasks by id
        seen_c_ids = set()
        dedup_calls: List[Call] = []
        for c in acc_calls:
            if c.id not in seen_c_ids:
                seen_c_ids.add(c.id)
                dedup_calls.append(c)
        dedup_calls.sort(key=lambda c: _as_utc(c.created_at) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

        seen_t_ids = set()
        dedup_pending: List[Task] = []
        for t in acc_pending:
            if t.id not in seen_t_ids:
                seen_t_ids.add(t.id)
                dedup_pending.append(t)
        dedup_pending.sort(key=lambda t: _as_utc(t.due_date) or datetime.max.replace(tzinfo=timezone.utc))

        acc_tl.sort(key=lambda x: _as_utc(x.activity_date or x.created_at) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        acc_lead_acts.sort(key=lambda x: _as_utc(x.activity_date or x.created_at) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

        disc_candidates = []
        if dedup_calls:
            c0 = dedup_calls[0]
            disc_candidates.append(
                (
                    _as_utc(c0.created_at) or datetime.min.replace(tzinfo=timezone.utc),
                    {
                        "title": f"Call • {c0.phone_number}",
                        "notes": c0.notes or c0.outcome or "Call logged",
                        "outcome": c0.outcome,
                        "timestamp": c0.created_at.isoformat() if c0.created_at else None,
                    },
                )
            )
        if acc_lead_acts:
            a0 = acc_lead_acts[0]
            disc_candidates.append(
                (
                    _as_utc(a0.activity_date or a0.created_at) or datetime.min.replace(tzinfo=timezone.utc),
                    {
                        "title": a0.subject,
                        "notes": a0.description or a0.subject,
                        "outcome": _enum_str(a0.outcome) if a0.outcome else None,
                        "timestamp": (a0.activity_date or a0.created_at).isoformat() if (a0.activity_date or a0.created_at) else None,
                    },
                )
            )
        if acc_tl:
            t0 = acc_tl[0]
            disc_candidates.append(
                (
                    _as_utc(t0.activity_date or t0.created_at) or datetime.min.replace(tzinfo=timezone.utc),
                    {
                        "title": _enum_str(t0.activity_type, "NOTE").replace("_", " ").title(),
                        "notes": t0.content,
                        "outcome": None,
                        "timestamp": (t0.activity_date or t0.created_at).isoformat() if (t0.activity_date or t0.created_at) else None,
                    },
                )
            )
        disc_candidates.sort(key=lambda item: item[0], reverse=True)
        last_disc = disc_candidates[0][1] if disc_candidates else None

        next_task = dedup_pending[0] if dedup_pending else None
        next_due = next_task.due_date if next_task else None
        next_due_utc = _as_utc(next_due)

        customer_track_records.append(
            {
                "kind": "account",
                "id": acc_id,
                "name": acc.name,
                "company": acc.contact_name or acc.name,
                "phone": acc.phone,
                "status": _enum_str(acc.type, "PROSPECT").lower(),
                "last_discussion": last_disc,
                "deal_name": top_deal.name if top_deal else None,
                "deal_stage": _enum_str(top_deal.stage, "PROSPECTING").lower() if top_deal else None,
                "deal_amount": float(top_deal.amount or 0) if top_deal else 0.0,
                "next_action": next_task.title if next_task else None,
                "next_followup_date": next_due.isoformat() if next_due else None,
                "is_overdue": bool(next_due_utc and next_due_utc < now_utc),
                "interactions_count": len(acc_tl) + len(dedup_calls) + len(acc_lead_acts),
            }
        )

    for l in leads[:50]:
        linked_acc_id = str(l.converted_account_id or l.account_id) if (l.converted_account_id or l.account_id) else None
        if linked_acc_id and linked_acc_id in seen_acc_ids:
            continue
        lid = str(l.id)
        l_calls = calls_by_lead.get(lid, [])
        l_acts = lead_acts_by_lead.get(lid, [])
        l_tl = tl_by_entity.get(f"leads:{lid}", [])
        l_deals = deals_by_lead.get(lid, [])
        top_deal = l_deals[0] if l_deals else None
        l_pending = pending_tasks_by_lead.get(lid, [])

        disc_candidates = []
        if l_calls:
            c0 = l_calls[0]
            disc_candidates.append(
                (
                    _as_utc(c0.created_at) or datetime.min.replace(tzinfo=timezone.utc),
                    {
                        "title": f"Call • {c0.phone_number}",
                        "notes": c0.notes or c0.outcome or "Call logged",
                        "outcome": c0.outcome,
                        "timestamp": c0.created_at.isoformat() if c0.created_at else None,
                    },
                )
            )
        if l_acts:
            a0 = l_acts[0]
            ts = _as_utc(a0.activity_date or a0.created_at) or datetime.min.replace(tzinfo=timezone.utc)
            disc_candidates.append(
                (
                    ts,
                    {
                        "title": a0.subject,
                        "notes": a0.description or a0.subject,
                        "outcome": _enum_str(a0.outcome) if a0.outcome else None,
                        "timestamp": (a0.activity_date or a0.created_at).isoformat() if (a0.activity_date or a0.created_at) else None,
                    },
                )
            )
        if not disc_candidates and l_tl:
            t0 = l_tl[0]
            ts = _as_utc(t0.activity_date or t0.created_at) or datetime.min.replace(tzinfo=timezone.utc)
            disc_candidates.append(
                (
                    ts,
                    {
                        "title": _enum_str(t0.activity_type, "NOTE").replace("_", " ").title(),
                        "notes": t0.content,
                        "outcome": None,
                        "timestamp": (t0.activity_date or t0.created_at).isoformat() if (t0.activity_date or t0.created_at) else None,
                    },
                )
            )
        disc_candidates.sort(key=lambda x: x[0], reverse=True)
        last_disc = disc_candidates[0][1] if disc_candidates else None

        next_task = l_pending[0] if l_pending else None
        next_due = next_task.due_date if next_task else l.next_followup_date
        next_due_utc = _as_utc(next_due)

        customer_track_records.append(
            {
                "kind": "lead",
                "id": lid,
                "name": l.full_name,
                "company": l.company,
                "phone": l.phone or l.mobile,
                "status": _enum_str(l.status, "NEW").lower(),
                "last_discussion": last_disc,
                "deal_name": top_deal.name if top_deal else None,
                "deal_stage": _enum_str(top_deal.stage, "PROSPECTING").lower() if top_deal else None,
                "deal_amount": float(top_deal.amount or 0) if top_deal else 0.0,
                "next_action": next_task.title if next_task else (l.remarks or None),
                "next_followup_date": next_due.isoformat() if next_due else None,
                "is_overdue": bool(
                    next_due_utc
                    and next_due_utc < now_utc
                    and l.status not in (LeadStatus.CONVERTED, LeadStatus.DEAD)
                ),
                "interactions_count": len(l_calls) + len(l_acts) + len(l_tl),
            }
        )

    return {
        "executive": {
            "id": str(exec_user.id),
            "first_name": exec_user.first_name,
            "last_name": exec_user.last_name,
            "full_name": exec_user.full_name,
            "email": exec_user.email,
            "phone": exec_user.phone,
            "role": exec_user.role.name if exec_user.role else "N/A",
            "is_active": exec_user.is_active,
        },
        "summary": {
            "leads_total": len(leads),
            "leads_assigned": len(assigned_leads),
            "leads_created": len(created_leads),
            "leads_checked": leads_checked,
            "leads_unchecked": leads_unchecked,
            "leads_converted": leads_converted,
            "conversion_rate": conversion_rate,
            "avg_check_minutes": avg_check_minutes,
            "overdue_followups": overdue_followups,
            "calls_count": len(calls),
            "total_call_seconds": total_call_seconds,
            "deals_total": len(deals),
            "deals_won": deals_won,
            "deals_lost": deals_lost,
            "deals_open": deals_open,
            "pipeline_value": round(pipeline_value, 2),
            "won_revenue": round(won_revenue, 2),
            "win_rate": win_rate,
            "quotations_count": len(quotations),
            "quotations_value": round(quotations_value, 2),
            "tasks_total": len(tasks),
            "tasks_completed": tasks_completed,
            "tasks_pending": tasks_pending,
            "tasks_overdue": tasks_overdue,
            "activities_count": len(process_events),
        },
        "insights": insights,
        "deal_stage_breakdown": list(stage_map.values()),
        "lead_status_breakdown": [
            {"status": k, "count": v} for k, v in lead_status_counts.items()
        ],
        "calls_by_outcome": [
            {"outcome": k, "count": v} for k, v in outcome_counts.items()
        ],
        "daily_trend": daily_trend,
        "calls": [
            {
                "id": str(c.id),
                "phone_number": c.phone_number,
                "call_type": _enum_str(c.call_type, "outbound"),
                "duration": c.duration or 0,
                "outcome": c.outcome,
                "notes": c.notes,
                "follow_up_date": c.follow_up_date.isoformat() if c.follow_up_date else None,
                "lead_name": (c.lead.full_name if c.lead else None) or (c.account.name if c.account else None),
                "account_name": c.account.name if c.account else None,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in calls[:50]
        ],
        "deals": [
            {
                "id": str(d.id),
                "name": d.name,
                "stage": _enum_str(d.stage, "PROSPECTING").lower(),
                "amount": float(d.amount or 0),
                "probability": float(d.probability) if d.probability is not None else None,
                "close_date": d.close_date.isoformat() if d.close_date else None,
                "account_id": str(d.account_id) if d.account_id else None,
                "account_name": d.account.name if d.account else None,
                "next_action": pending_tasks_by_opp[str(d.id)][0].title if pending_tasks_by_opp.get(str(d.id)) else None,
                "next_followup_date": (
                    pending_tasks_by_opp[str(d.id)][0].due_date.isoformat()
                    if pending_tasks_by_opp.get(str(d.id)) and pending_tasks_by_opp[str(d.id)][0].due_date
                    else None
                ),
                "is_won": d.is_won,
                "loss_reason": d.loss_reason,
                "created_at": d.created_at.isoformat() if d.created_at else None,
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
            for d in deals[:50]
        ],
        "customer_track_records": customer_track_records,
        "leads": [
            {
                "id": str(l.id),
                "full_name": l.full_name,
                "company": l.company,
                "phone": l.phone or l.mobile,
                "status": _enum_str(l.status, "NEW").lower(),
                "rating": _enum_str(l.rating).lower() if l.rating else None,
                "is_converted": l.is_converted,
                "is_assignment_checked": l.is_assignment_checked,
                "is_callback_reminder": l.is_callback_reminder,
                "reminder_note": l.reminder_note,
                "next_followup_date": l.next_followup_date.isoformat() if l.next_followup_date else None,
                "assigned_at": l.assigned_at.isoformat() if l.assigned_at else None,
                "assignment_checked_at": l.assignment_checked_at.isoformat() if l.assignment_checked_at else None,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in leads[:50]
        ],
        "tasks": [
            {
                "id": str(t.id),
                "title": t.title,
                "status": _enum_str(t.status, "PENDING").lower(),
                "priority": _enum_str(t.priority, "MEDIUM").lower(),
                "task_type": _enum_str(t.task_type, "task").lower(),
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in tasks[:50]
        ],
        "process_timeline": process_events[:100],
    }
