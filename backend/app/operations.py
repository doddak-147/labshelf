from datetime import date, timedelta
import logging
from threading import Event

from . import schedule
from .auth import problem
from .automation import CHECK_INTERVAL_SECONDS, AutomationHealth
from .notifications import notify_upcoming_pickups
from .schedule import HOUR, HORIZON, PICKUP_GRACE, RETURN_WAIT_WINDOW, calendar_starts, opening, today
from .waitlist import advance_waitlist

LOG = logging.getLogger(__name__)
PUBLIC_ITEM = "id, code, name, category, detail, location, image, state, accessories"


def release_no_shows(conn, workspace=None, equipment=None, *, ignore=None, limit=200):
    result = conn.execute(
        """WITH candidates AS (
               SELECT r.id, r.equipment_id, r.schedule, lower(r.schedule) + %s AS pickup_due
               FROM reservations r
               WHERE r.status='reserved' AND lower(r.schedule) <= clock_timestamp() - %s
                 AND (%s::bigint IS NULL OR r.workspace_id=%s)
                 AND (%s::bigint IS NULL OR r.equipment_id=%s)
                 AND (%s::bigint IS NULL OR r.id<>%s)
               ORDER BY lower(r.schedule), r.id
               LIMIT %s FOR UPDATE SKIP LOCKED
           ), outcome AS (
               SELECT c.id, CASE WHEN EXISTS (
                   SELECT 1 FROM maintenance_windows m WHERE m.equipment_id=c.equipment_id
                   AND m.schedule && c.schedule AND m.created_at<=c.pickup_due
                   AND (m.cancelled_at IS NULL OR m.cancelled_at>c.pickup_due)
               ) THEN '정비로 인수하지 못했습니다.' WHEN EXISTS (
                   SELECT 1 FROM reservations l WHERE l.equipment_id=c.equipment_id
                   AND upper(l.schedule)<=lower(c.schedule)
                   AND EXISTS (SELECT 1 FROM reservation_events e WHERE e.reservation_id=l.id
                               AND e.action='checked_out' AND e.occurred_at<=c.pickup_due)
                   AND (l.status='checked_out' OR EXISTS (
                       SELECT 1 FROM reservation_events e WHERE e.reservation_id=l.id
                       AND e.action='returned' AND e.occurred_at>c.pickup_due))
               ) THEN '이전 대여의 미반납으로 인수하지 못했습니다.' END AS note
               FROM candidates c
           ), changed AS (
               UPDATE reservations r SET status=CASE WHEN o.note IS NULL THEN 'no_show' ELSE 'unfulfilled' END
               FROM outcome o WHERE r.id=o.id RETURNING r.id, r.status, o.note
           )
           INSERT INTO reservation_events (reservation_id, action, note)
           SELECT id, status, note FROM changed""",
        (PICKUP_GRACE, PICKUP_GRACE, workspace, workspace, equipment, equipment, ignore, ignore, limit),
    )
    return result.rowcount


def housekeeping(pool, stop: Event, health: AutomationHealth):
    while not stop.is_set():
        try:
            with pool.connection() as conn:
                conn.execute(
                    """DELETE FROM workspaces WHERE id IN (
                       SELECT id FROM workspaces WHERE expires_at<=clock_timestamp()
                       ORDER BY expires_at LIMIT 12 FOR UPDATE SKIP LOCKED)"""
                )
                conn.execute("DELETE FROM sessions WHERE expires_at<=CURRENT_TIMESTAMP")
                release_no_shows(conn)
            review_pending_loans(pool, stop)
            if not stop.is_set():
                health.record_success()
        except Exception:
            health.record_failure()
            LOG.exception("LabShelf could not finish maintenance.")
        stop.wait(CHECK_INTERVAL_SECONDS)


def review_pending_loans(pool, stop):
    with pool.connection() as conn:
        equipment = conn.execute(
            """SELECT DISTINCT equipment_id, workspace_id FROM waitlist_entries
               WHERE status IN ('waiting','offered') ORDER BY equipment_id""",
        ).fetchall()
    for item in equipment:
        if stop.is_set():
            return
        with pool.connection() as conn:
            gear = conn.execute(
                "SELECT id, name, state FROM equipment WHERE id=%s FOR UPDATE SKIP LOCKED", (item["equipment_id"],),
            ).fetchone()
            if gear:
                advance_waitlist(conn, item["workspace_id"], gear, schedule.now_kst())
    with pool.connection() as conn:
        notify_upcoming_pickups(conn, schedule.now_kst())


def lock_equipment(conn, workspace, *identifiers):
    items = conn.execute(
        """SELECT id, state, category, name, code, accessories FROM equipment WHERE workspace_id=%s AND id=ANY(%s)
           ORDER BY id FOR UPDATE""",
        (workspace, sorted(set(identifiers))),
    )
    return {item["id"]: item for item in items}


