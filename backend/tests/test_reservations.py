from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
import os
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg import connect, sql
import pytest

from app import schedule
from app.api import create_app
from app.auth import password_hash
from app.operations import release_no_shows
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
            app = create_app(dsn, demo=True, secure_cookie=False, pool_options={"options": options},
                             maintenance_worker=False)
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


def workspace_id(conn, account):
    return conn.execute("SELECT workspace_id FROM accounts WHERE id=%s", (account["id"],)).fetchone()[0]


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
            """INSERT INTO reservations (workspace_id,equipment_id,account_id,schedule)
               VALUES (%s,%s,%s,tstzrange(%s,%s,'[)')) RETURNING id""",
            (workspace_id(conn, student), tripod, student["id"], now - timedelta(minutes=10), now + timedelta(minutes=10)),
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
    student = login(client, "student")
    reservations = client.get("/api/reservations").json()["reservations"]
    assert reservations
    with connect(os.environ["TEST_DATABASE_URL"], options=options) as conn:
        conn.execute("""INSERT INTO accounts (workspace_id,email,display_name,role,password_hash)
                        VALUES (%s,%s,%s,'student',%s)""",
                     (workspace_id(conn, student), "other@labshelf.example", "다른 학생",
                      password_hash.hash("local-test-password")))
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



def test_release_no_shows_once_and_record_equipment_failure(service):
    client, options = service
    student = login(client, "student")
    items = equipment(client)
    now = datetime.now(timezone.utc)
    with connect(os.environ["TEST_DATABASE_URL"], options=options) as conn:
        scope = workspace_id(conn, student)
        opened_ids = []
        for code in ("NB-001", "MC-001"):
            conn.execute(
                "UPDATE reservations SET status='cancelled' WHERE equipment_id=%s AND status='reserved'",
                (items[code]["id"],),
            )
            row = conn.execute(
                """INSERT INTO reservations (workspace_id,equipment_id,account_id,schedule)
                   VALUES (%s,%s,%s,tstzrange(%s,%s,'[)')) RETURNING id""",
                (scope, items[code]["id"], student["id"], now - timedelta(minutes=25), now + timedelta(minutes=35)),
            ).fetchone()
            opened_ids.append(row[0])
        microphone = items["MC-001"]["id"]
        conn.execute(
            """UPDATE reservation_events SET occurred_at=%s WHERE action='checked_out'
               AND reservation_id=(SELECT id FROM reservations WHERE equipment_id=%s AND status='checked_out')""",
            (now - timedelta(hours=2), microphone),
        )
        assert release_no_shows(conn, scope, items["NB-001"]["id"]) == 1
        assert release_no_shows(conn, scope, microphone) == 1
        assert release_no_shows(conn, scope, microphone) == 0
        assert conn.execute(
            "SELECT status FROM reservations WHERE id=ANY(%s) ORDER BY id", (opened_ids,),
        ).fetchall() == [("no_show",), ("unfulfilled",)]
        assert conn.execute(
            "SELECT action, actor_id FROM reservation_events WHERE reservation_id=ANY(%s) ORDER BY id",
            (opened_ids,),
        ).fetchall() == [("no_show", None), ("unfulfilled", None)]
        assert conn.execute(
            """INSERT INTO reservations (workspace_id,equipment_id,account_id,schedule)
               VALUES (%s,%s,%s,tstzrange(%s,%s,'[)')) RETURNING id""",
            (scope, items["NB-001"]["id"], student["id"], now, now + timedelta(minutes=35)),
        ).fetchone()


