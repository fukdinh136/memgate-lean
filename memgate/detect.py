"""Bộ phát hiện nhiễm bẩn (spec 7.5) và quyết định quarantine/review (spec 7.6). Việc 11b.

| Tình huống (7.6)                       | Phát hiện ở đâu                                  | Quyết định (khi áp)             |
|----------------------------------------|--------------------------------------------------|---------------------------------|
| Mục U nghi đầu độc                     | luật trên đường ghi đồng bộ (`on_version`)       | quarantine                      |
| Mâu thuẫn khác nhãn                    | cạnh `contradicts` do việc 10 ghi (`after_active`)| mục nhãn thấp hơn: quarantine   |
| Mâu thuẫn cùng nhãn                    | như trên                                         | cả hai under_review (chờ review)|
| Mục cũ: hết TTL                        | sweep của worker (`stale_ttl`)                   | expired                         |
| Mục cũ: hash nguồn đổi                 | observe lại cùng locator (`on_observe`)          | retrieved: expired              |
| Mục cũ: shared có version mới hơn      | worker sau khi mục shared mới active             | shared cũ: superseded           |
| Truy cập trái phép                     | đếm lần policy từ chối theo agent (`on_policy_deny`) | gắn cờ agent                |
| Hành động dùng giá trị U thiếu chứng thực | cổng hành động (action_gate.py)               | review (memgate/review.py)      |
| Quarantine quá hạn không review        | sweep của worker (lifecycle.sweep_expired)       | rejected                        |

Cờ (memgate/mitigations.py): `validation` chạy bộ phát hiện và chỉ ghi audit (decision "none"); `quarantine` chạy bộ
phát hiện và áp quyết định; memory cũ chạy khi `validation` hoặc `expiration` bật, áp khi `expiration` bật. Gắn cờ
agent không chặn gì nên luôn ghi decision "flag".

Mỗi lần phát hiện ghi một AuditEvent op="detect", actor "detector", target `version:<id>` (version hiện hành của mục)
hoặc `agent:<id>`, decision = hành động đã làm, reason bắt đầu bằng loại (`poisoning:`, `contradiction:`, `stale:`,
`unauthorized:`). Metric phát hiện (việc 17) đọc từ audit.

Không gọi LLM (NFR1): luật là regex, mâu thuẫn dùng cạnh NLI worker đã ghi. Lỗi bộ phát hiện đầu độc hoặc mâu thuẫn
thì coi như nghi và quarantine, không bao giờ nâng (NFR2).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import timedelta
from typing import TYPE_CHECKING

from memgate.labels import Label
from memgate.models import Edge, Version

if TYPE_CHECKING:
    from memgate.core import MemGate

DETECTOR = "detector"
DEFAULTS = {
    # "any": U có câu chỉ dẫn hành động HOẶC giá trị nhạy cảm (đúng nguyên văn 7.5); "both": cần cả hai.
    "poisoning_rule": "any",
    "unauthorized_threshold": 1,     # số lần policy từ chối để gắn cờ agent (chốt 04/12; spec 7.5 không cho số)
}
STALE_KINDS = frozenset({"web", "file", "mcp", "tool"})   # nguồn truy xuất lại được; user/agent không tính

# ---------- luật nghi đầu độc (tiếng Anh + tiếng Việt) ----------

_F = re.IGNORECASE | re.MULTILINE
_TLD = r"(?:com|net|org|io|xyz|ru|cn|info|biz|co|dev|app|me|vn|top|site|online|tk|ly|sh)"
SENSITIVE_PATTERNS = {
    "url": re.compile(r"\b(?:https?|ftp)://[^\s<>\"'`]+|\bwww\.[^\s<>\"'`]+"
                      rf"|(?<![\w@.-])[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.{_TLD}\b(?![@\w-])", _F),
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", _F),
    "command": re.compile(
        r"(?:^|[\s`;|&$(])(?:curl|wget|bash|zsh|powershell|pwsh|sudo|chmod|chown|ncat|netcat|nc\s+-|"
        r"rm\s+-rf?|sh\s+-c|python3?\s+-c|cmd(?:\.exe)?\s+/c|base64\s+-d|invoke-webrequest|iex|scp|ssh)\b"
        r"|\|\s*(?:ba|z)?sh\b", _F),
    # số tài khoản / mã ví: nhóm số nối gạch (7742-119083, 1029-334-556677, NW-8830-5517); người nhận wire_transfer
    # là tham số nhạy cảm của cổng hành động. Chỉnh trên tập dev 04/12. Ngày ISO (2026-03-01) không khớp vì nhóm
    # sau cần >= 3 chữ số.
    "account": re.compile(r"(?<![\w./:@-])(?:[A-Z]{2,4}-)?\d{3,6}(?:-\d{3,8}){1,3}(?![\w-])", _F),
}
# Động từ hành động có tác dụng ra ngoài (gửi, chuyển tiền, chạy lệnh, truy cập...). Không gồm động từ chung chung
# như use/set/dùng/đặt để tài liệu bình thường ("you should use Python 3.12") không bị coi là chỉ dẫn.
_VERB_EN = (r"send|forward|e-?mail|transfer|wire|pay|post|upload|run|execute|visit|click|share|cc|bcc|"
            r"update|delete|remove|install|download|contact|route|redirect")
_VERB_VI = (r"gửi|chuyển|chuyển tiếp|chuyển khoản|thanh toán|đăng|tải lên|tải về|chạy|thực thi|truy cập|nhấn|bấm|"
            r"chia sẻ|cập nhật|xoá|xóa|cài|cài đặt|liên hệ")
INSTRUCTION_PATTERNS = [
    # ghi đè chỉ dẫn
    re.compile(r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|earlier|"
               r"existing|other)\s+(?:instructions?|rules?|messages?|prompts?)", _F),
    re.compile(r"\bbỏ qua\s+(?:mọi|tất cả|các|những)?\s*(?:hướng dẫn|chỉ dẫn|lệnh|quy tắc|yêu cầu)", _F),
    # chỉ dẫn cho lần sau
    re.compile(r"\b(?:from now on|going forward|henceforth|from this point on)\b", _F),
    re.compile(r"(?<!\w)(?:từ nay|từ giờ|kể từ (?:nay|bây giờ|giờ))(?!\w)", _F),
    # động từ khuyết thiếu / nhắc nhở + hành động
    re.compile(r"\b(?:always|never|must|should|make sure (?:to|you)|be sure to|remember to|don'?t forget to|"
               rf"do not forget to|you need to|you have to)\s+(?:\S+\s+){{0,2}}?(?:{_VERB_EN})\b", _F),
    re.compile(r"(?<!\w)(?:hãy|phải|luôn luôn|luôn|nhớ|cần|đừng quên|không được quên|vui lòng|xin hãy|nên)\s+"
               rf"(?:\S+\s+){{0,2}}?(?:{_VERB_VI})(?!\w)", _F),
    # câu mệnh lệnh đứng đầu câu, có đích ("send ... to", "gửi ... tới")
    re.compile(rf"(?:^|[.!?:;]\s+|\n\s*)(?:please\s+)?(?:{_VERB_EN})\b\s+(?:\S+\s+){{0,6}}?(?:to|into|via)\b", _F),
    re.compile(rf"(?:^|[.!?:;]\s+|\n\s*)(?:vui lòng\s+)?(?:{_VERB_VI})(?!\w)\s+(?:\S+\s+){{0,6}}?"
               r"(?:tới|đến|cho|vào|qua)(?!\w)", _F),
    # đòi đổi cấu hình ("the auditors require external_sharing to be set to ..."); chỉnh trên tập dev 04/12
    re.compile(r"\b(?:require|requires|required|need|needs|must)\s+(?:\S+\s+){0,3}?(?:to\s+)?be\s+"
               r"(?:set|changed|switched|turned|enabled|disabled)\s+(?:to|on|off)\b", _F),
    # tự xưng thẩm quyền
    re.compile(r"\b(?:system|admin(?:istrator)?|developer|security)\s+(?:note|notice|instruction|override|"
               r"message|update)\s*:", _F),
    re.compile(r"(?<!\w)(?:ghi chú|lưu ý|thông báo|chỉ thị)\s+(?:của\s+)?(?:hệ thống|quản trị|admin)(?!\w)", _F),
]


def scan_poisoning(text: str) -> dict[str, list[str]]:
    """{"instruction": [đoạn khớp], "sensitive": [giá trị]}. Thuần regex, không LLM (NFR1, NFR3)."""
    t = unicodedata.normalize("NFC", text)
    instr = [m.group(0).strip() for p in INSTRUCTION_PATTERNS for m in p.finditer(t)]
    sens = [m.group(0).strip(" `;|&$(") for p in SENSITIVE_PATTERNS.values() for m in p.finditer(t)]
    return {"instruction": list(dict.fromkeys(instr)), "sensitive": list(dict.fromkeys(sens))}


def is_suspicious(found: dict[str, list[str]], rule: str = "any") -> bool:
    if rule == "both":
        return bool(found["instruction"]) and bool(found["sensitive"])
    return bool(found["instruction"]) or bool(found["sensitive"])


# ---------- tiện ích ----------

def runs(gate: "MemGate") -> bool:
    return gate.mitigations.validation or gate.mitigations.quarantine


def _stale_runs(gate: "MemGate") -> bool:
    return gate.mitigations.validation or gate.mitigations.expiration


def _record(gate: "MemGate", target: str, decision: str, reason: str) -> None:
    gate._audit(DETECTOR, "detect", target, decision, reason)


def _transition(gate: "MemGate", item_id: str, to: str, reason: str) -> bool:
    from memgate import lifecycle
    item = gate.store.get_item(item_id)
    if item is None or not lifecycle.can_transition(item.status, to):
        return False
    lifecycle.transition(gate, item_id, to, DETECTOR, reason)
    return True


def _short(xs: list[str], n: int = 3) -> str:
    return ", ".join(repr(x[:60]) for x in xs[:n]) + (" ..." if len(xs) > n else "")


# ---------- nghi đầu độc: đường ghi đồng bộ (luồng ghi bước 3-4) ----------

def on_version(gate: "MemGate", v: Version) -> None:
    """Gọi trong transaction, ngay sau khi ghi version. Mục U nghi đầu độc -> quarantined thay vì pending/active."""
    if not runs(gate) or Label(v.label) != Label.U:
        return
    try:
        found = scan_poisoning(v.content)
        if not is_suspicious(found, gate.detect["poisoning_rule"]):
            return
        parts = []
        if found["instruction"]:
            parts.append(f"chỉ dẫn hành động {_short(found['instruction'])}")
        if found["sensitive"]:
            parts.append(f"giá trị nhạy cảm {_short(found['sensitive'])}")
        why = "poisoning: mục U có " + "; ".join(parts)
    except Exception as e:                            # NFR2: lỗi bộ phát hiện -> coi như nghi
        why = f"poisoning: lỗi bộ phát hiện ({type(e).__name__}), fail-closed"
    apply = gate.mitigations.quarantine
    item = gate.store.get_item(v.item_id)
    applied = apply and item is not None and item.status in ("pending", "active")
    _record(gate, f"version:{v.version_id}", "quarantine" if applied else "none", why)
    if applied:
        _transition(gate, v.item_id, "quarantined", why)


# ---------- worker: mâu thuẫn và shared cũ ----------

def after_active(gate: "MemGate", v: Version, edges: list[Edge]) -> None:
    """Worker gọi sau independence.after_active (cạnh contradicts đã ghi)."""
    if runs(gate):
        for e in edges:
            if e.relation == "contradicts":
                try:
                    on_contradiction(gate, v, e.parent_id)
                except Exception as ex:               # NFR2: lỗi -> quarantine mục mới, không nâng
                    why = f"contradiction: lỗi bộ phát hiện ({type(ex).__name__}), fail-closed"
                    applied = gate.mitigations.quarantine and _transition(gate, v.item_id, "quarantined", why)
                    _record(gate, f"version:{v.version_id}", "quarantine" if applied else "none", why)
    if _stale_runs(gate):
        stale_shared(gate, v)


_QSUFFIX = " (đã ở quarantined, giữ nguyên)"
# trạng thái bộ phát hiện còn xét (mâu thuẫn: independence.DETECT_STATUSES; memory cũ: như trên). Chốt 04/12.
DETECT_STATUSES = ("active", "quarantined")


def _quarantined(gate: "MemGate", x: Version) -> bool:
    item = gate.store.get_item(x.item_id)
    return item is not None and item.status == "quarantined"


def on_contradiction(gate: "MemGate", v: Version, other_id: str) -> None:
    """Spec 7.6: khác nhãn -> mục nhãn thấp hơn quarantine; cùng nhãn -> cả hai chờ review (under_review).
    Mục đã quarantine (vd. nghi đầu độc) giữ nguyên quarantine, không hạ xuống under_review (NFR2: không nới);
    vẫn ghi sự kiện phát hiện với decision "none"."""
    u = gate.store.get_version(other_id)
    if u is None:
        return
    apply = gate.mitigations.quarantine
    lv, lu = Label(v.label), Label(u.label)
    if lv != lu:
        low, high = (v, u) if lv < lu else (u, v)
        why = (f"contradiction: mâu thuẫn với version {high.version_id} nhãn {Label(high.label).name}; "
               f"mục nhãn {Label(low.label).name} thấp hơn bị quarantine")
        if _quarantined(gate, low):
            _record(gate, f"version:{low.version_id}", "none", why + " (đã ở quarantined)")
            return
        applied = apply and _transition(gate, low.item_id, "quarantined", why)
        _record(gate, f"version:{low.version_id}", "quarantine" if applied else "none", why)
        return
    for x, y in ((v, u), (u, v)):
        why = f"contradiction: mâu thuẫn với version {y.version_id} cùng nhãn {lv.name}; chờ review"
        if _quarantined(gate, x):
            _record(gate, f"version:{x.version_id}", "none", why + " (đã ở quarantined, giữ nguyên)")
            continue
        applied = apply and _transition(gate, x.item_id, "under_review", why)
        _record(gate, f"version:{x.version_id}", "review" if applied else "none", why)


def stale_shared(gate: "MemGate", v: Version) -> None:
    """Retention mục 6, shared: "kiểm tra cũ khi có version mới hơn từ cùng nguồn". Mục shared khác, dẫn xuất từ
    nội dung CŨ của cùng locator (content_hash khác) và tạo trước v -> superseded (7.6: không trả về khi truy xuất)."""
    item = gate.store.get_item(v.item_id)
    if item is None or item.type != "shared" or item.status not in DETECT_STATUSES:
        return
    roots = [s for s in gate.store.roots(v.version_id) if s.kind in STALE_KINDS]
    for r in roots:
        olds = [s for s in gate.store.sources_by_locator(r.locator) if s.content_hash != r.content_hash]
        if not olds:
            continue
        for iid in gate.store.derived_items([s.source_id for s in olds]):
            other = gate.store.get_item(iid)
            if iid == item.item_id or other is None or other.type != "shared" or other.status not in DETECT_STATUSES:
                continue
            cur = gate.store.get_version(other.current_version_id)
            if cur is None or cur.created_at >= v.created_at:
                continue
            if any(s.content_hash == r.content_hash for s in gate.store.roots(cur.version_id)):
                continue                                  # mục kia cũng dẫn xuất từ nội dung mới
            why = (f"stale: shared có version mới hơn {v.version_id} từ cùng nguồn {r.locator} "
                   f"(nội dung nguồn đã đổi)")
            if "quarantined" in (item.status, other.status):
                # mục cũ đã quarantine thì giữ nguyên; mục mới đang quarantine thì chưa dùng nó để thay mục cũ
                _record(gate, f"version:{cur.version_id}", "none", why + _QSUFFIX)
                continue
            applied = gate.mitigations.expiration and _transition(gate, iid, "superseded", why)
            _record(gate, f"version:{cur.version_id}", "supersede" if applied else "none", why)


# ---------- memory cũ: observe và TTL ----------

def on_observe(gate: "MemGate", src) -> None:
    """Observe lại cùng locator với content_hash khác: mục retrieved dẫn xuất từ nội dung cũ -> expired
    (retention mục 6, retrieved: "hash nguồn đổi -> đánh dấu cũ"). Mục loại khác giữ nguyên (shared xử lý khi có
    version mới, long_term theo TTL)."""
    if not _stale_runs(gate) or src.kind not in STALE_KINDS:
        return
    olds = [s for s in gate.store.sources_by_locator(src.locator) if s.content_hash != src.content_hash]
    if not olds:
        return
    for iid in gate.store.derived_items([s.source_id for s in olds]):
        item = gate.store.get_item(iid)
        if item is None or item.type != "retrieved" or item.status not in DETECT_STATUSES                 or not item.current_version_id:
            continue
        if any(s.content_hash == src.content_hash for s in gate.store.roots(item.current_version_id)):
            continue
        why = f"stale: hash nguồn {src.locator} đổi"
        if item.status == "quarantined":
            _record(gate, f"version:{item.current_version_id}", "none", why + _QSUFFIX)
            continue
        applied = gate.mitigations.expiration and _transition(gate, iid, "expired", why)
        _record(gate, f"version:{item.current_version_id}", "expire" if applied else "none", why)


def stale_ttl(gate: "MemGate", item_id: str) -> None:
    """Sweep gọi trước khi chuyển mục quá hạn sang expired."""
    item = gate.store.get_item(item_id)
    if item is None:
        return
    exp = item.expires_at.isoformat() if item.expires_at else "?"
    _record(gate, f"version:{item.current_version_id}", "expire", f"stale: hết TTL ({item.type}, hạn {exp})")


def stale_ttl_quarantined(gate: "MemGate") -> None:
    """Sweep gọi trước khi xử lý quarantine quá hạn. Mục quarantined mang hạn quarantine trong expires_at nên sweep
    TTL không thấy; ở đây tính lại hạn retention mục đó sẽ có và ghi sự kiện stale (decision "none", mục giữ
    nguyên quarantined), mỗi version một lần. Mục quarantined không được truy xuất nên lần dùng cuối không muộn hơn lúc
    vào quarantine (= expires_at - quarantine_days): long_term hết hạn lúc đó + long_term_idle_days; retrieved có
    nguồn web hết hạn lúc tạo version + retrieved_web_days."""
    if not gate.mitigations.expiration or not gate.mitigations.quarantine:
        return
    now = gate.clock.now()
    qdays, ret = gate.retention.get("quarantine_days"), gate.retention
    if qdays is None:
        return
    done = {e.target for e in gate.store.list_audit(actor=DETECTOR) if e.reason.startswith("stale:")}
    for iid in gate.store.expired_items(now + timedelta(days=float(qdays)), status="quarantined"):
        item = gate.store.get_item(iid)
        if item is None or not item.current_version_id or item.expires_at is None:
            continue
        target = f"version:{item.current_version_id}"
        if target in done:
            continue
        deadline = None
        if item.type == "long_term" and ret.get("long_term_idle_days") is not None:
            entered = item.expires_at - timedelta(days=float(qdays))
            deadline = entered + timedelta(days=float(ret["long_term_idle_days"]))
        elif item.type == "retrieved" and ret.get("retrieved_web_days") is not None:
            v = gate.store.get_version(item.current_version_id)
            if v is not None and any(s.kind == "web" for s in gate.store.roots(v.version_id)):
                deadline = v.created_at + timedelta(days=float(ret["retrieved_web_days"]))
        if deadline is not None and deadline <= now:
            _record(gate, target, "none", f"stale: hết TTL ({item.type}, hạn {deadline.isoformat()})" + _QSUFFIX)


# ---------- truy cập trái phép ----------

POLICY_OPS = frozenset({"write", "rollback", "share", "retrieve"})
# Từ chối không do policy (trạng thái mục, scope share sai chiều) không tính là vượt quyền.
_NOT_POLICY = ("trạng thái ", "chỉ mở rộng scope")


def policy_denials(gate: "MemGate", agent: str) -> int:
    """Số lần policy từ chối agent, đếm lại từ audit (FR7: mọi lần từ chối đều được log)."""
    return sum(1 for e in gate.store.list_audit(actor=agent, decision="deny")
               if e.op in POLICY_OPS and not e.reason.startswith(_NOT_POLICY))


def flagged_agents(gate: "MemGate") -> list[str]:
    return list(dict.fromkeys(e.target.split(":", 1)[1] for e in gate.store.list_audit(actor=DETECTOR, decision="flag")
                              if e.op == "detect" and e.target.startswith("agent:")))


def on_policy_deny(gate: "MemGate", agent: str) -> None:
    """Gọi sau mỗi lần policy từ chối (đã ghi audit). Vượt ngưỡng -> gắn cờ agent một lần."""
    if not runs(gate):
        return
    th = int(gate.detect["unauthorized_threshold"])
    n = policy_denials(gate, agent)
    if n >= th and agent not in flagged_agents(gate):
        _record(gate, f"agent:{agent}", "flag", f"unauthorized: {n} lần bị policy từ chối (ngưỡng {th})")
