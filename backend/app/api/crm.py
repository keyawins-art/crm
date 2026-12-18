from app.schemas.activity import ActivityRead
from app.api.notifications import send_notification
from app.models.audit import NotificationType
from app.schemas.activity import ActivityCreate, ActivityRead
from datetime import date, datetime, timedelta, timezone
import math
import re
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Request, Depends, HTTPException, Query, status, BackgroundTasks, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.core.rbac import require_permission
from app.api.auth import get_current_user
from app.core.email import send_email
from app.core.workflow import execute_workflows
from app.core.security import get_password_hash
from app.models.lead import LeadStatus, LeadNote, LeadActivity, ActivityType, ActivityOutcome
from app.models.opportunity import OpportunityStage, QuotationItem
from app.models.call import Call, CallType
from app.models.task import Task, TaskStatus, TaskPriority, TaskType
from app.models.audit import AuditLog, AuditAction
from app.models.activity import TimelineActivity
from app.models import (
    Account,
    Contact,
    Lead,
    Opportunity,
    Product,
    Quotation,
    User,
    Role,
    CompanySettings,
)
from app.schemas.company_settings import CompanySettingsRead, CompanySettingsUpdate, CompanyIdentityRead
from app.schemas.crm import (
    AccountCreate, AccountRead, AccountUpdate,
    ContactCreate, ContactRead, ContactUpdate,
    LeadCreate, LeadRead, LeadUpdate, LeadConvert, LeadConversionResponse, LeadQuickAssignRequest, DuplicateLeadMatch, DuplicatePhoneCheckResponse, LeadCallbackReminderRequest, LeadNoteCreate, LeadNoteRead, LeadActivityCreate, LeadActivityRead, TrackInteractionCreate, DashboardRead, KPIRead, MonthlyLeadChart, RevenueChart, FunnelChart, AuditLogRead,
    OpportunityCreate, OpportunityRead, OpportunityUpdate,
    ProductCreate, ProductRead, ProductUpdate,
    QuotationCreate, QuotationRead, QuotationUpdate,
    UserCreate, UserRead, UserUpdate, RoleRead, PaginatedResponse
)
from typing import Union

router = APIRouter(prefix="/crm", tags=["CRM"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()



def log_audit(db: Session, user: User, action: AuditAction, entity_type: str, entity_id: UUID):
    user_name = user.first_name or "User"
    action_str = "created" if action == AuditAction.CREATED else "updated" if action == AuditAction.UPDATED else "deleted"
    message = f"{user_name} {action_str} {entity_type}"
    
    audit_log = AuditLog(
        user_id=user.id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=message
    )
    db.add(audit_log)
    # We do NOT commit here, we rely on the caller's transaction


@router.get("/health", include_in_schema=False)
def health_check():
    return {"status": "ok"}






def sanitize_account_data(data: dict) -> dict:
    from app.models.account import AccountType, AccountIndustry

    if "type" in data and data["type"]:
        try:
            data["type"] = AccountType(str(data["type"]).lower())
        except Exception:
            data["type"] = AccountType.PROSPECT

    if "industry" in data and data["industry"]:
        try:
            data["industry"] = AccountIndustry(str(data["industry"]).lower())
        except Exception:
            try:
                data["industry"] = AccountIndustry.OTHER
            except Exception:
                data["industry"] = None

    str_limits = {
        "name": 255,
        "website": 255,
        "phone": 20,
        "email": 255,
        "billing_street": 255,
        "billing_city": 100,
        "billing_state": 100,
        "billing_country": 100,
        "billing_pincode": 20,
        "shipping_street": 255,
        "shipping_city": 100,
        "shipping_state": 100,
        "shipping_country": 100,
        "shipping_pincode": 20,
        "gst_number": 20,
        "pan_number": 20,
        "contact_name": 255,
        "source": 255,
        "product_of_interest": 255,
    }

    for key, max_len in str_limits.items():
        if key in data and isinstance(data[key], str) and data[key]:
            data[key] = data[key][:max_len]

    return data


# Accounts
@router.post("/accounts", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
def create_account(
    payload: AccountCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("accounts:create")),
    db: Session = Depends(get_db),
):
    # Duplicate Customer Check: Company Name, GST, Email, Phone
    from sqlalchemy import or_, func
    dup_filters = []
    
    if payload.name and payload.name.strip():
        dup_filters.append(func.lower(Account.name) == payload.name.strip().lower())
    if payload.gst_number and payload.gst_number.strip():
        dup_filters.append(func.lower(Account.gst_number) == payload.gst_number.strip().lower())
    if payload.email and payload.email.strip():
        dup_filters.append(func.lower(Account.email) == payload.email.strip().lower())
    if payload.phone and payload.phone.strip():
        dup_filters.append(Account.phone == payload.phone.strip())
        
    if dup_filters:
        existing = db.query(Account).filter(
            Account.is_deleted == False,
            or_(*dup_filters)
        ).first()
        if existing:
            owner_info = "Unassigned"
            if getattr(existing, "owner", None):
                owner_info = f"{existing.owner.first_name} {existing.owner.last_name or ''} ({existing.owner.email})"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Customer details match an existing customer assigned to {owner_info}."
            )

    account_data = sanitize_account_data(payload.model_dump(exclude_none=True))
    obj = Account(**account_data)
    
    # Auto-assign ownership if applicable
    if hasattr(obj, 'owner_id') and not getattr(obj, 'owner_id', None):
        obj.owner_id = current_user.id
    elif hasattr(obj, 'assigned_to_id') and not getattr(obj, 'assigned_to_id', None):
        obj.assigned_to_id = current_user.id
        
    if hasattr(obj, 'created_by_id') and not getattr(obj, 'created_by_id', None):
        obj.created_by_id = current_user.id

    if obj.owner_id and obj.owner_id != current_user.id:
        obj.is_assignment_checked = False
        obj.assigned_at = datetime.now(timezone.utc)
    else:
        obj.is_assignment_checked = True

    try:
        db.add(obj)
        db.flush()

        # Create associated primary contact if contact_name provided
        if obj.contact_name:
            parts = obj.contact_name.strip().split(maxsplit=1)
            first_n = parts[0][:100]
            last_n = (parts[1] if len(parts) > 1 else "")[:100]
            contact = Contact(
                first_name=first_n,
                last_name=last_n,
                email=obj.email[:255] if obj.email else None,
                phone=obj.phone[:20] if obj.phone else None,
                account_id=obj.id,
                owner_id=obj.owner_id or current_user.id,
                mailing_city=obj.billing_city[:100] if obj.billing_city else None,
                mailing_state=obj.billing_state[:100] if obj.billing_state else None,
            )
            db.add(contact)
            db.flush()

        log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)
        if obj.owner_id and obj.owner_id != current_user.id:
            send_notification(
                db=db,
                user_id=obj.owner_id,
                title="Customer Assigned",
                message=f"You have been assigned a new customer: {obj.name}",
                type=NotificationType.INFO,
            )
        db.commit()
        db.refresh(obj)
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Failed to create customer: {str(e)}")

    if obj.email:
        background_tasks.add_task(
            send_email,
            obj.email,
            "Welcome to our CRM!",
            f"Hi {obj.name},\n\nThank you for connecting with us. We will follow up shortly.\n\nBest regards,\nSales Team"
        )
    return obj


def _enrich_account_summaries(db: Session, accounts: List[Account]) -> List[dict]:
    """Attach latest discussion, deal progress, and next follow-up info to Account rows."""
    if not accounts:
        return []

    acc_ids = [a.id for a in accounts]
    now_utc = datetime.now(timezone.utc)

    linked_leads = (
        db.query(Lead)
        .filter(
            Lead.is_deleted == False,
            or_(Lead.converted_account_id.in_(acc_ids), Lead.account_id.in_(acc_ids)),
        )
        .all()
    )
    leads_by_acc: dict = {}
    lead_to_acc: dict = {}
    for l in linked_leads:
        aid = l.converted_account_id or l.account_id
        if aid:
            leads_by_acc.setdefault(aid, []).append(l)
            lead_to_acc[l.id] = aid
    lead_ids = [l.id for l in linked_leads]

    contacts = (
        db.query(Contact)
        .filter(Contact.account_id.in_(acc_ids), Contact.is_deleted == False)
        .all()
    )
    contact_to_acc = {c.id: c.account_id for c in contacts}
    contact_ids = [c.id for c in contacts]

    opps = (
        db.query(Opportunity)
        .filter(Opportunity.account_id.in_(acc_ids), Opportunity.is_deleted == False)
        .order_by(Opportunity.updated_at.desc())
        .all()
    )
    opps_by_acc: dict = {}
    opp_to_acc: dict = {}
    for o in opps:
        if o.account_id:
            opps_by_acc.setdefault(o.account_id, []).append(o)
            opp_to_acc[o.id] = o.account_id
    opp_ids = [o.id for o in opps]

    # Calls linked directly to account, its contacts, leads, or deals
    call_filters = [Call.account_id.in_(acc_ids)]
    if contact_ids:
        call_filters.append(Call.contact_id.in_(contact_ids))
    if lead_ids:
        call_filters.append(Call.lead_id.in_(lead_ids))
    if opp_ids:
        call_filters.append(Call.opportunity_id.in_(opp_ids))
    calls = (
        db.query(Call)
        .filter(Call.is_deleted == False, or_(*call_filters))
        .order_by(Call.created_at.desc())
        .all()
    )

    calls_by_acc: dict = {}
    for c in calls:
        aid = (
            c.account_id
            or (contact_to_acc.get(c.contact_id) if c.contact_id else None)
            or (lead_to_acc.get(c.lead_id) if c.lead_id else None)
            or (opp_to_acc.get(c.opportunity_id) if c.opportunity_id else None)
        )
        if aid:
            calls_by_acc.setdefault(aid, []).append(c)

    # Timeline activities
    tl_filters = [(TimelineActivity.entity_type == "accounts") & (TimelineActivity.entity_id.in_(acc_ids))]
    if lead_ids:
        tl_filters.append((TimelineActivity.entity_type == "leads") & (TimelineActivity.entity_id.in_(lead_ids)))
    if opp_ids:
        tl_filters.append((TimelineActivity.entity_type == "opportunities") & (TimelineActivity.entity_id.in_(opp_ids)))
    tl_acts = (
        db.query(TimelineActivity)
        .filter(or_(*tl_filters))
        .order_by(TimelineActivity.created_at.desc())
        .all()
    )
    tl_by_acc: dict = {}
    for ta in tl_acts:
        aid = None
        if ta.entity_type == "accounts":
            aid = ta.entity_id
        elif ta.entity_type == "leads":
            aid = lead_to_acc.get(ta.entity_id)
        elif ta.entity_type == "opportunities":
            aid = opp_to_acc.get(ta.entity_id)
        if aid:
            tl_by_acc.setdefault(aid, []).append(ta)

    # Pending Tasks
    task_filters = [Task.account_id.in_(acc_ids)]
    if lead_ids:
        task_filters.append(Task.lead_id.in_(lead_ids))
    if opp_ids:
        task_filters.append(Task.opportunity_id.in_(opp_ids))
    tasks = (
        db.query(Task)
        .filter(
            Task.is_deleted == False,
            Task.status.in_([TaskStatus.PENDING, TaskStatus.IN_PROGRESS]),
            or_(*task_filters),
        )
        .order_by(Task.due_date.asc().nullslast())
        .all()
    )
    tasks_by_acc: dict = {}
    for t in tasks:
        aid = (
            t.account_id
            or (lead_to_acc.get(t.lead_id) if t.lead_id else None)
            or (opp_to_acc.get(t.opportunity_id) if t.opportunity_id else None)
        )
        if aid:
            tasks_by_acc.setdefault(aid, []).append(t)

    enriched: List[dict] = []
    for acc in accounts:
        data = AccountRead.model_validate(acc).model_dump()
        acc_calls = calls_by_acc.get(acc.id, [])
        acc_tl = tl_by_acc.get(acc.id, [])
        acc_deals = opps_by_acc.get(acc.id, [])
        acc_tasks = tasks_by_acc.get(acc.id, [])

        disc_candidates = []
        if acc_calls:
            c0 = acc_calls[0]
            ts = _ts_utc(c0.created_at) or datetime.min.replace(tzinfo=timezone.utc)
            disc_candidates.append((ts, c0.notes or c0.outcome or "Call logged", c0.outcome, c0.created_at))
        if acc_tl:
            t0 = acc_tl[0]
            dt_val = t0.activity_date or t0.created_at
            ts = _ts_utc(dt_val) or datetime.min.replace(tzinfo=timezone.utc)
            disc_candidates.append((ts, t0.content, _enum_val(t0.activity_type, "NOTE").lower(), dt_val))
        disc_candidates.sort(key=lambda item: item[0], reverse=True)

        if disc_candidates:
            data["last_discussion_note"] = disc_candidates[0][1]
            data["last_discussion_outcome"] = disc_candidates[0][2]
            data["last_discussion_at"] = disc_candidates[0][3]

        if acc_deals:
            top_deal = acc_deals[0]
            data["active_deal_name"] = top_deal.name
            data["active_deal_stage"] = _enum_val(top_deal.stage, "PROSPECTING").lower()
            data["active_deal_amount"] = float(top_deal.amount or 0)

        if acc_tasks:
            nt = acc_tasks[0]
            due_utc = _ts_utc(nt.due_date)
            data["next_action"] = nt.title
            data["next_followup_date"] = nt.due_date
            data["is_followup_overdue"] = bool(due_utc and due_utc < now_utc)

        data["interactions_count"] = len(acc_calls) + len(acc_tl)
        enriched.append(data)

    return enriched