def maintenance_conflict(conn, workspace, equipment, begin, end):
    return conn.execute(
        """SELECT 1 FROM maintenance_windows WHERE workspace_id=%s AND equipment_id=%s
           AND cancelled_at IS NULL AND schedule && tstzrange(%s,%s,'[)') LIMIT 1""",
        (workspace, equipment, begin, end),
    ).fetchone() is not None


def active_loan(conn, workspace, equipment):
    return conn.execute(
        """SELECT 1 FROM reservations WHERE workspace_id=%s AND equipment_id=%s AND status='checked_out'
           LIMIT 1""",
        (workspace, equipment),
    ).fetchone() is not None


def overdue_equipment_ids(conn, workspace, equipment, now):
    rows = conn.execute(
        """SELECT equipment_id FROM reservations WHERE workspace_id=%s AND equipment_id=ANY(%s)
           AND status='checked_out' AND upper(schedule)<=%s""",
        (workspace, equipment, now),
    )
    return {row["equipment_id"] for row in rows}


def ensure_returned_for_nearby_slot(conn, workspace, equipment, start, now):
    if start <= now + RETURN_WAIT_WINDOW and overdue_equipment_ids(conn, workspace, [equipment], now):
        raise problem(409, "awaiting_return", "이전 이용자의 반납을 기다리는 장비입니다.")


def timetable(conn, workspace, first: date, days=1, equipment=None, *, ignore=None):
    earliest = today()
    latest = earliest + HORIZON
    if not earliest <= first <= latest:
        raise problem(422, "date_out_of_range", "오늘부터 30일 이내의 날짜를 선택하세요.")
    days = min(days, (latest - first).days + 1)
    items = conn.execute(
        "SELECT " + PUBLIC_ITEM + """ FROM equipment WHERE workspace_id=%s
         AND (%s::bigint IS NULL OR id=%s) ORDER BY id""",
        (workspace, equipment, equipment),
    ).fetchall()
    results = {item["id"]: [] for item in items}
    if not items:
        return items, results
    now = schedule.now_kst()
    first_time = opening(first)
    last_time = opening(first + timedelta(days=days - 1)) + 9 * HOUR
    awaiting_return = (overdue_equipment_ids(conn, workspace, list(results), now)
                       if first_time <= now + RETURN_WAIT_WINDOW else set())
    blocking = {item["id"]: {"reserved": [], "maintenance": [], "waitlist_hold": []} for item in items}
    ranges = conn.execute(
        """SELECT equipment_id, lower(schedule) AS start, upper(schedule) AS finish, 'reserved' AS kind
           FROM reservations
           WHERE workspace_id=%s AND equipment_id=ANY(%s) AND schedule && tstzrange(%s,%s,'[)')
             AND (%s::bigint IS NULL OR id<>%s)
             AND (status='checked_out' OR (status='reserved' AND lower(schedule)>%s))
           UNION ALL
           SELECT equipment_id, lower(schedule), upper(schedule), 'maintenance' FROM maintenance_windows
           WHERE workspace_id=%s AND equipment_id=ANY(%s) AND cancelled_at IS NULL
             AND schedule && tstzrange(%s,%s,'[)')
           UNION ALL
           SELECT equipment_id, lower(schedule), upper(schedule), 'waitlist_hold' FROM waitlist_entries
           WHERE workspace_id=%s AND equipment_id=ANY(%s) AND status='offered' AND offer_until>%s
             AND schedule && tstzrange(%s,%s,'[)')""",
        (workspace, list(results), first_time, last_time, ignore, ignore, now - PICKUP_GRACE,
         workspace, list(results), first_time, last_time, workspace, list(results), now, first_time, last_time),
    )
    for block in ranges:
        blocking[block["equipment_id"]][block["kind"]].append((block["start"], block["finish"]))
    for item in items:
        blocks = blocking[item["id"]]
        for offset in range(days):
            day = first + timedelta(days=offset)
            slots = []
            for hour in calendar_starts(day):
                if hour < now:
                    status = "closed"
                elif item["state"] == "maintenance" or any(
                    start < hour + HOUR and hour < finish for start, finish in blocks["maintenance"]
                ):
                    status = "maintenance"
                elif any(start < hour + HOUR and hour < finish for start, finish in blocks["reserved"]):
                    status = "reserved"
                elif item["id"] in awaiting_return and hour <= now + RETURN_WAIT_WINDOW:
                    status = "awaiting_return"
                elif any(start < hour + HOUR and hour < finish for start, finish in blocks["waitlist_hold"]):
                    status = "waitlist_hold"
                else:
                    status = "available"
                slots.append({"starts_at": hour, "status": status})
            results[item["id"]].append({"date": day, "slots": slots})
        first_slots = results[item["id"]][0]["slots"]
        item["available_slots"] = sum(slot["status"] == "available" for slot in first_slots)
        item["total_slots"] = sum(slot["status"] != "closed" for slot in first_slots)
        item["awaiting_return_slots"] = sum(slot["status"] == "awaiting_return" for slot in first_slots)
    return items, results


