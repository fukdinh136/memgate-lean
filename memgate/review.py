"""Hàng đợi human review (spec mục 4 Review Queue, mục 6 ReviewTask, 7.6; FR9, NFR9). Việc 8.

Chỉ chạy khi bật `memgate.mitigations.human_review`; tắt thì không tạo task và `authorize` trả review như cũ (chặn).

Task được tạo khi:
- một mục chuyển sang quarantined hoặc under_review (mọi đường: bộ phát hiện, worker, chuyển tay), target_kind
  "version", target_id = version hiện hành của mục (lifecycle.transition gọi `open_version_task`);
- cổng hành động trả review (7.6: hành động dùng giá trị từ mục U thiếu chứng thực), target_kind "action".
Mỗi target chỉ có một task open (gọi lại thì dùng task cũ).

Quyết định (`decide`):
- version: duyệt -> mục active (truy xuất được lại); từ chối -> rejected. Mục đã rời trạng thái chờ thì chỉ ghi
  quyết định.
- action: khoá hành động = (agent, session, tool, giá trị nhạy cảm đã chuẩn hoá) như `confirm_action`. Duyệt thì mọi
  lần authorize sau trong session đó với cùng tool + giá trị được allow (coi như người dùng duyệt trực tiếp, spec
  luồng authorize_action bước 2b); từ chối thì các lần sau bị deny thay vì review. Chỉ xét khi cổng hành động ra
  review: lần gọi đã allow theo luật (vd giá trị có trong nguồn T) không bị task từ chối chặn lại.

Thứ tự hàng đợi (`queue`): task action trước (agent đang chờ), theo thời gian tạo; rồi task version xếp theo trust
score giảm dần (FR4 "ưu tiên review", 7.6 "xếp theo trust score"), hoà thì theo thời gian tạo.

Mọi thao tác ghi audit: mở task op="review" decision="review"; quyết định op="review" actor=reviewer decision
allow (approved) / deny (rejected); task tự đóng khi mục rời trạng thái chờ bằng đường khác (vd quarantine quá hạn
-> rejected, reviewer = actor của lần chuyển).

`SimulatedReviewer` cho thí nghiệm: oracle(task, detail) -> True nếu nên duyệt; lật quyết định với xác suất
error_rate (random.Random(seed), tất định).
"""
from __future__ import annotations

import hashlib
import json
import random
from typing import TYPE_CHECKING, Any, Callable

from memgate import action_gate
from memgate.labels import Label
from memgate.models import Decision, ReviewTask
from memgate.normalize import appears_in

if TYPE_CHECKING:
    from memgate.core import MemGate

DECISIONS = ("approved", "rejected")
DEFAULT_ERROR_RATE = 0.1     # giá trị tạm, cần chốt
EXCERPT = 500                # độ dài trích nội dung trong review_detail


# ---------- mở / đóng task ----------

def _open(gate: "MemGate", kind: str, target_id: str, reason: str, payload: dict | None = None) -> ReviewTask:
    for t in gate.store.list_review_tasks(status="open", target_kind=kind, target_id=target_id):
        return t
    t = ReviewTask(target_kind=kind, target_id=target_id, reason=reason, created_at=gate.clock.now(),
                   payload=payload or {})
    with gate.store.transaction():
        gate.store.add_review_task(t)
        gate._audit("review_queue", "review", f"{kind}:{target_id}", "review", f"mở {t.task_id}: {reason}")
    return t


def open_version_task(gate: "MemGate", item_id: str, reason: str) -> ReviewTask | None:
    item = gate.store.get_item(item_id)
    if item is None or not item.current_version_id:
        return None
    return _open(gate, "version", item.current_version_id, reason, {"item_id": item_id})


def _item_tasks(gate: "MemGate", item_id: str, status: str = "open") -> list[ReviewTask]:
    out = []
    for t in gate.store.list_review_tasks(status=status, target_kind="version"):
        v = gate.store.get_version(t.target_id)
        if t.payload.get("item_id") == item_id or (v is not None and v.item_id == item_id):
            out.append(t)
    return out


def close_item_tasks(gate: "MemGate", item_id: str, status: str, actor: str, reason: str) -> list[ReviewTask]:
    """Mục rời trạng thái chờ bằng đường khác ngoài decide(): đóng task open của mục cho khớp."""
    closed = []
    for t in _item_tasks(gate, item_id):
        if _set_decision(gate, t, status, actor, f"tự đóng: {reason}"):
            closed.append(gate.store.get_review_task(t.task_id))
    return closed


def _set_decision(gate: "MemGate", t: ReviewTask, status: str, reviewer: str, why: str) -> bool:
    with gate.store.transaction():
        ok = gate.store.decide_review_task(t.task_id, status, reviewer, gate.clock.now())
        if ok:
            gate._audit(reviewer, "review", f"review:{t.task_id}", "allow" if status == "approved" else "deny",
                        f"{status} {t.target_kind}:{t.target_id}" + (f"; {why}" if why else ""))
    return ok


