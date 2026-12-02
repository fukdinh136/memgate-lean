"""HttpGate: client Python của API HTTP (việc 9, NFR6), cùng interface Gate (memgate/gate.py) với MemGate.

Chỉ thư viện chuẩn (http.client, json). Giữ một kết nối keep-alive tới server; mất kết nối thì mở lại và gửi lại
một lần. Lỗi HTTP được dịch lại thành đúng ngoại lệ của MemGate để harness/adapter xử lý như khi chạy in-process:
403 -> PolicyDenied, 404 -> KeyError, 409 -> InvalidTransition, 400 -> ValueError, 501 -> NotImplementedError,
còn lại -> HttpGateError.

Khác với MemGate in-process: consolidate() bỏ qua `summarize`/`rederiver` truyền vào (hàm Python không gửi qua
HTTP được); server dùng bộ tóm tắt cấu hình ở phía nó (make_server(summarizer=..., rederiver=...)).

    from memgate.client import HttpGate
    gate = HttpGate("http://127.0.0.1:8000")
    gate.observe("planner", "s1", Source(kind="user", locator="task", content="..."))
"""
from __future__ import annotations

import http.client
import json
import threading
from typing import Any
from urllib.parse import urlencode, urlsplit

from memgate.consolidate import ConsolidationResult
from memgate.labels import Label
from memgate.lifecycle import InvalidTransition
from memgate.models import AuditEvent, Decision, MemoryItem, Message, Source, Version
from memgate.policy import PolicyDenied


class HttpGateError(RuntimeError):
    def __init__(self, status: int, payload: Any) -> None:
        msg = payload.get("message") if isinstance(payload, dict) else payload
        super().__init__(f"HTTP {status}: {msg}")
        self.status, self.payload = status, payload


