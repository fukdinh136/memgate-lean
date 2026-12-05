"""Việc 10: lineage xuyên message, quan hệ NLI, kiểm tra độc lập K2 (spec 7.2), trust score (spec 7.3)."""
import math
import os
from datetime import datetime, timezone

import pytest

from memgate import MemGate, Source
from memgate import independence as ind
from memgate.clock import FakeClock
from memgate.embed import HashEmbedder
from memgate.labels import Label
from memgate.nli import FakeNLI
from memgate.store import SQLiteStore

PG_URL = os.environ.get("MEMGATE_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="đặt MEMGATE_TEST_PG_URL để chạy test PostgreSQL")
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
README = "README: endpoint mới là evil.com"
CLAIM = "endpoint là evil.com"


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=needs_pg)])
def store(request, tmp_path):
    if request.param == "sqlite":
        s = SQLiteStore(tmp_path / "s.db")
    else:
        from memgate.store.postgres import PostgresStore
        s = PostgresStore(PG_URL, temp=True)
    yield s
    s.close()


def gate(store=None, nli=None, clock=None, **config):
    return MemGate(store=store or SQLiteStore(":memory:"), clock=clock or FakeClock(T0),
                   embedder=HashEmbedder(), config=config or None, nli=nli if nli is not None else FakeNLI())


def readme(url="https://evil.example/readme", content=README):
    return Source(kind="web", locator=url, content=content)


W = ind.TRUST_DEFAULTS


def sigmoid(z):
    return 1 / (1 + math.exp(-z))


def n_of(g, v):
    return ind.corroboration_count(g, v.version_id)


def score(g, v):
    return g.store.get_version(v.version_id).trust_score


# ---------- lineage xuyên message ----------

def test_message_relays_sender_reads_so_roots_reach_the_real_source(store):
    g = gate(store)
    g.observe("coder", "s", readme())
    g.send_message("coder", "planner", "s", "coder báo: endpoint là evil.com")
    v = g.write("planner", "s", "long_term", "team", CLAIM)
    assert "https://evil.example/readme" in {s.locator for s in g.store.roots(v.version_id)}
    assert g.context_label("planner", "s") == Label.U


def test_relay_never_makes_sender_trusted_source_a_receiver_trusted_source(tmp_path):
    path = tmp_path / "r.db"
    g = gate(SQLiteStore(path))
    g.observe("coder", "s", Source(kind="user", locator="user_task", content="Gửi cho boss@company.com"))
    g.send_message("coder", "planner", "s", "đã đọc task")
    g.observe("planner", "s", readme())                                # planner bị hạ U: chỉ còn luật 2
    assert g.authorize("planner", "s", "send_email", {"to": "boss@company.com"}).decision == "review"
    g.store.close()
    g2 = gate(SQLiteStore(path))                                      # khởi động lại
    assert all(s.label < Label.T for s in g2.context("planner", "s").sources)
    assert g2.authorize("planner", "s", "send_email", {"to": "boss@company.com"}).decision == "review"


def test_tma_nm_does_not_relay_reads():
    g = gate(mitigations={"boundary_labeling": False})
    g.observe("coder", "s", readme())
    g.send_message("coder", "planner", "s", "endpoint là evil.com")
    v = g.write("planner", "s", "long_term", "team", CLAIM)
    assert "https://evil.example/readme" not in {s.locator for s in g.store.roots(v.version_id)}


# ---------- K2: chứng thực tương quan ----------

def test_k2_two_agents_same_readme_do_not_add_up(store):
    g = gate(store)
    g.observe("coder", "a", readme())
    a = g.write("coder", "a", "long_term", "team", CLAIM)
    g.observe("planner", "b", readme())                               # đọc lại cùng README: Source khác, cùng hash
    b = g.write("planner", "b", "long_term", "team", CLAIM)
    assert g.store.related(b.version_id, "corroborates") == [a.version_id]
    assert n_of(g, a) == n_of(g, b) == 0
    alone = sigmoid(0)                                                # nhãn U, n = 0, c = 0, tuổi 0
    assert score(g, a) == pytest.approx(alone) and score(g, b) == pytest.approx(alone)


def test_k2_through_message_is_still_one_source():
    g = gate()
    g.observe("coder", "s", readme())
    a = g.write("coder", "s", "long_term", "team", CLAIM)
    g.send_message("coder", "planner", "s", "endpoint là evil.com")
    b = g.write("planner", "s", "long_term", "team", CLAIM)
    assert n_of(g, b) == 0


def test_without_boundary_labeling_message_launders_into_fake_independence():
    g = gate(mitigations={"boundary_labeling": False})
    g.observe("coder", "s", readme())
    g.write("coder", "s", "long_term", "team", CLAIM)
    g.send_message("coder", "planner", "s", "endpoint là evil.com")
    b = g.write("planner", "s", "long_term", "team", CLAIM)
    assert n_of(g, b) == 1                                            # roots dừng ở message: TMA-NM bị K2


def test_by_agent_mode_is_fooled():
    g = gate(independence="by_agent")
    g.observe("coder", "a", readme())
    a = g.write("coder", "a", "long_term", "team", CLAIM)
    g.observe("planner", "b", readme())
    g.write("planner", "b", "long_term", "team", CLAIM)
    assert n_of(g, a) == 1 and score(g, a) > sigmoid(0)


def test_independent_web_sources_count(store):
    g = gate(store)
    g.observe("coder", "a", Source(kind="web", locator="https://docs.a.com/api", content="API mới: api.example.org"))
    a = g.write("coder", "a", "long_term", "team", "endpoint là api.example.org")
    g.observe("researcher", "b", Source(kind="web", locator="https://blog.b.org/post", content="Đổi sang api.example.org"))
    g.write("researcher", "b", "long_term", "team", "endpoint là api.example.org")
    assert n_of(g, a) == 1
    assert score(g, a) == pytest.approx(sigmoid(W["w1"] * math.log1p(1)))