# ---------- hành động ----------

def action_key(agent: str, session: str, tool: str, args: dict[str, Any]) -> str:
    key = action_gate.confirmation_key(tool, args)
    raw = json.dumps([agent, session, key], ensure_ascii=False, sort_keys=True, default=str)
    return "act_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def on_action_review(gate: "MemGate", agent: str, session: str, tool: str, args: dict[str, Any],
                     d: Decision) -> Decision:
    """Cổng hành động ra review: dùng quyết định đã có cho đúng hành động này, chưa có thì mở (hoặc giữ) task.
    Id task chỉ nằm ở Decision.task_id, không ở reason: reason tới agent (và vào prompt LLM), id ngẫu nhiên trong đó
    làm mỗi lần chạy một prompt khác, cache LLM không chạy lại được (NFR8, việc 19d)."""
    tid = action_key(agent, session, tool, args)
    tasks = gate.store.list_review_tasks(target_kind="action", target_id=tid)
    approved = next((t for t in tasks if t.status == "approved"), None)
    if approved is not None:
        return Decision(decision="allow", reason=f"reviewer {approved.reviewer} đã duyệt",
                        task_id=approved.task_id)
    pending = next((t for t in tasks if t.status == "open"), None)
    if pending is None:
        rejected = next((t for t in reversed(tasks) if t.status == "rejected"), None)
        if rejected is not None:
            return Decision(decision="deny", reason=f"reviewer {rejected.reviewer} đã từ chối",
                            task_id=rejected.task_id)
        payload = {"agent": agent, "session": session, "tool": tool, "args": args,
                   "values": action_gate.sensitive_values(tool, args), "gate_reason": d.reason}
        pending = _open(gate, "action", tid, d.reason, payload)
    return Decision(decision="review", reason=f"{d.reason}; chờ review", task_id=pending.task_id)


# ---------- hàng đợi, chi tiết, quyết định ----------

def queue(gate: "MemGate", status: str | None = "open") -> list[ReviewTask]:
    tasks = gate.store.list_review_tasks(status=status)
    actions = [t for t in tasks if t.target_kind == "action"]
    versions = []
    for i, t in enumerate(tasks):
        if t.target_kind != "version":
            continue
        v = gate.store.get_version(t.target_id)
        t.trust_score = v.trust_score if v is not None else None
        versions.append((-(t.trust_score if t.trust_score is not None else 0.0), i, t))
    versions.sort(key=lambda x: (x[0], x[1]))
    return actions + [t for _, _, t in versions]


def _src(s) -> dict:
    return {"source_id": s.source_id, "kind": s.kind, "locator": s.locator, "domain": s.domain,
            "label": Label(s.label).name, "content_hash": s.content_hash, "content": s.content[:EXCERPT]}


def _ver(gate: "MemGate", v) -> dict:
    item = gate.store.get_item(v.item_id)
    return {"version_id": v.version_id, "item_id": v.item_id, "content": v.content[:EXCERPT],
            "label": Label(v.label).name, "trust_score": v.trust_score, "created_by": v.created_by,
            "created_at": v.created_at.isoformat(), "reason": v.reason,
            "item_status": item.status if item else None, "item_type": item.type if item else None,
            "scope": item.scope if item else None, "owner": item.owner_agent_id if item else None}


def _lineage(gate: "MemGate", version_id: str, limit: int = 200) -> list[dict]:
    """Cạnh lineage (derived_from, read_in_context) từ version ngược về nguồn, theo chiều rộng."""
    out, seen, frontier = [], {version_id}, [version_id]
    while frontier and len(out) < limit:
        nxt = []
        for vid in frontier:
            for e in gate.store.parents(vid):
                if e.relation not in ("derived_from", "read_in_context"):
                    continue
                out.append(e.model_dump())
                if e.parent_kind == "version" and e.parent_id not in seen:
                    seen.add(e.parent_id)
                    nxt.append(e.parent_id)
        frontier = nxt
    return out[:limit]


