INSERT INTO accounts (workspace_id, email, display_name, role)
SELECT id, 'student-peer@labshelf.example', '다른 실습실 학생', 'student'
FROM workspaces WHERE browser_hash IS NOT NULL
ON CONFLICT (workspace_id, email) DO NOTHING;

CREATE TABLE waitlist_entries (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL,
    account_id bigint NOT NULL,
    equipment_id bigint NOT NULL,
    schedule tstzrange NOT NULL CHECK (
        NOT isempty(schedule) AND NOT lower_inf(schedule) AND NOT upper_inf(schedule)
        AND lower_inc(schedule) AND NOT upper_inc(schedule)
    ),
    status text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting','offered','claimed','cancelled','expired')),
    offer_until timestamptz,
    reservation_id bigint REFERENCES reservations(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((status='offered') = (offer_until IS NOT NULL)),
    CHECK ((status='claimed') = (reservation_id IS NOT NULL)),
    FOREIGN KEY (workspace_id, account_id) REFERENCES accounts(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, equipment_id) REFERENCES equipment(workspace_id, id) ON DELETE CASCADE,
    EXCLUDE USING gist (equipment_id WITH =, schedule WITH &&) WHERE (status='offered')
);
CREATE UNIQUE INDEX waitlist_active_request ON waitlist_entries (account_id, equipment_id, schedule)
    WHERE status IN ('waiting','offered');
CREATE INDEX waitlist_active_equipment ON waitlist_entries (equipment_id, id)
    WHERE status IN ('waiting','offered');
CREATE INDEX waitlist_account_entries ON waitlist_entries (account_id, id DESC);

CREATE TABLE notifications (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL,
    account_id bigint NOT NULL,
    kind text NOT NULL CHECK (kind IN ('waitlist_offer','pickup_reminder','maintenance_hold')),
    source text NOT NULL,
    waitlist_id bigint REFERENCES waitlist_entries(id) ON DELETE CASCADE,
    reservation_id bigint REFERENCES reservations(id) ON DELETE CASCADE,
    equipment_name text NOT NULL,
    starts_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    read_at timestamptz,
    CHECK (
        (kind='waitlist_offer' AND waitlist_id IS NOT NULL AND reservation_id IS NULL)
        OR (kind<>'waitlist_offer' AND waitlist_id IS NULL AND reservation_id IS NOT NULL)
    ),
    FOREIGN KEY (workspace_id, account_id) REFERENCES accounts(workspace_id, id) ON DELETE CASCADE,
    UNIQUE (account_id, kind, source)
);
CREATE INDEX notifications_account ON notifications (account_id, id DESC);
