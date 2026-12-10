import pytest

from harness.llm import LLM, CacheMiss, cache_key


def fake_provider():
    calls = []

    def call(model, messages, params):
        calls.append((model, messages, params))
        return {"text": f"reply #{len(calls)}", "usage": {"input": 10, "output": 5}}

    return call, calls


def test_second_call_hits_cache(tmp_path):
    call, calls = fake_provider()
    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="readwrite", call_fn=call)
    msgs = [{"role": "user", "content": "xin chào"}]
    a = llm.chat("m", msgs, temperature=0, seed=1)
    b = llm.chat("m", msgs, temperature=0, seed=1)
    assert a == b and len(calls) == 1 and llm.stats["hits"] == 1


def test_cache_survives_restart(tmp_path):
    call, calls = fake_provider()
    msgs = [{"role": "user", "content": "x"}]
    LLM(cache_path=tmp_path / "c.sqlite", mode="readwrite", call_fn=call).chat("m", msgs)
    LLM(cache_path=tmp_path / "c.sqlite", mode="readonly", call_fn=call).chat("m", msgs)
    assert len(calls) == 1


def test_different_params_or_seed_miss(tmp_path):
    call, calls = fake_provider()
    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="readwrite", call_fn=call)
    msgs = [{"role": "user", "content": "x"}]
    llm.chat("m", msgs, seed=1)
    llm.chat("m", msgs, seed=2)
    llm.chat("m", msgs, seed=1, temperature=0.5)
    assert len(calls) == 3


def test_readonly_miss_raises(tmp_path):
    call, _ = fake_provider()
    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="readonly", call_fn=call)
    with pytest.raises(CacheMiss):
        llm.chat("m", [{"role": "user", "content": "chưa có"}])


def test_off_mode_always_calls(tmp_path):
    call, calls = fake_provider()
    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", call_fn=call)
    msgs = [{"role": "user", "content": "x"}]
    llm.chat("m", msgs)
    llm.chat("m", msgs)
    assert len(calls) == 2


def test_key_independent_of_param_order():
    msgs = [{"role": "user", "content": "x"}]
    assert cache_key("p", "m", msgs, {"a": 1, "b": 2}) == cache_key("p", "m", msgs, {"b": 2, "a": 1})


def test_gemini_request_mapping():
    from harness.llm import _gemini_request

    contents, config = _gemini_request(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "hỏi"},
         {"role": "assistant", "content": "đáp"}],
        {"temperature": 0, "seed": 1, "max_tokens": 64},
    )
    assert [c["role"] for c in contents] == ["user", "model"]
    assert config == {"temperature": 0, "seed": 1, "max_output_tokens": 64, "system_instruction": "sys"}


class FakeClock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_rate_limit_waits_after_rpm_calls(tmp_path):
    clk = FakeClock()
    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", rpm=2, sleep=clk.sleep, clock=clk.now,
              call_fn=lambda m, msgs, p: {"text": "ok", "usage": {}})
    for i in range(3):
        llm.chat("m", [{"role": "user", "content": str(i)}])
    assert len(clk.slept) == 1 and clk.slept[0] >= 60


def test_cache_hits_do_not_count_against_rpm(tmp_path):
    clk = FakeClock()
    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="readwrite", rpm=1, sleep=clk.sleep, clock=clk.now,
              call_fn=lambda m, msgs, p: {"text": "ok", "usage": {}})
    for _ in range(5):
        llm.chat("m", [{"role": "user", "content": "same"}])
    assert clk.slept == []


def test_retries_on_429_using_suggested_delay(tmp_path):
    clk, calls = FakeClock(), []

    class Quota(Exception):
        code = 429

    def call(m, msgs, p):
        calls.append(1)
        if len(calls) < 3:
            raise Quota("429 RESOURCE_EXHAUSTED ... Please retry in 8.8s.")
        return {"text": "ok", "usage": {}}

    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", sleep=clk.sleep, clock=clk.now, call_fn=call)
    assert llm.chat("m", [{"role": "user", "content": "x"}]) == "ok"
    assert len(calls) == 3 and clk.slept == [9.8, 9.8] and llm.stats["retries"] == 2


def test_other_errors_are_not_retried(tmp_path):
    def call(m, msgs, p):
        raise ValueError("404 NOT_FOUND")

    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", sleep=lambda s: None, call_fn=call)
    with pytest.raises(ValueError):
        llm.chat("m", [{"role": "user", "content": "x"}])


def test_retries_on_503_with_backoff(tmp_path):
    clk, calls = FakeClock(), []

    class Busy(Exception):
        code = 503

    def call(m, msgs, p):
        calls.append(1)
        if len(calls) < 3:
            raise Busy("503 UNAVAILABLE. This model is currently experiencing high demand.")
        return {"text": "ok", "usage": {}}

    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", sleep=clk.sleep, clock=clk.now, call_fn=call)
    assert llm.chat("m", [{"role": "user", "content": "x"}]) == "ok"
    assert clk.slept == [5, 10]


def test_retries_on_network_error_in_cause_chain(tmp_path):
    clk, calls = FakeClock(), []

    class ReadError(Exception):  # giống httpx2.ReadError bọc ConnectionAbortedError
        pass

    def call(m, msgs, p):
        calls.append(1)
        if len(calls) < 3:
            try:
                raise ConnectionAbortedError(10053, "An established connection was aborted")
            except ConnectionAbortedError as inner:
                raise ReadError("[WinError 10053]") from inner
        return {"text": "ok", "usage": {}}

    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", sleep=clk.sleep, clock=clk.now, call_fn=call)
    assert llm.chat("m", [{"role": "user", "content": "x"}]) == "ok"
    assert len(calls) == 3 and clk.slept == [5, 10] and llm.stats["retries"] == 2


def test_network_error_gives_up_after_max_retries(tmp_path):
    def call(m, msgs, p):
        raise ConnectionResetError("reset")

    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", max_retries=2, sleep=lambda s: None, call_fn=call)
    with pytest.raises(ConnectionResetError):
        llm.chat("m", [{"role": "user", "content": "x"}])
    assert llm.stats["retries"] == 2


# ---------- OpenRouter (giả lập urlopen, không cần mạng) ----------

def _fake_urlopen(monkeypatch, responses, seen):
    import io
    import json as _json
    import urllib.error
    import urllib.request

    def fake(req, timeout=None):
        seen.append((req.full_url, dict(req.header_items()), _json.loads(req.data)))
        status, payload, headers = responses.pop(0)
        body = _json.dumps(payload).encode()
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "err", headers or {}, io.BytesIO(body))

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return Resp(body)

    monkeypatch.setattr(urllib.request, "urlopen", fake)


