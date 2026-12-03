-- Việc 8: hàng đợi human review (spec mục 6, ReviewTask). Việc 11b: bộ phát hiện ghi audit op=detect.
-- created_at, payload, seq là cột phụ ngoài trường chính của đặc tả (thứ tự hàng đợi, chi tiết hành động).
CREATE TABLE review_tasks (
    task_id     TEXT PRIMARY KEY,
    target_kind TEXT NOT NULL CHECK (target_kind IN ('version','action')),
    target_id   TEXT NOT NULL,
    reason      TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('open','approved','rejected')),
    reviewer    TEXT,
    decided_at  TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL,
    payload     TEXT NOT NULL,
    seq         BIGSERIAL UNIQUE
);
CREATE INDEX idx_review_status ON review_tasks(status, created_at);
CREATE INDEX idx_review_target ON review_tasks(target_kind, target_id);
-- Bộ phát hiện memory cũ: tìm các lần observe cùng locator với content_hash khác.
CREATE INDEX idx_sources_locator ON sources(locator);
-- Quyết định của bộ phát hiện (quarantine, review, expire, supersede, flag, none).
ALTER TABLE audit_events DROP CONSTRAINT IF EXISTS audit_events_decision_check;
ALTER TABLE audit_events ADD CONSTRAINT audit_events_decision_check
    CHECK (decision IN ('allow','deny','review','quarantine','expire','supersede','flag','none'));
