from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
import os
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg import connect, sql
import pytest

from app.api import create_app
from app.auth import password_hash
from app.schedule import KST, today


@pytest.fixture(scope="module")
def service():
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        pytest.fail("Set TEST_DATABASE_URL to a PostgreSQL database dedicated to tests.")
    schema = "labshelf_test_" + uuid4().hex
    with connect(dsn, autocommit=True) as control:
        control.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        options = "-csearch_path=" + schema + ",public"
        try:
            app = create_app(dsn, demo=True, secure_cookie=False, pool_options={"options": options})
            with TestClient(app) as client:
                yield client, options
        finally:
            control.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def login(client, role):
    response = client.post("/api/session/demo", json={"role": role})
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=strict" in response.headers["set-cookie"]
    return response.json()["user"]


def equipment(client):
    day = today() + timedelta(days=2)
    response = client.get("/api/equipment", params={"day": day.isoformat()})
    assert response.status_code == 200
    return {item["code"]: item for item in response.json()["equipment"]}


def reservation(equipment_id, hour=10, duration=1):
    start = datetime.combine(today() + timedelta(days=2), time(hour), KST)
    return {"equipment_id": equipment_id, "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=duration)).isoformat()}


def test_twenty_overlapping_requests_confirm_exactly_one_reservation(service):
    client, options = service
    login(client, "student")
    laptop = equipment(client)["NB-001"]["id"]
    payload = reservation(laptop)
    simultaneous = Barrier(20)

    def attempt():
        simultaneous.wait(timeout=10)
        return client.post("/api/reservations", json=payload)

    with ThreadPoolExecutor(max_workers=20) as workers:
        responses = list(workers.map(lambda _: attempt(), range(20)))

    accepted = [response.json()["id"] for response in responses if response.status_code == 201]
    rejected = [response for response in responses if response.status_code == 409]
    assert len(accepted) == 1
    assert len(rejected) == 19
    assert all(response.json()["detail"]["code"] == "slot_conflict" for response in rejected)
    with connect(os.environ["TEST_DATABASE_URL"], options=options) as conn:
        stored = conn.execute("SELECT id FROM reservations WHERE equipment_id=%s", (laptop,)).fetchall()
        events = conn.execute("SELECT action FROM reservation_events WHERE reservation_id=%s", (accepted[0],)).fetchall()
    assert stored == [(accepted[0],)]
    assert events == [("reserved",)]


def test_adjacent_reservations_and_cancel(service):
    client, _ = service
    login(client, "student")
    tablet = equipment(client)["TB-001"]["id"]
    first = client.post("/api/reservations", json=reservation(tablet, 10))
    assert first.status_code == 201
    assert client.post("/api/reservations", json=reservation(tablet, 11)).status_code == 201
    assert client.post("/api/reservations", json=reservation(tablet, 9, 2)).status_code == 409
    identifier = first.json()["id"]
    assert client.post(f"/api/reservations/{identifier}/cancel").status_code == 200
    history = client.get(f"/api/reservations/{identifier}/events").json()["events"]
    assert [item["action"] for item in history] == ["reserved", "cancelled"]
    assert client.post("/api/reservations", json=reservation(tablet, 10)).status_code == 201


def test_check_out_and_return_change_status_and_history(service):
    client, options = service
    student = login(client, "student")
    tripod = equipment(client)["TR-001"]["id"]
    now = datetime.now(timezone.utc)
    with connect(os.environ["TEST_DATABASE_URL"], options=options) as conn:
        identifier = conn.execute(
            """INSERT INTO reservations (equipment_id,account_id,schedule)
               VALUES (%s,%s,tstzrange(%s,%s,'[)')) RETURNING id""",
            (tripod, student["id"], now - timedelta(minutes=10), now + timedelta(minutes=10)),
        ).fetchone()[0]
        conn.execute("INSERT INTO reservation_events (reservation_id,actor_id,action) VALUES (%s,%s,'reserved')",
                     (identifier, student["id"]))
    url = f"/api/reservations/{identifier}"
    assert client.post(url + "/checkout").status_code == 403
    login(client, "manager")
    assert client.post(url + "/checkout").json()["status"] == "checked_out"
    assert client.post(url + "/checkout").status_code == 409
    assert client.post(url + "/return").json()["status"] == "returned"
    assert [event["action"] for event in client.get(url + "/events").json()["events"]] == [
        "reserved", "checked_out", "returned",
    ]
    assert client.post("/api/reservations", json=reservation(tripod)).status_code == 403


def test_students_only_see_their_own_reservations(service):
    client, options = service
    login(client, "student")
    reservations = client.get("/api/reservations").json()["reservations"]
    assert reservations
    with connect(os.environ["TEST_DATABASE_URL"], options=options) as conn:
        conn.execute("INSERT INTO accounts (email,display_name,role,password_hash) VALUES (%s,%s,'student',%s)",
                     ("other@labshelf.example", "다른 학생", password_hash.hash("local-test-password")))
    response = client.post("/api/session", json={
        "email": "other@labshelf.example", "password": "local-test-password",
    })
    assert response.status_code == 200
    assert client.get("/api/reservations").json() == {"reservations": []}
    identifier = reservations[0]["id"]
    assert client.get(f"/api/reservations/{identifier}/events").status_code == 404
    assert client.post(f"/api/reservations/{identifier}/cancel").status_code == 404


def test_maintenance_validation_and_inventory_permissions(service):
    client, _ = service
    login(client, "student")
    projector = equipment(client)["PJ-001"]["id"]
    assert client.post("/api/reservations", json=reservation(projector)).json()["detail"]["code"] == "equipment_unavailable"
    assert client.post("/api/reservations", json=reservation(projector, 18)).status_code == 422
    manifest = {"code": "NB-XYZ", "name": "추가 실습 노트북", "category": "laptop",
                "detail": "USB-C 충전기", "location": "공학관 장비실"}
    assert client.post("/api/equipment", json=manifest).status_code == 403
    login(client, "manager")
    assert client.post("/api/equipment", json=manifest).status_code == 201
    assert client.post("/api/equipment", json=manifest).status_code == 409
