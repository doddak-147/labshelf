from contextlib import asynccontextmanager
from datetime import date, timedelta
import os
from typing import Annotated, Literal, Self

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from psycopg import errors
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .auth import COOKIE, account_for, create_session, discard_session, dummy_hash, password_hash, problem, require_account
from .db import DEMO_ACCOUNTS, add_event, initialize, new_pool
from .schedule import HOUR, HORIZON, booking_window, opening, starts_for, today, valid_window

Category = Literal["laptop", "tablet", "camera", "accessory"]
Role = Literal["student", "manager"]
BookingAction = Literal["cancel", "checkout", "return"]
PublicItem = "id, code, name, category, detail, location, image, state"
BookingRows = """
    SELECT r.id, r.equipment_id, e.name AS equipment, e.code, e.image, e.location,
           a.display_name AS borrower, r.status, lower(r.schedule) AS starts_at,
           upper(r.schedule) AS ends_at, r.created_at,
           r.status='checked_out' AND upper(r.schedule)<=CURRENT_TIMESTAMP AS overdue,
           r.status='reserved' AND CURRENT_TIMESTAMP <@ r.schedule AS can_checkout,
           r.status='reserved' AND upper(r.schedule)<=CURRENT_TIMESTAMP AS expired
    FROM reservations r JOIN equipment e ON e.id=r.equipment_id
    JOIN accounts a ON a.id=r.account_id
"""


