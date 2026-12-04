ALTER TABLE equipment
    ADD COLUMN accessories text[] NOT NULL DEFAULT '{}',
    ADD CHECK (cardinality(accessories) <= 12);

UPDATE equipment e
SET accessories = sample.parts
FROM workspaces w, (VALUES
    ('NB-001', ARRAY['USB-C 충전기']),
    ('TB-001', ARRAY['펜슬','충전기']),
    ('CM-001', ARRAY['표준 줌렌즈','배터리','SD 카드']),
    ('TR-001', ARRAY['퀵 릴리즈 플레이트']),
    ('MC-001', ARRAY['송신기 2개','수신기','보관 케이스']),
    ('PJ-001', ARRAY['전원 어댑터','HDMI 케이블'])
) AS sample(code, parts)
WHERE w.id=e.workspace_id AND w.browser_hash IS NOT NULL AND e.code=sample.code;

ALTER TABLE reservation_events DROP CONSTRAINT reservation_events_action_check,
    ADD CHECK (action IN ('reserved', 'checked_out', 'returned', 'cancelled', 'no_show', 'unfulfilled', 'reassigned', 'rescheduled'));

CREATE TABLE reservation_requests (
    workspace_id bigint NOT NULL,
    account_id bigint NOT NULL,
    request_key uuid NOT NULL,
    equipment_id bigint NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (starts_at < ends_at),
    reservation_id bigint NOT NULL REFERENCES reservations(id) ON DELETE CASCADE,
    PRIMARY KEY (workspace_id, account_id, request_key),
    FOREIGN KEY (workspace_id, account_id) REFERENCES accounts(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX reservation_requests_reservation ON reservation_requests (reservation_id);

CREATE TABLE loan_inspections (
    event_id bigint PRIMARY KEY REFERENCES reservation_events(id) ON DELETE CASCADE,
    condition text NOT NULL CHECK (condition IN ('normal','damaged')),
    expected_accessories text[] NOT NULL CHECK (cardinality(expected_accessories) <= 12),
    missing_accessories text[] NOT NULL CHECK (missing_accessories <@ expected_accessories),
    note text CHECK (length(note) <= 300)
);
