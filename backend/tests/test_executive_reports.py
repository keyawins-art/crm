from uuid import uuid4
from datetime import date
from fastapi.testclient import TestClient

from app.db.database import SessionLocal
from app.models import User, Role
from app.core.security import get_password_hash


def _create_exec(client: TestClient):
    db = SessionLocal()
    try:
        email = f"rep_exec_{uuid4().hex[:8]}@example.com"
        role = db.query(Role).filter(Role.name == "Sales Executive").first()
        user = User(
            email=email,
            first_name="Report",
            last_name="Exec",
            password_hash=get_password_hash("TestPass123!"),
            role_id=role.id if role else None,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = str(user.id)
    finally:
        db.close()

    resp = client.post("/auth/login", data={"username": email, "password": "TestPass123!"})
    assert resp.status_code == 200
    return user_id, {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_admin_can_view_executive_report_with_calls_deals_and_process(client: TestClient, admin_token: str):
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    exec_id, exec_headers = _create_exec(client)
    other_id, other_headers = _create_exec(client)

    # Executive logs a call and creates a deal
    call_resp = client.post(
        "/crm/calls",
        headers=exec_headers,
        json={"phone_number": "9876543210", "call_type": "outbound", "duration": 120, "outcome": "Connected"},
    )
    assert call_resp.status_code == 201

    opp_resp = client.post(
        "/crm/opportunities",
        headers=exec_headers,
        json={"name": "Report Test Deal", "stage": "PROPOSAL", "amount": 50000, "close_date": date.today().isoformat()},
    )
    assert opp_resp.status_code == 201

    # Admin fetches team comparison
    team_resp = client.get("/crm/reports/executives", headers=admin_headers)
    assert team_resp.status_code == 200
    execs = team_resp.json()["executives"]
    assert any(e["user_id"] == exec_id and e["calls_count"] >= 1 and e["deals_total"] >= 1 for e in execs)

    # Admin fetches detailed report
    detail_resp = client.get(f"/crm/reports/executive/{exec_id}", headers=admin_headers)
    assert detail_resp.status_code == 200
    data = detail_resp.json()
    assert data["summary"]["calls_count"] >= 1
    assert data["summary"]["deals_total"] >= 1
    assert len(data["process_timeline"]) >= 1
    assert len(data["calls"]) >= 1
    assert len(data["deals"]) >= 1

    # Another Sales Executive cannot view team comparison or someone else's detail
    assert client.get("/crm/reports/executives", headers=other_headers).status_code == 403
    assert client.get(f"/crm/reports/executive/{exec_id}", headers=other_headers).status_code == 403
    assert client.get(f"/crm/reports/executive/{other_id}", headers=other_headers).status_code == 200
