from asyncio import to_thread
from contextlib import asynccontextmanager
from datetime import date, timedelta
import os
from threading import Event, Thread
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse
from psycopg import errors
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from . import schedule
from .auth import COOKIE, account_for, create_session, discard_session, dummy_hash, password_hash, problem, require_account, workspace_for
from .automation import AutomationHealth
from .db import DEMO_ACCOUNTS, DEMO_PEER, add_event, initialize, new_pool
from .notifications import notify_maintenance
from .operations import (
    active_loan, affected_bookings, bookings, ensure_returned_for_nearby_slot, housekeeping,
    inspectable_accessories, lock_equipment, maintenance_conflict, release_no_shows,
    replacement_options, reservation_receipt, timetable,
)
from .schedule import HOUR, HORIZON, KST, PICKUP_GRACE, booking_window, valid_window
from .waitlist import advance_waitlist, ensure_no_hold, entries_for, entry_for, join_waitlist

Category = Literal["laptop", "tablet", "camera", "accessory"]
Role = Literal["student", "manager"]
BookingAction = Literal["cancel", "checkout", "return"]
EquipmentID = Annotated[int, Field(strict=True, gt=0)]
Accessory = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)]
AccessoryList = Annotated[list[Accessory], Field(max_length=12)]
MAINTENANCE_ROWS = """
    SELECT id, lower(schedule) AS starts_at, upper(schedule) AS ends_at, reason,
           cancelled_at, upper(schedule)<=clock_timestamp() AS finished
    FROM maintenance_windows
"""


