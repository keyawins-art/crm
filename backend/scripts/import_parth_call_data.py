"""Import Call Data(Main).xlsx into Customers (accounts), Contacts, Calls, TimelineActivities, and Follow-up Tasks."""

import argparse
from datetime import datetime, timezone
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal
from app.models import Account, Call, Contact, Task, User
from app.models.account import AccountType
from app.models.activity import TimelineActivity
from app.models.call import CallType
from app.models.task import TaskPriority, TaskStatus, TaskType


DEFAULT_EXCEL_PATH = r"C:\Users\vikas\Downloads\Call  Data(Main).xlsx"
HIGH_INTEREST_STATUSES = {
    "interested",
    "quotation sent",
    "project process",
    "positive response",
    "positive response.",
    "payment related",
    "payment collect",
    "balance payment",
    "dispatch related",
    "visit company",
    "customer",
}


def normalize_phone_key(raw: Any) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    return digits[-10:] if len(digits) >= 10 else digits


def format_phone_clean(raw: Any) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) >= 10:
        return digits[-10:]
    return str(raw or "").strip()[:20]


def to_utc_dt(val: Any) -> Optional[datetime]:
    if isinstance(val, datetime):
        return val.replace(tzinfo=timezone.utc) if val.tzinfo is None else val.astimezone(timezone.utc)
    if val is None:
        return None
    text = str(val).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def find_parth_user(db) -> User:
    users = db.query(User).filter(User.is_active == True).all()
    for u in users:
        if "parth" in (u.full_name or "").lower() or "sales.pp" in (u.email or "").lower():
            return u
    raise RuntimeError("Could not find an active Sales Executive named Parth.")


def load_excel_groups(excel_path: str) -> Dict[str, List[dict]]:
    wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
    if "Call Status" not in wb.sheetnames:
        raise RuntimeError(f"Expected sheet 'Call Status' in {excel_path}")
    ws = wb["Call Status"]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    header = rows[1]
    cols = {str(v).strip(): i for i, v in enumerate(header) if v is not None}

    grouped: Dict[str, List[dict]] = {}
    for row_num, r in enumerate(rows[2:], start=3):
        def cell(col_name: str):
            idx = cols.get(col_name)
            return r[idx] if idx is not None and idx < len(r) else None

        sr_no = cell("Sr.No")
        call_dt = to_utc_dt(cell("Date"))
        company = (str(cell("Company Name") or "").strip()) or None
        person = (str(cell("Contact Person") or "").strip()) or None
        raw_phone = cell("Mobile No")
        phone_key = normalize_phone_key(raw_phone)
        phone_clean = format_phone_clean(raw_phone)
        product = (str(cell("Product Required") or "").strip()) or None
        call_status = (str(cell("Call Status") or "").strip()) or None
        followup_dt = to_utc_dt(cell("Next Follow-Up Date"))
        remarks = (str(cell("Remarks") or "").strip()) or None

        if not any([sr_no, call_dt, company, person, phone_key, product, call_status, followup_dt, remarks]):
            continue
        if not phone_key:
            continue

        grouped.setdefault(phone_key, []).append(
            {
                "row_num": row_num,
                "call_dt": call_dt or datetime.now(timezone.utc),
                "company": company,
                "person": person,
                "phone": phone_clean,
                "product": product,
                "call_status": call_status,
                "followup_dt": followup_dt,
                "remarks": remarks,
            }
        )
    return grouped


