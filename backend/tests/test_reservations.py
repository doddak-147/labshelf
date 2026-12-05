from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
import os
from threading import Barrier, Event
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg import connect, sql
import pytest

from app import automation, operations, schedule
from app.api import create_app
from app.auth import password_hash
from app.operations import release_no_shows, review_pending_loans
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


def test_automation_health_detects_failure_and_stale_cycles_without_changing_api_health(service, monkeypatch):
    client, _ = service
    endpoint = "/api/health/automation"

    disabled = client.get(endpoint)
    assert disabled.status_code == 503 and disabled.json()["status"] == "disabled"
    health = automation.AutomationHealth(enabled=True)
    monkeypatch.setattr(client.app.state, "automation", health)
    tick = 100
    monkeypatch.setattr(automation, "monotonic", lambda: tick)

    starting = client.get(endpoint)
    assert starting.status_code == 503
    assert starting.json()["status"] == "starting" and starting.json()["last_success_at"] is None
    health.record_success()
    fresh = client.get(endpoint)
    assert fresh.status_code == 200 and fresh.json()["status"] == "ok"
    completed_at = fresh.json()["last_success_at"]
    assert completed_at

    health.record_failure()
    failed = client.get(endpoint)
    assert failed.status_code == 503 and failed.json()["status"] == "failed"
    assert failed.json()["last_success_at"] == completed_at
    assert failed.json()["consecutive_failures"] == 1
    assert client.get("/api/health").status_code == 200

    tick += 20
    health.record_success()
    recovered = client.get(endpoint)
    assert recovered.status_code == 200 and recovered.json()["consecutive_failures"] == 0
    tick += automation.STALE_AFTER_SECONDS
    stale = client.get(endpoint)
    assert stale.status_code == 503 and stale.json()["status"] == "stale"
    assert stale.json()["last_success_at"] == recovered.json()["last_success_at"]


def test_housekeeping_reports_a_failed_cycle_and_then_recovers(service, monkeypatch):
    client, _ = service
    health = automation.AutomationHealth(enabled=True)
    outcomes = []
    review = operations.review_pending_loans

    class TwoCycles:
        def is_set(self):
            return len(outcomes) == 2

        def wait(self, interval):
            assert interval == automation.CHECK_INTERVAL_SECONDS
            outcomes.append(health.snapshot())

    def review_after_cleanup(pool, stop):
        if not outcomes:
            raise RuntimeError("Test failure during the waitlist scan")
        review(pool, stop)

    monkeypatch.setattr(operations, "review_pending_loans", review_after_cleanup)
    operations.housekeeping(client.app.state.pool, TwoCycles(), health)
    assert [outcome["status"] for outcome in outcomes] == ["failed", "ok"]
    assert outcomes[0]["last_success_at"] is None
    assert outcomes[1]["last_success_at"]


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


def companion(visitor):
    client = TestClient(visitor.app)
    client.cookies.set("labshelf_demo", visitor.cookies.get("labshelf_demo"))
    return client