@router.get("/accounts", response_model=PaginatedResponse[AccountRead])
def list_accounts(
    request: Request,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(20, ge=1, le=1000, description="Items per page"),
    sort: Optional[str] = Query(None, description="Field to sort by"),
    order: str = Query("desc", pattern="^(asc|desc)$", description="Sort order"),
    include_deleted: bool = False,
    search: Optional[str] = None,
    industry: Optional[str] = None,
    type: Optional[str] = None,
    is_assignment_checked: Optional[bool] = None,
    is_callback_reminder: Optional[bool] = None,
):
    query = db.query(Account)
    if not include_deleted:
        query = query.filter(Account.is_deleted == False)

    if is_assignment_checked is not None:
        query = query.filter(Account.is_assignment_checked == is_assignment_checked)
    if is_callback_reminder is not None:
        query = query.filter(Account.is_callback_reminder == is_callback_reminder)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            query = query.filter(Account.owner_id == current_user.id)
        elif hasattr(Account, 'assigned_to_id'):
            if hasattr(Account, 'created_by_id'):
                query = query.filter(or_(Account.assigned_to_id == current_user.id, Account.created_by_id == current_user.id))
            else:
                query = query.filter(Account.assigned_to_id == current_user.id)
        elif hasattr(Account, 'created_by_id'):
            query = query.filter(Account.created_by_id == current_user.id)

    if search:
        search_filters = []
        for field in [
            'name',
            'first_name',
            'last_name',
            'email',
            'phone',
            'company',
            'subject',
            'contact_name',
            'gst_number',
            'product_of_interest',
            'billing_city',
            'source',
            'description',
        ]:
            if hasattr(Account, field):
                search_filters.append(getattr(Account, field).ilike(f"%{search}%"))
        if search_filters:
            query = query.filter(or_(*search_filters))

    if type:
        from app.models.account import AccountType
        try:
            query = query.filter(Account.type == AccountType(type.strip().lower()))
        except Exception:
            pass

    # Dynamic Field Filtering
    known_params = {"page", "size", "sort", "order", "include_deleted", "search", "type", "is_assignment_checked", "is_callback_reminder"}
    for key, value in request.query_params.items():
        if key not in known_params and hasattr(Account, key):
            query = query.filter(getattr(Account, key) == value)

    # Sorting — pin active callback reminders & unchecked assignments at top
    if sort and hasattr(Account, sort):
        sort_attr = getattr(Account, sort)
        if order == "desc":
            query = query.order_by(sort_attr.desc())
        else:
            query = query.order_by(sort_attr.asc())
    else:
        if order == "desc":
            is_top_stack = or_(
                Account.is_callback_reminder == True,
                Account.is_assignment_checked == False,
            )
            stack_rank = case((is_top_stack, 1), else_=0)
            sort_ts = case(
                (is_top_stack, func.coalesce(Account.assigned_at, Account.created_at)),
                else_=Account.created_at,
            )
            query = query.order_by(stack_rank.desc(), sort_ts.desc())
        else:
            query = query.order_by(Account.created_at.asc())

    total = query.count()
    offset = (page - 1) * size
    
    items = query.offset(offset).limit(size).all()
    
    import math
    return {
        "items": _enrich_account_summaries(db, items),
        "page": page,
        "size": size,
        "total": total,
        "pages": math.ceil(total / size) if size > 0 else 0
    }


