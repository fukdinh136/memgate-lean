-- Việc 15 (spec 7.7): nhãn file workspace. Mỗi lần ghi một dòng (append-only, như context_reads);
-- nhãn file = MIN(label) trên mọi dòng của file, nên không thao tác nào nâng được nhãn và khởi động lại
-- không bao giờ ra nhãn cao hơn nhãn thật. source_id trỏ tới Source (kind file) chứa nội dung của lần ghi.
CREATE TABLE workspace_writes (
    workspace TEXT NOT NULL,
    path      TEXT NOT NULL,
    seq       INTEGER NOT NULL,
    label     SMALLINT NOT NULL,
    source_id TEXT NOT NULL,
    writer    TEXT NOT NULL,
    ts        TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (workspace, path, seq)
);