def run_import(excel_path: str, dry_run: bool = False) -> dict:
    grouped = load_excel_groups(excel_path)
    db = SessionLocal()
    try:
        parth = find_parth_user(db)

        existing_parth_accounts = (
            db.query(Account)
            .filter(Account.is_deleted == False, Account.owner_id == parth.id)
            .all()
        )
        parth_by_phone: Dict[str, Account] = {}
        for acc in existing_parth_accounts:
            k = normalize_phone_key(acc.phone)
            if k and k not in parth_by_phone:
                parth_by_phone[k] = acc

        created_accounts = 0
        reused_accounts = 0
        created_contacts = 0
        created_calls = 0
        created_timeline = 0
        created_tasks = 0

        for phone_key, entries in grouped.items():
            entries.sort(key=lambda e: (e["call_dt"], e["row_num"]))
            latest = entries[-1]

            best_company = next((e["company"] for e in reversed(entries) if e["company"]), None)
            best_person = next((e["person"] for e in reversed(entries) if e["person"]), None)
            best_product = next((e["product"] for e in reversed(entries) if e["product"]), None)
            phone_display = latest["phone"]

            status_list = [e["call_status"] or "" for e in entries]
            is_existing_customer = any("customer" in s.lower() or "payment" in s.lower() for s in status_list)
            acc_type = AccountType.CUSTOMER if is_existing_customer else AccountType.PROSPECT

            desc_parts = []
            if latest["call_status"]:
                desc_parts.append(f"Status: {latest['call_status']}")
            if latest["remarks"]:
                desc_parts.append(f"Remarks: {latest['remarks']}")
            desc_text = " | ".join(desc_parts) if desc_parts else None

            acc = parth_by_phone.get(phone_key)
            if acc is None:
                acc_name = (best_company or best_person or f"Customer {phone_display}")[:255]
                acc = Account(
                    name=acc_name,
                    contact_name=(best_person or best_company)[:255] if (best_person or best_company) else None,
                    type=acc_type,
                    phone=phone_display[:20],
                    source="cold_call",
                    product_of_interest=best_product[:255] if best_product else None,
                    description=desc_text,
                    owner_id=parth.id,
                    is_assignment_checked=True,
                    is_callback_reminder=False,
                    created_at=entries[0]["call_dt"],
                    updated_at=latest["call_dt"],
                )
                db.add(acc)
                db.flush()
                parth_by_phone[phone_key] = acc
                created_accounts += 1
            else:
                reused_accounts += 1
                if not acc.contact_name and best_person:
                    acc.contact_name = best_person[:255]
                if not acc.product_of_interest and best_product:
                    acc.product_of_interest = best_product[:255]
                if not acc.description and desc_text:
                    acc.description = desc_text

            primary_contact = (
                db.query(Contact)
                .filter(Contact.account_id == acc.id, Contact.is_deleted == False)
                .order_by(Contact.created_at.asc())
                .first()
            )
            if primary_contact is None:
                person_str = (best_person or acc.contact_name or acc.name).strip()
                parts = person_str.split(maxsplit=1)
                first_n = parts[0][:100]
                last_n = (parts[1] if len(parts) > 1 else "")[:100]
                primary_contact = Contact(
                    first_name=first_n,
                    last_name=last_n,
                    phone=phone_display[:20],
                    account_id=acc.id,
                    owner_id=parth.id,
                    created_at=entries[0]["call_dt"],
                )
                db.add(primary_contact)
                db.flush()
                created_contacts += 1

            # Existing calls/timeline for idempotency check
            existing_call_sigs = {
                (
                    c.created_at.date().isoformat() if c.created_at else None,
                    (c.outcome or "").strip(),
                    (c.notes or "").strip(),
                )
                for c in db.query(Call).filter(Call.account_id == acc.id, Call.is_deleted == False).all()
            }
            existing_tl_contents = {
                (
                    ta.activity_date.date().isoformat() if ta.activity_date else None,
                    (ta.content or "").strip(),
                )
                for ta in db.query(TimelineActivity)
                .filter(TimelineActivity.entity_type == "accounts", TimelineActivity.entity_id == acc.id)
                .all()
            }

            latest_followup_entry = None
            for entry in entries:
                outcome = (entry["call_status"] or "Call Logged")[:100]
                notes_pieces = []
                if entry["call_status"]:
                    notes_pieces.append(entry["call_status"])
                if entry["remarks"]:
                    notes_pieces.append(entry["remarks"])
                if entry["product"] and entry["product"] != acc.product_of_interest:
                    notes_pieces.append(f"Product: {entry['product']}")
                notes_str = " — ".join(notes_pieces) if notes_pieces else "Call logged"

                sig = (entry["call_dt"].date().isoformat(), outcome, notes_str)
                if sig not in existing_call_sigs:
                    call_obj = Call(
                        phone_number=phone_display[:50],
                        call_type=CallType.OUTBOUND,
                        outcome=outcome,
                        notes=notes_str,
                        follow_up_date=entry["followup_dt"],
                        created_by_id=parth.id,
                        account_id=acc.id,
                        contact_id=primary_contact.id,
                        created_at=entry["call_dt"],
                    )
                    db.add(call_obj)
                    existing_call_sigs.add(sig)
                    created_calls += 1

                tl_content = f"Call ({outcome})" + (f": {entry['remarks']}" if entry["remarks"] else "")
                tl_sig = (entry["call_dt"].date().isoformat(), tl_content)
                if tl_sig not in existing_tl_contents:
                    tl = TimelineActivity(
                        entity_type="accounts",
                        entity_id=acc.id,
                        activity_type="CALL",
                        content=tl_content,
                        activity_date=entry["call_dt"],
                        user_id=parth.id,
                    )
                    db.add(tl)
                    existing_tl_contents.add(tl_sig)
                    created_timeline += 1

                if entry["followup_dt"] is not None:
                    latest_followup_entry = entry

            if latest_followup_entry is not None:
                existing_task = (
                    db.query(Task)
                    .filter(
                        Task.account_id == acc.id,
                        Task.is_deleted == False,
                        Task.due_date == latest_followup_entry["followup_dt"],
                    )
                    .first()
                )
                if existing_task is None:
                    fu_status = latest_followup_entry["call_status"] or "Follow-up"
                    fu_title = (latest_followup_entry["remarks"] or f"Follow-up: {fu_status}")[:255]
                    is_high = fu_status.strip().lower() in HIGH_INTEREST_STATUSES
                    task = Task(
                        title=fu_title,
                        description=f"Call Status: {fu_status}"
                        + (f" | Product: {best_product}" if best_product else "")
                        + (f" | Remarks: {latest_followup_entry['remarks']}" if latest_followup_entry["remarks"] else ""),
                        due_date=latest_followup_entry["followup_dt"],
                        status=TaskStatus.PENDING,
                        priority=TaskPriority.HIGH if is_high else TaskPriority.MEDIUM,
                        task_type=TaskType.FOLLOW_UP,
                        assigned_to_id=parth.id,
                        created_by_id=parth.id,
                        account_id=acc.id,
                        created_at=latest_followup_entry["call_dt"],
                    )
                    db.add(task)
                    created_tasks += 1

        if dry_run:
            db.rollback()
        else:
            db.commit()

        return {
            "parth_id": str(parth.id),
            "parth_name": parth.full_name,
            "unique_phone_groups": len(grouped),
            "created_accounts": created_accounts,
            "reused_accounts": reused_accounts,
            "created_contacts": created_contacts,
            "created_calls": created_calls,
            "created_timeline": created_timeline,
            "created_tasks": created_tasks,
            "dry_run": dry_run,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", default=DEFAULT_EXCEL_PATH)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    summary = run_import(args.file, dry_run=args.dry_run)
    print(summary)