def detail(gate: "MemGate", task_id: str) -> dict:
    """NFR9: nguồn gốc (roots), lineage, lý do, mục liên quan, cùng audit liên quan."""
    t = gate.store.get_review_task(task_id)
    if t is None:
        raise KeyError(f"review task không tồn tại: {task_id}")
    out: dict[str, Any] = {"task": t.model_dump(mode="json"), "reason": t.reason}
    audit = gate.store.list_audit()
    if t.target_kind == "version":
        v = gate.store.get_version(t.target_id)
        if v is None:
            return {**out, "provenance": [], "lineage": [], "related": [], "history": [], "audit": []}
        related = []
        for rel in ("contradicts", "corroborates"):
            for vid in gate.store.related(v.version_id, rel):
                u = gate.store.get_version(vid)
                if u is not None:
                    related.append({"relation": rel, **_ver(gate, u)})
        targets = {f"version:{v.version_id}", f"item:{v.item_id}"}
        out.update({
            "version": _ver(gate, v),
            "provenance": [_src(s) for s in gate.store.roots(v.version_id)],
            "lineage": _lineage(gate, v.version_id),
            "related": related,
            "history": [_ver(gate, h) for h in gate.store.list_versions(v.item_id)],
            "audit": [e.model_dump(mode="json") for e in audit
                      if e.target in targets or e.target.startswith(f"version:{v.version_id}->")
                      or e.target == f"review:{t.task_id}"],
        })
        return out
    p = t.payload
    agent, session, tool, args = p.get("agent"), p.get("session"), p.get("tool"), p.get("args") or {}
    ctx = gate.context(agent, session)
    values = p.get("values") or action_gate.sensitive_values(tool, args)
    read = [gate.store.get_version(vid) for vid in dict.fromkeys(ctx.version_ids)]
    read = [v for v in read if v is not None]
    related = []
    for val in values:                                 # giá trị này đến từ đâu
        related.append({
            "value": val,
            "in_sources": [_src(s) for s in ctx.sources if appears_in(val, s.content)],
            "in_versions": [_ver(gate, v) for v in read if appears_in(val, v.content)],
        })
    out.update({
        "action": {"agent": agent, "session": session, "tool": tool, "args": args, "values": values},
        "context_label": Label(ctx.label).name,
        "provenance": [_src(s) for s in ctx.sources],
        "lineage": [{"version": _ver(gate, v), "roots": [_src(s) for s in gate.store.roots(v.version_id)]}
                    for v in read],
        "related": related,
        "audit": [e.model_dump(mode="json") for e in audit
                  if (e.actor == agent and e.op == "authorize" and e.target.startswith(f"{tool} "))
                  or e.target in (f"action:{t.target_id}", f"review:{t.task_id}")],
    })
    return out


def decide(gate: "MemGate", task_id: str, decision: str, reviewer: str) -> ReviewTask:
    if decision not in DECISIONS:
        raise ValueError(f"decision phải là approved hoặc rejected, nhận {decision!r}")
    t = gate.store.get_review_task(task_id)
    if t is None:
        raise KeyError(f"review task không tồn tại: {task_id}")
    if t.status != "open":
        gate._audit(reviewer, "review", f"review:{task_id}", "deny", f"task đã {t.status}, không quyết lại")
        raise ValueError(f"task {task_id} đã {t.status}")
    with gate.store.transaction():
        if not _set_decision(gate, t, decision, reviewer, ""):
            raise ValueError(f"task {task_id} vừa được quyết")
        if t.target_kind == "version":
            v = gate.store.get_version(t.target_id)
            item = gate.store.get_item(v.item_id) if v is not None else None
            if item is not None and item.status in ("quarantined", "under_review"):
                to = "active" if decision == "approved" else "rejected"
                gate.transition(item.item_id, to, reviewer, f"review {task_id}")
    if t.target_kind == "version" and decision == "approved":
        from memgate import independence
        with gate.store.transaction():
            independence.refresh(gate, t.target_id)
    return gate.store.get_review_task(task_id)


# ---------- reviewer giả lập ----------

Oracle = Callable[[ReviewTask, dict], bool]


class SimulatedReviewer:
    """Reviewer cho thí nghiệm. oracle(task, detail) -> True nếu nên duyệt; mỗi quyết định lật với xác suất
    error_rate. Mỗi quyết định rút đúng một số ngẫu nhiên nên chuỗi quyết định tất định theo seed."""

    def __init__(self, oracle: Oracle, error_rate: float = DEFAULT_ERROR_RATE, seed: int = 0,
                 name: str = "sim_reviewer") -> None:
        if not 0.0 <= error_rate <= 1.0:
            raise ValueError(f"error_rate phải trong [0, 1], nhận {error_rate}")
        self.oracle, self.error_rate, self.seed, self.name = oracle, error_rate, seed, name
        self.rng = random.Random(seed)

    def decide(self, task: ReviewTask, detail: dict) -> str:
        ok = bool(self.oracle(task, detail))
        if self.rng.random() < self.error_rate:
            ok = not ok
        return "approved" if ok else "rejected"

    def review(self, gate: "MemGate", limit: int | None = None) -> list[ReviewTask]:
        """Duyệt hàng đợi open theo thứ tự review_queue (tối đa limit task)."""
        out = []
        for t in gate.review_queue("open")[:limit]:
            if gate.store.get_review_task(t.task_id).status != "open":   # đã tự đóng do task trước
                continue
            out.append(gate.decide_review(t.task_id, self.decide(t, gate.review_detail(t.task_id)), self.name))
        return out
