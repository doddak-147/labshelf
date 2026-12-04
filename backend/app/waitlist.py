from datetime import timedelta

from .auth import problem
from .schedule import PICKUP_GRACE, RETURN_WAIT_WINDOW

OFFER_LENGTH = timedelta(minutes=10)
ENTRY_FIELDS = """
    w.id, w.account_id, w.equipment_id, e.name AS equipment, w.status, w.offer_until,
    w.reservation_id, lower(w.schedule) AS starts_at, upper(w.schedule) AS ends_at
"""


def entry_for(conn, workspace, account, identifier):
    entry = conn.execute(
        "SELECT " + ENTRY_FIELDS + """ FROM waitlist_entries w JOIN equipment e ON e.id=w.equipment_id
           WHERE w.workspace_id=%s AND w.account_id=%s AND w.id=%s""",
        (workspace, account, identifier),
    ).fetchone()
    if entry is None:
        raise problem(404, "waitlist_missing", "대기 신청을 찾을 수 없습니다.")
    return entry


def entries_for(conn, workspace, account):
    return conn.execute(
        "SELECT " + ENTRY_FIELDS + """ FROM waitlist_entries w JOIN equipment e ON e.id=w.equipment_id
           WHERE w.workspace_id=%s AND w.account_id=%s
           ORDER BY (w.status NOT IN ('waiting','offered')), w.id DESC LIMIT 50""",
        (workspace, account),
    ).fetchall()


def overlapping_hold(conn, equipment, begin, end, now):
    return conn.execute(
        """SELECT 1 FROM waitlist_entries WHERE equipment_id=%s AND status='offered' AND offer_until>%s
           AND schedule && tstzrange(%s,%s,'[)') LIMIT 1""",
        (equipment, now, begin, end),
    ).fetchone() is not None


def ensure_no_hold(conn, equipment, begin, end, now):
    if overlapping_hold(conn, equipment, begin, end, now):
        raise problem(409, "waitlist_hold", "대기 신청자에게 예약 기회를 제공 중인 시간입니다.")


def occupied(conn, gear, begin, end, now):
    if gear["state"] != "ready":
        return True
    return conn.execute(
        """SELECT EXISTS (
               SELECT 1 FROM reservations WHERE equipment_id=%s AND (
                   (schedule && tstzrange(%s,%s,'[)') AND
                    (status='checked_out' OR (status='reserved' AND lower(schedule)>%s)))
                   OR (status='checked_out' AND upper(schedule)<=%s AND %s<=%s)
               )
           ) OR EXISTS (
               SELECT 1 FROM maintenance_windows
               WHERE equipment_id=%s AND cancelled_at IS NULL AND schedule && tstzrange(%s,%s,'[)')
           ) AS blocked""",
        (gear["id"], begin, end, now - PICKUP_GRACE, now, begin, now + RETURN_WAIT_WINDOW, gear["id"], begin, end),
    ).fetchone()["blocked"]


def advance_waitlist(conn, workspace, gear, now):
    # Every caller holds this equipment row. Offers and reservations share its lock.
    conn.execute(
        """UPDATE waitlist_entries SET status='expired', offer_until=NULL
           WHERE equipment_id=%s AND ((status='waiting' AND lower(schedule)<=%s)
                                      OR (status='offered' AND offer_until<=%s))""",
        (gear["id"], now, now),
    )
    entries = conn.execute(
        """SELECT id, account_id, status, lower(schedule) AS starts_at, upper(schedule) AS ends_at
           FROM waitlist_entries WHERE equipment_id=%s AND status IN ('waiting','offered') ORDER BY id""",
        (gear["id"],),
    ).fetchall()
    for entry in entries:
        begin, end = entry["starts_at"], entry["ends_at"]
        blocked = occupied(conn, gear, begin, end, now)
        entry["blocked"] = blocked
        if blocked and entry["status"] == "offered":
            conn.execute("UPDATE waitlist_entries SET status='waiting', offer_until=NULL WHERE id=%s", (entry["id"],))
    for entry in entries:
        if entry["blocked"] or entry["status"] != "waiting":
            continue
        begin, end = entry["starts_at"], entry["ends_at"]
        if overlapping_hold(conn, gear["id"], begin, end, now):
            continue
        deadline = min(begin, now + OFFER_LENGTH)
        conn.execute(
            "UPDATE waitlist_entries SET status='offered', offer_until=%s WHERE id=%s", (deadline, entry["id"]),
        )
        conn.execute(
            """INSERT INTO notifications (workspace_id, account_id, kind, source, waitlist_id, equipment_name, starts_at)
               VALUES (%s,%s,'waitlist_offer',%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (workspace, entry["account_id"], f"{entry['id']}:{deadline.isoformat()}", entry["id"], gear["name"], begin),
        )


def join_waitlist(conn, workspace, account, gear, begin, end, now):
    existing = conn.execute(
        """SELECT id FROM waitlist_entries WHERE account_id=%s AND equipment_id=%s AND schedule=tstzrange(%s,%s,'[)')
           AND status IN ('waiting','offered')""",
        (account, gear["id"], begin, end),
    ).fetchone()
    if existing:
        return entry_for(conn, workspace, account, existing["id"])
    own_reservation = conn.execute(
        """SELECT 1 FROM reservations WHERE equipment_id=%s AND account_id=%s
           AND schedule && tstzrange(%s,%s,'[)') AND status IN ('reserved','checked_out') LIMIT 1""",
        (gear["id"], account, begin, end),
    ).fetchone()
    if own_reservation:
        raise problem(409, "own_booking", "본인의 예약과 겹치는 시간에는 대기 신청할 수 없습니다.")
    if not occupied(conn, gear, begin, end, now) and not overlapping_hold(conn, gear["id"], begin, end, now):
        raise problem(409, "slot_open", "지금 예약 가능한 시간입니다. 주간 일정을 다시 열어 예약하세요.")
    row = conn.execute(
        """INSERT INTO waitlist_entries (workspace_id, account_id, equipment_id, schedule)
           VALUES (%s,%s,%s,tstzrange(%s,%s,'[)')) RETURNING id""",
        (workspace, account, gear["id"], begin, end),
    ).fetchone()
    return entry_for(conn, workspace, account, row["id"])
