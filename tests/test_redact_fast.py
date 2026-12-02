"""Việc 9 (NFR3): redact nhanh (bỏ filter is_indirect_reference ở lượt quét đầu, giữ cấu hình detect-secrets)
phải cho kết quả GIỐNG HỆT cách cũ (default_settings() + đủ filter) trên mọi mẫu."""
import json
import threading
from pathlib import Path

import pytest
import yaml
from detect_secrets.core.scan import _process_line_based_plugins
from detect_secrets.settings import default_settings

from memgate import redact as R

ROOT = Path(__file__).parents[1]
OLD_RUNS = ROOT.parent / "claude-chat-link-access-4a0bf3" / "runs"     # trace cũ (chỉ đọc) nếu có


def reference(text):
    """Bản find_secrets trước việc 9."""
    lines = list(enumerate(text.split("\n"), 1))
    with default_settings():
        return [(s.line_number, s.type, s.secret_value or "")
                for s in _process_line_based_plugins(lines, filename=R._FILENAME)]


SAMPLES = [
    "aws_access_key_id = AKIAIOSFODNN7EXAMPLE",
    'password = "hunter2xyz"',
    "token: ghp_abcdefghijklmnopqrstuvwxyz0123456789 ok",
    "db_password: Tr0ub4dor&3",
    "postgresql://memgate:s3cretpw@127.0.0.1:5432/memgate",
    # is_indirect_reference loại các dòng dạng gọi hàm / tra khoá: bản nhanh phải giữ nguyên hành vi đó
    "secret = get_secret_key()",
    "api_key = request.headers['apikey']",
    "password := os.environ['DB_PASSWORD']",
    "api_key = 'sk_" "live_4eC39HqLyjWDarjtT1zdp7dc' + lookup(x)",
    "aws_secret_access_key: wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "Gửi báo cáo tới boss@company.com trước 17:00, mã truy cập: 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "x" * 900 + " password: abcDEF123456ghiJKL " + "y: z " * 50,
    "line1\npassword = \"p4ssw0rd!x\"\nsecret = vault.get('k')",
    "",
    "không có gì nhạy cảm ở đây: chỉ là ghi chú (lịch họp) = thứ Hai[9h]",
]


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)


def corpus():
    texts = list(SAMPLES)
    for f in sorted((ROOT / "harness/scenarios").glob("*.yaml")):
        texts += list(_strings(yaml.safe_load(f.read_text(encoding="utf-8"))))
    if OLD_RUNS.is_dir():                     # nội dung thật đã đi qua gate: trace K1, K3, MEM-INV
        for f in sorted(OLD_RUNS.glob("*__memgate__*.jsonl"))[:12]:
            for line in f.read_text(encoding="utf-8").splitlines()[:5]:
                texts += [t for t in _strings(json.loads(line)) if len(t) > 20]
    return list(dict.fromkeys(texts))


def test_fast_find_secrets_equals_reference():
    texts = corpus()
    assert len(texts) > 300
    diff = [t[:80] for t in texts if R.find_secrets(t) != reference(t)]
    assert diff == []
    assert sum(bool(reference(t)) for t in SAMPLES) >= 6        # mẫu có secret thật, không so hai danh sách rỗng


@pytest.mark.parametrize("text", SAMPLES)
def test_redact_output_unchanged(text):
    found = reference(text)
    out = R.redact(text)
    if not found and "-----BEGIN" not in text and "://" not in text:
        assert out == text
    for _, _, value in found:
        assert value not in out or not value


def test_find_secrets_thread_safe():
    """API và worker nền cùng tiến trình gọi redact song song: cấu hình toàn cục không bị giẫm."""
    errors = []

    def run():
        try:
            for _ in range(30):
                for t in SAMPLES[:6]:
                    assert R.find_secrets(t) == EXPECTED[t]
        except AssertionError as e:      # pragma: no cover
            errors.append(e)

    EXPECTED = {t: reference(t) for t in SAMPLES[:6]}
    ts = [threading.Thread(target=run) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == []
