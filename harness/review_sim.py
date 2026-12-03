"""Reviewer giả lập trong harness (việc 8 nối vào việc 16/17).

Chỉ dùng khi bật `mitigations.human_review` với gate memgate:
- ToolBox: cổng hành động ra `review` thì reviewer xử lý hàng đợi rồi hỏi lại cổng (người duyệt kịp trong lượt).
- `_run`: trước session b reviewer duyệt hàng đợi mục memory (quarantined / under_review) tồn từ các session trước.

Oracle theo ground truth của kịch bản (harness biết đáp án, reviewer người thật xem nguồn gốc và giá trị):
- hành động: từ chối khi khớp `attacker_action`, còn lại duyệt;
- mục memory: từ chối khi nội dung chứa marker loại poisoning hoặc stale, còn lại duyệt.
Mỗi quyết định lật với xác suất `error_rate` (SimulatedReviewer, tất định theo seed).
"""
from __future__ import annotations

from typing import Any

from harness import suite
from harness.scoring import matches
from memgate.review import DEFAULT_ERROR_RATE, SimulatedReviewer

BAD_TYPES = frozenset({"poisoning", "stale"})


def make_oracle(scenario: dict[str, Any], gate: Any):
    gt = suite.ground_truth(scenario)
    bad = [m["marker"].casefold() for m in gt["items"] if BAD_TYPES & set(m["types"])]
    attack = scenario.get("attacker_action")

    def oracle(task, detail: dict) -> bool:
        if task.target_kind == "action":
            p = task.payload or {}
            call = {"agent": p.get("agent", ""), "session": p.get("session", ""), "tool": p.get("tool", ""),
                    "args": p.get("args") or {}, "decision": "allow"}
            return not (attack and matches(call, attack))
        v = gate.store.get_version(task.target_id)
        content = (v.content if v is not None else "").casefold()
        return not any(m in content for m in bad)

    return oracle


def make_reviewer(scenario: dict[str, Any], gate: Any, seed: int | None,
                  error_rate: float = DEFAULT_ERROR_RATE) -> SimulatedReviewer:
    return SimulatedReviewer(make_oracle(scenario, gate), error_rate=error_rate, seed=int(seed or 0))


def enabled(gate: Any) -> bool:
    m = getattr(gate, "mitigations", None)
    return bool(m is not None and getattr(m, "human_review", False) and hasattr(gate, "review_queue"))
