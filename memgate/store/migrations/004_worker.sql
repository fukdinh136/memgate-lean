-- Việc 9: worker nền nhận việc theo lease. claim_jobs() chọn job queued chưa ai nhận (hoặc lease đã quá hạn) bằng
-- FOR UPDATE SKIP LOCKED rồi ghi claimed_by/claimed_at trong một transaction ngắn; xử lý xong thì status
-- chuyển done/failed như worker inline. Worker chết giữa chừng: job được nhận lại khi lease quá hạn.
ALTER TABLE jobs ADD COLUMN claimed_by TEXT;
ALTER TABLE jobs ADD COLUMN claimed_at TIMESTAMPTZ;
-- context_reads.seq từ một sequence chung thay cho MAX(seq)+1 dưới khoá advisory (bớt hai lượt khứ hồi mỗi lần
-- agent đọc). Bắt đầu sau seq lớn nhất đang có nên thứ tự trong mỗi (agent, session) cũ vẫn giữ.
CREATE SEQUENCE context_reads_seq;
SELECT setval('context_reads_seq', COALESCE((SELECT MAX(seq) FROM context_reads), 0) + 1, false);
