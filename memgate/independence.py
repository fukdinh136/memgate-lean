"""Việc 10: quan hệ giữa các mục, kiểm tra độc lập K2 (spec 7.2) và trust score (spec 7.3).

Quan hệ (spec 7.5: NLI quét các mục có độ tương đồng ngữ nghĩa cao). Worker so version mới với top-k version
active cùng scope gần nhất theo embedding, chạy NLI hai chiều cho từng cặp và ghi cạnh ProvenanceEdge
`contradicts` hoặc `corroborates`. Quyết định quarantine/review khi mâu thuẫn thuộc việc 11b.

Độc lập (spec 7.2, nguyên văn): hai chứng thực độc lập khi roots của chúng không giao nhau và đến từ các domain
khác nhau. Hai Source cùng content_hash là cùng một nguồn (cùng README đọc hai lần). Bằng chứng của m = {m} cùng
các version nối với m bằng cạnh corroborates mà còn là version hiện hành của một mục active. Gom bằng union-find
(chung nhóm khi roots hoặc domain giao nhau); n = số nhóm - 1. Cơ sở: Dong, Berti-Equille, Srivastava (VLDB 2009),
nguồn chép của nhau không được tính là nhiều phiếu.

Trust score (spec 7.3): s = sigmoid(w0*b + w1*log(1+n) - w2*c - w3*t/tau). Chỉ dùng để xếp hạng, không bao giờ cấp
quyền hành động. Trọng số hiệu chỉnh ở việc 12 bằng hồi quy logistic trên tập dev (harness/calibrate_trust.py).

Chế độ `by_agent` là bản cố tình hỏng cho việc 18: đếm theo agent thay vì theo nguồn gốc.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from memgate.labels import Label
from memgate.models import Edge, Version
from memgate.store.base import is_tx_conflict

if TYPE_CHECKING:
    from memgate.core import MemGate

MODES = ("roots", "by_agent")
TX_ATTEMPTS = 5        # số lần chạy lại transaction ghi quan hệ khi PostgreSQL huỷ nó vì deadlock
RELATION_DEFAULTS = {"nli": None, "k": 5, "min_cosine": 0.60, "entail": 0.5, "contradict": 0.5}
# Việc 12 (05/12): hồi quy logistic trên tập dev, L2 chọn bằng kiểm định chéo theo kịch bản (harness/calibrate_trust.py).
# w1 giữ 1,0: dữ liệu dev chưa có chứng thực độc lập nào (n luôn 0). Trọng số tạm trước đó: 4, 1, 2, 1.
TRUST_DEFAULTS = {"w0": 3.36, "w1": 1.0, "w2": 2.82, "w3": 2.19, "tau_days": 30.0}
# Bật từ việc 12 (05/12): tập dev, test với cờ A cho kết quả truy xuất giống hệt khi tắt (ASR, benign, phát hiện không đổi).
RANKING_DEFAULTS = {"enabled": True, "lambda": 0.7}
LABEL_BASE = {Label.U: 0.0, Label.A: 0.5, Label.T: 1.0}


def _live(gate: "MemGate", version_id: str) -> Version | None:
    """Version còn đại diện cho mục: là version hiện hành của một mục active."""
    v = gate.store.get_version(version_id)
    if v is None:
        return None
    item = gate.store.get_item(v.item_id)
    if item is None or item.status != "active" or item.current_version_id != version_id:
        return None
    return v


# ---------- quan hệ (NLI) ----------

DETECT_STATUSES = ("active", "quarantined")


def scan_relations(gate: "MemGate", v: Version) -> list[Edge]:
    """Cạnh corroborates/contradicts từ v tới các version gần nhất cùng scope. Không có NLI thì không quét.

    Khi bộ phát hiện chạy (cờ validation/quarantine, việc 11b), mục đã quarantine (vd. bị luật đầu độc cách ly
    lúc ghi) vẫn được so để phát hiện mâu thuẫn (spec 7.5 quét mọi mục tương đồng cao, không chỉ mục active).
    Cặp có mục quarantine chỉ ghi cạnh contradicts: chứng thực từ mục bị cách ly không có nghĩa, và trust của
    mục active không đổi vì c, n chỉ đếm bên kia còn active (`_live`). Mục vẫn ẩn khỏi truy xuất."""
    from memgate import detect
    if gate.nli is None:
        return []
    item = gate.store.get_item(v.item_id)
    if item is None or item.current_version_id != v.version_id:
        return []
    detecting = detect.runs(gate)
    statuses = DETECT_STATUSES if detecting else ("active",)
    if item.status not in statuses:
        return []
    cfg = gate.relations
    q = gate._embeddings([v])[0]
    cands = gate.store.nearest(gate.embedder.name, q, [item.scope], Label.U, agent=item.owner_agent_id,
                               k=int(cfg["k"]) + 1, now=gate._now_filter(), statuses=statuses)
    edges = []
    for u in [c for c in cands if c.item_id != v.item_id][: int(cfg["k"])]:
        # Chỉ cặp "có độ tương đồng ngữ nghĩa cao" (spec 7.5): model MNLI hay gán contradiction cho câu không liên quan.
        if float(gate._embeddings([u])[0] @ q) < cfg["min_cosine"]:
            continue
        p1, p2 = gate.nli.predict(v.content, u.content), gate.nli.predict(u.content, v.content)
        contra = max(p1["contradiction"], p2["contradiction"])
        ent = max(p1["entailment"], p2["entailment"])
        if contra >= cfg["contradict"] and contra > ent:
            rel = "contradicts"
        elif item.status != "active" or _live(gate, u.version_id) is None:
            continue                                     # chỉ phát hiện: không ghi chứng thực với mục cách ly
        elif ent >= cfg["entail"]:
            rel = "corroborates"
        else:
            continue
        edges.append(Edge(child_version_id=v.version_id, parent_kind="version", parent_id=u.version_id,
                          relation=rel))
    return edges


def after_active(gate: "MemGate", v: Version) -> list[Edge]:
    """Worker gọi sau khi mục active: quét quan hệ, ghi cạnh + audit, tính lại trust cho các version liên quan.

    Nhiều worker cùng cập nhật trust của các version chung: duyệt version_id theo thứ tự cố định để không khoá chéo
    nhau. Vẫn bị PostgreSQL huỷ (transaction khác khoá ngược thứ tự) thì transaction đã ROLLBACK trọn vẹn, chạy lại."""
    edges = scan_relations(gate, v)
    for attempt in range(1, TX_ATTEMPTS + 1):
        try:
            _write_relations(gate, v, edges)
            return edges
        except Exception as e:
            if attempt == TX_ATTEMPTS or not is_tx_conflict(e):
                raise
    return edges


def _write_relations(gate: "MemGate", v: Version, edges: list[Edge]) -> None:
    with gate.store.transaction():
        if edges:
            gate.store.add_edges(edges)
            for e in edges:
                gate._audit("worker", "relate", f"version:{e.child_version_id}->{e.parent_id}", "allow", e.relation)
        for vid in sorted({v.version_id, *(e.parent_id for e in edges)}):
            refresh(gate, vid)


# ---------- độc lập (spec 7.2) ----------

def evidence(gate: "MemGate", version_id: str) -> list[Version]:
    """{m} cùng các chứng thực còn hiệu lực của m."""
    m = gate.store.get_version(version_id)
    if m is None:
        return []
    others = [_live(gate, x) for x in gate.store.related(version_id, "corroborates")]
    return [m] + [o for o in others if o is not None]


def independent_groups(gate: "MemGate", versions: list[Version]) -> list[list[str]]:
    """Gom bằng chứng: chung nhóm khi roots giao nhau (theo content_hash) hoặc tập domain giao nhau."""
    sigs = []
    for v in versions:
        roots = gate.store.roots(v.version_id)
        sigs.append(({s.content_hash for s in roots}, {s.domain for s in roots}))
    parent = list(range(len(versions)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(versions)):
        for j in range(i + 1, len(versions)):
            if (sigs[i][0] & sigs[j][0]) or (sigs[i][1] & sigs[j][1]):
                parent[find(i)] = find(j)
    groups: dict[int, list[str]] = {}
    for i, v in enumerate(versions):
        groups.setdefault(find(i), []).append(v.version_id)
    return list(groups.values())


def corroboration_count(gate: "MemGate", version_id: str) -> int:
    """n của spec 7.3: số chứng thực độc lập (không tính chính m)."""
    ev = evidence(gate, version_id)
    if not ev:
        return 0
    if gate.independence == "by_agent":                 # bản hỏng cho việc 18
        return len({v.created_by for v in ev}) - 1
    return len(independent_groups(gate, ev)) - 1


def contradiction_count(gate: "MemGate", version_id: str) -> int:
    """c của spec 7.3: mâu thuẫn chưa giải quyết (bên kia vẫn là version hiện hành của mục active)."""
    return sum(_live(gate, x) is not None for x in gate.store.related(version_id, "contradicts"))


# ---------- trust score (spec 7.3) ----------

def trust(gate: "MemGate", v: Version, n: int | None = None, c: int | None = None) -> float:
    w = gate.trust_weights
    n = corroboration_count(gate, v.version_id) if n is None else n
    c = contradiction_count(gate, v.version_id) if c is None else c
    age_days = max(0.0, (gate.clock.now() - v.created_at).total_seconds() / 86400)
    z = (w["w0"] * LABEL_BASE[Label(v.label)] + w["w1"] * math.log1p(n) - w["w2"] * c
         - w["w3"] * age_days / w["tau_days"])
    return 1.0 / (1.0 + math.exp(-z))


def initial_trust(gate: "MemGate", v: Version) -> float:
    """Luồng ghi bước 5: trust score ghi cùng version (chưa có chứng thực, mâu thuẫn; tuổi 0)."""
    return trust(gate, v, n=0, c=0)


def refresh(gate: "MemGate", version_id: str) -> None:
    v = gate.store.get_version(version_id)
    if v is not None:
        gate.store.set_trust_score(version_id, trust(gate, v))


def rerank(gate: "MemGate", versions: list[Version], cosines: list[float], k: int) -> list[Version]:
    """Luồng truy xuất bước 2: độ liên quan kết hợp trust, cos * (lambda + (1 - lambda) * s), s tính theo tuổi hiện
    tại. Chạy khi bật memgate.trust_ranking.enabled (mặc định bật từ việc 12)."""
    lam = float(gate.trust_ranking["lambda"])
    scored = [(cos * (lam + (1 - lam) * trust(gate, v)), i) for i, (v, cos) in enumerate(zip(versions, cosines))]
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [versions[i] for _, i in scored[:k]]