def test_waitlist_holds_a_slot_for_fifo_and_replays_concurrent_claims(service, visitor, monkeypatch):
    student = login(visitor, "student")
    laptop = equipment(visitor)["NB-001"]["id"]
    payload = reservation(laptop)
    identifier = visitor.post("/api/reservations", json=payload).json()["id"]
    with connect(os.environ["TEST_DATABASE_URL"], options=service[1]) as conn:
        conn.execute(
            """INSERT INTO accounts (workspace_id, email, display_name, role, password_hash)
               VALUES (%s,%s,%s,'student',%s)""",
            (workspace_id(conn, student), "third@labshelf.example", "세 번째 학생", password_hash.hash("test-password")),
        )
    first, second = companion(visitor), companion(visitor)
    try:
        login(first, "student_peer")
        assert second.post("/api/session", json={"email": "third@labshelf.example", "password": "test-password"}).status_code == 200
        assert visitor.post("/api/waitlist", json=payload).json()["detail"]["code"] == "own_booking"
        first_entry = first.post("/api/waitlist", json=payload)
        assert first_entry.status_code == 201
        first_url = f"/api/waitlist/{first_entry.json()['id']}"
        assert first.post("/api/waitlist", json=payload).json()["id"] == first_entry.json()["id"]
        second_entry = second.post("/api/waitlist", json=payload)
        assert second_entry.status_code == 201
        second_url = f"/api/waitlist/{second_entry.json()['id']}"
        assert second.post(first_url + "/claim").status_code == 404
        assert visitor.post(f"/api/reservations/{identifier}/cancel").status_code == 200
        assert first.get("/api/waitlist").json()["entries"][0]["status"] == "offered"
        assert second.get("/api/waitlist").json()["entries"][0]["status"] == "waiting"
        assert visitor.post("/api/reservations", json=payload).json()["detail"]["code"] == "waitlist_hold"
        calendar = visitor.get(f"/api/equipment/{laptop}/calendar", params={"day": payload["starts_at"][:10]}).json()
        assert calendar["days"][0]["slots"][1]["status"] == "waitlist_hold"
        alert = first.get("/api/notifications").json()["notifications"][0]
        assert alert["kind"] == "waitlist_offer" and alert["read_at"] is None
        assert first.post(f"/api/notifications/{alert['id']}/read").json()["read_at"]
        assert second.post(f"/api/notifications/{alert['id']}/read").status_code == 404

        now = schedule.now_kst() + timedelta(minutes=11)
        monkeypatch.setattr(schedule, "now_kst", lambda: now)
        review_pending_loans(visitor.app.state.pool, Event())
        assert first.post(first_url + "/claim").json()["detail"]["code"] == "offer_closed"
        assert first.get("/api/waitlist").json()["entries"][0]["status"] == "expired"
        assert second.get("/api/waitlist").json()["entries"][0]["status"] == "offered"
        assert len(second.get("/api/notifications").json()["notifications"]) == 1

        simultaneous = Barrier(4)
        def claim(_):
            simultaneous.wait(timeout=10)
            response = second.post(second_url + "/claim")
            assert response.status_code == 200
            return response.json()["id"]

        with ThreadPoolExecutor(max_workers=4) as workers:
            accepted = list(workers.map(claim, range(4)))
        assert len(set(accepted)) == 1
        assert len(second.get("/api/reservations").json()["reservations"]) == 1
        events = second.get(f"/api/reservations/{accepted[0]}/events").json()["events"]
        assert [event["action"] for event in events] == ["reserved"]
    finally:
        first.close()
        second.close()


def test_pickup_and_maintenance_notices_are_private_and_reminders_deduplicate(visitor, monkeypatch):
    login(visitor, "student")
    body = reservation(equipment(visitor)["NB-001"]["id"], 14)
    identifier = visitor.post("/api/reservations", json=body).json()["id"]
    now = datetime.fromisoformat(body["starts_at"]) - timedelta(minutes=25)
    monkeypatch.setattr(schedule, "now_kst", lambda: now)
    for _ in range(2):
        review_pending_loans(visitor.app.state.pool, Event())
    alerts = visitor.get("/api/notifications").json()["notifications"]
    pickup = next(alert for alert in alerts if alert["reservation_id"] == identifier)
    assert pickup["kind"] == "pickup_reminder"
    assert sum(alert["reservation_id"] == identifier for alert in alerts) == 1

    login(visitor, "manager")
    result = visitor.post(f"/api/equipment/{body['equipment_id']}/maintenance", json={
        "starts_at": body["starts_at"], "ends_at": body["ends_at"], "reason": "인수 전 점검",
    })
    assert result.status_code == 201
    assert visitor.get("/api/notifications").json()["notifications"] == []
    login(visitor, "student")
    alerts = [alert for alert in visitor.get("/api/notifications").json()["notifications"]
              if alert["reservation_id"] == identifier]
    assert [alert["kind"] for alert in alerts] == ["maintenance_hold", "pickup_reminder"]


def test_no_show_can_offer_the_remaining_time_to_the_next_student(service, visitor):
    student = login(visitor, "student")
    laptop = equipment(visitor)["NB-001"]["id"]
    wanted = reservation(laptop, 10)
    now = schedule.now_kst()
    dsn = os.environ["TEST_DATABASE_URL"]
    with connect(dsn, options=service[1]) as conn:
        booking = conn.execute(
            """INSERT INTO reservations (workspace_id, equipment_id, account_id, schedule)
               VALUES (%s,%s,%s,tstzrange(%s,%s,'[)')) RETURNING id""",
            (workspace_id(conn, student), laptop, student["id"],
             now - timedelta(minutes=5), wanted["ends_at"]),
        ).fetchone()[0]
    waiting = companion(visitor)
    try:
        login(waiting, "student_peer")
        response = waiting.post("/api/waitlist", json=wanted)
        assert response.status_code == 201 and response.json()["status"] == "waiting"
        with connect(dsn, options=service[1]) as conn:
            conn.execute(
                "UPDATE reservations SET schedule=tstzrange(%s, upper(schedule), '[)') WHERE id=%s",
                (now - timedelta(minutes=25), booking),
            )
            assert release_no_shows(conn, equipment=laptop) == 1
        review_pending_loans(visitor.app.state.pool, Event())
        assert waiting.get("/api/waitlist").json()["entries"][0]["status"] == "offered"
    finally:
        waiting.close()