def bookings(conn, workspace, account=None):
    rows = conn.execute(
        """SELECT r.id, r.equipment_id, e.name AS equipment, e.code, e.image, e.location, e.category,
                  a.display_name AS borrower, r.status, lower(r.schedule) AS starts_at,
                  upper(r.schedule) AS ends_at, r.created_at, e.state AS equipment_state,
                  CURRENT_TIMESTAMP AS viewed_at,
                  EXISTS (SELECT 1 FROM reservations l WHERE l.equipment_id=r.equipment_id
                          AND l.status='checked_out' AND l.id<>r.id) AS another_loan,
                  EXISTS (SELECT 1 FROM maintenance_windows m WHERE m.equipment_id=r.equipment_id
                          AND m.cancelled_at IS NULL AND m.schedule && r.schedule) AS maintenance
           FROM reservations r JOIN equipment e ON e.id=r.equipment_id
           JOIN accounts a ON a.id=r.account_id
           WHERE r.workspace_id=%s AND (%s::bigint IS NULL OR r.account_id=%s)
           ORDER BY lower(r.schedule) DESC, r.id DESC""",
        (workspace, account, account),
    ).fetchall()
    for row in rows:
        now = row.pop("viewed_at")
        gear_state, maintenance, loan = row.pop("equipment_state"), row.pop("maintenance"), row.pop("another_loan")
        booked = row["status"] == "reserved"
        pickup_due_at = row["starts_at"] + PICKUP_GRACE
        expired = booked and now >= pickup_due_at
        reason = None
        if booked and not expired:
            if gear_state == "maintenance" or maintenance:
                reason = "maintenance"
            elif loan and row["starts_at"] <= now + HOUR:
                reason = "previous_loan"
        row.update(overdue=row["status"] == "checked_out" and row["ends_at"] <= now,
                   pickup_due_at=pickup_due_at, expired=expired, blocked_by=reason,
                   can_checkout=booked and row["starts_at"] <= now < pickup_due_at and reason is None)
    return rows


def affected_bookings(conn, workspace, equipment, begin, end):
    return conn.execute(
        """SELECT r.id, a.display_name AS borrower, r.status, lower(r.schedule) AS starts_at,
                  upper(r.schedule) AS ends_at
           FROM reservations r JOIN accounts a ON a.id=r.account_id
           WHERE r.workspace_id=%s AND r.equipment_id=%s AND r.schedule && tstzrange(%s,%s,'[)')
             AND (r.status='checked_out' OR
                  (r.status='reserved' AND lower(r.schedule)>clock_timestamp() - %s))
           ORDER BY lower(r.schedule)""",
        (workspace, equipment, begin, end, PICKUP_GRACE),
    ).fetchall()


def replacement_options(conn, workspace, equipment, category, begin, end):
    return conn.execute(
        "SELECT " + PUBLIC_ITEM + """ FROM equipment e
           WHERE e.workspace_id=%s AND e.id<>%s AND e.category=%s AND e.state='ready'
             AND NOT EXISTS (
               SELECT 1 FROM reservations r WHERE r.equipment_id=e.id AND
                 ((r.schedule && tstzrange(%s,%s,'[)') AND
                    (r.status='checked_out' OR (r.status='reserved' AND lower(r.schedule)>clock_timestamp() - %s)))
                  OR (r.status='checked_out' AND %s <= clock_timestamp() + %s))
             )
             AND NOT EXISTS (
               SELECT 1 FROM maintenance_windows m WHERE m.equipment_id=e.id AND m.cancelled_at IS NULL
                 AND m.schedule && tstzrange(%s,%s,'[)')
             )
             AND NOT EXISTS (
               SELECT 1 FROM waitlist_entries w WHERE w.equipment_id=e.id AND w.status='offered'
                 AND w.offer_until>clock_timestamp() AND w.schedule && tstzrange(%s,%s,'[)')
             ) ORDER BY id""",
        (workspace, equipment, category, begin, end, PICKUP_GRACE, begin, HOUR, begin, end, begin, end),
    ).fetchall()


def inspectable_accessories(conn, reservation, defaults):
    if reservation["status"] == "checked_out":
        row = conn.execute(
            """SELECT i.expected_accessories FROM loan_inspections i
               JOIN reservation_events e ON e.id=i.event_id
               WHERE e.reservation_id=%s AND e.action='checked_out' ORDER BY e.id DESC LIMIT 1""",
            (reservation["id"],),
        ).fetchone()
        if row:
            return row["expected_accessories"]
    return defaults


def reservation_receipt(conn, workspace, account, key):
    # Identical request keys share a transaction lock even when sent for different equipment.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                 (f"labshelf-booking:{workspace}:{account}:{key}",))
    return conn.execute(
        """SELECT reservation_id, equipment_id, starts_at, ends_at FROM reservation_requests
           WHERE workspace_id=%s AND account_id=%s AND request_key=%s""",
        (workspace, account, key),
    ).fetchone()
