CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;

CREATE TABLE accounts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email text NOT NULL UNIQUE,
    display_name text NOT NULL,
    role text NOT NULL CHECK (role IN ('student', 'manager')),
    password_hash text
);

CREATE TABLE sessions (
    token_hash bytea PRIMARY KEY,
    account_id bigint NOT NULL REFERENCES accounts(id),
    expires_at timestamptz NOT NULL
);
CREATE INDEX sessions_expiry ON sessions (expires_at);

CREATE TABLE equipment (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE,
    name text NOT NULL,
    category text NOT NULL CHECK (category IN ('laptop', 'tablet', 'camera', 'accessory')),
    detail text NOT NULL,
    location text NOT NULL,
    image text NOT NULL CHECK (image IN ('laptop', 'tablet', 'camera', 'tripod', 'microphone', 'projector')),
    state text NOT NULL DEFAULT 'ready' CHECK (state IN ('ready', 'maintenance'))
);

CREATE TABLE reservations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    equipment_id bigint NOT NULL REFERENCES equipment(id),
    account_id bigint NOT NULL REFERENCES accounts(id),
    schedule tstzrange NOT NULL CHECK (
        NOT isempty(schedule) AND NOT lower_inf(schedule) AND NOT upper_inf(schedule)
        AND lower_inc(schedule) AND NOT upper_inc(schedule)
    ),
    status text NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved', 'checked_out', 'returned', 'cancelled')),
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT no_equipment_overlap EXCLUDE USING gist (
        equipment_id WITH =, schedule WITH &&
    ) WHERE (status IN ('reserved', 'checked_out'))
);
CREATE INDEX reservations_account ON reservations (account_id, created_at DESC);
CREATE UNIQUE INDEX one_active_loan_per_equipment ON reservations (equipment_id)
    WHERE status = 'checked_out';

CREATE TABLE reservation_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reservation_id bigint NOT NULL REFERENCES reservations(id),
    actor_id bigint NOT NULL REFERENCES accounts(id),
    action text NOT NULL CHECK (action IN ('reserved', 'checked_out', 'returned', 'cancelled')),
    occurred_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX reservation_events_lookup ON reservation_events (reservation_id, id);
