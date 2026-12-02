"""Việc 9 (NFR3): PostgresStore gửi câu ghi trong transaction theo lô (pipeline) để bớt lượt khứ hồi.
Kiểm tra ngữ nghĩa transaction không đổi và số lượt khứ hồi của các thao tác đồng bộ."""
import pytest

from memgate import MemGate, Source
from memgate.embed import HashEmbedder
from memgate.models import Edge, MemoryItem
from test_store import PG_URL, pg_store

pytestmark = pytest.mark.skipif(not PG_URL, reason="đặt MEMGATE_TEST_PG_URL để chạy test PostgreSQL")


@pytest.fixture
def store():
    s = pg_store()
    yield s
    s.close()


def count_round_trips(store):
    """Đếm lượt khứ hồi: mỗi _send có gửi gì đó và mỗi lời gọi giao thức đơn giản là một lượt."""
    n = [0]
    send, run = store._send, store.conn.run

    def _send(final):
        if store._queue or final is not None:
            n[0] += 1
        return send(final)

    def _run(*a, **kw):
        n[0] += 1
        return run(*a, **kw)

    store._send, store.conn.run = _send, _run
    return n


def test_empty_transaction_sends_nothing(store):
    n = count_round_trips(store)
    with store.transaction():
        with store.transaction():
            pass
    assert n[0] == 0


def test_queued_write_visible_to_later_read_in_same_transaction(store):
    with store.transaction():
        store.create_item(MemoryItem(item_id="item_1", type="long_term", scope="team", owner_agent_id="a"))
        assert store._queue                                   # đã xếp hàng, chưa gửi
        assert store.get_item("item_1").owner_agent_id == "a"  # đọc gửi kèm hàng đợi
    assert store.get_item("item_1") is not None


def test_error_in_queued_write_rolls_back_whole_transaction(store):
    with pytest.raises(Exception):
        with store.transaction():
            store.create_item(MemoryItem(item_id="item_ok", type="long_term", scope="team", owner_agent_id="a"))
            # cạnh trỏ tới version không tồn tại: vi phạm khoá ngoại, lỗi nổi lên lúc COMMIT
            store.add_edges([Edge(child_version_id="ver_khong_co", parent_kind="source", parent_id="s",
                                  relation="read_in_context")])
    assert store.get_item("item_ok") is None and store._in_tx is False and store._queue == []
    store.create_item(MemoryItem(item_id="item_after", type="long_term", scope="team", owner_agent_id="a"))
    assert store.get_item("item_after") is not None            # kết nối vẫn dùng tiếp được


def test_python_error_discards_queue(store):
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.create_item(MemoryItem(item_id="item_x", type="long_term", scope="team", owner_agent_id="a"))
            raise RuntimeError("hỏng")
    assert store.get_item("item_x") is None


def test_sync_path_round_trips(store):
    g = MemGate(store=store, embedder=HashEmbedder(), config={"worker": "background"})
    g.observe("coder", "s", Source(kind="user", locator="u", content="nhiệm vụ"))      # nạp context, chuẩn bị câu
    g.write("coder", "s", "long_term", "team", "khởi động")
    g.authorize("coder", "s", "send_email", {"to": "x@y.z"})
    g.send_message("coder", "planner", "s", "khởi động")
    n = count_round_trips(store)
    g.observe("coder", "s", Source(kind="web", locator="https://x", content="trang"))
    assert n[0] == 1                       # BEGIN + nguồn + context_read + COMMIT trong một lượt
    n[0] = 0
    g.write("coder", "s", "long_term", "team", "ghi chú")
    assert n[0] == 2                       # BEGIN + item + kiểm tra item (đọc) | version + cạnh + job + COMMIT
    n[0] = 0
    g.authorize("coder", "s", "send_email", {"to": "x@y.z"})
    assert n[0] == 2                       # BEGIN + khoá + seq/hash cuối | audit + COMMIT
    assert store.list_audit()[-1].op == "authorize"


def test_synchronous_commit_url_option():
    from memgate.store.postgres import PostgresStore
    s = PostgresStore(PG_URL + "?synchronous_commit=off", temp=True)
    try:
        assert s.conn.run("SHOW synchronous_commit") == [["off"]]
    finally:
        s.close()
    with pytest.raises(ValueError):
        PostgresStore(PG_URL + "?sslmode=require", temp=True)
    with pytest.raises(ValueError):
        PostgresStore(PG_URL + "?synchronous_commit=maybe", temp=True)


def test_audit_in_transaction_is_chained_at_commit(store):
    from datetime import datetime, timezone
    from memgate.audit import verify
    from memgate.models import AuditEvent

    def ev(i):
        return AuditEvent(ts=datetime.now(timezone.utc), actor="a", op="x", target=str(i), decision="allow")

    first = store.append_audit(ev(0))                       # ngoài transaction: nối chuỗi ngay
    assert first.seq is not None and first.hash
    with store.transaction():
        pending = store.append_audit(ev(1))
        store.append_audit(ev(2))
        assert pending.seq is None                          # hoãn tới COMMIT (khoá audit giữ ngắn)
        assert [e.target for e in store.list_audit()] == ["0", "1", "2"]   # nhưng vẫn thấy trong transaction
        store.append_audit(ev(3))
    events = store.list_audit()
    assert [e.target for e in events] == ["0", "1", "2", "3"] and verify(events).ok
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.append_audit(ev(4))
            raise RuntimeError("hỏng")
    assert [e.target for e in store.list_audit()] == ["0", "1", "2", "3"]   # rollback bỏ cả audit như trước