class Login(BaseModel):
    email: Annotated[str, Field(min_length=3, max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class SampleLogin(BaseModel):
    role: Role


class Booking(BaseModel):
    equipment_id: Annotated[int, Field(strict=True, gt=0)]
    starts_at: AwareDatetime
    ends_at: AwareDatetime

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if not valid_window(self.starts_at, self.ends_at):
            raise ValueError("오전 9시부터 오후 6시 사이에 정시 단위로 1~4시간을 선택하세요.")
        return self


class NewEquipment(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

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


def catalog_on(conn, day: date, equipment_id: int | None = None):
    if day < today() or day > today() + HORIZON:
        raise problem(422, "date_out_of_range", "오늘부터 30일 이내의 날짜를 선택하세요.")
    filter_equipment = " WHERE id=%s" if equipment_id is not None else ""
    items = conn.execute(
        "SELECT " + PublicItem + " FROM equipment" + filter_equipment + " ORDER BY id",
        (equipment_id,) if equipment_id is not None else None,
    ).fetchall()
    available = {item["id"]: [] for item in items}
    if not items:
        return items, available
    hours = starts_for(day)
    first = opening(day)
    busy = {item["id"]: [] for item in items}
    if hours:
        ranges = conn.execute(
            """SELECT equipment_id, lower(schedule) AS start, upper(schedule) AS finish FROM reservations
               WHERE status IN ('reserved','checked_out') AND equipment_id=ANY(%s)
                 AND schedule && tstzrange(%s,%s,'[)')""",
            (list(busy), first, first + 9 * HOUR),
        )
        for reservation in ranges:
            busy[reservation["equipment_id"]].append((reservation["start"], reservation["finish"]))
    for item in items:
        free = []
        if item["state"] == "ready":
            free = [hour for hour in hours if not any(
                left < hour + HOUR and hour < right for left, right in busy[item["id"]]
            )]
        available[item["id"]] = free
        item["available_slots"] = len(free)
        item["total_slots"] = len(hours)
    return items, available


def create_app(dsn: str | None = None, *, demo: bool | None = None, secure_cookie: bool | None = None,
               pool_options: dict | None = None):
    demo = flag("DEMO_MODE") if demo is None else demo
    secure_cookie = flag("COOKIE_SECURE", True) if secure_cookie is None else secure_cookie
    public_origin = os.getenv("APP_ORIGIN", "").rstrip("/")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = new_pool(dsn or os.environ["DATABASE_URL"], **(pool_options or {}))
        try:
            pool.open(wait=True)
            with pool.connection() as conn:
                initialize(conn, demo)
            app.state.pool = pool
            yield
        finally:
            pool.close()

    app = FastAPI(title="LabShelf API", version="0.1.0", lifespan=lifespan,
                  telemetry={"tracing": False, "metrics": False, "logs": False})
    app.state.secure_cookie = secure_cookie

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
        return {"status": "ok"}

    @app.get("/api/session")
    def account(request: Request):
        with app.state.pool.connection() as conn:
            return {"user": account_for(request, conn), "demo_enabled": demo, "window": booking_window()}

    @app.post("/api/session")
    def login(body: Login, request: Request, response: Response):
        with app.state.pool.connection() as conn:
            row = conn.execute(
                "SELECT id, display_name, role, password_hash FROM accounts WHERE email=%s",
                (body.email.strip().casefold(),),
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
        email = next(email for email, _, role in DEMO_ACCOUNTS if role == body.role)
        with app.state.pool.connection() as conn:
            user = conn.execute("SELECT id, display_name, role FROM accounts WHERE email=%s", (email,)).fetchone()
            create_session(request, response, conn, user["id"])
            return {"user": user}

    @app.delete("/api/session")
    def sign_out(request: Request, response: Response):
        with app.state.pool.connection() as conn:
            discard_session(request, conn)
        response.delete_cookie(COOKIE, secure=secure_cookie, httponly=True, samesite="strict")
        return {"user": None}

    @app.get("/api/equipment")
    def equipment(day: date):
        with app.state.pool.connection() as conn:
            items, _ = catalog_on(conn, day)
        return {"date": day, "equipment": items}

    @app.get("/api/equipment/{identifier}/availability")
    def equipment_availability(identifier: int, day: date):
        with app.state.pool.connection() as conn:
            items, starts = catalog_on(conn, day, identifier)
        if not items:
            raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
        return {"equipment": items[0], "starts": starts[identifier]}

    @app.post("/api/equipment", status_code=201)
    def register_equipment(body: NewEquipment, request: Request):
        image = "projector" if body.category == "accessory" else body.category
        try:
            with app.state.pool.connection() as conn:
                require_account(request, conn, "manager")
                item = conn.execute(
                    """INSERT INTO equipment (code, name, category, detail, location, image, state)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (body.code, body.name, body.category, body.detail, body.location, image, body.state),
                ).fetchone()
                return item
        except errors.UniqueViolation as exc:
            raise problem(409, "duplicate_code", "이미 사용 중인 장비 코드입니다.") from exc

    @app.get("/api/reservations")
    def reservations(request: Request):
        with app.state.pool.connection() as conn:
            user = require_account(request, conn)
            predicate = "" if user["role"] == "manager" else " WHERE r.account_id=%s"
            parameters = None if not predicate else (user["id"],)
            bookings = conn.execute(BookingRows + predicate + " ORDER BY lower(r.schedule) DESC, r.id DESC",
                                    parameters).fetchall()
        return {"reservations": bookings}

    @app.get("/api/reservations/{identifier}/events")
    def history(identifier: int, request: Request):
        with app.state.pool.connection() as conn:
            user = require_account(request, conn)
            row = conn.execute("SELECT account_id FROM reservations WHERE id=%s", (identifier,)).fetchone()
            if not row or (user["role"] != "manager" and row["account_id"] != user["id"]):
                raise problem(404, "reservation_missing", "예약을 찾을 수 없습니다.")
            events = conn.execute(
                """SELECT events.action, events.occurred_at, accounts.display_name AS actor
                   FROM reservation_events events JOIN accounts ON accounts.id=events.actor_id
                   WHERE events.reservation_id=%s ORDER BY events.id""",
                (identifier,),
            ).fetchall()
        return {"events": events}

    @app.post("/api/reservations", status_code=201)
    def reserve(body: Booking, request: Request):
        try:
            with app.state.pool.connection() as conn:
                user = require_account(request, conn, "student")
                item = conn.execute("SELECT state FROM equipment WHERE id=%s", (body.equipment_id,)).fetchone()
                if not item:
                    raise problem(404, "equipment_missing", "장비를 찾을 수 없습니다.")
                if item["state"] != "ready":
                    raise problem(409, "equipment_unavailable", "점검 중인 장비는 예약할 수 없습니다.")
                booking = conn.execute(
                    """INSERT INTO reservations (equipment_id, account_id, schedule)
                       VALUES (%s,%s,tstzrange(%s,%s,'[)')) RETURNING id,status""",
                    (body.equipment_id, user["id"], body.starts_at, body.ends_at),
                ).fetchone()
                add_event(conn, booking["id"], user["id"], booking["status"])
                return booking
        except errors.ExclusionViolation as exc:
            raise problem(409, "slot_conflict", "이미 예약된 시간입니다. 다른 시간을 골라 주세요.") from exc

    @app.post("/api/reservations/{identifier}/{action}")
    def transition(identifier: int, action: BookingAction, request: Request):
        previous, next_status = {
            "cancel": ("reserved", "cancelled"), "checkout": ("reserved", "checked_out"),
            "return": ("checked_out", "returned"),
        }[action]
        try:
            with app.state.pool.connection() as conn:
                user = require_account(request, conn, "student" if action == "cancel" else "manager")
                before = conn.execute(
                    """SELECT account_id, status, CURRENT_TIMESTAMP <@ schedule AS within_window,
                              upper(schedule)>CURRENT_TIMESTAMP AS still_scheduled
                       FROM reservations WHERE id=%s FOR UPDATE""",
                    (identifier,),
                ).fetchone()
                if not before or (action == "cancel" and before["account_id"] != user["id"]):
                    raise problem(404, "reservation_missing", "예약을 찾을 수 없습니다.")
                if before["status"] != previous:
                    raise problem(409, "invalid_transition", "이미 처리되었거나 현재 상태에서 처리할 수 없습니다.")
                if action == "checkout" and not before["within_window"]:
                    raise problem(409, "checkout_window", "예약 시간 안에만 인수 처리할 수 있습니다.")
                if action == "cancel" and not before["still_scheduled"]:
                    raise problem(409, "cancel_window", "예약 종료 시각이 지났습니다.")
                conn.execute("UPDATE reservations SET status=%s WHERE id=%s", (next_status, identifier,))
                add_event(conn, identifier, user["id"], next_status)
                return {"id": identifier, "status": next_status}
        except errors.UniqueViolation as exc:
            raise problem(409, "equipment_still_on_loan", "이전 대여의 반납 처리가 먼저 필요합니다.") from exc

    return app


app = create_app()
