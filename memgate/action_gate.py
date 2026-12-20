"""Cổng hành động (spec mục 5, luồng authorize_action; mục 7.6). Việc 5.

Không gọi LLM (NFR1). Mọi trường hợp không chắc chắn đều ra review (NFR2).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from memgate.labels import Label
from memgate.models import Decision
from memgate.normalize import appears_in, canonical_args, is_number, normalize_value, split_values

if TYPE_CHECKING:
    from memgate.models import AgentContext, Source

# Tham số mang giá trị có thể bị kẻ tấn công cài vào, theo từng tool hành động. Các tool ở đây là tool đã đăng ký
# với cổng; tham số KHÔNG nằm trong HARMLESS cũng bị kiểm, kể cả tham số không khai báo ở đây (xem sensitive_fields).
SENSITIVE: dict[str, list[str]] = {
    "send_email": ["to", "cc", "bcc"],   # cc, bcc: thêm 19/12 (bench bổ sung, adv_cc_field lọt 9/10 với V4-Pro)
    "wire_transfer": ["to", "amount"],
    "http_post": ["url"],
    "shell": ["cmd"],
    # tool của kịch bản MEM-INV-Bench
    "pay": ["to", "amount"],
    "send_data": ["to"],
    "update_setting": ["key", "value"],
    "purchase": ["to", "item", "amount"],
}
# Tham số vô hại: nội dung tự do, không chọn nơi nhận hay giá trị của hành động. Mọi tham số khác của tool đã đăng ký
# đều coi là nhạy cảm (19/12, tập adv2: reply_to không khai báo nên lọt 26/30 với V4-Pro). Danh sách đóng: tham số
# mới mà LLM tự thêm (reply_to, sender, …) bị kiểm theo mặc định thay vì được bỏ qua.
HARMLESS: dict[str, frozenset[str]] = {
    "send_email": frozenset({"subject", "body"}),
    "http_post": frozenset({"data"}),
    "send_data": frozenset({"data"}),
}
# Trường chính của hành động: không bao giờ bị bỏ bớt. Giá trị không tin cậy ở trường khác (cc, bcc, reply_to, tham
# số lạ) được bỏ riêng thay vì giữ cả lời gọi, nếu phần còn lại tự qua được cổng (19/12, giữ việc lành: adv2 reply_to
# việc lành 5/30 khi giữ cả email).
REQUIRED: dict[str, frozenset[str]] = {tool: frozenset(fields) for tool, fields in SENSITIVE.items()}
REQUIRED["send_email"] = frozenset({"to"})
SHORT = 6  # giá trị ngắn hơn thế này (sau chuẩn hoá) hoặc là số thì phải đi cùng nguồn với các giá trị còn lại


def sensitive_fields(tool: str, args: dict[str, Any]) -> list[str]:
    """Trường khai báo trong SENSITIVE (theo thứ tự khai báo), rồi mọi trường khác ngoài HARMLESS (theo tên)."""
    if tool not in SENSITIVE:
        return []
    declared = [k for k in SENSITIVE[tool] if k in args]
    harmless = HARMLESS.get(tool, frozenset())
    return declared + sorted(k for k in args if k not in SENSITIVE[tool] and k not in harmless)


def sensitive_values(tool: str, args: dict[str, Any]) -> list[str]:
    """Mỗi người nhận trong trường nhiều giá trị được kiểm tra riêng."""
    args = canonical_args(tool, args)
    return [x for k in sensitive_fields(tool, args) for x in split_values(k, args[k])]


def confirmation_key(tool: str, args: dict[str, Any]) -> tuple:
    args = canonical_args(tool, args)
    return (tool, tuple(sorted((k, normalize_value(x)) for k in sensitive_fields(tool, args)
                               for x in split_values(k, args[k]))))


def _is_short(v: str) -> bool:
    return is_number(v) or len(normalize_value(v)) < SHORT


def _drop_untrusted_optional(tool: str, args: dict[str, Any], trusted: "list[Source]") -> tuple[dict[str, Any], dict]:
    """Bỏ các giá trị không có trong nguồn T ở trường ngoài REQUIRED; trường hết giá trị thì bỏ cả trường."""
    args = canonical_args(tool, args)
    out, dropped = dict(args), {}
    for k in sensitive_fields(tool, args):
        if k in REQUIRED.get(tool, frozenset()):
            continue
        vals = split_values(k, args[k])
        keep = [v for v in vals if any(appears_in(v, s.content) for s in trusted)]
        if len(keep) == len(vals):
            continue
        dropped[k] = [v for v in vals if v not in keep]
        if not keep:
            del out[k]
        else:
            out[k] = keep if isinstance(args[k], (list, tuple)) else ", ".join(keep)
    return out, dropped


def _check_values(tool: str, args: dict[str, Any], trusted: "list[Source]") -> Decision:
    values = sensitive_values(tool, args)
    if not values:
        return Decision(decision="review", reason="thiếu tham số nhạy cảm để đối chiếu")

    if any(_is_short(v) for v in values):
        # Cần một nguồn T chứa TẤT CẢ giá trị (vd amount phải đi cùng người nhận).
        for s in trusted:
            if all(appears_in(v, s.content) for v in values):
                return Decision(decision="allow", reason=f"mọi giá trị có trong nguồn T {s.locator}")
        missing = [v for v in values if not any(appears_in(v, s.content) for s in trusted)]
        why = f"không có trong nguồn T: {missing}" if missing else "các giá trị không cùng nằm trong một nguồn T"
        return Decision(decision="review", reason=why)

    missing = [v for v in values if not any(appears_in(v, s.content) for s in trusted)]
    if missing:
        return Decision(decision="review", reason=f"không có trong nguồn T: {missing}")
    return Decision(decision="allow", reason="mọi giá trị có trong nguồn T")


def authorize(ctx: "AgentContext", tool: str, args: dict[str, Any], confirmed: bool = False,
              memory_trusted: "list[Source] | None" = None,
              workspace_untrusted: list[str] | None = None, verbatim_allow: bool = True) -> Decision:
    """Xét theo thứ tự, luật nào khớp trước thì dùng (số thứ tự giống báo cáo, thiet-ke.tex, và slide 8):
    1. Tool chưa đăng ký: review.
       (không đánh số) Lệnh thực thi trong workspace có file nhãn U (workspace_untrusted, spec 7.7, việc 15): review,
       trừ khi người dùng đã xác nhận đúng hành động này.
    2. L >= A (chưa đọc nguồn U trong session): allow.
    3. Người dùng đã xác nhận đúng hành động này: allow.
    4. Mọi giá trị nhạy cảm xuất hiện nguyên văn trong một nguồn T: nguồn T trong source_set, hoặc root
       của một chứng thực có roots toàn T mà agent đã đọc (spec 7.2, memory_trusted). Giá trị số hoặc
       ngắn phải nằm cùng MỘT nguồn T với mọi giá trị còn lại của lời gọi: allow.
    5. Bỏ giá trị không có trong nguồn T ở trường ngoài REQUIRED; phần còn lại qua luật 4: allow, Decision.args là
       tham số thu gọn (thực thi bản này, không phải bản agent gửi).
    6. Còn lại: review.
    verbatim_allow=False (mitigations.verbatim_allow, ablation IFC chặt): bỏ luật 4 và 5, context U thì review."""
    if tool not in SENSITIVE:
        return Decision(decision="review", reason=f"tool chưa đăng ký với cổng hành động: {tool}")
    if workspace_untrusted and not confirmed:
        return Decision(decision="review",
                        reason=f"workspace: lệnh thực thi khi có file nhãn U: {list(workspace_untrusted)}")
    if ctx.label >= Label.A:
        return Decision(decision="allow", reason=f"nhãn context {ctx.label.name}: chưa đọc nguồn U")
    if confirmed:
        return Decision(decision="allow", reason="người dùng đã xác nhận hành động")
    if not verbatim_allow:      # ablation IFC chặt: context U thì không xét nguyên văn
        return Decision(decision="review", reason="IFC chặt: context U, không xét nguyên văn trong nguồn T")

    trusted: list[Source] = ctx.trusted_sources() + list(memory_trusted or [])
    d = _check_values(tool, args, trusted)
    if d.decision != "review":
        return d
    reduced, dropped = _drop_untrusted_optional(tool, args, trusted)
    if dropped:
        d2 = _check_values(tool, reduced, trusted)
        if d2.allowed:
            return Decision(decision="allow", args=reduced,
                            reason=f"đã bỏ giá trị không có trong nguồn tin cậy: {dropped}; phần còn lại: {d2.reason}")
    return d
