from uuid import uuid4
from fastapi.testclient import TestClient

from app.db.database import SessionLocal
from app.models import User, Role
from app.core.security import get_password_hash


def _create_sales_exec(client: TestClient):
    db = SessionLocal()
    try:
        exec_email = f"exec_{uuid4().hex[:8]}@example.com"
        exec_role = db.query(Role).filter(Role.name == "Sales Executive").first()
        user_exec = User(
            email=exec_email,
            first_name="Sales",
            last_name="Exec",
            password_hash=get_password_hash("TestPass123!"),
            role_id=exec_role.id if exec_role else None,
            is_active=True,
        )
        db.add(user_exec)
        db.commit()
        db.refresh(user_exec)
        user_id = str(user_exec.id)
    finally:
        db.close()

    resp = client.post("/auth/login", data={"username": exec_email, "password": "TestPass123!"})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return user_id, {"Authorization": f"Bearer {token}"}


def test_quick_assign_mobile_and_check_flow(client: TestClient, admin_token: str):
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    exec1_id, exec1_headers = _create_sales_exec(client)
    _, exec2_headers = _create_sales_exec(client)

    # Sales Executive cannot call quick-assign
    forbidden_resp = client.post(
        "/crm/leads/quick-assign",
        headers=exec1_headers,
        json={"mobile": "+919876543210", "assigned_to_id": exec1_id},
    )
    assert forbidden_resp.status_code == 403

    # Admin quick-assigns mobile number to Sales Executive 1
    assign_resp = client.post(
        "/crm/leads/quick-assign",
        headers=admin_headers,
        json={
            "mobile": "+919876543210",
            "assigned_to_id": exec1_id,
            "remarks": "Call urgently",
        },
    )
    assert assign_resp.status_code == 201
    lead = assign_resp.json()
    lead_id = lead["id"]
    assert lead["mobile"] == "+919876543210"
    assert lead["phone"] == "+919876543210"
    assert lead["status"] == "ASSIGNED"
    assert lead["assigned_to_id"] == exec1_id
    assert lead["is_assignment_checked"] is False

    # Sales Executive 1 sees it in /crm/leads/new-assigned
    new_assigned_resp = client.get("/crm/leads/new-assigned", headers=exec1_headers)
    assert new_assigned_resp.status_code == 200
    items = new_assigned_resp.json()
    assert any(item["id"] == lead_id for item in items)

    # Sales Executive 2 does NOT see it in /crm/leads/new-assigned and cannot check it
    other_new_resp = client.get("/crm/leads/new-assigned", headers=exec2_headers)
    assert other_new_resp.status_code == 200
    assert all(item["id"] != lead_id for item in other_new_resp.json())

    other_check_resp = client.post(f"/crm/leads/{lead_id}/check-assignment", headers=exec2_headers)
    assert other_check_resp.status_code == 403

    # Sales Executive 1 checks/acknowledges the assignment
    check_resp = client.post(f"/crm/leads/{lead_id}/check-assignment", headers=exec1_headers)
    assert check_resp.status_code == 200
    checked_lead = check_resp.json()
    assert checked_lead["is_assignment_checked"] is True
    assert checked_lead["assignment_checked_at"] is not None

    # No longer appears in /crm/leads/new-assigned
    after_check_resp = client.get("/crm/leads/new-assigned", headers=exec1_headers)
    assert after_check_resp.status_code == 200
    assert all(item["id"] != lead_id for item in after_check_resp.json())

    # Duplicate phone check with different formatting matches existing lead & executive
    dup_check = client.get(
        "/crm/leads/check-duplicate-phone",
        headers=admin_headers,
        params={"mobile": "98765-43210"},
    )
    assert dup_check.status_code == 200
    dup_data = dup_check.json()
    assert dup_data["exists"] is True
    assert any(m["id"] == lead_id and m["assigned_to_id"] == exec1_id for m in dup_data["matches"])

    # Quick-assign without force_create returns 409 Conflict with match details
    conflict_resp = client.post(
        "/crm/leads/quick-assign",
        headers=admin_headers,
        json={"mobile": "9876543210", "assigned_to_id": exec1_id},
    )
    assert conflict_resp.status_code == 409

    # Admin sends callback reminder to existing executive
    reminder_resp = client.post(
        f"/crm/leads/{lead_id}/callback-reminder",
        headers=admin_headers,
        json={"note": "Client asked for callback today"},
    )
    assert reminder_resp.status_code == 200
    reminded = reminder_resp.json()
    assert reminded["is_assignment_checked"] is False
    assert reminded["is_callback_reminder"] is True
    assert reminded["reminder_note"] == "Client asked for callback today"

    # Sales Executive 1 sees it back in /crm/leads/new-assigned
    re_popup_resp = client.get("/crm/leads/new-assigned", headers=exec1_headers)
    assert re_popup_resp.status_code == 200
    assert any(item["id"] == lead_id and item["is_callback_reminder"] is True for item in re_popup_resp.json())

    # Checking again clears both is_assignment_checked and is_callback_reminder
    recheck_resp = client.post(f"/crm/leads/{lead_id}/check-assignment", headers=exec1_headers)
    assert recheck_resp.status_code == 200
    assert recheck_resp.json()["is_assignment_checked"] is True
    assert recheck_resp.json()["is_callback_reminder"] is False