@router.get("/accounts/check-duplicate-phone", response_model=DuplicatePhoneCheckResponse)
def check_duplicate_account_phone(
    mobile: str = Query(..., min_length=5, description="Mobile/phone number to check"),
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    """Check whether a mobile/phone number already exists on any active Customer or Lead."""
    matches = _find_all_duplicate_phone_matches(db, mobile)
    return DuplicatePhoneCheckResponse(
        exists=len(matches) > 0,
        matches=matches,
    )


@router.get("/accounts/new-assigned", response_model=List[AccountRead])
def list_new_assigned_accounts(
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    """Return unchecked newly assigned or callback-reminded customers for the current user."""
    items = (
        db.query(Account)
        .filter(
            Account.is_deleted == False,
            Account.owner_id == current_user.id,
            Account.is_assignment_checked == False,
        )
        .order_by(Account.assigned_at.desc().nullslast(), Account.created_at.desc())
        .all()
    )
    return _enrich_account_summaries(db, items)


@router.post("/accounts/{id}/check-assignment", response_model=AccountRead)
def check_account_assignment(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    """Mark a newly assigned or callback-reminded customer as acknowledged (keeps callback reminder active until completed)."""
    obj = db.query(Account).filter(Account.id == id, Account.is_deleted == False).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Customer not found")

    if obj.owner_id != current_user.id and not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned executive or an admin can check this customer.",
        )

    if not obj.is_assignment_checked:
        obj.is_assignment_checked = True
        obj.assignment_checked_at = datetime.now(timezone.utc)
        log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
        db.commit()
        db.refresh(obj)

    return _enrich_account_summaries(db, [obj])[0]


@router.post("/accounts/{id}/complete-callback", response_model=AccountRead)
def complete_account_callback(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    """Clear active callback reminder on a Customer and log today's callback completion."""
    obj = db.query(Account).filter(Account.id == id, Account.is_deleted == False).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Customer not found")

    if obj.owner_id != current_user.id and not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned executive or an admin can complete this callback reminder.",
        )

    if obj.is_callback_reminder or not obj.is_assignment_checked:
        now_utc = datetime.now(timezone.utc)
        note_text = (
            f"Callback completed for reminder: {obj.reminder_note}"
            if obj.reminder_note
            else "Callback reminder completed"
        )
        obj.is_assignment_checked = True
        obj.is_callback_reminder = False
        obj.assignment_checked_at = obj.assignment_checked_at or now_utc

        primary_contact = (
            db.query(Contact)
            .filter(Contact.account_id == obj.id, Contact.is_deleted == False)
            .order_by(Contact.created_at.asc())
            .first()
        )
        top_opp = (
            db.query(Opportunity)
            .filter(Opportunity.account_id == obj.id, Opportunity.is_deleted == False)
            .order_by(Opportunity.updated_at.desc())
            .first()
        )
        db.add(
            Call(
                phone_number=obj.phone or "Unknown",
                call_type=CallType.OUTBOUND,
                outcome="Callback Completed",
                notes=note_text,
                created_by_id=current_user.id,
                account_id=obj.id,
                contact_id=primary_contact.id if primary_contact else None,
                opportunity_id=top_opp.id if top_opp else None,
                created_at=now_utc,
            )
        )
        db.add(
            TimelineActivity(
                entity_type="accounts",
                entity_id=obj.id,
                activity_type="CALL",
                content=note_text,
                activity_date=now_utc,
                user_id=current_user.id,
            )
        )
        log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
        db.commit()
        db.refresh(obj)

    return _enrich_account_summaries(db, [obj])[0]


@router.post("/accounts/{id}/callback-reminder", response_model=AccountRead)
def send_account_callback_reminder(
    id: UUID,
    payload: LeadCallbackReminderRequest,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    """Send a callback reminder to the Sales Executive who owns this Customer."""
    if not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Admin or Sales Manager can send callback reminders.",
        )

    obj = db.query(Account).filter(Account.id == id, Account.is_deleted == False).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Customer not found")

    if not obj.owner_id:
        raise HTTPException(
            status_code=400,
            detail="This customer is not currently assigned to any executive.",
        )

    now_utc = datetime.now(timezone.utc)
    note_clean = (payload.note or "").strip() or "Please call this customer back."
    display_label = f"{obj.name}" + (f" ({obj.phone})" if obj.phone else "")

    obj.is_assignment_checked = False
    obj.is_callback_reminder = True
    obj.reminder_note = note_clean
    obj.assigned_at = now_utc
    obj.assignment_checked_at = None

    assignee_name = obj.owner.full_name if obj.owner else str(obj.owner_id)
    audit_log = AuditLog(
        user_id=current_user.id,
        entity_type="Account",
        entity_id=obj.id,
        action=AuditAction.UPDATED,
        details=f"Sent callback reminder to {assignee_name} for {display_label}: {note_clean}",
    )
    db.add(audit_log)

    send_notification(
        db=db,
        user_id=obj.owner_id,
        title="Customer Callback Reminder",
        message=f"Please call {display_label} back. Note: {note_clean}",
        type=NotificationType.WARNING,
    )

    db.commit()
    db.refresh(obj)
    return _enrich_account_summaries(db, [obj])[0]


@router.get("/accounts/{id}", response_model=AccountRead)
def get_account(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Account).filter(Account.id == id, Account.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            query = query.filter(Account.owner_id == current_user.id)
        elif hasattr(Account, 'assigned_to_id'):
            if hasattr(Account, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Account.assigned_to_id == current_user.id, Account.created_by_id == current_user.id))
            else:
                query = query.filter(Account.assigned_to_id == current_user.id)
        elif hasattr(Account, 'created_by_id'):
            query = query.filter(Account.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Account not found")
    return obj


@router.get("/accounts/{id}/context")
def get_account_context(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Account).filter(Account.id == id, Account.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            query = query.filter(Account.owner_id == current_user.id)
        elif hasattr(Account, 'assigned_to_id'):
            if hasattr(Account, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Account.assigned_to_id == current_user.id, Account.created_by_id == current_user.id))
            else:
                query = query.filter(Account.assigned_to_id == current_user.id)
        elif hasattr(Account, 'created_by_id'):
            query = query.filter(Account.created_by_id == current_user.id)

    account = query.first()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    contact = db.query(Contact).filter(Contact.account_id == id, Contact.is_deleted == False).order_by(Contact.created_at.asc()).first()

    billing_parts = [account.billing_street, account.billing_city, account.billing_state, account.billing_pincode]
    shipping_parts = [account.shipping_street, account.shipping_city, account.shipping_state, account.shipping_pincode]
    
    billing_address = ", ".join(p for p in billing_parts if p)
    shipping_address = ", ".join(p for p in shipping_parts if p)

    return {
        "account": {
            "name": account.name,
            "phone": account.phone,
            "email": account.email,
            "gst_number": account.gst_number,
            "industry": account.industry,
            "annual_revenue": account.annual_revenue,
            "product_of_interest": account.product_of_interest,
        },
        "primary_contact": {
            "first_name": contact.first_name if contact else None,
            "last_name": contact.last_name if contact else None,
            "phone": contact.phone if contact else None,
            "email": contact.email if contact else None,
            "title": contact.title if contact else None,
        } if contact else None,
        "billing_address": billing_address,
        "shipping_address": shipping_address,
    }

@router.put("/accounts/{id}", response_model=AccountRead)
def update_account(
    id: UUID,
    payload: AccountUpdate,
    current_user: User = Depends(require_permission("accounts:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Account).filter(Account.id == id, Account.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            query = query.filter(Account.owner_id == current_user.id)
        elif hasattr(Account, 'assigned_to_id'):
            if hasattr(Account, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Account.assigned_to_id == current_user.id, Account.created_by_id == current_user.id))
            else:
                query = query.filter(Account.assigned_to_id == current_user.id)
        elif hasattr(Account, 'created_by_id'):
            query = query.filter(Account.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Account not found")
    
    previous_owner_id = obj.owner_id
    update_data = sanitize_account_data(payload.model_dump(exclude_unset=True))
    for key, value in update_data.items():
        setattr(obj, key, value)

    new_owner_id = update_data.get("owner_id")
    if (
        "owner_id" in update_data
        and new_owner_id
        and new_owner_id != previous_owner_id
        and new_owner_id != current_user.id
    ):
        obj.is_assignment_checked = False
        obj.is_callback_reminder = False
        obj.assigned_at = datetime.now(timezone.utc)
        obj.assignment_checked_at = None
        send_notification(
            db=db,
            user_id=new_owner_id,
            title="Customer Assigned",
            message=f"You have been assigned a customer: {obj.name}",
            type=NotificationType.INFO,
        )

    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return _enrich_account_summaries(db, [obj])[0]


@router.delete("/accounts/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:delete")),
    db: Session = Depends(get_db),
):
    from sqlalchemy.sql import func
    query = db.query(Account).filter(Account.id == id, Account.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            query = query.filter(Account.owner_id == current_user.id)
        elif hasattr(Account, 'assigned_to_id'):
            if hasattr(Account, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Account.assigned_to_id == current_user.id, Account.created_by_id == current_user.id))
            else:
                query = query.filter(Account.assigned_to_id == current_user.id)
        elif hasattr(Account, 'created_by_id'):
            query = query.filter(Account.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Account not found")
        
    obj.is_deleted = True
    obj.deleted_at = func.now()
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.delete("/accounts/{id}/hard", status_code=status.HTTP_204_NO_CONTENT)
def hard_delete_account(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:delete")),
    db: Session = Depends(get_db),
):
    query = db.query(Account).filter(Account.id == id)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            query = query.filter(Account.owner_id == current_user.id)
        elif hasattr(Account, 'assigned_to_id'):
            if hasattr(Account, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Account.assigned_to_id == current_user.id, Account.created_by_id == current_user.id))
            else:
                query = query.filter(Account.assigned_to_id == current_user.id)
        elif hasattr(Account, 'created_by_id'):
            query = query.filter(Account.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Account not found")
        
    db.delete(obj)
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.post("/accounts/{id}/restore", response_model=AccountRead)
def restore_account(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Account).filter(Account.id == id, Account.is_deleted == True)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            query = query.filter(Account.owner_id == current_user.id)
        elif hasattr(Account, 'assigned_to_id'):
            if hasattr(Account, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Account.assigned_to_id == current_user.id, Account.created_by_id == current_user.id))
            else:
                query = query.filter(Account.assigned_to_id == current_user.id)
        elif hasattr(Account, 'created_by_id'):
            query = query.filter(Account.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Account not found or not deleted")
        
    obj.is_deleted = False
    obj.deleted_at = None
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


# Contacts
@router.post("/contacts", response_model=ContactRead, status_code=status.HTTP_201_CREATED)
def create_contact(
    payload: ContactCreate,
    current_user: User = Depends(require_permission("contacts:create")),
    db: Session = Depends(get_db),
):
    if payload.email and db.query(Contact).filter(Contact.email == payload.email, Contact.is_deleted == False).first():
        raise HTTPException(status_code=400, detail="Contact with this email already exists")
    obj = Contact(**payload.model_dump(exclude_none=True))
    
    # Auto-assign ownership if applicable
    if hasattr(obj, 'owner_id') and not getattr(obj, 'owner_id', None):
        obj.owner_id = current_user.id
    elif hasattr(obj, 'assigned_to_id') and not getattr(obj, 'assigned_to_id', None):
        obj.assigned_to_id = current_user.id
        
    if hasattr(obj, 'created_by_id') and not getattr(obj, 'created_by_id', None):
        obj.created_by_id = current_user.id

    db.add(obj)
    db.flush()
    log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)
    db.commit()
    log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)
    db.commit() # secondary commit for audit if needed, but actually we should log before commit.
    db.refresh(obj)
    return obj


@router.get("/contacts", response_model=PaginatedResponse[ContactRead])
def list_contacts(
    request: Request,
    current_user: User = Depends(require_permission("contacts:read")),
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(20, ge=1, le=1000, description="Items per page"),
    sort: Optional[str] = Query(None, description="Field to sort by"),
    order: str = Query("desc", pattern="^(asc|desc)$", description="Sort order"),
    include_deleted: bool = False,
    search: Optional[str] = None,
):
    query = db.query(Contact)
    if not include_deleted:
        query = query.filter(Contact.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Contact, 'owner_id'):
            query = query.filter(Contact.owner_id == current_user.id)
        elif hasattr(Contact, 'assigned_to_id'):
            if hasattr(Contact, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Contact.assigned_to_id == current_user.id, Contact.created_by_id == current_user.id))
            else:
                query = query.filter(Contact.assigned_to_id == current_user.id)
        elif hasattr(Contact, 'created_by_id'):
            query = query.filter(Contact.created_by_id == current_user.id)

    if search:
        search_filters = []
        for field in ['name', 'first_name', 'last_name', 'email', 'phone', 'company', 'subject']:
            if hasattr(Contact, field):
                search_filters.append(getattr(Contact, field).ilike(f"%{search}%"))
        if search_filters:
            from sqlalchemy import or_
            query = query.filter(or_(*search_filters))

    # Dynamic Field Filtering
    known_params = {"page", "size", "sort", "order", "include_deleted", "search"}
    for key, value in request.query_params.items():
        if key not in known_params and hasattr(Contact, key):
            query = query.filter(getattr(Contact, key) == value)

    # Sorting
    if sort and hasattr(Contact, sort):
        sort_attr = getattr(Contact, sort)
        if order == "desc":
            query = query.order_by(sort_attr.desc())
        else:
            query = query.order_by(sort_attr.asc())
    else:
        # Default sort by created_at if it exists
        if hasattr(Contact, 'created_at'):
            if order == "desc":
                query = query.order_by(Contact.created_at.desc())
            else:
                query = query.order_by(Contact.created_at.asc())

    total = query.count()
    offset = (page - 1) * size
    
    items = query.offset(offset).limit(size).all()
    
    import math
    return {
        "items": items,
        "page": page,
        "size": size,
        "total": total,
        "pages": math.ceil(total / size) if size > 0 else 0
    }


@router.get("/contacts/{id}", response_model=ContactRead)
def get_contact(
    id: UUID,
    current_user: User = Depends(require_permission("contacts:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Contact).filter(Contact.id == id, Contact.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Contact, 'owner_id'):
            query = query.filter(Contact.owner_id == current_user.id)
        elif hasattr(Contact, 'assigned_to_id'):
            if hasattr(Contact, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Contact.assigned_to_id == current_user.id, Contact.created_by_id == current_user.id))
            else:
                query = query.filter(Contact.assigned_to_id == current_user.id)
        elif hasattr(Contact, 'created_by_id'):
            query = query.filter(Contact.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Contact not found")
    return obj


@router.put("/contacts/{id}", response_model=ContactRead)
def update_contact(
    id: UUID,
    payload: ContactUpdate,
    current_user: User = Depends(require_permission("contacts:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Contact).filter(Contact.id == id, Contact.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Contact, 'owner_id'):
            query = query.filter(Contact.owner_id == current_user.id)
        elif hasattr(Contact, 'assigned_to_id'):
            if hasattr(Contact, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Contact.assigned_to_id == current_user.id, Contact.created_by_id == current_user.id))
            else:
                query = query.filter(Contact.assigned_to_id == current_user.id)
        elif hasattr(Contact, 'created_by_id'):
            query = query.filter(Contact.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Contact not found")
    
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(obj, key, value)
        
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/contacts/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_contact(
    id: UUID,
    current_user: User = Depends(require_permission("contacts:delete")),
    db: Session = Depends(get_db),
):
    from sqlalchemy.sql import func
    query = db.query(Contact).filter(Contact.id == id, Contact.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Contact, 'owner_id'):
            query = query.filter(Contact.owner_id == current_user.id)
        elif hasattr(Contact, 'assigned_to_id'):
            if hasattr(Contact, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Contact.assigned_to_id == current_user.id, Contact.created_by_id == current_user.id))
            else:
                query = query.filter(Contact.assigned_to_id == current_user.id)
        elif hasattr(Contact, 'created_by_id'):
            query = query.filter(Contact.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Contact not found")
        
    obj.is_deleted = True
    obj.deleted_at = func.now()
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.delete("/contacts/{id}/hard", status_code=status.HTTP_204_NO_CONTENT)
def hard_delete_contact(
    id: UUID,
    current_user: User = Depends(require_permission("contacts:delete")),
    db: Session = Depends(get_db),
):
    query = db.query(Contact).filter(Contact.id == id)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Contact, 'owner_id'):
            query = query.filter(Contact.owner_id == current_user.id)
        elif hasattr(Contact, 'assigned_to_id'):
            if hasattr(Contact, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Contact.assigned_to_id == current_user.id, Contact.created_by_id == current_user.id))
            else:
                query = query.filter(Contact.assigned_to_id == current_user.id)
        elif hasattr(Contact, 'created_by_id'):
            query = query.filter(Contact.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Contact not found")
        
    db.delete(obj)
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.post("/contacts/{id}/restore", response_model=ContactRead)
def restore_contact(
    id: UUID,
    current_user: User = Depends(require_permission("contacts:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Contact).filter(Contact.id == id, Contact.is_deleted == True)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Contact, 'owner_id'):
            query = query.filter(Contact.owner_id == current_user.id)
        elif hasattr(Contact, 'assigned_to_id'):
            if hasattr(Contact, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Contact.assigned_to_id == current_user.id, Contact.created_by_id == current_user.id))
            else:
                query = query.filter(Contact.assigned_to_id == current_user.id)
        elif hasattr(Contact, 'created_by_id'):
            query = query.filter(Contact.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Contact not found or not deleted")
        
    obj.is_deleted = False
    obj.deleted_at = None
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


# Leads
def _is_admin_or_manager(user: User) -> bool:
    """Return True if the user holds an Admin or Sales Manager role."""
    if not user or not user.role or not user.role.name:
        return False
    role_lower = user.role.name.lower()
    return "admin" in role_lower or role_lower == "sales manager"


def _normalize_phone_digits(raw: Optional[str]) -> str:
    """Strip all non-digit characters from a phone/mobile number."""
    return re.sub(r"\D", "", raw or "")


def _phones_match(digits_a: str, digits_b: str) -> bool:
    """Compare two normalized digit strings (exact or trailing 10-digit match)."""
    if not digits_a or not digits_b:
        return False
    if digits_a == digits_b:
        return True
    if len(digits_a) >= 10 and len(digits_b) >= 10:
        return digits_a[-10:] == digits_b[-10:]
    return False


def _find_matching_leads_by_phone(db: Session, phone_input: str) -> List[Lead]:
    """Find active leads whose phone or mobile matches the given number."""
    target_digits = _normalize_phone_digits(phone_input)
    if len(target_digits) < 5:
        return []

    query = db.query(Lead).filter(
        Lead.is_deleted == False,
        or_(Lead.phone.isnot(None), Lead.mobile.isnot(None)),
    )

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        tail = target_digits[-10:] if len(target_digits) >= 10 else target_digits
        clean_phone = func.regexp_replace(func.coalesce(Lead.phone, ""), r"[^0-9]", "", "g")
        clean_mobile = func.regexp_replace(func.coalesce(Lead.mobile, ""), r"[^0-9]", "", "g")
        query = query.filter(
            or_(
                clean_phone.like(f"%{tail}"),
                clean_mobile.like(f"%{tail}"),
            )
        )

    candidates = query.order_by(Lead.created_at.desc()).all()
    matches = [
        lead
        for lead in candidates
        if _phones_match(target_digits, _normalize_phone_digits(lead.phone))
        or _phones_match(target_digits, _normalize_phone_digits(lead.mobile))
    ]
    # Prefer leads that already have an assigned executive
    matches.sort(key=lambda l: 0 if l.assigned_to_id else 1)
    return matches


def _find_matching_accounts_by_phone(db: Session, phone_input: str) -> List[Account]:
    """Find active customers (accounts) whose phone matches the given number."""
    target_digits = _normalize_phone_digits(phone_input)
    if len(target_digits) < 5:
        return []

    query = db.query(Account).filter(
        Account.is_deleted == False,
        Account.phone.isnot(None),
    )

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        tail = target_digits[-10:] if len(target_digits) >= 10 else target_digits
        clean_phone = func.regexp_replace(func.coalesce(Account.phone, ""), r"[^0-9]", "", "g")
        query = query.filter(clean_phone.like(f"%{tail}"))

    candidates = query.order_by(Account.created_at.desc()).all()
    matches = [
        acc
        for acc in candidates
        if _phones_match(target_digits, _normalize_phone_digits(acc.phone))
    ]
    matches.sort(key=lambda a: 0 if a.owner_id else 1)
    return matches


def _serialize_duplicate_match(lead: Lead) -> DuplicateLeadMatch:
    assignee = lead.assigned_to
    return DuplicateLeadMatch(
        id=lead.id,
        entity_type="lead",
        full_name=lead.full_name,
        company=lead.company,
        phone=lead.phone,
        mobile=lead.mobile,
        status=lead.status.value if hasattr(lead.status, "value") else (str(lead.status) if lead.status else None),
        assigned_to_id=lead.assigned_to_id,
        assigned_to_name=assignee.full_name if assignee else None,
        assigned_to_email=assignee.email if assignee else None,
        created_at=lead.created_at,
    )


def _serialize_duplicate_account_match(acc: Account) -> DuplicateLeadMatch:
    owner = acc.owner
    return DuplicateLeadMatch(
        id=acc.id,
        entity_type="account",
        full_name=acc.contact_name or acc.name,
        company=acc.name,
        phone=acc.phone,
        mobile=acc.phone,
        status=acc.type.value if hasattr(acc.type, "value") else (str(acc.type) if acc.type else "PROSPECT"),
        assigned_to_id=acc.owner_id,
        assigned_to_name=owner.full_name if owner else None,
        assigned_to_email=owner.email if owner else None,
        created_at=acc.created_at,
    )


def _find_all_duplicate_phone_matches(db: Session, phone_input: str) -> List[DuplicateLeadMatch]:
    """Find matching phone numbers across both Leads and Customers (Accounts)."""
    acc_matches = [_serialize_duplicate_account_match(a) for a in _find_matching_accounts_by_phone(db, phone_input)]
    lead_matches = [_serialize_duplicate_match(l) for l in _find_matching_leads_by_phone(db, phone_input)]
    combined = acc_matches + lead_matches
    combined.sort(key=lambda m: 0 if m.assigned_to_id else 1)
    return combined


@router.get("/leads/check-duplicate-phone", response_model=DuplicatePhoneCheckResponse)
def check_duplicate_lead_phone(
    mobile: str = Query(..., min_length=5, description="Mobile/phone number to check"),
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    """Check whether a mobile/phone number already exists on any active lead or customer."""
    matches = _find_all_duplicate_phone_matches(db, mobile)
    return DuplicatePhoneCheckResponse(
        exists=len(matches) > 0,
        matches=matches,
    )


@router.post("/leads/quick-assign", response_model=LeadRead, status_code=status.HTTP_201_CREATED)
def quick_assign_mobile_lead(
    payload: LeadQuickAssignRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("leads:create")),
    db: Session = Depends(get_db),
):
    """Quickly assign a mobile number to a Sales Executive as an unchecked new assignment."""
    if not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Admin or Sales Manager can assign mobile numbers.",
        )

    mobile_clean = payload.mobile.strip()
    if not mobile_clean:
        raise HTTPException(status_code=400, detail="Mobile number is required")

    if not payload.force_create:
        existing_matches = _find_all_duplicate_phone_matches(db, mobile_clean)
        if existing_matches:
            first_match = existing_matches[0]
            owner_label = first_match.assigned_to_name or "Unassigned"
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": f"Number {mobile_clean} already exists with {owner_label}.",
                    "matches": [m.model_dump(mode="json") for m in existing_matches],
                },
            )

    assignee = db.query(User).filter(
        User.id == payload.assigned_to_id,
        User.is_active == True,
    ).first()
    if not assignee:
        raise HTTPException(status_code=404, detail="Target Sales Executive not found or inactive")

    now_utc = datetime.now(timezone.utc)
    first_name = (payload.first_name or "").strip() or "Mobile Lead"
    last_name = (payload.last_name or "").strip() or mobile_clean
    source_val = (payload.source or "").strip().upper() or "DIRECT_CALL"

    obj = Lead(
        first_name=first_name,
        last_name=last_name,
        phone=mobile_clean,
        mobile=mobile_clean,
        company=(payload.company or "").strip() or None,
        remarks=(payload.remarks or "").strip() or None,
        status=LeadStatus.ASSIGNED,
        source=source_val,
        assigned_to_id=assignee.id,
        created_by_id=current_user.id,
        is_assignment_checked=False,
        is_callback_reminder=False,
        assigned_at=now_utc,
    )

    db.add(obj)
    db.flush()
    log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)

    if assignee.id != current_user.id:
        send_notification(
            db=db,
            user_id=assignee.id,
            title="New Mobile Assigned",
            message=f"Admin assigned mobile number {mobile_clean} to you.",
            type=NotificationType.INFO,
        )

    db.commit()
    background_tasks.add_task(execute_workflows, "Lead", "created", obj.id, current_user.id)
    db.refresh(obj)
    return obj


@router.post("/leads/{id}/callback-reminder", response_model=LeadRead)
def send_lead_callback_reminder(
    id: UUID,
    payload: LeadCallbackReminderRequest,
    current_user: User = Depends(require_permission("leads:create")),
    db: Session = Depends(get_db),
):
    """Send a callback reminder to the Sales Executive who already owns this lead/number."""
    if not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Admin or Sales Manager can send callback reminders.",
        )

    obj = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found")

    if not obj.assigned_to_id:
        raise HTTPException(
            status_code=400,
            detail="This lead is not currently assigned to any Sales Executive.",
        )

    now_utc = datetime.now(timezone.utc)
    note_clean = (payload.note or "").strip() or "Please call this number back."
    display_number = obj.mobile or obj.phone or obj.full_name

    obj.is_assignment_checked = False
    obj.is_callback_reminder = True
    obj.reminder_note = note_clean
    obj.assigned_at = now_utc
    obj.assignment_checked_at = None

    assignee_name = obj.assigned_to.full_name if obj.assigned_to else str(obj.assigned_to_id)
    audit_log = AuditLog(
        user_id=current_user.id,
        entity_type="Lead",
        entity_id=obj.id,
        action=AuditAction.UPDATED,
        details=f"Sent callback reminder to {assignee_name} for {display_number}: {note_clean}",
    )
    db.add(audit_log)

    send_notification(
        db=db,
        user_id=obj.assigned_to_id,
        title="Callback Reminder",
        message=f"Please call {display_number} back. Note: {note_clean}",
        type=NotificationType.WARNING,
    )

    db.commit()
    db.refresh(obj)
    return obj


@router.get("/leads/new-assigned", response_model=List[LeadRead])
def list_new_assigned_leads(
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    """Return unchecked newly assigned leads for the current user."""
    items = (
        db.query(Lead)
        .filter(
            Lead.is_deleted == False,
            Lead.assigned_to_id == current_user.id,
            Lead.is_assignment_checked == False,
        )
        .order_by(Lead.assigned_at.desc().nullslast(), Lead.created_at.desc())
        .all()
    )
    return items


@router.post("/leads/{id}/check-assignment", response_model=LeadRead)
def check_lead_assignment(
    id: UUID,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    """Acknowledge a newly assigned lead or callback reminder popup (keeps callback reminder active until called back)."""
    obj = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found")

    if obj.assigned_to_id != current_user.id and not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned executive or an admin can check this assignment.",
        )

    if not obj.is_assignment_checked:
        obj.is_assignment_checked = True
        obj.assignment_checked_at = datetime.now(timezone.utc)
        log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
        db.commit()
        db.refresh(obj)

    return obj


@router.post("/leads/{id}/complete-callback", response_model=LeadRead)
def complete_lead_callback(
    id: UUID,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    """Clear active callback reminder on a Lead and log today's callback completion."""
    obj = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found")

    if obj.assigned_to_id != current_user.id and not _is_admin_or_manager(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned executive or an admin can complete this callback reminder.",
        )

    if obj.is_callback_reminder or not obj.is_assignment_checked:
        now_utc = datetime.now(timezone.utc)
        note_text = (
            f"Callback completed for reminder: {obj.reminder_note}"
            if obj.reminder_note
            else "Callback reminder completed"
        )
        obj.is_assignment_checked = True
        obj.is_callback_reminder = False
        obj.assignment_checked_at = obj.assignment_checked_at or now_utc
        if obj.status in (LeadStatus.NEW, LeadStatus.ASSIGNED):
            obj.status = LeadStatus.IN_PROCESS

        db.add(
            Call(
                phone_number=obj.phone or obj.mobile or "Unknown",
                call_type=CallType.OUTBOUND,
                outcome="Callback Completed",
                notes=note_text,
                created_by_id=current_user.id,
                lead_id=obj.id,
                created_at=now_utc,
            )
        )
        db.add(
            LeadActivity(
                lead_id=obj.id,
                user_id=current_user.id,
                type="CALL",
                outcome="CALLBACK",
                subject="Callback Completed",
                description=note_text,
                activity_date=now_utc,
            )
        )
        db.add(
            TimelineActivity(
                entity_type="leads",
                entity_id=obj.id,
                activity_type="CALL",
                content=note_text,
                activity_date=now_utc,
                user_id=current_user.id,
            )
        )
        log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
        db.commit()
        db.refresh(obj)

    return obj


@router.post("/leads", response_model=LeadRead, status_code=status.HTTP_201_CREATED)
def create_lead(
    payload: LeadCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("leads:create")),
    db: Session = Depends(get_db),
):
    if payload.email and db.query(Lead).filter(Lead.email == payload.email, Lead.is_deleted == False).first():
        raise HTTPException(status_code=400, detail="Lead with this email already exists")
    obj = Lead(**payload.model_dump(exclude_none=True))
    
    # Auto-assign ownership if applicable
    if hasattr(obj, 'owner_id') and not getattr(obj, 'owner_id', None):
        obj.owner_id = current_user.id
    elif hasattr(obj, 'assigned_to_id') and not getattr(obj, 'assigned_to_id', None):
        obj.assigned_to_id = current_user.id
        
    if hasattr(obj, 'created_by_id') and not getattr(obj, 'created_by_id', None):
        obj.created_by_id = current_user.id

    if obj.phone and not obj.mobile:
        obj.mobile = obj.phone

    if obj.assigned_to_id and obj.assigned_to_id != current_user.id:
        obj.is_assignment_checked = False
        obj.assigned_at = datetime.now(timezone.utc)
    else:
        obj.is_assignment_checked = True

    db.add(obj)
    db.flush()
    log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)

    if hasattr(obj, 'assigned_to_id') and obj.assigned_to_id and obj.assigned_to_id != current_user.id:
        send_notification(
            db=db,
            user_id=obj.assigned_to_id,
            title="Lead Assigned",
            message=f"You have been assigned a new lead: {obj.first_name} {obj.last_name}",
            type=NotificationType.INFO
        )

    db.commit()

    # Trigger Workflows
    background_tasks.add_task(execute_workflows, "Lead", "created", obj.id, current_user.id)

    db.refresh(obj)
    return obj


@router.get("/leads", response_model=PaginatedResponse[LeadRead])
def list_leads(
    request: Request,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(50, ge=1, le=1000, description="Items per page"),
    sort: Optional[str] = Query(None, description="Field to sort by"),
    order: str = Query("desc", pattern="^(asc|desc)$", description="Sort order"),
    include_deleted: bool = False,
    search: Optional[str] = None,
    status: Optional[str] = None,
    is_assignment_checked: Optional[bool] = None,
    is_callback_reminder: Optional[bool] = None,
):
    query = db.query(Lead)
    if not include_deleted:
        query = query.filter(Lead.is_deleted == False)

    if is_assignment_checked is not None:
        query = query.filter(Lead.is_assignment_checked == is_assignment_checked)
    if is_callback_reminder is not None:
        query = query.filter(Lead.is_callback_reminder == is_callback_reminder)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    if search:
        search_filters = []
        for field in ['name', 'first_name', 'last_name', 'email', 'phone', 'mobile', 'company', 'subject', 'address', 'requirements', 'remarks', 'source']:
            if hasattr(Lead, field):
                search_filters.append(getattr(Lead, field).ilike(f"%{search}%"))
        if search_filters:
            query = query.filter(or_(*search_filters))

    if status:
        try:
            query = query.filter(Lead.status == LeadStatus(status.strip().upper()))
        except Exception:
            pass

    # Dynamic Field Filtering
    known_params = {"page", "size", "sort", "order", "include_deleted", "search", "status", "is_assignment_checked", "is_callback_reminder"}
    for key, value in request.query_params.items():
        if key not in known_params and hasattr(Lead, key):
            query = query.filter(getattr(Lead, key) == value)

    # Sorting — pin active callback reminders & unchecked assignments at top
    if sort and hasattr(Lead, sort):
        sort_attr = getattr(Lead, sort)
        if order == "desc":
            query = query.order_by(sort_attr.desc())
        else:
            query = query.order_by(sort_attr.asc())
    else:
        if order == "desc":
            is_top_stack = or_(
                Lead.is_callback_reminder == True,
                Lead.is_assignment_checked == False,
            )
            stack_rank = case((is_top_stack, 1), else_=0)
            sort_ts = case(
                (is_top_stack, func.coalesce(Lead.assigned_at, Lead.created_at)),
                else_=Lead.created_at,
            )
            query = query.order_by(stack_rank.desc(), sort_ts.desc())
        else:
            query = query.order_by(Lead.created_at.asc())

    total = query.count()
    offset = (page - 1) * size
    
    items = query.offset(offset).limit(size).all()
    
    import math
    return {
        "items": items,
        "page": page,
        "size": size,
        "total": total,
        "pages": math.ceil(total / size) if size > 0 else 0
    }


@router.get("/leads/{id}", response_model=LeadRead)
def get_lead(
    id: UUID,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found")
    return obj


@router.put("/leads/{id}", response_model=LeadRead)
def update_lead(
    id: UUID,
    payload: LeadUpdate,
    current_user: User = Depends(require_permission("leads:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    # User's requirement: "lead assign hone ke badd lock ho jani chaiye aur durea sales exicutive usko edit nhi kr sake"
    if current_user.role and current_user.role.name == "Sales Executive":
        if obj.assigned_to_id and obj.assigned_to_id != current_user.id:
            raise HTTPException(status_code=403, detail="This lead is assigned to another user and is locked for editing.")
            
    previous_assigned_to_id = obj.assigned_to_id
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(obj, key, value)

    if obj.phone and not obj.mobile:
        obj.mobile = obj.phone

    new_assignee_id = update_data.get('assigned_to_id')
    if (
        'assigned_to_id' in update_data
        and new_assignee_id
        and new_assignee_id != previous_assigned_to_id
        and new_assignee_id != current_user.id
    ):
        obj.is_assignment_checked = False
        obj.assigned_at = datetime.now(timezone.utc)
        obj.assignment_checked_at = None

    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    if (
        'assigned_to_id' in update_data
        and new_assignee_id
        and new_assignee_id != previous_assigned_to_id
        and new_assignee_id != current_user.id
    ):
        send_notification(
            db=db,
            user_id=new_assignee_id,
            title="Lead Assigned",
            message=f"You have been assigned a lead: {obj.first_name} {obj.last_name}",
            type=NotificationType.INFO
        )
        
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/leads/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lead(
    id: UUID,
    current_user: User = Depends(require_permission("leads:delete")),
    db: Session = Depends(get_db),
):
    from sqlalchemy.sql import func
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    obj.is_deleted = True
    obj.deleted_at = func.now()
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.delete("/leads/{id}/hard", status_code=status.HTTP_204_NO_CONTENT)
def hard_delete_lead(
    id: UUID,
    current_user: User = Depends(require_permission("leads:delete")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    db.delete(obj)
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.post("/leads/{id}/restore", response_model=LeadRead)
def restore_lead(
    id: UUID,
    current_user: User = Depends(require_permission("leads:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == True)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Lead not found or not deleted")
        
    obj.is_deleted = False
    obj.deleted_at = None
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


import os
import shutil
from uuid import uuid4

@router.post("/products/upload-image")
def upload_product_image(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file uploaded.")
    file_ext = os.path.splitext(file.filename)[1].lower()
    if file_ext not in [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"]:
        raise HTTPException(status_code=400, detail=f"Unsupported file format. Supported: .jpg, .jpeg, .png, .gif, .webp, .svg")
        
    os.makedirs("uploads", exist_ok=True)
    unique_filename = f"product_{uuid4().hex}{file_ext}"
    file_path = os.path.join("uploads", unique_filename)
    
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    return {"url": f"/crm/uploads/{unique_filename}"}

@router.get("/uploads/{filename}")
def get_public_upload(filename: str):
    if not (filename.startswith("logo_") or filename.startswith("product_")):
        raise HTTPException(status_code=403, detail="Access denied")
    
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
        
    from pathlib import Path
    from fastapi.responses import FileResponse
    file_path = Path("uploads") / filename
    
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
        
    return FileResponse(file_path)


# Products
@router.post("/products", response_model=ProductRead, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.code and db.query(Product).filter(Product.code == payload.code).first():
        raise HTTPException(status_code=400, detail="Product with this code already exists")

    obj = Product(**payload.model_dump(exclude_none=True))
    
    # Auto-assign ownership if applicable
    if hasattr(obj, 'owner_id') and not getattr(obj, 'owner_id', None):
        obj.owner_id = current_user.id
    elif hasattr(obj, 'assigned_to_id') and not getattr(obj, 'assigned_to_id', None):
        obj.assigned_to_id = current_user.id
        
    if hasattr(obj, 'created_by_id') and not getattr(obj, 'created_by_id', None):
        obj.created_by_id = current_user.id

    db.add(obj)
    db.flush()
    log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/products", response_model=PaginatedResponse[ProductRead])
def list_products(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(20, ge=1, le=1000, description="Items per page"),
    sort: Optional[str] = Query(None, description="Field to sort by"),
    order: str = Query("desc", pattern="^(asc|desc)$", description="Sort order"),
    include_deleted: bool = False,
    search: Optional[str] = None,
):
    query = db.query(Product)
    if not include_deleted:
        query = query.filter(Product.is_deleted == False)



    if search:
        search_filters = []
        for field in ['name', 'first_name', 'last_name', 'email', 'phone', 'company', 'subject']:
            if hasattr(Product, field):
                search_filters.append(getattr(Product, field).ilike(f"%{search}%"))
        if search_filters:
            from sqlalchemy import or_
            query = query.filter(or_(*search_filters))

    # Dynamic Field Filtering
    known_params = {"page", "size", "sort", "order", "include_deleted", "search"}
    for key, value in request.query_params.items():
        if key not in known_params and hasattr(Product, key):
            query = query.filter(getattr(Product, key) == value)

    # Sorting
    if sort and hasattr(Product, sort):
        sort_attr = getattr(Product, sort)
        if order == "desc":
            query = query.order_by(sort_attr.desc())
        else:
            query = query.order_by(sort_attr.asc())
    else:
        # Default sort by created_at if it exists
        if hasattr(Product, 'created_at'):
            if order == "desc":
                query = query.order_by(Product.created_at.desc())
            else:
                query = query.order_by(Product.created_at.asc())

    total = query.count()
    print("API TOTAL IS:", total)
    offset = (page - 1) * size
    
    items = query.offset(offset).limit(size).all()
    
    import math
    return {
        "items": items,
        "page": page,
        "size": size,
        "total": total,
        "pages": math.ceil(total / size) if size > 0 else 0
    }


@router.get("/products/{id}", response_model=ProductRead)
def get_product(
    id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Product).filter(Product.id == id, Product.is_deleted == False)



    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Product not found")
    return obj


@router.put("/products/{id}", response_model=ProductRead)
def update_product(
    id: UUID,
    payload: ProductUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Product).filter(Product.id == id, Product.is_deleted == False)



    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Product not found")
    
    update_data = payload.model_dump(exclude_unset=True)
    if update_data.get("code"):
        existing_code = (
            db.query(Product)
            .filter(Product.code == update_data["code"], Product.id != id)
            .first()
        )
        if existing_code:
            raise HTTPException(status_code=400, detail="Product with this code already exists")

    for key, value in update_data.items():
        setattr(obj, key, value)
        
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/products/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(
    id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from sqlalchemy.sql import func
    query = db.query(Product).filter(Product.id == id, Product.is_deleted == False)



    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Product not found")
        
    obj.is_deleted = True
    obj.deleted_at = func.now()
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.delete("/products/{id}/hard", status_code=status.HTTP_204_NO_CONTENT)
def hard_delete_product(
    id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Product).filter(Product.id == id)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Product, 'owner_id'):
            query = query.filter(Product.owner_id == current_user.id)
        elif hasattr(Product, 'assigned_to_id'):
            if hasattr(Product, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Product.assigned_to_id == current_user.id, Product.created_by_id == current_user.id))
            else:
                query = query.filter(Product.assigned_to_id == current_user.id)
        elif hasattr(Product, 'created_by_id'):
            query = query.filter(Product.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Product not found")
        
    db.delete(obj)
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.post("/products/{id}/restore", response_model=ProductRead)
def restore_product(
    id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Product).filter(Product.id == id, Product.is_deleted == True)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Product, 'owner_id'):
            query = query.filter(Product.owner_id == current_user.id)
        elif hasattr(Product, 'assigned_to_id'):
            if hasattr(Product, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Product.assigned_to_id == current_user.id, Product.created_by_id == current_user.id))
            else:
                query = query.filter(Product.assigned_to_id == current_user.id)
        elif hasattr(Product, 'created_by_id'):
            query = query.filter(Product.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Product not found or not deleted")
        
    obj.is_deleted = False
    obj.deleted_at = None
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


# Opportunities
@router.post("/opportunities", response_model=OpportunityRead, status_code=status.HTTP_201_CREATED)
def create_opportunitie(
    payload: OpportunityCreate,
    current_user: User = Depends(require_permission("opportunities:create")),
    db: Session = Depends(get_db),
):
    obj = Opportunity(**payload.model_dump(exclude_none=True))
    
    # Auto-assign ownership if applicable
    if hasattr(obj, 'owner_id') and not getattr(obj, 'owner_id', None):
        obj.owner_id = current_user.id
    elif hasattr(obj, 'assigned_to_id') and not getattr(obj, 'assigned_to_id', None):
        obj.assigned_to_id = current_user.id
        
    if hasattr(obj, 'created_by_id') and not getattr(obj, 'created_by_id', None):
        obj.created_by_id = current_user.id

    db.add(obj)
    db.flush()
    log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/opportunities", response_model=PaginatedResponse[OpportunityRead])
def list_opportunities(
    request: Request,
    current_user: User = Depends(require_permission("opportunities:read")),
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(20, ge=1, le=1000, description="Items per page"),
    sort: Optional[str] = Query(None, description="Field to sort by"),
    order: str = Query("desc", pattern="^(asc|desc)$", description="Sort order"),
    include_deleted: bool = False,
    search: Optional[str] = None,
):
    query = db.query(Opportunity)
    if not include_deleted:
        query = query.filter(Opportunity.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'assigned_to_id'):
            if hasattr(Opportunity, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Opportunity.assigned_to_id == current_user.id, Opportunity.created_by_id == current_user.id))
            else:
                query = query.filter(Opportunity.assigned_to_id == current_user.id)
        elif hasattr(Opportunity, 'created_by_id'):
            query = query.filter(Opportunity.created_by_id == current_user.id)

    if search:
        search_filters = []
        for field in ['name', 'first_name', 'last_name', 'email', 'phone', 'company', 'subject']:
            if hasattr(Opportunity, field):
                search_filters.append(getattr(Opportunity, field).ilike(f"%{search}%"))
        if search_filters:
            from sqlalchemy import or_
            query = query.filter(or_(*search_filters))

    # Dynamic Field Filtering
    known_params = {"page", "size", "sort", "order", "include_deleted", "search"}
    for key, value in request.query_params.items():
        if key not in known_params and hasattr(Opportunity, key):
            query = query.filter(getattr(Opportunity, key) == value)

    # Sorting
    if sort and hasattr(Opportunity, sort):
        sort_attr = getattr(Opportunity, sort)
        if order == "desc":
            query = query.order_by(sort_attr.desc())
        else:
            query = query.order_by(sort_attr.asc())
    else:
        # Default sort by created_at if it exists
        if hasattr(Opportunity, 'created_at'):
            if order == "desc":
                query = query.order_by(Opportunity.created_at.desc())
            else:
                query = query.order_by(Opportunity.created_at.asc())

    total = query.count()
    offset = (page - 1) * size
    
    items = query.offset(offset).limit(size).all()
    
    import math
    return {
        "items": items,
        "page": page,
        "size": size,
        "total": total,
        "pages": math.ceil(total / size) if size > 0 else 0
    }


@router.get("/opportunities/{id}", response_model=OpportunityRead)
def get_opportunitie(
    id: UUID,
    current_user: User = Depends(require_permission("opportunities:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Opportunity).filter(Opportunity.id == id, Opportunity.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'owner_id'):
            query = query.filter(Opportunity.owner_id == current_user.id)
        elif hasattr(Opportunity, 'assigned_to_id'):
            if hasattr(Opportunity, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Opportunity.assigned_to_id == current_user.id, Opportunity.created_by_id == current_user.id))
            else:
                query = query.filter(Opportunity.assigned_to_id == current_user.id)
        elif hasattr(Opportunity, 'created_by_id'):
            query = query.filter(Opportunity.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return obj


@router.put("/opportunities/{id}", response_model=OpportunityRead)
def update_opportunitie(
    id: UUID,
    payload: OpportunityUpdate,
    current_user: User = Depends(require_permission("opportunities:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Opportunity).filter(Opportunity.id == id, Opportunity.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'owner_id'):
            query = query.filter(Opportunity.owner_id == current_user.id)
        elif hasattr(Opportunity, 'assigned_to_id'):
            if hasattr(Opportunity, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Opportunity.assigned_to_id == current_user.id, Opportunity.created_by_id == current_user.id))
            else:
                query = query.filter(Opportunity.assigned_to_id == current_user.id)
        elif hasattr(Opportunity, 'created_by_id'):
            query = query.filter(Opportunity.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(obj, key, value)
        
    # Auto-create Sales Order on Deal Won
    if update_data.get('stage') == 'closed_won' or getattr(obj, 'stage') == 'closed_won':
        from app.models.sales_order import SalesOrder, SalesOrderStatus
        from app.api.sales_process import generate_unique_number
        
        existing_so = db.query(SalesOrder).filter(SalesOrder.opportunity_id == obj.id, SalesOrder.is_deleted == False).first()
        if not existing_so:
            sales_order = SalesOrder(
                order_number=generate_unique_number("SO"),
                status=SalesOrderStatus.CONFIRMED,
                total_amount=obj.amount or 0,
                opportunity_id=obj.id,
                account_id=obj.account_id
            )
            db.add(sales_order)
            log_audit(db, current_user, AuditAction.CREATED, "SalesOrder", None) # Just audit that it was created

    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


@router.post("/opportunities/{id}/pay", response_model=OpportunityRead)
def mark_opportunity_paid(
    id: UUID,
    current_user: User = Depends(require_permission("opportunities:update")),
    db: Session = Depends(get_db),
):
    """Mock endpoint to record a payment and trigger a notification."""
    obj = db.query(Opportunity).filter(Opportunity.id == id, Opportunity.is_deleted == False).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Opportunity not found")
        
    obj.stage = OpportunityStage.CLOSED_WON
    log_audit(db, current_user, AuditAction.UPDATED, "Opportunity (Payment)", obj.id)
    
    # Send Notification to Opportunity Owner
    owner_id = getattr(obj, 'assigned_to_id', getattr(obj, 'owner_id', current_user.id))
    send_notification(
        db=db,
        user_id=owner_id,
        title="Payment Received",
        message=f"Payment received for Opportunity: {obj.name}. Status updated to Closed Won.",
        type=NotificationType.SUCCESS
    )
    
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/opportunities/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_opportunitie(
    id: UUID,
    current_user: User = Depends(require_permission("opportunities:delete")),
    db: Session = Depends(get_db),
):
    from sqlalchemy.sql import func
    query = db.query(Opportunity).filter(Opportunity.id == id, Opportunity.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'owner_id'):
            query = query.filter(Opportunity.owner_id == current_user.id)
        elif hasattr(Opportunity, 'assigned_to_id'):
            if hasattr(Opportunity, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Opportunity.assigned_to_id == current_user.id, Opportunity.created_by_id == current_user.id))
            else:
                query = query.filter(Opportunity.assigned_to_id == current_user.id)
        elif hasattr(Opportunity, 'created_by_id'):
            query = query.filter(Opportunity.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Opportunity not found")
        
    obj.is_deleted = True
    obj.deleted_at = func.now()
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.delete("/opportunities/{id}/hard", status_code=status.HTTP_204_NO_CONTENT)
def hard_delete_opportunitie(
    id: UUID,
    current_user: User = Depends(require_permission("opportunities:delete")),
    db: Session = Depends(get_db),
):
    query = db.query(Opportunity).filter(Opportunity.id == id)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'owner_id'):
            query = query.filter(Opportunity.owner_id == current_user.id)
        elif hasattr(Opportunity, 'assigned_to_id'):
            if hasattr(Opportunity, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Opportunity.assigned_to_id == current_user.id, Opportunity.created_by_id == current_user.id))
            else:
                query = query.filter(Opportunity.assigned_to_id == current_user.id)
        elif hasattr(Opportunity, 'created_by_id'):
            query = query.filter(Opportunity.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Opportunity not found")
        
    db.delete(obj)
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.post("/opportunities/{id}/restore", response_model=OpportunityRead)
def restore_opportunitie(
    id: UUID,
    current_user: User = Depends(require_permission("opportunities:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Opportunity).filter(Opportunity.id == id, Opportunity.is_deleted == True)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'owner_id'):
            query = query.filter(Opportunity.owner_id == current_user.id)
        elif hasattr(Opportunity, 'assigned_to_id'):
            if hasattr(Opportunity, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Opportunity.assigned_to_id == current_user.id, Opportunity.created_by_id == current_user.id))
            else:
                query = query.filter(Opportunity.assigned_to_id == current_user.id)
        elif hasattr(Opportunity, 'created_by_id'):
            query = query.filter(Opportunity.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Opportunity not found or not deleted")
        
    obj.is_deleted = False
    obj.deleted_at = None
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


# Quotations
@router.post("/quotations", response_model=QuotationRead, status_code=status.HTTP_201_CREATED)
def create_quotation(
    payload: QuotationCreate,
    current_user: User = Depends(require_permission("quotations:create")),
    db: Session = Depends(get_db),
):
    data = payload.model_dump(exclude_none=True, exclude={'items'})
    obj = Quotation(**data)
    
    # Auto-assign ownership if applicable
    if hasattr(obj, 'owner_id') and not getattr(obj, 'owner_id', None):
        obj.owner_id = current_user.id
    elif hasattr(obj, 'assigned_to_id') and not getattr(obj, 'assigned_to_id', None):
        obj.assigned_to_id = current_user.id
        
    if hasattr(obj, 'created_by_id') and not getattr(obj, 'created_by_id', None):
        obj.created_by_id = current_user.id

    db.add(obj)
    db.flush()

    subtotal = 0.0
    tax_amount = 0.0
    
    # Process Items
    if payload.items:
        for idx, item in enumerate(payload.items):
            qty = float(item.quantity)
            rate = float(item.unit_price)
            discount_pct = float(item.discount_percent)
            tax_pct = float(item.tax_percent)
            
            line_taxable = (qty * rate) * (1 - (discount_pct / 100.0))
            line_tax = line_taxable * (tax_pct / 100.0)
            line_total = line_taxable + line_tax
            
            subtotal += line_taxable
            tax_amount += line_tax
            
            qi = QuotationItem(
                quotation_id=obj.id,
                product_id=item.product_id,
                sort_order=idx,
                description=item.description,
                quantity=qty,
                unit_price=rate,
                discount_percent=discount_pct,
                tax_percent=tax_pct,
                total_price=line_total
            )
            db.add(qi)
            
    # Update totals
    obj.subtotal = subtotal
    obj.tax_amount = tax_amount
    obj.grand_total = subtotal + tax_amount

    log_audit(db, current_user, AuditAction.CREATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/quotations", response_model=PaginatedResponse[QuotationRead])
def list_quotations(
    request: Request,
    current_user: User = Depends(require_permission("quotations:read")),
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(20, ge=1, le=1000, description="Items per page"),
    sort: Optional[str] = Query(None, description="Field to sort by"),
    order: str = Query("desc", pattern="^(asc|desc)$", description="Sort order"),
    include_deleted: bool = False,
    search: Optional[str] = None,
):
    query = db.query(Quotation)
    if not include_deleted:
        query = query.filter(Quotation.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'owner_id'):
            query = query.filter(Quotation.owner_id == current_user.id)
        elif hasattr(Quotation, 'assigned_to_id'):
            if hasattr(Quotation, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Quotation.assigned_to_id == current_user.id, Quotation.created_by_id == current_user.id))
            else:
                query = query.filter(Quotation.assigned_to_id == current_user.id)
        elif hasattr(Quotation, 'created_by_id'):
            query = query.filter(Quotation.created_by_id == current_user.id)

    if search:
        search_filters = []
        for field in ['name', 'first_name', 'last_name', 'email', 'phone', 'company', 'subject']:
            if hasattr(Quotation, field):
                search_filters.append(getattr(Quotation, field).ilike(f"%{search}%"))
        if search_filters:
            from sqlalchemy import or_
            query = query.filter(or_(*search_filters))

    # Dynamic Field Filtering
    known_params = {"page", "size", "sort", "order", "include_deleted", "search"}
    for key, value in request.query_params.items():
        if key not in known_params and hasattr(Quotation, key):
            query = query.filter(getattr(Quotation, key) == value)

    # Sorting
    if sort and hasattr(Quotation, sort):
        sort_attr = getattr(Quotation, sort)
        if order == "desc":
            query = query.order_by(sort_attr.desc())
        else:
            query = query.order_by(sort_attr.asc())
    else:
        # Default sort by created_at if it exists
        if hasattr(Quotation, 'created_at'):
            if order == "desc":
                query = query.order_by(Quotation.created_at.desc())
            else:
                query = query.order_by(Quotation.created_at.asc())

    total = query.count()
    offset = (page - 1) * size
    
    items = query.offset(offset).limit(size).all()
    
    import math
    return {
        "items": items,
        "page": page,
        "size": size,
        "total": total,
        "pages": math.ceil(total / size) if size > 0 else 0
    }


@router.get("/quotations/{id}", response_model=QuotationRead)
def get_quotation(
    id: UUID,
    current_user: User = Depends(require_permission("quotations:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Quotation).filter(Quotation.id == id, Quotation.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'owner_id'):
            query = query.filter(Quotation.owner_id == current_user.id)
        elif hasattr(Quotation, 'assigned_to_id'):
            if hasattr(Quotation, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Quotation.assigned_to_id == current_user.id, Quotation.created_by_id == current_user.id))
            else:
                query = query.filter(Quotation.assigned_to_id == current_user.id)
        elif hasattr(Quotation, 'created_by_id'):
            query = query.filter(Quotation.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Quotation not found")
    return obj


@router.put("/quotations/{id}", response_model=QuotationRead)
def update_quotation(
    id: UUID,
    payload: QuotationUpdate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("quotations:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Quotation).filter(Quotation.id == id, Quotation.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'owner_id'):
            query = query.filter(Quotation.owner_id == current_user.id)
        elif hasattr(Quotation, 'assigned_to_id'):
            if hasattr(Quotation, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Quotation.assigned_to_id == current_user.id, Quotation.created_by_id == current_user.id))
            else:
                query = query.filter(Quotation.assigned_to_id == current_user.id)
        elif hasattr(Quotation, 'created_by_id'):
            query = query.filter(Quotation.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Quotation not found")
    
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(obj, key, value)
        
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    if 'status' in update_data and str(update_data['status']).lower() == 'accepted':
        send_notification(
            db=db,
            user_id=obj.created_by_id or current_user.id,
            title="Quotation Approved",
            message=f"Quotation {getattr(obj, 'quote_number', 'unknown')} has been approved!",
            type=NotificationType.SUCCESS
        )

    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/quotations/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_quotation(
    id: UUID,
    current_user: User = Depends(require_permission("quotations:delete")),
    db: Session = Depends(get_db),
):
    from sqlalchemy.sql import func
    query = db.query(Quotation).filter(Quotation.id == id, Quotation.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'owner_id'):
            query = query.filter(Quotation.owner_id == current_user.id)
        elif hasattr(Quotation, 'assigned_to_id'):
            if hasattr(Quotation, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Quotation.assigned_to_id == current_user.id, Quotation.created_by_id == current_user.id))
            else:
                query = query.filter(Quotation.assigned_to_id == current_user.id)
        elif hasattr(Quotation, 'created_by_id'):
            query = query.filter(Quotation.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Quotation not found")
        
    obj.is_deleted = True
    obj.deleted_at = func.now()
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.delete("/quotations/{id}/hard", status_code=status.HTTP_204_NO_CONTENT)
def hard_delete_quotation(
    id: UUID,
    current_user: User = Depends(require_permission("quotations:delete")),
    db: Session = Depends(get_db),
):
    query = db.query(Quotation).filter(Quotation.id == id)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'owner_id'):
            query = query.filter(Quotation.owner_id == current_user.id)
        elif hasattr(Quotation, 'assigned_to_id'):
            if hasattr(Quotation, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Quotation.assigned_to_id == current_user.id, Quotation.created_by_id == current_user.id))
            else:
                query = query.filter(Quotation.assigned_to_id == current_user.id)
        elif hasattr(Quotation, 'created_by_id'):
            query = query.filter(Quotation.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Quotation not found")
        
    db.delete(obj)
    log_audit(db, current_user, AuditAction.DELETED, obj.__class__.__name__, obj.id)
    db.commit()


@router.post("/quotations/{id}/restore", response_model=QuotationRead)
def restore_quotation(
    id: UUID,
    current_user: User = Depends(require_permission("quotations:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Quotation).filter(Quotation.id == id, Quotation.is_deleted == True)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'owner_id'):
            query = query.filter(Quotation.owner_id == current_user.id)
        elif hasattr(Quotation, 'assigned_to_id'):
            if hasattr(Quotation, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Quotation.assigned_to_id == current_user.id, Quotation.created_by_id == current_user.id))
            else:
                query = query.filter(Quotation.assigned_to_id == current_user.id)
        elif hasattr(Quotation, 'created_by_id'):
            query = query.filter(Quotation.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Quotation not found or not deleted")
        
    obj.is_deleted = False
    obj.deleted_at = None
    log_audit(db, current_user, AuditAction.UPDATED, obj.__class__.__name__, obj.id)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/quotations/{id}/pdf")
def get_quotation_pdf(
    id: UUID,
    current_user: User = Depends(require_permission("quotations:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Quotation).filter(Quotation.id == id, Quotation.is_deleted == False)

    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'owner_id'):
            query = query.filter(Quotation.owner_id == current_user.id)
        elif hasattr(Quotation, 'assigned_to_id'):
            if hasattr(Quotation, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Quotation.assigned_to_id == current_user.id, Quotation.created_by_id == current_user.id))
            else:
                query = query.filter(Quotation.assigned_to_id == current_user.id)
        elif hasattr(Quotation, 'created_by_id'):
            query = query.filter(Quotation.created_by_id == current_user.id)

    obj = query.first()
    if not obj:
        raise HTTPException(status_code=404, detail="Quotation not found")
        
    from app.services.pdf_generator import generate_quotation_pdf
    pdf_buffer = generate_quotation_pdf(obj)
    
    return StreamingResponse(
        pdf_buffer, 
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=Quotation_{obj.quote_number}.pdf"}
    )



# Activity Timeline
@router.get("/leads/{id}/timeline", response_model=List[ActivityRead])
def get_lead_timeline(
    id: UUID,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    
    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    activities = db.query(TimelineActivity).filter(
        TimelineActivity.entity_type == "leads",
        TimelineActivity.entity_id == id
    ).order_by(TimelineActivity.created_at.desc()).all()
    
    return activities


@router.post("/leads/{id}/notes", response_model=LeadNoteRead)
def add_lead_note(
    id: UUID,
    payload: LeadNoteCreate,
    current_user: User = Depends(require_permission("leads:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    
    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    note = LeadNote(
        lead_id=id,
        user_id=current_user.id,
        content=payload.content,
        is_pinned=payload.is_pinned
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    return note

@router.get("/leads/{id}/notes", response_model=List[LeadNoteRead])
def get_lead_notes(
    id: UUID,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    
    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    notes = db.query(LeadNote).filter(LeadNote.lead_id == id).order_by(LeadNote.created_at.desc()).all()
    return notes


@router.post("/leads/{id}/activities", response_model=LeadActivityRead)
def add_lead_activity(
    id: UUID,
    payload: LeadActivityCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("leads:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    
    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    act_type = payload.type.strip().upper().replace("-", "_").replace(" ", "_")
    if act_type == "PHONE_CALL":
        act_type = "CALL"
    if act_type not in {e.value for e in ActivityType}:
        act_type = ActivityType.OTHER.value

    act_outcome = None
    if payload.outcome:
        norm_outcome = payload.outcome.strip().upper().replace("-", "_").replace(" ", "_")
        if norm_outcome in {e.value for e in ActivityOutcome}:
            act_outcome = norm_outcome
        else:
            act_outcome = ActivityOutcome.OTHER.value

    activity = LeadActivity(
        lead_id=id,
        user_id=current_user.id,
        type=act_type,
        subject=payload.subject,
        outcome=act_outcome,
        description=payload.description,
        activity_date=payload.date,
        duration_minutes=payload.duration_minutes
    )
    db.add(activity)
    
    # Add to Timeline
    timeline_activity = TimelineActivity(
        entity_type="leads",
        entity_id=id,
        activity_type=act_type,
        content=f"{payload.type}: {payload.subject}",
        activity_date=payload.date,
        user_id=current_user.id
    )
    db.add(timeline_activity)
    
    db.commit()
    db.refresh(activity)
    if act_type == 'EMAIL' and lead.email:
        background_tasks.add_task(
            send_email,
            lead.email,
            activity.subject or "Follow-up",
            activity.description or f"Hi {lead.first_name},\n\nThis is a follow up regarding our previous conversation.\n\nBest regards,\nSales Team"
        )
    return activity

@router.get("/leads/{id}/activities", response_model=List[LeadActivityRead])
def get_lead_activities(
    id: UUID,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    
    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    activities = db.query(LeadActivity).filter(LeadActivity.lead_id == id).order_by(LeadActivity.created_at.desc()).all()
    return activities


@router.get("/dashboard", response_model=DashboardRead)
def get_dashboard(
    current_user: User = Depends(require_permission("accounts:read")), # Base permission check
    db: Session = Depends(get_db),
):
    from sqlalchemy import func
    
    # 1. Accounts Count
    acc_query = db.query(Account).filter(Account.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Account, 'owner_id'):
            acc_query = acc_query.filter(Account.owner_id == current_user.id)
    accounts_count = acc_query.count()

    # 2. Contacts Count
    cont_query = db.query(Contact).filter(Contact.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Contact, 'owner_id'):
            cont_query = cont_query.filter(Contact.owner_id == current_user.id)
    contacts_count = cont_query.count()

    # 3. Leads Count
    lead_query = db.query(Lead).filter(Lead.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            lead_query = lead_query.filter(Lead.owner_id == current_user.id)
    leads_count = lead_query.count()

    # 4. Opportunities Count & Revenue
    opp_query = db.query(Opportunity).filter(Opportunity.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'assigned_to_id'):
            opp_query = opp_query.filter(Opportunity.assigned_to_id == current_user.id)
    
    opportunities_count = opp_query.count()

    # 5. Products Count
    products_count = db.query(Product).filter(Product.is_deleted == False).count()

    # 6. Quotations Count
    quot_query = db.query(Quotation).filter(Quotation.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Quotation, 'created_by_id'):
            quot_query = quot_query.filter(Quotation.created_by_id == current_user.id)
    quotations_count = quot_query.count()

    # 7. Users Count
    users_count = db.query(User).filter(User.is_active == True).count()

    return {
        "accounts": accounts_count,
        "contacts": contacts_count,
        "leads": leads_count,
        "opportunities": opportunities_count,
        "products": products_count,
        "quotations": quotations_count,
        "users": users_count
    }


@router.post("/{module_name}/{id}/activities", response_model=ActivityRead, status_code=status.HTTP_201_CREATED)
def create_activity(
    module_name: str,
    id: UUID,
    payload: ActivityCreate,
    current_user: User = Depends(require_permission("accounts:read")), # Must have basic read access
    db: Session = Depends(get_db),
):
    from sqlalchemy.sql import func
    # Validate that module_name is valid
    valid_modules = ["accounts", "contacts", "leads", "opportunities", "products", "quotations"]
    if module_name not in valid_modules:
        raise HTTPException(status_code=400, detail="Invalid module name")

    raw_type = (payload.activity_type or "OTHER").strip().upper().replace("-", "_").replace(" ", "_")
    if raw_type == "PHONE_CALL":
        raw_type = "CALL"
    act_type = raw_type if raw_type in {e.value for e in ActivityType} else ActivityType.OTHER.value

    activity = TimelineActivity(
        entity_type=module_name,
        entity_id=id,
        activity_type=act_type,
        content=payload.content,
        activity_date=payload.activity_date or func.now(),
        user_id=current_user.id
    )
    db.add(activity)
    
    # We log this creation to audit logs too
    log_audit(db, current_user, AuditAction.CREATED, "Activity", id)
    
    db.commit()
    db.refresh(activity)
    return activity


@router.get("/{module_name}/{id}/activities", response_model=PaginatedResponse[ActivityRead])
def list_activities(
    module_name: str,
    id: UUID,
    request: Request,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100)
):
    valid_modules = ["accounts", "contacts", "leads", "opportunities", "products", "quotations"]
    if module_name not in valid_modules:
        raise HTTPException(status_code=400, detail="Invalid module name")
        
    query = db.query(TimelineActivity).filter(
        TimelineActivity.entity_type == module_name,
        TimelineActivity.entity_id == id
    )
    
    total = query.count()
    offset = (page - 1) * size
    items = query.order_by(TimelineActivity.created_at.desc()).offset(offset).limit(size).all()
    
    import math
    return {
        "items": items,
        "page": page,
        "size": size,
        "total": total,
        "pages": math.ceil(total / size) if size > 0 else 0
    }



@router.get("/leads/{id}/track-record")
def get_lead_track_record(
    id: UUID,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    """Return full chronological track record, deal stage progress, and next follow-up for a Lead."""
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    return _build_track_record_payload(db, "lead", lead)


@router.get("/accounts/{id}/track-record")
def get_account_track_record(
    id: UUID,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    """Return full chronological track record, deal stage progress, and next follow-up for a Customer."""
    query = db.query(Account).filter(Account.id == id, Account.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        query = query.filter(Account.owner_id == current_user.id)
    account = query.first()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    return _build_track_record_payload(db, "account", account)


@router.post("/leads/{id}/log-interaction")
def log_lead_interaction(
    id: UUID,
    payload: TrackInteractionCreate,
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    """Log what was talked about, outcome, and next follow-up action/date for a Lead."""
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    _save_interaction(db, current_user, payload, lead=lead)
    return _build_track_record_payload(db, "lead", lead)


@router.post("/accounts/{id}/log-interaction")
def log_account_interaction(
    id: UUID,
    payload: TrackInteractionCreate,
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    """Log what was talked about, outcome, and next follow-up action/date for a Customer."""
    query = db.query(Account).filter(Account.id == id, Account.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        query = query.filter(Account.owner_id == current_user.id)
    account = query.first()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    _save_interaction(db, current_user, payload, account=account)
    return _build_track_record_payload(db, "account", account)


def _normalize_act_type(raw: Optional[str]) -> str:
    cleaned = (raw or "CALL").strip().upper().replace("-", "_").replace(" ", "_")
    if cleaned == "PHONE_CALL":
        cleaned = "CALL"
    return cleaned if cleaned in {e.value for e in ActivityType} else ActivityType.OTHER.value


def _normalize_act_outcome(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    cleaned = raw.strip().upper().replace("-", "_").replace(" ", "_")
    return cleaned if cleaned in {e.value for e in ActivityOutcome} else ActivityOutcome.OTHER.value


def _save_interaction(
    db: Session,
    current_user: User,
    payload: TrackInteractionCreate,
    lead: Optional[Lead] = None,
    account: Optional[Account] = None,
):
    now_utc = datetime.now(timezone.utc)
    when_dt = payload.interaction_at or now_utc
    act_type = _normalize_act_type(payload.interaction_type)
    act_outcome = _normalize_act_outcome(payload.outcome)
    notes_clean = payload.notes.strip()
    subject_clean = (payload.subject or "").strip() or (
        f"{act_type.replace('_', ' ').title()} Discussion"
    )

    if lead is not None:
        lead_act = LeadActivity(
            lead_id=lead.id,
            user_id=current_user.id,
            type=act_type,
            outcome=act_outcome,
            subject=subject_clean,
            description=notes_clean,
            activity_date=when_dt,
            duration_minutes=str(round(payload.duration_seconds / 60, 1)) if payload.duration_seconds else None,
        )
        db.add(lead_act)

        tl = TimelineActivity(
            entity_type="leads",
            entity_id=lead.id,
            activity_type=act_type,
            content=f"{subject_clean}: {notes_clean}",
            activity_date=when_dt,
            user_id=current_user.id,
        )
        db.add(tl)

        if act_type == "CALL":
            phone_num = lead.phone or lead.mobile or "Unknown"
            call_obj = Call(
                phone_number=phone_num,
                call_type=CallType.OUTBOUND,
                duration=payload.duration_seconds,
                outcome=payload.outcome or "Connected",
                notes=notes_clean,
                follow_up_date=payload.next_followup_date,
                created_by_id=current_user.id,
                lead_id=lead.id,
            )
            db.add(call_obj)

        if payload.next_followup_date:
            lead.next_followup_date = payload.next_followup_date
        if payload.lead_status:
            status_up = payload.lead_status.strip().upper()
            if status_up in {s.value for s in LeadStatus}:
                lead.status = LeadStatus(status_up)
        elif lead.status in (LeadStatus.NEW, LeadStatus.ASSIGNED):
            lead.status = LeadStatus.IN_PROCESS

        if (not lead.is_assignment_checked or lead.is_callback_reminder) and (
            lead.assigned_to_id == current_user.id or _is_admin_or_manager(current_user)
        ):
            lead.is_assignment_checked = True
            lead.is_callback_reminder = False
            lead.assignment_checked_at = lead.assignment_checked_at or now_utc

        if payload.next_action or payload.next_followup_date:
            next_title = (payload.next_action or "").strip() or f"Follow up: {lead.full_name}"
            task = Task(
                title=next_title,
                description=f"Last discussion: {notes_clean}",
                due_date=payload.next_followup_date,
                priority=TaskPriority.HIGH,
                status=TaskStatus.PENDING,
                task_type=TaskType.FOLLOW_UP,
                assigned_to_id=lead.assigned_to_id or current_user.id,
                created_by_id=current_user.id,
                lead_id=lead.id,
            )
            db.add(task)

        log_audit(db, current_user, AuditAction.UPDATED, "Lead", lead.id)

    elif account is not None:
        tl = TimelineActivity(
            entity_type="accounts",
            entity_id=account.id,
            activity_type=act_type,
            content=f"{subject_clean}" + (f" [{act_outcome}]" if act_outcome else "") + f": {notes_clean}",
            activity_date=when_dt,
            user_id=current_user.id,
        )
        db.add(tl)

        if act_type == "CALL":
            primary_contact = (
                db.query(Contact)
                .filter(Contact.account_id == account.id, Contact.is_deleted == False)
                .order_by(Contact.created_at.asc())
                .first()
            )
            top_opp = (
                db.query(Opportunity)
                .filter(Opportunity.account_id == account.id, Opportunity.is_deleted == False)
                .order_by(Opportunity.updated_at.desc())
                .first()
            )
            call_obj = Call(
                phone_number=account.phone or "Unknown",
                call_type=CallType.OUTBOUND,
                duration=payload.duration_seconds,
                outcome=payload.outcome or "Connected",
                notes=notes_clean,
                follow_up_date=payload.next_followup_date,
                created_by_id=current_user.id,
                account_id=account.id,
                contact_id=primary_contact.id if primary_contact else None,
                opportunity_id=top_opp.id if top_opp else None,
            )
            db.add(call_obj)

        if (not account.is_assignment_checked or account.is_callback_reminder) and (
            account.owner_id == current_user.id or _is_admin_or_manager(current_user)
        ):
            account.is_assignment_checked = True
            account.is_callback_reminder = False
            account.assignment_checked_at = account.assignment_checked_at or now_utc

        if payload.next_action or payload.next_followup_date:
            next_title = (payload.next_action or "").strip() or f"Follow up: {account.name}"
            task = Task(
                title=next_title,
                description=f"Last discussion: {notes_clean}",
                due_date=payload.next_followup_date,
                priority=TaskPriority.HIGH,
                status=TaskStatus.PENDING,
                task_type=TaskType.FOLLOW_UP,
                assigned_to_id=account.owner_id or current_user.id,
                created_by_id=current_user.id,
                account_id=account.id,
            )
            db.add(task)

        log_audit(db, current_user, AuditAction.UPDATED, "Account", account.id)

    db.commit()


def _enum_val(val, default=""):
    if val is None:
        return default
    return val.value if hasattr(val, "value") else str(val)


def _ts_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _build_track_record_payload(db: Session, kind: str, entity_obj):
    now_utc = datetime.now(timezone.utc)
    lead_ids: List[UUID] = []
    contact_ids: List[UUID] = []
    opp_ids: List[UUID] = []
    account_id: Optional[UUID] = None
    linked_leads: List[Lead] = []

    if kind == "lead":
        lead: Lead = entity_obj
        linked_leads = [lead]
        lead_ids = [lead.id]
        if lead.converted_account_id or lead.account_id:
            account_id = lead.converted_account_id or lead.account_id
        if lead.converted_contact_id or lead.contact_id:
            contact_ids = [lead.converted_contact_id or lead.contact_id]
        opps_q = db.query(Opportunity).filter(
            Opportunity.is_deleted == False,
            or_(
                Opportunity.lead_id == lead.id,
                Opportunity.id == lead.converted_opportunity_id if lead.converted_opportunity_id else False,
            ),
        )
        deals = opps_q.order_by(Opportunity.updated_at.desc()).all()
        opp_ids = [d.id for d in deals]
    else:
        acc: Account = entity_obj
        account_id = acc.id
        linked_leads = (
            db.query(Lead)
            .filter(
                Lead.is_deleted == False,
                or_(Lead.converted_account_id == acc.id, Lead.account_id == acc.id),
            )
            .all()
        )
        lead_ids = [l.id for l in linked_leads]
        contacts = db.query(Contact).filter(Contact.account_id == acc.id, Contact.is_deleted == False).all()
        contact_ids = [c.id for c in contacts]
        deals = (
            db.query(Opportunity)
            .filter(Opportunity.account_id == acc.id, Opportunity.is_deleted == False)
            .order_by(Opportunity.updated_at.desc())
            .all()
        )
        opp_ids = [d.id for d in deals]

    # Calls
    call_filters = []
    if account_id:
        call_filters.append(Call.account_id == account_id)
    if lead_ids:
        call_filters.append(Call.lead_id.in_(lead_ids))
    if contact_ids:
        call_filters.append(Call.contact_id.in_(contact_ids))
    if opp_ids:
        call_filters.append(Call.opportunity_id.in_(opp_ids))
    calls = (
        db.query(Call).filter(Call.is_deleted == False, or_(*call_filters)).order_by(Call.created_at.desc()).all()
        if call_filters
        else []
    )

    # Lead Activities & Notes
    lead_activities = (
        db.query(LeadActivity).filter(LeadActivity.lead_id.in_(lead_ids)).order_by(LeadActivity.created_at.desc()).all()
        if lead_ids
        else []
    )
    lead_notes = (
        db.query(LeadNote).filter(LeadNote.lead_id.in_(lead_ids)).order_by(LeadNote.created_at.desc()).all()
        if lead_ids
        else []
    )

    # Timeline Activities across account, contacts, opportunities, leads
    tl_filters = []
    if account_id:
        tl_filters.append((TimelineActivity.entity_type == "accounts") & (TimelineActivity.entity_id == account_id))
    if contact_ids:
        tl_filters.append((TimelineActivity.entity_type == "contacts") & (TimelineActivity.entity_id.in_(contact_ids)))
    if opp_ids:
        tl_filters.append((TimelineActivity.entity_type == "opportunities") & (TimelineActivity.entity_id.in_(opp_ids)))
    if lead_ids:
        tl_filters.append((TimelineActivity.entity_type == "leads") & (TimelineActivity.entity_id.in_(lead_ids)))
    timeline_acts = (
        db.query(TimelineActivity).filter(or_(*tl_filters)).order_by(TimelineActivity.created_at.desc()).all()
        if tl_filters
        else []
    )

    # Tasks (next steps / follow-ups)
    task_filters = []
    if account_id:
        task_filters.append(Task.account_id == account_id)
    if lead_ids:
        task_filters.append(Task.lead_id.in_(lead_ids))
    if opp_ids:
        task_filters.append(Task.opportunity_id.in_(opp_ids))
    tasks = (
        db.query(Task).filter(Task.is_deleted == False, or_(*task_filters)).order_by(Task.created_at.desc()).all()
        if task_filters
        else []
    )

    # Quotations
    quote_filters = []
    if account_id:
        quote_filters.append(Quotation.account_id == account_id)
    if opp_ids:
        quote_filters.append(Quotation.opportunity_id.in_(opp_ids))
    quotations = (
        db.query(Quotation).filter(Quotation.is_deleted == False, or_(*quote_filters)).order_by(Quotation.created_at.desc()).all()
        if quote_filters
        else []
    )

    # Unified chronological timeline
    timeline: List[dict] = []
    for c in calls:
        when_ts = c.created_at
        timeline.append(
            {
                "id": f"call-{c.id}",
                "category": "call",
                "title": f"{_enum_val(c.call_type, 'outbound').title()} Call • {c.phone_number}",
                "notes": c.notes or c.transcript or "Call logged",
                "outcome": c.outcome,
                "by_user": c.created_by.full_name if c.created_by else "Executive",
                "duration_seconds": c.duration,
                "timestamp": when_ts.isoformat() if when_ts else None,
            }
        )

    for la in lead_activities:
        when_ts = la.activity_date or la.created_at
        timeline.append(
            {
                "id": f"la-{la.id}",
                "category": _enum_val(la.type, "OTHER").lower(),
                "title": la.subject,
                "notes": la.description or la.subject,
                "outcome": _enum_val(la.outcome) if la.outcome else None,
                "by_user": la.user.full_name if la.user else "Executive",
                "duration_seconds": None,
                "timestamp": when_ts.isoformat() if when_ts else None,
            }
        )

    for ta in timeline_acts:
        when_ts = ta.activity_date or ta.created_at
        timeline.append(
            {
                "id": f"ta-{ta.id}",
                "category": _enum_val(ta.activity_type, "OTHER").lower(),
                "title": f"{ta.entity_type.title()} {_enum_val(ta.activity_type, 'OTHER').replace('_', ' ').title()}",
                "notes": ta.content,
                "outcome": None,
                "by_user": ta.user.full_name if ta.user else "Executive",
                "duration_seconds": None,
                "timestamp": when_ts.isoformat() if when_ts else None,
            }
        )

    for ln in lead_notes:
        timeline.append(
            {
                "id": f"ln-{ln.id}",
                "category": "note",
                "title": "Lead Note",
                "notes": ln.content,
                "outcome": None,
                "by_user": ln.user.full_name if ln.user else "Executive",
                "duration_seconds": None,
                "timestamp": ln.created_at.isoformat() if ln.created_at else None,
            }
        )

    for q in quotations:
        timeline.append(
            {
                "id": f"qt-{q.id}",
                "category": "quotation",
                "title": f"Quotation {q.quote_number} ({_enum_val(q.status, 'DRAFT')})",
                "notes": f"{q.subject} • Total: ₹{float(q.grand_total or 0):,.0f}",
                "outcome": _enum_val(q.status, "DRAFT"),
                "by_user": q.created_by.full_name if q.created_by else "Executive",
                "duration_seconds": None,
                "timestamp": q.created_at.isoformat() if q.created_at else None,
            }
        )

    for t in tasks:
        due_str = t.due_date.strftime("%d/%m/%Y %I:%M %p") if t.due_date else "No due date"
        timeline.append(
            {
                "id": f"task-{t.id}",
                "category": "task",
                "title": f"Next Action: {t.title}",
                "notes": f"Status: {_enum_val(t.status, 'PENDING')} • Due: {due_str}"
                + (f" — {t.description}" if t.description else ""),
                "outcome": _enum_val(t.status, "PENDING"),
                "by_user": t.assigned_to.full_name if t.assigned_to else "Executive",
                "duration_seconds": None,
                "timestamp": t.created_at.isoformat() if t.created_at else None,
            }
        )

    timeline.sort(key=lambda item: item["timestamp"] or "", reverse=True)

    discussion_items = [t for t in timeline if t["category"] not in ("task", "quotation")]
    last_discussion = discussion_items[0] if discussion_items else None

    pending_tasks = [
        t for t in tasks if t.status in (TaskStatus.PENDING, TaskStatus.IN_PROGRESS)
    ]
    pending_tasks.sort(key=lambda t: _ts_utc(t.due_date) or datetime.max.replace(tzinfo=timezone.utc))

    next_step = None
    if pending_tasks:
        nt = pending_tasks[0]
        due_utc = _ts_utc(nt.due_date)
        next_step = {
            "action": nt.title,
            "notes": nt.description,
            "due_date": nt.due_date.isoformat() if nt.due_date else None,
            "priority": _enum_val(nt.priority, "MEDIUM").lower(),
            "status": _enum_val(nt.status, "PENDING").lower(),
            "assigned_to_name": nt.assigned_to.full_name if nt.assigned_to else None,
            "is_overdue": bool(due_utc and due_utc < now_utc),
            "source": "task",
        }
    elif kind == "lead" and entity_obj.next_followup_date:
        due_utc = _ts_utc(entity_obj.next_followup_date)
        next_step = {
            "action": entity_obj.remarks or "Scheduled Follow-up",
            "notes": entity_obj.requirements,
            "due_date": entity_obj.next_followup_date.isoformat(),
            "priority": "high",
            "status": "scheduled",
            "assigned_to_name": entity_obj.assigned_to.full_name if entity_obj.assigned_to else None,
            "is_overdue": bool(due_utc and due_utc < now_utc and entity_obj.status not in (LeadStatus.CONVERTED, LeadStatus.DEAD)),
            "source": "lead_followup",
        }

    stage_order = [
        "prospecting",
        "qualification",
        "needs_analysis",
        "value_proposition",
        "proposal",
        "negotiation",
        "closed_won",
    ]
    serialized_deals = [
        {
            "id": str(d.id),
            "name": d.name,
            "stage": _enum_val(d.stage, "PROSPECTING").lower(),
            "amount": float(d.amount or 0),
            "probability": float(d.probability) if d.probability is not None else None,
            "close_date": d.close_date.isoformat() if d.close_date else None,
            "is_won": d.is_won,
            "loss_reason": d.loss_reason,
            "owner_name": d.assigned_to.full_name if d.assigned_to else None,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        }
        for d in deals
    ]

    if kind == "lead":
        entity_summary = {
            "kind": "lead",
            "id": str(entity_obj.id),
            "name": entity_obj.full_name,
            "company": entity_obj.company,
            "phone": entity_obj.phone or entity_obj.mobile,
            "email": entity_obj.email,
            "status": _enum_val(entity_obj.status, "NEW").lower(),
            "owner_name": entity_obj.assigned_to.full_name if entity_obj.assigned_to else "Unassigned",
            "next_followup_date": entity_obj.next_followup_date.isoformat() if entity_obj.next_followup_date else None,
            "remarks": entity_obj.remarks,
            "requirements": entity_obj.requirements,
            "created_at": entity_obj.created_at.isoformat() if entity_obj.created_at else None,
        }
    else:
        entity_summary = {
            "kind": "account",
            "id": str(entity_obj.id),
            "name": entity_obj.name,
            "company": entity_obj.name,
            "phone": entity_obj.phone,
            "email": entity_obj.email,
            "status": _enum_val(entity_obj.type, "PROSPECT").lower(),
            "owner_name": entity_obj.owner.full_name if entity_obj.owner else "Unassigned",
            "next_followup_date": next_step["due_date"] if next_step else None,
            "remarks": entity_obj.description,
            "requirements": entity_obj.product_of_interest,
            "created_at": entity_obj.created_at.isoformat() if entity_obj.created_at else None,
        }

    return {
        "entity": entity_summary,
        "last_discussion": last_discussion,
        "next_step": next_step,
        "deal_progress": {
            "stage_order": stage_order,
            "total_deals": len(serialized_deals),
            "active_deal": serialized_deals[0] if serialized_deals else None,
            "deals": serialized_deals,
        },
        "quotations": [
            {
                "id": str(q.id),
                "quote_number": q.quote_number,
                "subject": q.subject,
                "status": _enum_val(q.status, "DRAFT").lower(),
                "grand_total": float(q.grand_total or 0),
                "valid_until": q.valid_until.isoformat() if q.valid_until else None,
                "created_at": q.created_at.isoformat() if q.created_at else None,
            }
            for q in quotations
        ],
        "tasks": [
            {
                "id": str(t.id),
                "title": t.title,
                "description": t.description,
                "status": _enum_val(t.status, "PENDING").lower(),
                "priority": _enum_val(t.priority, "MEDIUM").lower(),
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "assigned_to_name": t.assigned_to.full_name if t.assigned_to else None,
            }
            for t in tasks
        ],
        "timeline": timeline,
    }


@router.post("/leads/{id}/convert", response_model=LeadConversionResponse)
def convert_lead(
    id: UUID,
    payload: LeadConvert,
    current_user: User = Depends(require_permission("leads:update")),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.id == id, Lead.is_deleted == False)
    
    # RLS Enforcement
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
        elif hasattr(Lead, 'assigned_to_id'):
            if hasattr(Lead, 'created_by_id'):
                from sqlalchemy import or_
                query = query.filter(or_(Lead.assigned_to_id == current_user.id, Lead.created_by_id == current_user.id))
            else:
                query = query.filter(Lead.assigned_to_id == current_user.id)
        elif hasattr(Lead, 'created_by_id'):
            query = query.filter(Lead.created_by_id == current_user.id)

    lead = query.first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
        
    if lead.is_converted:
        raise HTTPException(status_code=400, detail="Lead is already converted")

    from sqlalchemy.sql import func
    
    try:
        # 1. Handle Account
        account_id = payload.account_id
        if not account_id:
            acc_name = lead.company if lead.company else (lead.first_name + " " + lead.last_name)
            
            industry_val = None
            if lead.industry:
                try:
                    from app.models.account import AccountIndustry
                    industry_val = AccountIndustry(lead.industry.lower())
                except Exception:
                    try:
                        from app.models.account import AccountIndustry
                        industry_val = AccountIndustry.OTHER
                    except Exception:
                        industry_val = None

            account = Account(
                name=acc_name,
                industry=industry_val,
                annual_revenue=lead.annual_revenue,
                owner_id=lead.assigned_to_id or current_user.id,
                contact_name=(lead.first_name + " " + lead.last_name).strip(),
                phone=lead.phone,
                email=lead.email,
                source=lead.source,
                product_of_interest=lead.requirements,
                billing_street=lead.address[:255] if lead.address else None
            )
            db.add(account)
            db.flush()
            account_id = account.id

        # 2. Handle Contact
        contact_id = payload.contact_id
        if not contact_id:
            salutation_val = None
            if lead.salutation:
                try:
                    from app.models.contact import ContactSalutation
                    salutation_val = ContactSalutation(lead.salutation)
                except Exception:
                    salutation_val = None

            contact = Contact(
                salutation=salutation_val,
                first_name=lead.first_name,
                last_name=lead.last_name,
                email=lead.email,
                phone=lead.phone,
                mobile=lead.mobile,
                title=lead.title,
                account_id=account_id,
                owner_id=lead.assigned_to_id or current_user.id,
                mailing_street=lead.address[:255] if lead.address else None
            )
            db.add(contact)
            db.flush()
            contact_id = contact.id

        # 3. Handle Opportunity
        opportunity_id = None
        if payload.create_opportunity:
            opp_name = payload.opportunity_name
            if not opp_name:
                acc_name = lead.company if lead.company else (lead.first_name + " " + lead.last_name)
                opp_name = f"{acc_name} - Deal"
                
            opportunity = Opportunity(
                name=opp_name,
                stage=OpportunityStage.PROSPECTING,
                amount=payload.amount,
                close_date=date.today() + timedelta(days=30),
                account_id=account_id,
                contact_id=contact_id,
                lead_id=lead.id,
                assigned_to_id=lead.assigned_to_id or current_user.id,
                created_by_id=current_user.id
            )
            db.add(opportunity)
            db.flush()
            opportunity_id = opportunity.id

        # 4. Update Lead
        lead.is_converted = True
        lead.status = LeadStatus.CONVERTED
        lead.converted_at = func.now()
        lead.converted_account_id = account_id
        lead.converted_contact_id = contact_id
        lead.converted_opportunity_id = opportunity_id
        
        log_audit(db, current_user, AuditAction.UPDATED, "Lead", lead.id)
        
        db.commit()
        db.refresh(lead)
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Lead conversion failed: {str(e)}")
    
    return LeadConversionResponse(
        lead_id=lead.id,
        account_id=account_id,
        contact_id=contact_id,
        opportunity_id=opportunity_id,
        status="converted"
    )



@router.get("/dashboard/kpi", response_model=KPIRead)
def get_dashboard_kpi(
    current_user: User = Depends(require_permission("accounts:read")),
    db: Session = Depends(get_db),
):
    # Base queries with RLS
    lead_query = db.query(Lead).filter(Lead.is_deleted == False)
    opp_query = db.query(Opportunity).filter(Opportunity.is_deleted == False)
    
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            lead_query = lead_query.filter(Lead.owner_id == current_user.id)
        if hasattr(Opportunity, 'assigned_to_id'):
            opp_query = opp_query.filter(Opportunity.assigned_to_id == current_user.id)
            
    # Lead Conversion Rate
    total_leads = lead_query.count()
    converted_leads = lead_query.filter(Lead.status == LeadStatus.CONVERTED).count()
    conversion_rate = round((converted_leads / total_leads * 100), 2) if total_leads > 0 else 0.0

    # Win / Loss Rate
    total_opps = opp_query.count()
    won_opps = opp_query.filter(Opportunity.stage == OpportunityStage.CLOSED_WON).count()
    lost_opps = opp_query.filter(Opportunity.stage == OpportunityStage.CLOSED_LOST).count()
    
    win_rate = round((won_opps / total_opps * 100), 2) if total_opps > 0 else 0.0
    lost_rate = round((lost_opps / total_opps * 100), 2) if total_opps > 0 else 0.0

    return {
        "conversion_rate": conversion_rate,
        "win_rate": win_rate,
        "lost_rate": lost_rate
    }



@router.get("/reports/monthly-leads", response_model=List[MonthlyLeadChart])
def get_monthly_leads(
    current_user: User = Depends(require_permission("leads:read")),
    db: Session = Depends(get_db),
):
    from sqlalchemy import func
    
    query = db.query(Lead).filter(Lead.is_deleted == False)
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            query = query.filter(Lead.owner_id == current_user.id)
            
    # Group by YYYY-MM
    results = (
        db.query(
            func.to_char(Lead.created_at, 'YYYY-MM').label("month"),
            func.count(Lead.id).label("count")
        )
        .filter(Lead.is_deleted == False)
    )
    
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Lead, 'owner_id'):
            results = results.filter(Lead.owner_id == current_user.id)
            
    results = results.group_by("month").order_by("month").all()
    
    return [{"month": r.month, "count": r.count} for r in results]


@router.get("/reports/revenue", response_model=List[RevenueChart])
def get_revenue_report(
    current_user: User = Depends(require_permission("opportunities:read")),
    db: Session = Depends(get_db),
):
    from sqlalchemy import func
    
    # Group by YYYY-MM of close_date
    results = (
        db.query(
            func.to_char(Opportunity.close_date, 'YYYY-MM').label("month"),
            func.sum(Opportunity.amount).label("revenue")
        )
        .filter(Opportunity.is_deleted == False)
    )
    
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'assigned_to_id'):
            results = results.filter(Opportunity.assigned_to_id == current_user.id)
            
    results = results.group_by("month").order_by("month").all()
    
    return [{"month": r.month, "revenue": float(r.revenue or 0)} for r in results]


@router.get("/reports/funnel", response_model=List[FunnelChart])
def get_funnel_report(
    current_user: User = Depends(require_permission("opportunities:read")),
    db: Session = Depends(get_db),
):
    from sqlalchemy import func
    
    results = (
        db.query(
            Opportunity.stage,
            func.count(Opportunity.id).label("count")
        )
        .filter(Opportunity.is_deleted == False)
    )
    
    if current_user.role and current_user.role.name == "Sales Executive":
        if hasattr(Opportunity, 'assigned_to_id'):
            results = results.filter(Opportunity.assigned_to_id == current_user.id)
            
    results = results.group_by(Opportunity.stage).all()
    
    return [{"stage": r.stage.value if hasattr(r.stage, 'value') else str(r.stage), "count": r.count} for r in results]



@router.get("/audit-logs", response_model=List[AuditLogRead])
def get_audit_logs(
    current_user: User = Depends(require_permission("accounts:read")), # Must have basic CRM access
    db: Session = Depends(get_db),
):
    # Only show logs related to the user if they are a sales executive, otherwise all
    query = db.query(AuditLog)
    if current_user.role and current_user.role.name == "Sales Executive":
        query = query.filter(AuditLog.user_id == current_user.id)
        
    logs = query.order_by(AuditLog.created_at.desc()).limit(100).all()
    return logs

# Users
@router.post("/users", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    current_user: User = Depends(require_permission("users:create")),
    db: Session = Depends(get_db),
):
    data = payload.model_dump(exclude_none=True, exclude={"password"})
    data["password_hash"] = get_password_hash(payload.password)
    user = User(**data)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.get("/users", response_model=List[UserRead])
def list_users(
    current_user: User = Depends(require_permission("users:read")),
    db: Session = Depends(get_db),
    skip: int = 0,
    limit: int = 100,
):
    return db.query(User).offset(skip).limit(limit).all()

@router.put('/users/{id}', response_model=UserRead)
def update_user(
    id: UUID,
    payload: UserUpdate,
    current_user: User = Depends(require_permission('users:update')),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == id).first()
    if not user:
        raise HTTPException(status_code=404, detail='User not found')
    
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(user, key, value)
        
    db.commit()
    db.refresh(user)
    return user


@router.delete('/users/{id}', status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    id: UUID,
    current_user: User = Depends(require_permission('users:delete')),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == id).first()
    if not user:
        raise HTTPException(status_code=404, detail='User not found')
        
    db.delete(user)
    db.commit()

@router.get('/roles', response_model=List[RoleRead])
def list_roles(
    current_user: User = Depends(require_permission('users:read')),
    db: Session = Depends(get_db),
):
    return db.query(Role).all()


# Company Settings
@router.get("/company-settings", response_model=Union[CompanySettingsRead, CompanyIdentityRead])
def get_company_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    settings = db.query(CompanySettings).first()
    if not settings:
        raise HTTPException(status_code=404, detail="Company settings not configured")
        
    if current_user.role and current_user.role.name.lower() in ("admin", "support"):
        return settings
    return CompanyIdentityRead.model_validate(settings)


@router.put("/company-settings", response_model=CompanySettingsRead)
def update_company_settings(
    payload: CompanySettingsUpdate,
    current_user: User = Depends(require_permission("users:update")), # Requires admin-level permission to modify system settings
    db: Session = Depends(get_db),
):
    settings = db.query(CompanySettings).first()
    if not settings:
        settings = CompanySettings(company_name="Keya Fusion Technology Pvt Ltd")
        db.add(settings)
        db.flush()
        
    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(settings, key, value)
        
    db.commit()
    db.refresh(settings)
    return settings


@router.post("/company-settings/logo")
def upload_company_logo(
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission("users:update")),
    db: Session = Depends(get_db),
):
    import os
    from uuid import uuid4
    import shutil
    
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file uploaded.")
    file_ext = os.path.splitext(file.filename)[1].lower()
    if file_ext not in [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp"]:
        raise HTTPException(status_code=400, detail=f"Only images (.jpg, .jpeg, .png, .gif, .webp, .svg) are allowed. Got: '{file_ext}'")
        
    os.makedirs("uploads", exist_ok=True)
    unique_filename = f"logo_{uuid4().hex}{file_ext}"
    file_path = os.path.join("uploads", unique_filename)
    
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    settings = db.query(CompanySettings).first()
    if not settings:
        settings = CompanySettings(company_name="Keya Fusion Technology Pvt Ltd")
        db.add(settings)
        db.flush()
        
    settings.logo_url = f"/crm/uploads/{unique_filename}"
    db.commit()
    db.refresh(settings)
    return settings