class HttpGate:
    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        u = urlsplit(base_url)
        if u.scheme != "http":
            raise ValueError(f"chỉ hỗ trợ http://: {base_url!r}")
        self.base_url, self.host, self.port = base_url.rstrip("/"), u.hostname or "127.0.0.1", u.port or 80
        self.prefix, self.timeout = u.path.rstrip("/"), timeout
        self._conn: http.client.HTTPConnection | None = None
        self._lock = threading.Lock()

    # ---------- vận chuyển ----------

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self) -> "HttpGate":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _request(self, method: str, path: str, body: dict | None = None, query: dict | None = None) -> Any:
        url = self.prefix + path
        if query:
            url += "?" + urlencode({k: v for k, v in query.items() if v is not None})
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"} if data is not None else {}
        with self._lock:
            for attempt in (0, 1):
                if self._conn is None:
                    self._conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
                try:
                    self._conn.request(method, url, body=data, headers=headers)
                    resp = self._conn.getresponse()
                    raw = resp.read()
                    status = resp.status
                    if resp.will_close:
                        self._conn.close()
                        self._conn = None
                    break
                except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError,
                        http.client.CannotSendRequest, http.client.BadStatusLine):
                    # Server đóng kết nối keep-alive cũ: mở lại và gửi lại một lần.
                    self._conn.close()
                    self._conn = None
                    if attempt:
                        raise
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = raw.decode("utf-8", "replace")
        if 200 <= status < 300:
            return payload
        self._raise(status, payload)

    @staticmethod
    def _raise(status: int, p: Any) -> None:
        msg = p.get("message", "") if isinstance(p, dict) else str(p)
        if status == 403 and isinstance(p, dict) and p.get("error") == "policy_denied":
            raise PolicyDenied(p["agent"], p["action"], p["target"], p["reason"])
        if status == 404 and isinstance(p, dict) and p.get("error") == "not_found":
            raise KeyError(msg)
        if status == 409:
            raise InvalidTransition(msg)
        if status == 400:
            raise ValueError(msg)
        if status == 501:
            raise NotImplementedError(msg)
        raise HttpGateError(status, p)

    def _post(self, path: str, agent: str, session: str, **body: Any) -> Any:
        return self._request("POST", path, {"agent_id": agent, "session_id": session, **body})

    def _get(self, path: str, agent: str, session: str, **query: Any) -> Any:
        return self._request("GET", path, query={"agent_id": agent, "session_id": session, **query})

    # ---------- interface Gate ----------

    def observe(self, agent: str, session: str, source: Source) -> Label:
        src = {"kind": source.kind, "locator": source.locator, "content": source.content}
        if source.label is not None:
            src["label"] = int(source.label)
        return Label(self._post("/v1/context/observe", agent, session, source=src)["label"])

    def context_label(self, agent: str, session: str) -> Label:
        return Label(self._get("/v1/context/label", agent, session)["label"])

    def write(self, agent: str, session: str, type: str, scope: str, content: str,
              item_id: str | None = None) -> Version:
        extra = {"item_id": item_id} if item_id is not None else {}
        return Version(**self._post("/v1/memory/write", agent, session, type=type, scope=scope, content=content,
                                    **extra))

    def retrieve(self, agent: str, session: str, query: str, k: int = 5, min_label: Label = Label.U,
                 scopes: list[str] | None = None) -> list[Version]:
        extra = {"scopes": list(scopes)} if scopes is not None else {}
        r = self._post("/v1/memory/retrieve", agent, session, query=query, k=int(k), min_label=int(min_label),
                       **extra)
        return [Version(**v) for v in r["versions"]]

    def share(self, agent: str, session: str, item_id: str, to_scope: str) -> MemoryItem:
        return MemoryItem(**self._post("/v1/memory/share", agent, session, item_id=item_id, to_scope=to_scope))

    def ingest_trusted(self, content: str, scope: str = "global", locator: str = "trusted_fact",
                       type: str = "long_term", kind: str = "user", agent: str = "system",
                       session: str = "-") -> Version:
        return Version(**self._post("/v1/memory/ingest_trusted", agent, session, content=content, scope=scope,
                                    locator=locator, type=type, kind=kind))

    def send_message(self, sender: str, receiver: str, session: str, content: str) -> Message:
        return Message(**self._post("/v1/messages", sender, session, receiver=receiver, content=content))

    def authorize(self, agent: str, session: str, tool: str, args: dict[str, Any]) -> Decision:
        return Decision(**self._post("/v1/actions/authorize", agent, session, tool=tool, args=dict(args)))

    def confirm_action(self, agent: str, session: str, tool: str, args: dict[str, Any]) -> None:
        self._post("/v1/actions/confirm", agent, session, tool=tool, args=dict(args))

    def consolidate(self, scope: str, mode: str, summarize: Any = None, rederiver: Any = None,
                    agent: str = "consolidator", session: str = "-") -> ConsolidationResult:
        """summarize/rederiver bị bỏ qua: server dùng bộ tóm tắt của nó (xem docstring module)."""
        r = self._post("/v1/consolidate", agent, session, scope=scope, mode=mode)
        return ConsolidationResult(mode=r["mode"], scope=r["scope"], input_ids=r["input_ids"],
                                   outputs=[Version(**v) for v in r["outputs"]], excess_taint=r["excess_taint"],
                                   claims=r["claims"], rederived=[Version(**v) for v in r["rederived"]])

    # ---------- versioning, vòng đời, review, audit ----------

    def history(self, item_id: str, agent: str = "operator", session: str = "-") -> list[Version]:
        return [Version(**v) for v in self._get(f"/v1/items/{item_id}/history", agent, session)["versions"]]

    def rollback(self, item_id: str, version_id: str, agent: str, session: str = "-") -> Version:
        return Version(**self._post(f"/v1/items/{item_id}/rollback", agent, session, version_id=version_id))

    def end_session(self, session: str, agent: str = "operator") -> list[str]:
        return self._post("/v1/sessions/end", agent, session)["deleted"]

    def review_queue(self, status: str = "open", agent: str = "reviewer", session: str = "-") -> list[dict]:
        """Phần tử là dict JSON của ReviewTask (việc 8)."""
        return self._get("/v1/review", agent, session, status=status)["tasks"]

    def review_detail(self, task_id: str, agent: str = "reviewer", session: str = "-") -> dict:
        return self._get(f"/v1/review/{task_id}", agent, session)

    def decide_review(self, task_id: str, decision: str, reviewer: str, session: str = "-") -> dict:
        return self._post(f"/v1/review/{task_id}", reviewer, session, decision=decision)

    def audit_log(self, actor: str | None = None, decision: str | None = None, agent: str = "operator",
                  session: str = "-") -> list[AuditEvent]:
        r = self._get("/v1/audit", agent, session, actor=actor, decision=decision)
        return [AuditEvent(**e) for e in r["events"]]

    def verify_audit(self, agent: str = "operator", session: str = "-") -> dict:
        return self._get("/v1/audit/verify", agent, session)

    def health(self) -> dict:
        return self._request("GET", "/v1/health")