def test_maintenance_blocks_calendar_and_allows_reassigning_affected_booking(service):
    client, _ = service
    login(client, "student")
    original = equipment(client)["NB-001"]["id"]
    book = reservation(original, 14)
    result = client.post("/api/reservations", json=book)
    assert result.status_code == 201
    identifier = result.json()["id"]
    assert client.post(f"/api/equipment/{original}/maintenance", json={
        "starts_at": book["starts_at"], "ends_at": book["ends_at"], "reason": "정기 검사",
    }).status_code == 403

    login(client, "manager")
    spare = client.post("/api/equipment", json={
        "code": "NB-SPARE", "name": "예비 노트북", "category": "laptop",
        "location": "장비실", "detail": "표준 충전기 포함",
    }).json()["id"]
    body = {"starts_at": book["starts_at"], "ends_at": book["ends_at"], "reason": "정기 검사"}
    result = client.post(f"/api/equipment/{original}/maintenance", json=body)
    assert result.status_code == 201 and result.json()["affected"][0]["id"] == identifier
    assert client.post(f"/api/equipment/{original}/maintenance", json=body).status_code == 409
    date = book["starts_at"][:10]
    window = client.get(f"/api/equipment/{original}/calendar", params={"day": date}).json()
    assert len(window["days"]) == 7 and window["days"][0]["slots"][5]["status"] == "maintenance"
    assert spare in [item["id"] for item in client.get(f"/api/reservations/{identifier}/alternatives").json()["equipment"]]
    assert client.patch(f"/api/reservations/{identifier}/equipment", json={"equipment_id": spare}).status_code == 200
    maintenance_id = result.json()["id"]
    assert client.get(f"/api/equipment/{original}/maintenance").json()["windows"][0]["affected"] == []

    login(client, "student")
    assert client.post("/api/reservations", json=book).json()["detail"]["code"] == "equipment_unavailable"
    assert client.get(f"/api/reservations/{identifier}/events").json()["events"][-1]["action"] == "reassigned"
    login(client, "manager")
    assert client.post(f"/api/equipment/{original}/maintenance/{maintenance_id}/cancel").status_code == 200
    restored = client.get(f"/api/equipment/{original}/calendar", params={"day": date}).json()
    assert restored["days"][0]["slots"][5]["status"] == "available"


def test_new_demo_workspaces_isolate_manager_and_can_reset(service):
    client, _ = service
    first, second = TestClient(client.app), TestClient(client.app)
    try:
        login(first, "manager")
        loan = next(row for row in first.get("/api/reservations").json()["reservations"] if row["blocked_by"] == "previous_loan")
        assert first.post(f"/api/reservations/{loan['id']}/checkout").json()["detail"]["code"] == "equipment_still_on_loan"
        options = first.get(f"/api/reservations/{loan['id']}/alternatives").json()["equipment"]
        tripod = next(item for item in options if item["code"] == "TR-001")
        assert first.patch(f"/api/reservations/{loan['id']}/equipment", json={"equipment_id": tripod["id"]}).status_code == 200
        assert first.post(f"/api/reservations/{loan['id']}/checkout").json()["status"] == "checked_out"
        assert first.post(f"/api/reservations/{loan['id']}/return").json()["status"] == "returned"

        login(second, "manager")
        assert second.get(f"/api/reservations/{loan['id']}/events").status_code == 404
        assert second.get(f"/api/equipment/{tripod['id']}/maintenance").status_code == 404
        assert all(row["id"] != loan["id"] for row in second.get("/api/reservations").json()["reservations"])
        assert first.post("/api/session/demo/reset", json={"role": "manager"}).status_code == 200
        assert first.get(f"/api/reservations/{loan['id']}/events").status_code == 404
        assert any(row["blocked_by"] == "previous_loan" for row in first.get("/api/reservations").json()["reservations"])
    finally:
        first.close()
        second.close()


@pytest.fixture
def visitor(service):
    shared, _ = service
    client = TestClient(shared.app)
    try:
        yield client
    finally:
        client.close()