class Login(BaseModel):
    email: Annotated[str, Field(min_length=3, max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class SampleLogin(BaseModel):
    role: Literal["student", "student_peer", "manager"]


class ScheduledTimes(BaseModel):
    starts_at: AwareDatetime
    ends_at: AwareDatetime


class Booking(ScheduledTimes):
    equipment_id: EquipmentID


class Replacement(BaseModel):
    equipment_id: EquipmentID


class Maintenance(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    reason: Annotated[str, Field(min_length=2, max_length=120)]

    @model_validator(mode="after")
    def check_period(self) -> Self:
        now = schedule.now_kst()
        if not now - timedelta(minutes=5) <= self.starts_at < self.ends_at <= now + HORIZON:
            raise ValueError("현재부터 30일 이내에서 점검 시작과 종료 시각을 확인하세요.")
        if self.ends_at <= now:
            raise ValueError("점검 종료 시각은 현재보다 늦어야 합니다.")
        return self


class Accessories(BaseModel):
    accessories: AccessoryList

    @field_validator("accessories")
    @classmethod
    def distinct_accessories(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("구성품은 중복해서 등록할 수 없습니다.")
        return values


class Inspection(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    expected_accessories: list[Accessory] = Field(max_length=12)
    missing_accessories: list[Accessory] = Field(default_factory=list, max_length=12)
    condition: Literal["normal", "damaged"]
    note: Annotated[str, Field(max_length=300)] = ""
    maintenance_until: AwareDatetime | None = None


class NewEquipment(Accessories):
    model_config = ConfigDict(str_strip_whitespace=True)

    accessories: AccessoryList = Field(default_factory=list)
    code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9-]{2,19}$")]
    name: Annotated[str, Field(min_length=2, max_length=60)]
    category: Category
    detail: Annotated[str, Field(min_length=2, max_length=150)]
    location: Annotated[str, Field(min_length=2, max_length=80)]
    state: Literal["ready", "maintenance"] = "ready"


def flag(name: str, default: bool = False):
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes"}


def public_account(account):
    return {field: account[field] for field in ("id", "display_name", "role")}


def sample_account(conn, workspace, role):
    email = DEMO_PEER[0] if role == "student_peer" else next(
        email for email, _, account_role in DEMO_ACCOUNTS if account_role == role
    )
    return conn.execute(
        "SELECT id, display_name, role FROM accounts WHERE workspace_id=%s AND email=%s",
        (workspace, email),
    ).fetchone()


def reservation_for(conn, workspace, identifier, lock=False):
    row = conn.execute(
        """SELECT id, account_id, equipment_id, status, lower(schedule) AS starts_at,
                  upper(schedule) AS ends_at
           FROM reservations WHERE workspace_id=%s AND id=%s""" + (" FOR UPDATE" if lock else ""),
        (workspace, identifier),
    ).fetchone()
    if not row:
        raise problem(404, "reservation_missing", "예약을 찾을 수 없습니다.")
    return row


def lock_booking(conn, workspace, identifier, target=None):
    original = reservation_for(conn, workspace, identifier)
    equipment_id = original["equipment_id"]
    items = lock_equipment(conn, workspace, equipment_id, *([] if target is None else [target]))
    item = reservation_for(conn, workspace, identifier, lock=True)
    if item["equipment_id"] != equipment_id:
        raise problem(409, "booking_changed", "예약 장비가 변경되었습니다. 다시 확인하세요.")
    return item, items


def ensure_pickup_period(booking, now):
    if booking["status"] != "reserved" or now >= booking["starts_at"] + PICKUP_GRACE:
        raise problem(409, "pickup_closed", "인수 유예 시간이 끝났거나 이미 처리된 예약입니다.")


def ensure_gear_available(conn, workspace, gear, begin, end):
    if gear["state"] != "ready" or maintenance_conflict(conn, workspace, gear["id"], begin, end):
        raise problem(409, "equipment_unavailable", "선택한 시간에 이 장비의 점검이 예정되어 있습니다.")


def validate_booking_window(body: ScheduledTimes):
    if not valid_window(body.starts_at, body.ends_at):
        raise problem(422, "booking_window", "오전 9시부터 오후 6시 사이에 정시 단위로 1~4시간을 선택하세요.")


def create_maintenance_window(conn, workspace, equipment, begin, end, reason, actor):
    row = conn.execute(
        """INSERT INTO maintenance_windows (workspace_id, equipment_id, schedule, reason, created_by)
           VALUES (%s,%s,tstzrange(%s,%s,'[)'),%s,%s) RETURNING id""",
        (workspace, equipment, begin, end, reason, actor),
    ).fetchone()
    notify_maintenance(conn, workspace, equipment, begin, end, row["id"], schedule.now_kst())
    return {**row, "affected": affected_bookings(conn, workspace, equipment, begin, end)}


def format_period(start, end):
    return (
        start.astimezone(KST).strftime("%Y-%m-%d %H:%M") + "–" +
        end.astimezone(KST).strftime("%H:%M")
    )


def apply_inspection(conn, workspace, before, gear, actor, action, now, body):
    expected = inspectable_accessories(conn, before, gear["accessories"])
    if expected != body.expected_accessories:
        raise problem(409, "inspection_changed", "구성품 목록이 변경되었습니다. 다시 확인하세요.")
    missing = set(body.missing_accessories)
    if not missing.issubset(expected) or len(missing) != len(body.missing_accessories):
        raise problem(422, "invalid_accessories", "확인한 구성품만 선택하세요.")
    maintenance = None
    if body.maintenance_until is not None:
        if action != "return" or (body.condition == "normal" and not missing):
            raise problem(422, "maintenance_not_needed", "반납 시 확인한 파손이나 구성품 누락에 점검을 등록할 수 있습니다.")
        if not now < body.maintenance_until <= now + HORIZON:
            raise problem(422, "maintenance_window", "점검 종료 시각은 현재부터 30일 사이여야 합니다.")
        findings = ["파손"] if body.condition == "damaged" else []
        if missing:
            findings.append("구성품 누락")
        maintenance = create_maintenance_window(
            conn, workspace, gear["id"], now, body.maintenance_until, "반납 점검 · " + " 및 ".join(findings), actor,
        )
    return expected, [part for part in expected if part in missing], maintenance


def create_app(dsn: str | None = None, *, demo: bool | None = None, secure_cookie: bool | None = None,
               pool_options: dict | None = None, maintenance_worker: bool = True):
    demo = flag("DEMO_MODE") if demo is None else demo
    secure_cookie = flag("COOKIE_SECURE", True) if secure_cookie is None else secure_cookie
    public_origin = os.getenv("APP_ORIGIN", "").rstrip("/")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = new_pool(dsn or os.environ["DATABASE_URL"], **(pool_options or {}))
        stop = Event()
        worker = None
        try:
            pool.open(wait=True)
            with pool.connection() as conn:
                initialize(conn)
            app.state.pool = pool
            app.state.automation = AutomationHealth(maintenance_worker)
            if maintenance_worker:
                worker = Thread(target=housekeeping, args=(pool, stop, app.state.automation),
                                name="labshelf-housekeeping", daemon=True)
                worker.start()
            yield
        finally:
            stop.set()
            if worker is not None:
                await to_thread(worker.join, 4)
            pool.close()

    app = FastAPI(title="LabShelf API", version="0.5.0", lifespan=lifespan,
                  telemetry={"tracing": False, "metrics": False, "logs": False})
    app.state.secure_cookie = secure_cookie
    app.state.cookie_path = os.getenv("APP_COOKIE_PATH", "/").rstrip("/") or "/"
    app.state.demo_enabled = demo

    @app.middleware("http")
    async def protect_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if public_origin and origin and request.method not in {"GET", "HEAD", "OPTIONS"} and origin != public_origin:
            return JSONResponse(status_code=403, content={"detail": {
                "code": "invalid_origin", "message": "서비스 화면에서 다시 시도하세요.",
            }})
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health():
        with app.state.pool.connection() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "version": app.version}

    @app.get("/api/health/automation", responses={503: {"description": "Automation unavailable"}})
    def automation_health(response: Response):
        report = app.state.automation.snapshot()
        if report["status"] != "ok":
            response.status_code = 503
        return report

    @app.get("/api/session")
    def account(request: Request, response: Response):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn, response)
            return {"user": account_for(request, conn, workspace), "demo_enabled": demo, "window": booking_window()}

    @app.post("/api/session")
    def login(body: Login, request: Request, response: Response):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn, response)
            row = conn.execute(
                "SELECT id, display_name, role, password_hash FROM accounts WHERE workspace_id=%s AND email=%s",
                (workspace, body.email.strip().casefold()),
            ).fetchone()
            usable_hash = row and row["password_hash"]
            match = password_hash.verify(body.password, usable_hash or dummy_hash)
            if not usable_hash or not match:
                raise problem(401, "invalid_credentials", "이메일 또는 비밀번호를 확인하세요.")
            create_session(request, response, conn, row["id"])
            return {"user": public_account(row)}

    @app.post("/api/session/demo")
    def demo_login(body: SampleLogin, request: Request, response: Response):
        if not demo:
            raise problem(404, "demo_disabled", "데모 계정을 사용할 수 없습니다.")
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn, response)
            user = sample_account(conn, workspace, body.role)
            create_session(request, response, conn, user["id"])
            return {"user": user}

    @app.post("/api/session/demo/reset")
    def demo_reset(body: SampleLogin, request: Request, response: Response):
        if not demo:
            raise problem(404, "demo_disabled", "데모 계정을 사용할 수 없습니다.")
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn, response, renew=True)
            user = sample_account(conn, workspace, body.role)
            create_session(request, response, conn, user["id"])
            return {"user": user, "demo_enabled": True, "window": booking_window()}

    @app.delete("/api/session")
    def sign_out(request: Request, response: Response):
        with app.state.pool.connection() as conn:
            discard_session(request, conn)
        response.delete_cookie(COOKIE, secure=secure_cookie, httponly=True, samesite="strict", path=app.state.cookie_path)
        return {"user": None}

    @app.get("/api/equipment")
    def equipment(day: date, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            items, _ = timetable(conn, workspace, day)
        return {"date": day, "equipment": items}

    @app.get("/api/equipment/{identifier}/availability")
    def equipment_availability(identifier: int, day: date, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            items, calendars = timetable(conn, workspace, day, equipment=identifier)
        if not items:
            raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
        return {"equipment": items[0], "starts": [
            slot["starts_at"] for slot in calendars[identifier][0]["slots"] if slot["status"] == "available"
        ]}

    @app.get("/api/equipment/{identifier}/calendar")
    def calendar(identifier: int, day: date, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            items, calendars = timetable(conn, workspace, day, days=7, equipment=identifier)
        if not items:
            raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
        return {"equipment": items[0], "days": calendars[identifier]}

    @app.post("/api/equipment", status_code=201)
    def register_equipment(body: NewEquipment, request: Request):
        image = "projector" if body.category == "accessory" else body.category
        try:
            with app.state.pool.connection() as conn:
                workspace = workspace_for(request, conn)
                require_account(request, conn, workspace, "manager")
                return conn.execute(
                    """INSERT INTO equipment
                       (workspace_id, code, name, category, detail, location, image, state, accessories)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (workspace, body.code, body.name, body.category, body.detail, body.location,
                     image, body.state, body.accessories),
                ).fetchone()
        except errors.UniqueViolation as exc:
            raise problem(409, "duplicate_code", "이미 사용 중인 장비 코드입니다.") from exc

    @app.patch("/api/equipment/{identifier}/accessories")
    def update_accessories(identifier: int, body: Accessories, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            require_account(request, conn, workspace, "manager")
            item = conn.execute(
                """UPDATE equipment SET accessories=%s WHERE workspace_id=%s AND id=%s
                   RETURNING id, accessories""",
                (body.accessories, workspace, identifier),
            ).fetchone()
            if not item:
                raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
            return item

    @app.get("/api/equipment/{identifier}/maintenance")
    def maintenance_list(identifier: int, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            require_account(request, conn, workspace, "manager")
            if not conn.execute("SELECT 1 FROM equipment WHERE workspace_id=%s AND id=%s", (workspace, identifier)).fetchone():
                raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
            windows = conn.execute(
                MAINTENANCE_ROWS + """ WHERE workspace_id=%s AND equipment_id=%s
                ORDER BY (cancelled_at IS NOT NULL OR upper(schedule)<=clock_timestamp()), lower(schedule) LIMIT 50""",
                (workspace, identifier),
            ).fetchall()
            for window in windows:
                window["affected"] = [] if window["cancelled_at"] or window["finished"] else affected_bookings(
                    conn, workspace, identifier, window["starts_at"], window["ends_at"],
                )
            return {"windows": windows}

    @app.post("/api/equipment/{identifier}/maintenance", status_code=201)
    def create_maintenance(identifier: int, body: Maintenance, request: Request):
        try:
            with app.state.pool.connection() as conn:
                workspace = workspace_for(request, conn)
                user = require_account(request, conn, workspace, "manager")
                gear = lock_equipment(conn, workspace, identifier).get(identifier)
                if not gear:
                    raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
                created = create_maintenance_window(
                    conn, workspace, identifier, body.starts_at, body.ends_at, body.reason, user["id"],
                )
                advance_waitlist(conn, workspace, gear, schedule.now_kst())
                return created
        except errors.ExclusionViolation as exc:
            raise problem(409, "maintenance_overlap", "이미 등록된 점검 일정과 겹칩니다.") from exc

    @app.post("/api/equipment/{identifier}/maintenance/{window_id}/cancel")
    def cancel_maintenance(identifier: int, window_id: int, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace, "manager")
            gear = lock_equipment(conn, workspace, identifier).get(identifier)
            if not gear:
                raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
            row = conn.execute(
                """UPDATE maintenance_windows SET cancelled_at=clock_timestamp(), cancelled_by=%s
                   WHERE id=%s AND workspace_id=%s AND equipment_id=%s
                   AND cancelled_at IS NULL AND upper(schedule)>clock_timestamp() RETURNING id""",
                (user["id"], window_id, workspace, identifier),
            ).fetchone()
            if not row:
                raise problem(409, "maintenance_closed", "이미 종료되었거나 취소된 점검입니다.")
            advance_waitlist(conn, workspace, gear, schedule.now_kst())
            return row

    @app.get("/api/waitlist")
    def waitlist(request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace, "student")
            return {"entries": entries_for(conn, workspace, user["id"])}

    @app.post("/api/waitlist", status_code=201)
    def waitlist_join(body: Booking, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace, "student")
            gear = lock_equipment(conn, workspace, body.equipment_id).get(body.equipment_id)
            if not gear:
                raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
            validate_booking_window(body)
            now = schedule.now_kst()
            if body.starts_at <= now:
                raise problem(409, "waitlist_started", "시작 시각이 지난 시간에는 대기 신청할 수 없습니다.")
            release_no_shows(conn, workspace, gear["id"])
            advance_waitlist(conn, workspace, gear, now)
            return join_waitlist(conn, workspace, user["id"], gear, body.starts_at, body.ends_at, now)

    @app.post("/api/waitlist/{identifier}/cancel")
    def waitlist_cancel(identifier: int, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace, "student")
            entry = entry_for(conn, workspace, user["id"], identifier)
            gear = lock_equipment(conn, workspace, entry["equipment_id"]).get(entry["equipment_id"])
            cancelled = conn.execute(
                """UPDATE waitlist_entries SET status='cancelled', offer_until=NULL
                   WHERE id=%s AND status IN ('waiting','offered') RETURNING id""", (identifier,),
            ).fetchone()
            if cancelled is None:
                raise problem(409, "waitlist_closed", "이미 종료된 대기 신청입니다.")
            advance_waitlist(conn, workspace, gear, schedule.now_kst())
            return entry_for(conn, workspace, user["id"], identifier)

    @app.post("/api/waitlist/{identifier}/claim")
    def waitlist_claim(identifier: int, request: Request):
        try:
            with app.state.pool.connection() as conn:
                workspace = workspace_for(request, conn)
                user = require_account(request, conn, workspace, "student")
                entry = entry_for(conn, workspace, user["id"], identifier)
                gear = lock_equipment(conn, workspace, entry["equipment_id"]).get(entry["equipment_id"])
                now = schedule.now_kst()
                release_no_shows(conn, workspace, gear["id"])
                advance_waitlist(conn, workspace, gear, now)
                entry = entry_for(conn, workspace, user["id"], identifier)
                if entry["status"] == "claimed":
                    return {"id": entry["reservation_id"], "status": "reserved"}
                if entry["status"] == "offered":
                    booking = conn.execute(
                        """INSERT INTO reservations (workspace_id, equipment_id, account_id, schedule)
                           SELECT workspace_id, equipment_id, account_id, schedule FROM waitlist_entries WHERE id=%s
                           RETURNING id,status""", (identifier,),
                    ).fetchone()
                    add_event(conn, booking["id"], user["id"], "reserved", "대기 신청에서 예약을 확정했습니다.")
                    conn.execute(
                        """UPDATE waitlist_entries SET status='claimed', offer_until=NULL, reservation_id=%s
                           WHERE id=%s""", (booking["id"], identifier),
                    )
                    return booking
            raise problem(409, "offer_closed", "지금 확정할 수 있는 제안이 없습니다. 대기 신청을 확인하세요.")
        except errors.ExclusionViolation as exc:
            raise problem(409, "slot_conflict", "이미 예약된 시간입니다. 대기 신청을 다시 확인하세요.") from exc

    @app.get("/api/notifications")
    def notifications(request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace)
            rows = conn.execute(
                """SELECT id, kind, equipment_name, starts_at, created_at, read_at, waitlist_id, reservation_id
                   FROM notifications WHERE workspace_id=%s AND account_id=%s
                   ORDER BY id DESC LIMIT 50""", (workspace, user["id"]),
            ).fetchall()
            return {"notifications": rows}

    @app.post("/api/notifications/{identifier}/read")
    def notification_read(identifier: int, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace)
            row = conn.execute(
                """UPDATE notifications SET read_at=coalesce(read_at, clock_timestamp())
                   WHERE workspace_id=%s AND account_id=%s AND id=%s RETURNING id, read_at""",
                (workspace, user["id"], identifier),
            ).fetchone()
            if row is None:
                raise problem(404, "notification_missing", "알림을 찾을 수 없습니다.")
            return row

    @app.get("/api/reservations")
    def reservations(request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace)
            return {"reservations": bookings(conn, workspace, user["id"] if user["role"] == "student" else None)}

    @app.get("/api/reservations/{identifier}/events")
    def history(identifier: int, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace)
            row = reservation_for(conn, workspace, identifier)
            if user["role"] != "manager" and row["account_id"] != user["id"]:
                raise problem(404, "reservation_missing", "예약을 찾을 수 없습니다.")
            events = conn.execute(
                """SELECT events.action, events.occurred_at, events.note,
                          coalesce(accounts.display_name, '자동 처리') AS actor,
                          CASE WHEN inspection.event_id IS NOT NULL THEN jsonb_build_object(
                              'condition', inspection.condition,
                              'expected_accessories', inspection.expected_accessories,
                              'missing_accessories', inspection.missing_accessories,
                              'note', CASE WHEN %s THEN inspection.note END
                          ) END AS inspection
                   FROM reservation_events events LEFT JOIN accounts ON accounts.id=events.actor_id
                   LEFT JOIN loan_inspections inspection ON inspection.event_id=events.id
                   WHERE events.reservation_id=%s ORDER BY events.id""",
                (user["role"] == "manager", identifier),
            ).fetchall()
            return {"events": events}

    @app.post("/api/reservations", status_code=201)
    def reserve(body: Booking, request: Request, response: Response,
                idempotency_key: Annotated[UUID | None, Header()] = None):
        try:
            with app.state.pool.connection() as conn:
                workspace = workspace_for(request, conn)
                user = require_account(request, conn, workspace, "student")
                if idempotency_key is not None:
                    receipt = reservation_receipt(conn, workspace, user["id"], idempotency_key)
                    if receipt:
                        if (receipt["equipment_id"], receipt["starts_at"], receipt["ends_at"]) != (
                            body.equipment_id, body.starts_at, body.ends_at,
                        ):
                            raise problem(409, "idempotency_mismatch", "이미 다른 예약 요청에 사용된 요청 번호입니다.")
                        response.headers["Idempotency-Replayed"] = "true"
                        return {"id": receipt["reservation_id"], "status": "reserved"}
                validate_booking_window(body)
                gear = lock_equipment(conn, workspace, body.equipment_id).get(body.equipment_id)
                if not gear:
                    raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
                if not valid_window(body.starts_at, body.ends_at):
                    raise problem(409, "booking_window", "예약 시작 시각이 지났습니다. 다른 시간을 골라 주세요.")
                now = schedule.now_kst()
                ensure_gear_available(conn, workspace, gear, body.starts_at, body.ends_at)
                ensure_returned_for_nearby_slot(conn, workspace, gear["id"], body.starts_at, now)
                release_no_shows(conn, workspace, body.equipment_id)
                advance_waitlist(conn, workspace, gear, now)
                ensure_no_hold(conn, gear["id"], body.starts_at, body.ends_at, now)
                booking = conn.execute(
                    """INSERT INTO reservations (workspace_id, equipment_id, account_id, schedule)
                       VALUES (%s,%s,%s,tstzrange(%s,%s,'[)')) RETURNING id,status""",
                    (workspace, body.equipment_id, user["id"], body.starts_at, body.ends_at),
                ).fetchone()
                add_event(conn, booking["id"], user["id"], booking["status"])
                if idempotency_key is not None:
                    conn.execute(
                        """INSERT INTO reservation_requests
                           (workspace_id, account_id, request_key, reservation_id, equipment_id, starts_at, ends_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        (workspace, user["id"], idempotency_key, booking["id"], gear["id"], body.starts_at, body.ends_at),
                    )
                return booking
        except errors.ExclusionViolation as exc:
            raise problem(409, "slot_conflict", "이미 예약된 시간입니다. 다른 시간을 골라 주세요.") from exc

    @app.get("/api/reservations/{identifier}/availability")
    def availability_for_change(identifier: int, day: date, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            user = require_account(request, conn, workspace, "student")
            row = reservation_for(conn, workspace, identifier)
            if row["account_id"] != user["id"]:
                raise problem(404, "reservation_missing", "예약을 찾을 수 없습니다.")
            ensure_pickup_period(row, schedule.now_kst())
            _, calendars = timetable(conn, workspace, day, equipment=row["equipment_id"], ignore=identifier)
            return {"starts": [
                slot["starts_at"] for slot in calendars[row["equipment_id"]][0]["slots"] if slot["status"] == "available"
            ]}

    @app.patch("/api/reservations/{identifier}/schedule")
    def reschedule(identifier: int, body: ScheduledTimes, request: Request):
        try:
            with app.state.pool.connection() as conn:
                workspace = workspace_for(request, conn)
                user = require_account(request, conn, workspace, "student")
                row, items = lock_booking(conn, workspace, identifier)
                if row["account_id"] != user["id"]:
                    raise problem(404, "reservation_missing", "예약을 찾을 수 없습니다.")
                now = schedule.now_kst()
                ensure_pickup_period(row, now)
                result = {"id": identifier, "status": row["status"]}
                if (row["starts_at"], row["ends_at"]) == (body.starts_at, body.ends_at):
                    return result
                validate_booking_window(body)
                gear = items[row["equipment_id"]]
                ensure_gear_available(conn, workspace, gear, body.starts_at, body.ends_at)
                ensure_returned_for_nearby_slot(conn, workspace, gear["id"], body.starts_at, now)
                release_no_shows(conn, workspace, gear["id"], ignore=identifier)
                advance_waitlist(conn, workspace, gear, now)
                ensure_no_hold(conn, gear["id"], body.starts_at, body.ends_at, now)
                conn.execute(
                    "UPDATE reservations SET schedule=tstzrange(%s,%s,'[)') WHERE id=%s",
                    (body.starts_at, body.ends_at, identifier),
                )
                previous = format_period(row["starts_at"], row["ends_at"])
                selected = format_period(body.starts_at, body.ends_at)
                add_event(conn, identifier, user["id"], "rescheduled", previous + " → " + selected)
                advance_waitlist(conn, workspace, gear, now)
                return result
        except errors.ExclusionViolation as exc:
            raise problem(409, "slot_conflict", "이미 예약된 시간입니다. 다른 시간을 골라 주세요.") from exc

    @app.get("/api/reservations/{identifier}/alternatives")
    def alternatives(identifier: int, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            require_account(request, conn, workspace, "manager")
            row = reservation_for(conn, workspace, identifier)
            ensure_pickup_period(row, schedule.now_kst())
            category = conn.execute("SELECT category FROM equipment WHERE id=%s", (row["equipment_id"],)).fetchone()["category"]
            return {"equipment": replacement_options(
                conn, workspace, row["equipment_id"], category, row["starts_at"], row["ends_at"],
            )}

    @app.patch("/api/reservations/{identifier}/equipment")
    def replace_equipment(identifier: int, body: Replacement, request: Request):
        try:
            with app.state.pool.connection() as conn:
                workspace = workspace_for(request, conn)
                user = require_account(request, conn, workspace, "manager")
                row, items = lock_booking(conn, workspace, identifier, body.equipment_id)
                gear = items.get(body.equipment_id)
                existing = items[row["equipment_id"]]
                now = schedule.now_kst()
                ensure_pickup_period(row, now)
                if not gear or gear["id"] == existing["id"] or gear["category"] != existing["category"]:
                    raise problem(422, "invalid_replacement", "같은 분류의 다른 장비를 선택하세요.")
                ensure_gear_available(conn, workspace, gear, row["starts_at"], row["ends_at"])
                if row["starts_at"] <= now + HOUR and active_loan(conn, workspace, gear["id"]):
                    raise problem(409, "equipment_still_on_loan", "선택한 장비의 이전 대여가 반납되지 않았습니다.")
                release_no_shows(conn, workspace, gear["id"])
                advance_waitlist(conn, workspace, gear, now)
                ensure_no_hold(conn, gear["id"], row["starts_at"], row["ends_at"], now)
                conn.execute("UPDATE reservations SET equipment_id=%s WHERE id=%s", (gear["id"], identifier))
                add_event(conn, identifier, user["id"], "reassigned",
                          existing["name"] + " (" + existing["code"] + ") → " + gear["name"] + " (" + gear["code"] + ")")
                advance_waitlist(conn, workspace, existing, now)
                return {"id": identifier, "equipment_id": gear["id"]}
        except errors.ExclusionViolation as exc:
            raise problem(409, "slot_conflict", "선택한 대체 장비가 이미 예약됐습니다.") from exc

    @app.get("/api/reservations/{identifier}/inspection")
    def inspection_for_loan(identifier: int, request: Request):
        with app.state.pool.connection() as conn:
            workspace = workspace_for(request, conn)
            require_account(request, conn, workspace, "manager")
            row = reservation_for(conn, workspace, identifier)
            gear = conn.execute("SELECT accessories FROM equipment WHERE id=%s", (row["equipment_id"],)).fetchone()
            return {"expected_accessories": inspectable_accessories(conn, row, gear["accessories"])}

    @app.post("/api/reservations/{identifier}/{action}")
    def transition(identifier: int, action: BookingAction, request: Request, inspection: Inspection | None = None):
        previous, next_status = {
            "cancel": ("reserved", "cancelled"), "checkout": ("reserved", "checked_out"),
            "return": ("checked_out", "returned"),
        }[action]
        try:
            with app.state.pool.connection() as conn:
                workspace = workspace_for(request, conn)
                user = require_account(request, conn, workspace, "student" if action == "cancel" else "manager")
                before, items = lock_booking(conn, workspace, identifier)
                gear = items[before["equipment_id"]]
                if action == "cancel" and before["account_id"] != user["id"]:
                    raise problem(404, "reservation_missing", "예약을 찾을 수 없습니다.")
                if before["status"] != previous:
                    raise problem(409, "invalid_transition", "이미 처리되었거나 현재 상태에서 처리할 수 없습니다.")
                now = schedule.now_kst()
                if action in {"checkout", "cancel"}:
                    ensure_pickup_period(before, now)
                if action == "checkout":
                    if now < before["starts_at"]:
                        raise problem(409, "checkout_window", "예약 시작 시각부터 20분 이내에 인수할 수 있습니다.")
                    ensure_gear_available(conn, workspace, gear, before["starts_at"], before["ends_at"])
                conn.execute("UPDATE reservations SET status=%s WHERE id=%s", (next_status, identifier))
                event = add_event(conn, identifier, user["id"], next_status)
                result = {"id": identifier, "status": next_status}
                if inspection is not None:
                    if action == "cancel":
                        raise problem(422, "invalid_inspection", "체크리스트는 인수와 반납에만 사용합니다.")
                    expected, missing, maintenance = apply_inspection(
                        conn, workspace, before, gear, user["id"], action, now, inspection,
                    )
                    conn.execute(
                        """INSERT INTO loan_inspections
                           (event_id, condition, expected_accessories, missing_accessories, note)
                           VALUES (%s,%s,%s,%s,%s)""",
                        (event, inspection.condition, expected, missing, inspection.note),
                    )
                    if maintenance:
                        result.update(maintenance_id=maintenance["id"], affected_count=len(maintenance["affected"]))
                if action != "checkout":
                    advance_waitlist(conn, workspace, gear, now)
                return result
        except errors.UniqueViolation as exc:
            raise problem(409, "equipment_still_on_loan", "이전 대여의 반납 처리가 먼저 필요합니다.") from exc
        except errors.ExclusionViolation as exc:
            raise problem(409, "maintenance_overlap", "기존 점검과 겹칩니다. 점검 종료 시각을 조정하거나 점검 선택을 해제한 뒤 다시 시도하세요.") from exc

    return app


app = create_app()
