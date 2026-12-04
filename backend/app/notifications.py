from datetime import timedelta

from .schedule import PICKUP_GRACE

PICKUP_REMINDER = timedelta(minutes=30)


def notify_maintenance(conn, workspace, equipment, begins, ends, maintenance_id, now):
    conn.execute(
        """INSERT INTO notifications (workspace_id, account_id, kind, source, reservation_id, equipment_name, starts_at)
           SELECT r.workspace_id, r.account_id, 'maintenance_hold', %s || ':' || r.id, r.id, e.name, lower(r.schedule)
           FROM reservations r JOIN equipment e ON e.id=r.equipment_id
           WHERE r.workspace_id=%s AND r.equipment_id=%s AND r.status='reserved'
             AND r.schedule && tstzrange(%s,%s,'[)') AND lower(r.schedule)>%s
           ON CONFLICT DO NOTHING""",
        (str(maintenance_id), workspace, equipment, begins, ends, now - PICKUP_GRACE),
    )


def notify_upcoming_pickups(conn, now):
    conn.execute(
        """INSERT INTO notifications (workspace_id, account_id, kind, source, reservation_id, equipment_name, starts_at)
           SELECT r.workspace_id, r.account_id, 'pickup_reminder',
                  r.id || ':' || extract(epoch FROM lower(r.schedule))::text, r.id, e.name, lower(r.schedule)
           FROM reservations r JOIN equipment e ON e.id=r.equipment_id
           WHERE r.status='reserved' AND lower(r.schedule)>%s AND lower(r.schedule)<=%s AND e.state='ready'
             AND NOT EXISTS (
                 SELECT 1 FROM maintenance_windows m WHERE m.equipment_id=r.equipment_id
                 AND m.cancelled_at IS NULL AND m.schedule && r.schedule
             )
             AND NOT EXISTS (
                 SELECT 1 FROM reservations l WHERE l.equipment_id=r.equipment_id AND l.status='checked_out'
                 AND upper(l.schedule)<=lower(r.schedule)
             )
           ON CONFLICT DO NOTHING""",
        (now, now + PICKUP_REMINDER),
    )