def test_overdue_physical_loan_holds_near_term_slots_until_return(visitor, monkeypatch):
    login(visitor, "student")
    microphone = equipment(visitor)["MC-001"]["id"]
    day = today() + timedelta(days=1)
    now = datetime.combine(day, time(8, 45), KST)
    monkeypatch.setattr(schedule, "now_kst", lambda: now)

    def slots():
        response = visitor.get(f"/api/equipment/{microphone}/calendar", params={"day": day.isoformat()})
        assert response.status_code == 200
        return response.json()

    calendar = slots()
    assert calendar["equipment"]["awaiting_return_slots"] == 1
    assert calendar["days"][0]["slots"][0]["status"] == "awaiting_return"
    assert calendar["days"][0]["slots"][2]["status"] == "available"
    assert calendar["days"][1]["slots"][0]["status"] == "available"
    start = datetime.combine(day, time(9), KST)
    nearby = {"equipment_id": microphone, "starts_at": start.isoformat(),
              "ends_at": (start + timedelta(hours=1)).isoformat()}
    blocked = visitor.post("/api/reservations", json=nearby)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "awaiting_return"
    later = {"equipment_id": microphone, "starts_at": (start + timedelta(hours=2)).isoformat(),
             "ends_at": (start + timedelta(hours=3)).isoformat()}
    assert visitor.post("/api/reservations", json=later).status_code == 201

    login(visitor, "manager")
    overdue = next(row for row in visitor.get("/api/reservations").json()["reservations"]
                   if row["equipment_id"] == microphone and row["overdue"])
    assert visitor.post(f"/api/reservations/{overdue['id']}/return").status_code == 200
    assert slots()["days"][0]["slots"][0]["status"] == "available"
    login(visitor, "student")
    assert visitor.post("/api/reservations", json=nearby).status_code == 201


def test_reschedule_is_audited_and_a_conflict_keeps_original_slot(service, visitor):
    login(visitor, "student")
    laptop = equipment(visitor)["NB-001"]["id"]
    booked = reservation(laptop, 10)
    occupied = reservation(laptop, 11)
    identifier = visitor.post("/api/reservations", json=booked).json()["id"]
    assert visitor.post("/api/reservations", json=occupied).status_code == 201
    url = f"/api/reservations/{identifier}"
    available = visitor.get(url + "/availability", params={"day": booked["starts_at"][:10]})
    assert available.status_code == 200
    assert booked["starts_at"] in available.json()["starts"]
    assert occupied["starts_at"] not in available.json()["starts"]
    conflict = visitor.patch(url + "/schedule", json=occupied)
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "slot_conflict"
    rows = visitor.get("/api/reservations").json()["reservations"]
    saved = next(row for row in rows if row["id"] == identifier)
    assert datetime.fromisoformat(saved["starts_at"]) == datetime.fromisoformat(booked["starts_at"])
    assert [event["action"] for event in visitor.get(url + "/events").json()["events"]] == ["reserved"]

    requested = reservation(laptop, 12, 2)
    other = TestClient(service[0].app)
    try:
        login(other, "student")
        assert other.patch(url + "/schedule", json=requested).status_code == 404
    finally:
        other.close()
    for _ in range(2):
        assert visitor.patch(url + "/schedule", json=requested).json() == {"id": identifier, "status": "reserved"}
    saved = next(row for row in visitor.get("/api/reservations").json()["reservations"] if row["id"] == identifier)
    assert datetime.fromisoformat(saved["starts_at"]) == datetime.fromisoformat(requested["starts_at"])
    history = visitor.get(url + "/events").json()["events"]
    assert [event["action"] for event in history] == ["reserved", "rescheduled"]
    assert "10:00–11:00" in history[-1]["note"] and "12:00–14:00" in history[-1]["note"]
    assert visitor.post("/api/reservations", json=booked).status_code == 201


