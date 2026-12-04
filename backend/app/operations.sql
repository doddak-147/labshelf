CREATE TABLE workspaces (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    browser_hash bytea UNIQUE,
    expires_at timestamptz,
    CHECK ((browser_hash IS NULL) = (expires_at IS NULL))
);
INSERT INTO workspaces DEFAULT VALUES;
CREATE INDEX workspaces_expiry ON workspaces (expires_at) WHERE expires_at IS NOT NULL;

ALTER TABLE accounts
    ADD COLUMN workspace_id bigint NOT NULL DEFAULT 1 REFERENCES workspaces(id) ON DELETE CASCADE,
    DROP CONSTRAINT accounts_email_key,
    ADD UNIQUE (workspace_id, email),
    ADD UNIQUE (workspace_id, id);

ALTER TABLE sessions DROP CONSTRAINT sessions_account_id_fkey,
    ADD FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE;

ALTER TABLE equipment
    ADD COLUMN workspace_id bigint NOT NULL DEFAULT 1 REFERENCES workspaces(id) ON DELETE CASCADE,
    DROP CONSTRAINT equipment_code_key,
    ADD UNIQUE (workspace_id, code),
    ADD UNIQUE (workspace_id, id);

ALTER TABLE reservations
    ADD COLUMN workspace_id bigint NOT NULL DEFAULT 1,
    DROP CONSTRAINT reservations_account_id_fkey,
    DROP CONSTRAINT reservations_equipment_id_fkey,
    DROP CONSTRAINT reservations_status_check,
    ADD CHECK (status IN ('reserved', 'checked_out', 'returned', 'cancelled', 'no_show', 'unfulfilled')),
    ADD FOREIGN KEY (workspace_id, account_id) REFERENCES accounts(workspace_id, id) ON DELETE CASCADE,
    ADD FOREIGN KEY (workspace_id, equipment_id) REFERENCES equipment(workspace_id, id) ON DELETE CASCADE;
CREATE INDEX reservations_workspace_schedule ON reservations (workspace_id, lower(schedule));
CREATE INDEX reservations_pickup_queue ON reservations (lower(schedule)) WHERE status = 'reserved';

ALTER TABLE reservation_events
    DROP CONSTRAINT reservation_events_actor_id_fkey,
    DROP CONSTRAINT reservation_events_reservation_id_fkey,
    DROP CONSTRAINT reservation_events_action_check,
    ALTER COLUMN actor_id DROP NOT NULL,
    ALTER COLUMN occurred_at SET DEFAULT clock_timestamp(),
    ADD FOREIGN KEY (actor_id) REFERENCES accounts(id) ON DELETE SET NULL,
    ADD FOREIGN KEY (reservation_id) REFERENCES reservations(id) ON DELETE CASCADE,
    ADD CHECK (action IN ('reserved', 'checked_out', 'returned', 'cancelled', 'no_show', 'unfulfilled', 'reassigned')),
    ADD COLUMN note text;

CREATE TABLE maintenance_windows (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL,
    equipment_id bigint NOT NULL,
    schedule tstzrange NOT NULL CHECK (
        NOT isempty(schedule) AND NOT lower_inf(schedule) AND NOT upper_inf(schedule)
        AND lower_inc(schedule) AND NOT upper_inc(schedule)
    ),
    reason text NOT NULL CHECK (length(reason) BETWEEN 2 AND 120),
    created_by bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cancelled_at timestamptz,
    cancelled_by bigint,
    FOREIGN KEY (workspace_id, equipment_id) REFERENCES equipment(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, created_by) REFERENCES accounts(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, cancelled_by) REFERENCES accounts(workspace_id, id),
    CONSTRAINT no_maintenance_overlap EXCLUDE USING gist (
        equipment_id WITH =, schedule WITH &&
    ) WHERE (cancelled_at IS NULL)
);
CREATE INDEX maintenance_workspace_schedule ON maintenance_windows (workspace_id, lower(schedule));
