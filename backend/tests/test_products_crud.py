from uuid import uuid4
from fastapi.testclient import TestClient


def test_create_product_lowercase_enums_and_empty_optional_fields(client: TestClient, admin_token: str):
    headers = {"Authorization": f"Bearer {admin_token}"}
    unique_code = f"PRD-{uuid4().hex[:6].upper()}"

    payload = {
        "name": "Vacuum Packing Machine",
        "code": unique_code,
        "description": "",
        "category": "hardware",
        "status": "active",
        "list_price": 0,
        "currency": "INR",
        "image_url": "",
        "specifications": {"Capacity": "50 kg/hr"},
    }
    resp = client.post("/crm/products", headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["name"] == "Vacuum Packing Machine"
    assert data["category"] == "HARDWARE"
    assert data["status"] == "ACTIVE"
    assert data["description"] is None
    assert data["image_url"] is None

    # Duplicate code returns 400 cleanly
    dup_resp = client.post("/crm/products", headers=headers, json=payload)
    assert dup_resp.status_code == 400
    assert "already exists" in dup_resp.json()["detail"]

    # Blank code does not conflict across multiple products
    blank_code_payload = {
        "name": f"No Code Product {uuid4().hex[:4]}",
        "code": "",
        "status": "active",
    }
    r1 = client.post("/crm/products", headers=headers, json=blank_code_payload)
    r2 = client.post("/crm/products", headers=headers, json=blank_code_payload)
    assert r1.status_code == 201
    assert r2.status_code == 201