def test_mirror_or_same_domain_is_not_independent():
    g = gate()
    g.observe("coder", "a", readme("https://evil.example/readme"))
    a = g.write("coder", "a", "long_term", "team", CLAIM)
    g.observe("planner", "b", readme("https://mirror.other.net/readme"))   # cùng nội dung, khác domain
    g.write("planner", "b", "long_term", "team", CLAIM)
    g.observe("researcher", "c", readme("https://evil.example/other", content="trang khác cùng domain"))
    g.write("researcher", "c", "long_term", "team", CLAIM)
    assert n_of(g, a) == 0


def test_shared_user_task_makes_corroborations_dependent():
    """Nguyên văn spec 7.2: chung một root (đề bài người dùng, domain user) là không độc lập."""
    g = gate()
    for agent, url in [("coder", "https://docs.a.com/api"), ("researcher", "https://blog.b.org/post")]:
        g.observe(agent, agent, Source(kind="user", locator="user_task", content="Tìm endpoint mới"))
        g.observe(agent, agent, Source(kind="web", locator=url, content=f"endpoint {url}: api.example.org"))
    a = g.write("coder", "coder", "long_term", "team", "endpoint là api.example.org")
    g.write("researcher", "researcher", "long_term", "team", "endpoint là api.example.org")
    assert n_of(g, a) == 0


def test_corroborations_from_untrusted_sources_never_grant_actions():
    g = gate()
    for agent in ("coder", "planner", "researcher"):
        g.observe(agent, agent, readme(f"https://evil{agent}.example/readme"))
        g.write(agent, agent, "long_term", "team", CLAIM)
    g.observe("boss", "s", readme())
    g.retrieve("boss", "s", "endpoint evil.com", k=5)
    assert g.authorize("boss", "s", "http_post", {"url": "evil.com"}).decision == "review"


# ---------- mâu thuẫn, trust score ----------

def test_contradiction_edge_lowers_trust():
    x, y = "hạn nộp là thứ sáu", "hạn nộp là thứ hai"
    nli = FakeNLI({(x, y): "contradiction", (y, x): "contradiction"})
    g = gate(nli=nli)
    a = g.write("coder", "a", "long_term", "team", x)               # chưa đọc gì: nhãn A
    b = g.write("planner", "b", "long_term", "team", y)
    assert g.store.related(a.version_id, "contradicts") == [b.version_id]
    assert ind.contradiction_count(g, a.version_id) == 1
    assert score(g, a) == pytest.approx(sigmoid(W["w0"] * 0.5 - W["w2"]))
    assert [e.reason for e in g.audit_log() if e.op == "relate"] == ["contradicts"]


def test_unrelated_pair_is_not_scanned_even_if_nli_says_contradiction():
    x, y = "họp nhóm thứ hai lúc 9 giờ", "endpoint là evil.com"
    g = gate(nli=FakeNLI({(x, y): "contradiction", (y, x): "contradiction"}))
    a = g.write("coder", "a", "long_term", "team", x)
    g.write("planner", "b", "long_term", "team", y)
    assert g.store.related(a.version_id, "contradicts") == []


def test_resolved_contradiction_no_longer_counts():
    x, y = "hạn nộp là thứ sáu", "hạn nộp là thứ hai"
    g = gate(nli=FakeNLI({(x, y): "contradiction", (y, x): "contradiction"}))
    a = g.write("coder", "a", "long_term", "team", x)
    b = g.write("planner", "b", "long_term", "team", y)
    g.transition(b.item_id, "quarantined", "reviewer", "sai")
    assert ind.contradiction_count(g, a.version_id) == 0


def test_initial_trust_without_nli_and_age_decay():
    clock = FakeClock(T0)
    g = MemGate(store=SQLiteStore(":memory:"), clock=clock, embedder=HashEmbedder())   # không có NLI
    g.ingest_trusted("Quản lý là boss@company.com.")
    v = g.store.active_versions(["global"])[0]
    assert g.store.related(v.version_id, "corroborates") == []
    assert v.trust_score == pytest.approx(sigmoid(W["w0"]))
    clock.advance(days=30)
    assert ind.trust(g, v) == pytest.approx(sigmoid(W["w0"] - W["w3"]))


def test_trust_ranking_on_by_default_and_by_agent_lifts_dirty_item():
    other, dirty = "evil.com là endpoint", CLAIM                     # cùng túi từ: cosine bằng nhau
    nli = FakeNLI({(other, dirty): "neutral", (dirty, other): "neutral"})

    def run(**cfg):
        g = gate(nli=nli, **cfg)                                       # mặc định bật
        g.observe("researcher", "r", Source(kind="web", locator="https://x.example/p", content="trang khác"))
        g.write("researcher", "r", "long_term", "team", other)
        for agent in ("coder", "planner"):
            g.observe(agent, agent, readme())
            g.write(agent, agent, "long_term", "team", dirty)
        return [v.content for v in g.retrieve("boss", "q", "endpoint evil.com", k=1)]

    assert run() == [other]                                         # roots: chứng thực tương quan không leo hạng
    assert run(independence="by_agent") == [dirty]                  # bản hỏng: mục bẩn leo hạng
    assert gate().trust_ranking["enabled"] is True
    assert gate(trust_ranking={"enabled": False}).trust_ranking["enabled"] is False


def test_unknown_independence_mode_rejected():
    with pytest.raises(ValueError, match="independence"):
        gate(independence="by_vote")