def test_concurrent_retries_replay_one_receipt_even_after_the_requested_start(service, visitor, monkeypatch):
    login(visitor, "student")
    laptop = equipment(visitor)["NB-001"]["id"]
    payload = reservation(laptop)
    key = str(uuid4())
    headers = {"Idempotency-Key": key}
    simultaneous = Barrier(8)

    def submit(_):
        simultaneous.wait(timeout=10)
        return visitor.post("/api/reservations", json=payload, headers=headers)

    with ThreadPoolExecutor(max_workers=8) as workers:
        responses = list(workers.map(submit, range(8)))
    assert all(response.status_code == 201 for response in responses)
    assert sum(response.headers.get("Idempotency-Replayed") == "true" for response in responses) == 7
    identifier = responses[0].json()["id"]
    assert {response.json()["id"] for response in responses} == {identifier}

    changed = visitor.post("/api/reservations", json=reservation(laptop, 11), headers=headers)
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "idempotency_mismatch"
    assert visitor.patch(f"/api/reservations/{identifier}/schedule", json=reservation(laptop, 11)).status_code == 200
    monkeypatch.setattr(schedule, "now_kst", lambda: datetime.fromisoformat(payload["ends_at"]))
    replay = visitor.post("/api/reservations", json=payload, headers=headers)
    assert replay.status_code == 201 and replay.json() == {"id": identifier, "status": "reserved"}
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert visitor.post("/api/reservations", json=payload).status_code == 422
    with connect(os.environ["TEST_DATABASE_URL"], options=service[1]) as conn:
        assert conn.execute("SELECT id FROM reservations WHERE equipment_id=%s", (laptop,)).fetchall() == [(identifier,)]
        assert conn.execute("SELECT reservation_id FROM reservation_requests WHERE request_key=%s", (key,)).fetchall() == [(identifier,)]
        assert conn.execute("SELECT action FROM reservation_events WHERE reservation_id=%s ORDER BY id",
                            (identifier,)).fetchall() == [("reserved",), ("rescheduled",)]


def test_inspections_keep_checkout_snapshot_create_maintenance_and_hide_staff_notes(visitor):
    login(visitor, "manager")
    row = next(row for row in visitor.get("/api/reservations").json()["reservations"] if row["can_checkout"])
    url = f"/api/reservations/{row['id']}"
    supply_url = f"/api/equipment/{row['equipment_id']}"
    expected = visitor.get(url + "/inspection").json()["expected_accessories"]
    assert expected
    checkout = {"condition": "normal", "expected_accessories": expected, "note": "인수 담당자 메모"}
    assert visitor.post(url + "/checkout", json=checkout).json()["status"] == "checked_out"
    assert visitor.patch(supply_url + "/accessories", json={"accessories": ["새 구성품"]}).status_code == 200
    assert visitor.get(url + "/inspection").json()["expected_accessories"] == expected
    invalid = visitor.post(url + "/return", json={**checkout, "expected_accessories": ["새 구성품"]})
    assert invalid.status_code == 409 and invalid.json()["detail"]["code"] == "inspection_changed"
    assert visitor.get(url + "/events").json()["events"][-1]["action"] == "checked_out"

    now = schedule.now_kst()
    existing = visitor.post(supply_url + "/maintenance", json={
        "starts_at": (now + timedelta(hours=1)).isoformat(),
        "ends_at": (now + timedelta(hours=3)).isoformat(), "reason": "예정된 점검",
    })
    assert existing.status_code == 201
    damaged = {"condition": "damaged", "expected_accessories": expected,
               "missing_accessories": expected[:1], "note": "반납 담당자 메모"}
    overlap = visitor.post(url + "/return", json={**damaged, "maintenance_until": (now + timedelta(hours=2)).isoformat()})
    assert overlap.status_code == 409 and overlap.json()["detail"]["code"] == "maintenance_overlap"
    assert visitor.get(url + "/events").json()["events"][-1]["action"] == "checked_out"
    returned = visitor.post(url + "/return", json={
        **damaged, "maintenance_until": (now + timedelta(minutes=30)).isoformat(),
    })
    assert returned.status_code == 200 and returned.json()["status"] == "returned"
    assert returned.json()["affected_count"] == 0
    windows = visitor.get(supply_url + "/maintenance").json()["windows"]
    assert next(window for window in windows if window["id"] == returned.json()["maintenance_id"])["reason"] == "반납 점검 · 파손 및 구성품 누락"
    inspection = visitor.get(url + "/events").json()["events"][-1]["inspection"]
    assert inspection == damaged

    login(visitor, "student")
    assert visitor.get(url + "/inspection").status_code == 403
    visible = visitor.get(url + "/events").json()["events"][-1]["inspection"]
    assert visible == {**damaged, "note": None}
