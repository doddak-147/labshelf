from datetime import datetime, time, timedelta
import os
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .schedule import HOUR, KST, today

DEMO_ACCOUNTS = (
    ("student@labshelf.example", "실습실 학생", "student"),
    ("manager@labshelf.example", "장비실 관리자", "manager"),
)
DEMO_PEER = ("student-peer@labshelf.example", "다른 실습실 학생", "student")
DEMO_EQUIPMENT = (
    ("NB-001", "경량 노트북 16″", "laptop", "16형 · 16GB RAM · USB-C 충전기", "공학관 2층 장비실", "laptop", "ready"),
    ("TB-001", "펜 태블릿 11″", "tablet", "11형 · 펜슬 및 충전기 포함", "공학관 2층 장비실", "tablet", "ready"),
    ("CM-001", "미러리스 카메라", "camera", "표준 줌렌즈 · 배터리 · SD 카드", "공학관 2층 장비실", "camera", "ready"),
    ("TR-001", "카메라 삼각대", "accessory", "최대 160cm · 퀵 릴리즈 플레이트", "공학관 2층 장비실", "tripod", "ready"),
    ("MC-001", "무선 마이크 세트", "accessory", "송신기 2개 · 수신기 · 보관 케이스", "공학관 2층 장비실", "microphone", "ready"),
    ("PJ-001", "휴대용 빔프로젝터", "accessory", "HDMI 연결 · 전원 어댑터 포함", "공학관 2층 장비실", "projector", "maintenance"),
)
DEMO_ACCESSORIES = {
    "NB-001": ["USB-C 충전기"],
    "TB-001": ["펜슬", "충전기"],
    "CM-001": ["표준 줌렌즈", "배터리", "SD 카드"],
    "TR-001": ["퀵 릴리즈 플레이트"],
    "MC-001": ["송신기 2개", "수신기", "보관 케이스"],
    "PJ-001": ["전원 어댑터", "HDMI 케이블"],
}


def new_pool(dsn: str, **kwargs):
    limit = int(os.getenv("DB_POOL_MAX_SIZE", "24"))
    return ConnectionPool(dsn, kwargs={"row_factory": dict_row, **kwargs}, min_size=1, max_size=limit, open=False)


def initialize(conn):
    # Serialize migrations and seeding if several API instances start together.
    conn.execute("SELECT pg_advisory_xact_lock(3478194061503)")
    conn.execute("CREATE TABLE IF NOT EXISTS applied_changes (name text PRIMARY KEY)")
    migrations = (("schema-1", "schema.sql"), ("schema-2", "operations.sql"),
                  ("schema-3", "lending_controls.sql"), ("schema-4", "waitlist.sql"))
    for key, filename in migrations:
        if conn.execute("SELECT 1 FROM applied_changes WHERE name=%s", (key,)).fetchone() is None:
            conn.execute(Path(__file__).with_name(filename).read_text(encoding="utf-8"), prepare=False)
            conn.execute("INSERT INTO applied_changes VALUES (%s)", (key,))


def seed_demo(conn, workspace):
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO accounts (workspace_id, email, display_name, role) VALUES (%s,%s,%s,%s)",
            [(workspace, *account) for account in (*DEMO_ACCOUNTS, DEMO_PEER)],
        )
        cur.executemany(
            """INSERT INTO equipment (workspace_id, code, name, category, detail, location, image, state, accessories)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [(workspace, *item, DEMO_ACCESSORIES[item[0]]) for item in DEMO_EQUIPMENT],
        )
    users = {
        row["email"]: row["id"]
        for row in conn.execute("SELECT id, email FROM accounts WHERE workspace_id=%s", (workspace,))
    }
    day = today()
    now = datetime.now(KST).replace(second=0, microsecond=0)
    samples = (
        ("CM-001", datetime.combine(day + timedelta(days=1), time(14), KST), "reserved"),
        ("MC-001", datetime.combine(day - timedelta(days=1), time(14), KST), "checked_out"),
        ("MC-001", now, "reserved"),
        ("TB-001", now, "reserved"),
    )
    for code, start, status in samples:
        booking = conn.execute(
            """INSERT INTO reservations (workspace_id, equipment_id, account_id, schedule, status)
               SELECT workspace_id, id, %s, tstzrange(%s, %s, '[)'), %s
               FROM equipment WHERE workspace_id=%s AND code=%s RETURNING id""",
            (users[DEMO_ACCOUNTS[0][0]], start, start + 2 * HOUR, status, workspace, code),
        ).fetchone()
        add_event(conn, booking["id"], users[DEMO_ACCOUNTS[0][0]], "reserved")
        if status == "checked_out":
            add_event(conn, booking["id"], users[DEMO_ACCOUNTS[1][0]], status)


def add_event(conn, reservation_id: int, actor_id: int | None, action: str, note=None):
    return conn.execute(
        """INSERT INTO reservation_events (reservation_id, actor_id, action, note) VALUES (%s,%s,%s,%s)
           RETURNING id""",
        (reservation_id, actor_id, action, note),
    ).fetchone()["id"]