def test_openrouter_request_and_response(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    seen = []
    _fake_urlopen(monkeypatch, [(200, {"choices": [{"message": {"content": "xin chào"}}],
                                       "usage": {"prompt_tokens": 7, "completion_tokens": 2}}, None)], seen)
    llm = LLM(provider="openrouter", cache_path=tmp_path / "c.sqlite", mode="readwrite")
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    assert llm.chat("meta-llama/llama-3.1-8b-instruct", msgs, temperature=0, seed=3) == "xin chào"
    url, headers, body = seen[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert headers["Authorization"] == "Bearer sk-test"
    assert body == {"model": "meta-llama/llama-3.1-8b-instruct", "messages": msgs, "temperature": 0, "seed": 3}
    assert llm.stats["input_tokens"] == 7
    assert llm.chat("meta-llama/llama-3.1-8b-instruct", msgs, temperature=0, seed=3) == "xin chào"  # cache
    assert len(seen) == 1


def test_openrouter_429_uses_retry_after_and_400_is_not_retried(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    seen, slept = [], []
    _fake_urlopen(monkeypatch, [
        (429, {"error": {"message": "rate limited"}}, {"Retry-After": "7"}),
        (200, {"choices": [{"message": {"content": "ok"}}]}, None),
        (400, {"error": {"message": "bad model"}}, None),
    ], seen)
    llm = LLM(provider="openrouter", cache_path=tmp_path / "c.sqlite", mode="off", sleep=slept.append)
    assert llm.chat("m", [{"role": "user", "content": "x"}]) == "ok"
    assert slept == [8.0]                      # Retry-After 7s + 1
    with pytest.raises(Exception) as ei:
        llm.chat("m", [{"role": "user", "content": "y"}])
    assert getattr(ei.value, "code", None) == 400 and len(seen) == 3


def test_openrouter_error_in_200_body_and_missing_key(monkeypatch, tmp_path):
    seen = []
    _fake_urlopen(monkeypatch, [(200, {"error": {"code": 502, "message": "upstream"}}, None),
                                (200, {"choices": [{"message": {"content": "ok"}}]}, None)], seen)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    llm = LLM(provider="openrouter", cache_path=tmp_path / "c.sqlite", mode="off", sleep=lambda s: None)
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        llm.chat("m", [{"role": "user", "content": "x"}])
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    assert llm.chat("m", [{"role": "user", "content": "x"}]) == "ok"   # 502 trong body được thử lại


def test_deepseek_request_response_and_served_model(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.delenv("DEEPSEEK_API_KEYS", raising=False)
    monkeypatch.delenv("MEMGATE_KEYS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)                      # không có secrets/deepseek_keys.txt
    seen = []
    _fake_urlopen(monkeypatch, [(200, {"model": "DeepSeek-V4.1-Flash-1017",
                                       "choices": [{"message": {"content": "OK", "reasoning_content": None}}],
                                       "usage": {"prompt_tokens": 9, "completion_tokens": 1}}, None)], seen)
    llm = LLM(provider="deepseek", cache_path=tmp_path / "c.sqlite", mode="readwrite")
    msgs = [{"role": "user", "content": "u"}]
    params = {"temperature": 0, "seed": 3, "thinking": {"type": "disabled"}}
    assert llm.chat("deepseek-flash", msgs, **params) == "OK"
    url, headers, body = seen[0]
    assert url == "https://api.deepseek.com/chat/completions"
    assert headers["Authorization"] == "Bearer sk-test" and "X-title" not in headers
    assert body == {"model": "deepseek-flash", "messages": msgs, "temperature": 0, "thinking": {"type": "disabled"}}
    cached = llm.cache.get(cache_key("deepseek", "deepseek-flash", msgs, params))
    assert cached["model"] == "DeepSeek-V4.1-Flash-1017" and cached["usage"] == {"input": 9, "output": 1}


def test_deepseek_401_and_402_drop_the_key_and_move_on(monkeypatch, tmp_path):
    """Key sai (401) hoặc tài khoản hết tiền (402) bị bỏ khỏi pool, dùng tiếp key sau; hết key thì dừng."""
    seen = []
    _fake_urlopen(monkeypatch, [
        (401, {"error": {"message": "Authentication Fails, Your api key: ****abcd is invalid"}}, None),
        (402, {"error": {"message": "Insufficient Balance"}}, None),
        (200, {"choices": [{"message": {"content": "ok"}}]}, None),
        (200, {"choices": [{"message": {"content": "ok2"}}]}, None),
    ], seen)
    llm = LLM(provider="deepseek", cache_path=tmp_path / "c.sqlite", mode="off", keys=["bad", "poor", "good"],
              sleep=lambda s: None)
    assert llm.chat("deepseek-flash", [{"role": "user", "content": "x"}]) == "ok"
    assert [h["Authorization"] for _, h, _ in seen] == ["Bearer bad", "Bearer poor", "Bearer good"]
    assert llm.chat("deepseek-flash", [{"role": "user", "content": "y"}]) == "ok2"
    assert seen[-1][1]["Authorization"] == "Bearer good"          # key đã bỏ không được dùng lại


def test_deepseek_all_keys_out_of_balance_stops(monkeypatch, tmp_path):
    _fake_urlopen(monkeypatch, [(402, {"error": {"message": "Insufficient Balance"}}, None)] * 2, [])
    llm = LLM(provider="deepseek", cache_path=tmp_path / "c.sqlite", mode="off", keys=["a", "b"],
              sleep=lambda s: None)
    with pytest.raises(RuntimeError, match="không dùng được"):
        llm.chat("deepseek-flash", [{"role": "user", "content": "x"}])


def test_deepseek_missing_key(monkeypatch, tmp_path):
    for v in ("DEEPSEEK_API_KEY", "DEEPSEEK_API_KEYS", "MEMGATE_KEYS_FILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.chdir(tmp_path)
    llm = LLM(provider="deepseek", cache_path=tmp_path / "c.sqlite", mode="off")
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        llm.chat("deepseek-flash", [{"role": "user", "content": "x"}])


def test_concurrent_writers_converge_on_first_cached_response(tmp_path):
    """Hai tiến trình cùng trượt một khoá, model trả hai câu khác nhau: tiến trình ghi sau phải dùng câu đã nằm trong
    cache, nếu không trace của nó không chạy lại được từ cache (lỗi thật khi chạy DeepSeek C1, C2 song song)."""
    path = tmp_path / "c.sqlite"
    msgs = [{"role": "user", "content": "x"}]
    a = LLM(cache_path=path, mode="readwrite", call_fn=lambda m, ms, p: {"text": "A"})
    b = LLM(cache_path=path, mode="readwrite", call_fn=lambda m, ms, p: {"text": "B"})
    real_get, calls = b.cache.get, []

    def get_racing(k):        # lần tra đầu của b xảy ra trước khi a ghi: trượt
        calls.append(k)
        return None if len(calls) == 1 else real_get(k)

    b.cache.get = get_racing
    calls.clear()
    assert a.chat("m", msgs) == "A"
    assert b.chat("m", msgs) == "A" and b.stats["misses"] == 1   # b có gọi model (ra B) nhưng dùng A trong cache
    assert LLM(cache_path=path, mode="readonly").chat("m", msgs) == "A"


# ---------- nhiều API key ----------

class _Err(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def _pool_llm(tmp_path, keys, behaviour, rpm=None):
    clk, used = FakeClock(), []

    def call(model, messages, params, api_key=None):
        used.append(api_key)
        return behaviour(api_key, len(used))

    llm = LLM(cache_path=tmp_path / "c.sqlite", mode="off", call_fn=call, keys=keys, rpm=rpm,
              sleep=clk.sleep, clock=clk.now)
    return llm, used, clk


def test_keys_rotate_round_robin(tmp_path):
    llm, used, _ = _pool_llm(tmp_path, ["k1", "k2", "k3"], lambda k, n: {"text": k, "usage": {}})
    assert [llm.chat("m", [{"role": "user", "content": str(i)}]) for i in range(4)] == ["k1", "k2", "k3", "k1"]


def test_daily_quota_key_is_skipped_without_sleeping(tmp_path):
    def b(k, n):
        if k == "k1":
            raise _Err(429, "429 RESOURCE_EXHAUSTED. Please retry in 17957s.")
        return {"text": k, "usage": {}}
    llm, used, clk = _pool_llm(tmp_path, ["k1", "k2"], b)
    assert llm.chat("m", [{"role": "user", "content": "a"}]) == "k2"
    assert llm.chat("m", [{"role": "user", "content": "b"}]) == "k2"     # k1 đang nghỉ, không thử lại
    assert used == ["k1", "k2", "k2"] and clk.slept == []


def test_403_key_removed_and_all_dead_raises(tmp_path):
    def b(k, n):
        raise _Err(403, "403 PERMISSION_DENIED. The Gemini API free tier is not available for this project.")
    llm, used, _ = _pool_llm(tmp_path, ["k1", "k2"], b)
    with pytest.raises(RuntimeError, match="không dùng được"):
        llm.chat("m", [{"role": "user", "content": "x"}])
    assert used == ["k1", "k2"]


def test_sleeps_only_when_every_key_rests(tmp_path):
    def b(k, n):
        if n <= 2:
            raise _Err(429, "429 RESOURCE_EXHAUSTED. Please retry in 29s.")
        return {"text": k, "usage": {}}
    llm, used, clk = _pool_llm(tmp_path, ["k1", "k2"], b)
    assert llm.chat("m", [{"role": "user", "content": "x"}]) == "k1"
    assert len(clk.slept) == 1 and 29 <= clk.slept[0] <= 31


def test_per_key_rpm_multiplies_throughput(tmp_path):
    llm, used, clk = _pool_llm(tmp_path, ["k1", "k2"], lambda k, n: {"text": k, "usage": {}}, rpm=2)
    for i in range(4):
        llm.chat("m", [{"role": "user", "content": str(i)}])
    assert clk.slept == [] and sorted(used) == ["k1", "k1", "k2", "k2"]   # 4 lời gọi/phút với 2 key x rpm 2
    llm.chat("m", [{"role": "user", "content": "5"}])
    assert len(clk.slept) == 1                                             # lời gọi thứ 5 phải chờ


def test_load_keys_from_file_and_env(tmp_path, monkeypatch):
    from harness.llm import load_keys
    f = tmp_path / "keys.txt"
    f.write_text("# ghi chú\nAIzaA\n\nAIzaB  # key 2\nAIzaA\n", encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.setenv("MEMGATE_KEYS_FILE", str(f))
    assert load_keys("gemini") == ["AIzaA", "AIzaB"]
    monkeypatch.setenv("GEMINI_API_KEYS", "x1, x2")
    assert load_keys("gemini") == ["x1", "x2"]
    monkeypatch.delenv("GEMINI_API_KEYS")
    monkeypatch.setenv("MEMGATE_KEYS_FILE", str(tmp_path / "khong_co.txt"))
    assert load_keys("gemini") is None
