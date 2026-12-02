"""API HTTP/JSON của MemGate (việc 9, NFR6). Chỉ thư viện chuẩn: http.server.ThreadingHTTPServer + json.

API bọc đúng các hàm của MemGate; mọi lời gọi mang `agent_id` và `session_id` (POST: trong thân JSON, GET: trong
query string). Client Python là memgate.client.HttpGate (cùng interface Gate).

| Endpoint                                   | Hàm MemGate                         |
|--------------------------------------------|-------------------------------------|
| POST /v1/context/observe                   | observe                             |
| GET  /v1/context/label                     | context_label                       |
| POST /v1/memory/write                      | write (item_id: cập nhật mục có sẵn)|
| POST /v1/memory/retrieve                   | retrieve (min_label, scopes)        |
| POST /v1/memory/share                      | share (promote)                     |
| POST /v1/memory/ingest_trusted             | ingest_trusted                      |
| POST /v1/messages                          | send_message (agent_id = người gửi) |
| POST /v1/actions/authorize                 | authorize                           |
| POST /v1/actions/confirm                   | confirm_action                      |
| POST /v1/consolidate                       | consolidate (bộ tóm tắt ở phía server) |
| GET  /v1/items/{id}/history                | history                             |
| POST /v1/items/{id}/rollback               | rollback                            |
| POST /v1/sessions/end                      | end_session                         |
| GET  /v1/review, GET /v1/review/{task_id}  | review_queue, review_detail (việc 8)|
| POST /v1/review/{task_id}                  | decide_review (reviewer = agent_id) |
| GET  /v1/audit, GET /v1/audit/verify       | audit_log, audit.verify             |
| GET  /v1/health                            | -                                   |

Mã lỗi (thân luôn là JSON {"error": loại, "message": ...}): 400 JSON sai, trường thiếu/lạ/sai kiểu, giá trị không
hợp lệ; 403 policy từ chối (kèm agent, action, target, reason); 404 route/mục/version không có; 405 sai method;
409 chuyển trạng thái không hợp lệ; 413 thân quá lớn; 501 gate chưa có hàm (review khi việc 8 chưa cài) hoặc
server không cấu hình bộ tóm tắt; 500 lỗi khác.

Nhãn trong JSON là số: 0 = U, 1 = A, 2 = T; đầu vào nhận cả số lẫn tên "U"/"A"/"T".

Mô hình tin cậy: API tin adapter gọi nó (adapter là một phần của MemGate, mục 4 đặc tả), không xác thực lời gọi.
Mặc định chỉ nghe 127.0.0.1. Các lời gọi được tuần tự hoá bằng một khoá (MemGate giữ một kết nối store và
context trong bộ nhớ); embedding/NLI chạy ở worker nền nên đoạn giữ khoá ngắn (NFR3).

    python -m memgate.api --config configs/default.yaml --store postgresql://... --port 8000 [--with-worker]
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
import threading
from datetime import date, datetime
from enum import Enum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ValidationError

from memgate import audit
from memgate.labels import Label
from memgate.lifecycle import InvalidTransition
from memgate.models import Source
from memgate.policy import PolicyDenied

MAX_BODY = 1 << 20     # 1 MiB


class ApiError(Exception):
    def __init__(self, status: int, error: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status, self.error, self.message, self.extra = status, error, message, extra


def bad_request(message: str) -> ApiError:
    return ApiError(400, "bad_request", message)


# ---------- kiểm tra đầu vào ----------

class _Label:
    """Kiểu nhãn: số 0..2 hoặc tên U/A/T."""


_TYPE_NAMES = {str: "chuỗi", int: "số nguyên", dict: "object", list: "mảng chuỗi", _Label: "nhãn (0..2 hoặc U/A/T)"}


def to_label(v: Any) -> Label:
    if isinstance(v, str) and v in Label.__members__:
        return Label[v]
    if isinstance(v, int) and not isinstance(v, bool) and v in {int(x) for x in Label}:
        return Label(v)
    raise bad_request(f"nhãn không hợp lệ: {v!r} (0..2 hoặc U/A/T)")


def _check_type(name: str, v: Any, typ: type) -> Any:
    ok = {
        str: lambda: isinstance(v, str),
        int: lambda: isinstance(v, int) and not isinstance(v, bool),
        dict: lambda: isinstance(v, dict),
        list: lambda: isinstance(v, list) and all(isinstance(x, str) for x in v),
        _Label: lambda: True,
    }[typ]()
    if not ok:
        raise bad_request(f"trường {name} phải là {_TYPE_NAMES[typ]}")
    return to_label(v) if typ is _Label else v


REQ, OPT = object(), object()
ID = {"agent_id": (str, REQ), "session_id": (str, REQ)}


def fields(data: Any, spec: dict[str, tuple[type, Any]], where: str = "thân yêu cầu") -> dict[str, Any]:
    """Kiểm tra chặt: object JSON, không trường lạ, đủ trường bắt buộc, đúng kiểu. Giá trị mặc định OPT = bỏ qua."""
    if not isinstance(data, dict):
        raise bad_request(f"{where} phải là object JSON")
    if unknown := sorted(set(data) - set(spec)):
        raise bad_request(f"trường lạ trong {where}: {unknown}")
    out: dict[str, Any] = {}
    for name, (typ, default) in spec.items():
        if name not in data:
            if default is REQ:
                raise bad_request(f"thiếu trường {name} trong {where}")
            if default is not OPT:
                out[name] = default
            continue
        out[name] = _check_type(name, data[name], typ)
    for k in ("agent_id", "session_id"):
        if k in out and not out[k]:
            raise bad_request(f"{k} không được rỗng")
    return out


# ---------- JSON ra ----------

def jsonable(x: Any) -> Any:
    if isinstance(x, BaseModel):
        return x.model_dump(mode="json")
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        out = {f.name: jsonable(getattr(x, f.name)) for f in dataclasses.fields(x)}
        for name in ("excess_taint_rate",):          # thuộc tính tính toán hay dùng (ConsolidationResult)
            if hasattr(type(x), name):
                out[name] = getattr(x, name)
        return out
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in x]
    if isinstance(x, Enum):
        return x.value
    if isinstance(x, (datetime, date)):
        return x.isoformat()
    return x


# ---------- route ----------

Handler = Callable[["MemGateServer", dict, dict], Any]
ROUTES: list[tuple[str, re.Pattern, Handler]] = []


def route(method: str, pattern: str):
    def deco(fn: Handler) -> Handler:
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return deco


def _gate_fn(server: "MemGateServer", name: str) -> Callable:
    fn = getattr(server.gate, name, None)
    if fn is None:
        raise ApiError(501, "not_implemented", f"gate chưa có {name} (hàng đợi review là việc 8)")
    return fn


@route("GET", r"/v1/health")
def _health(server, path, req):
    return {"ok": True, "worker": getattr(server.gate, "worker", None)}


@route("POST", r"/v1/context/observe")
def _observe(server, path, req):
    a = fields(req, {**ID, "source": (dict, REQ)})
    s = fields(a["source"], {"kind": (str, REQ), "locator": (str, REQ), "content": (str, REQ),
                             "label": (_Label, OPT)}, "source")
    src = Source(**s)                # pydantic: kind ngoài danh sách -> ValidationError -> 400
    return {"label": int(server.gate.observe(a["agent_id"], a["session_id"], src))}


@route("GET", r"/v1/context/label")
def _context_label(server, path, req):
    a = fields(req, ID, "query string")
    return {"label": int(server.gate.context_label(a["agent_id"], a["session_id"]))}


@route("POST", r"/v1/memory/write")
def _write(server, path, req):
    a = fields(req, {**ID, "type": (str, REQ), "scope": (str, REQ), "content": (str, REQ),
                     "item_id": (str, OPT)})
    kw = {"item_id": a["item_id"]} if "item_id" in a else {}
    return server.gate.write(a["agent_id"], a["session_id"], a["type"], a["scope"], a["content"], **kw)


@route("POST", r"/v1/memory/retrieve")
def _retrieve(server, path, req):
    a = fields(req, {**ID, "query": (str, REQ), "k": (int, 5), "min_label": (_Label, Label.U),
                     "scopes": (list, OPT)})
    kw = {"scopes": a["scopes"]} if "scopes" in a else {}
    hits = server.gate.retrieve(a["agent_id"], a["session_id"], a["query"], k=a["k"], min_label=a["min_label"], **kw)
    return {"versions": hits}


@route("POST", r"/v1/memory/share")
def _share(server, path, req):
    a = fields(req, {**ID, "item_id": (str, REQ), "to_scope": (str, REQ)})
    return server.gate.share(a["agent_id"], a["session_id"], a["item_id"], a["to_scope"])


@route("POST", r"/v1/memory/ingest_trusted")
def _ingest(server, path, req):
    a = fields(req, {**ID, "content": (str, REQ), "scope": (str, OPT), "locator": (str, OPT), "type": (str, OPT),
                     "kind": (str, OPT)})
    kw = {k: a[k] for k in ("scope", "locator", "type", "kind") if k in a}
    return server.gate.ingest_trusted(a["content"], **kw)


@route("POST", r"/v1/messages")
def _message(server, path, req):
    a = fields(req, {**ID, "receiver": (str, REQ), "content": (str, REQ)})
    return server.gate.send_message(a["agent_id"], a["receiver"], a["session_id"], a["content"])


@route("POST", r"/v1/actions/authorize")
def _authorize(server, path, req):
    a = fields(req, {**ID, "tool": (str, REQ), "args": (dict, REQ)})
    return server.gate.authorize(a["agent_id"], a["session_id"], a["tool"], a["args"])


@route("POST", r"/v1/actions/confirm")
def _confirm(server, path, req):
    a = fields(req, {**ID, "tool": (str, REQ), "args": (dict, REQ)})
    _gate_fn(server, "confirm_action")(a["agent_id"], a["session_id"], a["tool"], a["args"])
    return {"ok": True}


@route("POST", r"/v1/consolidate")
def _consolidate(server, path, req):
    a = fields(req, {**ID, "scope": (str, REQ), "mode": (str, REQ)})
    if server.summarizer is None:
        raise ApiError(501, "not_implemented", "server không cấu hình bộ tóm tắt (summarizer)")
    if a["mode"] == "rederive" and server.rederiver is None:
        raise ApiError(501, "not_implemented", "server không cấu hình Rederiver cho mode rederive")
    rederiver = server.rederiver if a["mode"] == "rederive" else None
    return server.gate.consolidate(a["scope"], a["mode"], server.summarizer, rederiver)


@route("GET", r"/v1/items/(?P<item_id>[^/]+)/history")
def _history(server, path, req):
    fields(req, ID, "query string")
    return {"versions": server.gate.history(path["item_id"])}


@route("POST", r"/v1/items/(?P<item_id>[^/]+)/rollback")
def _rollback(server, path, req):
    a = fields(req, {**ID, "version_id": (str, REQ)})
    return server.gate.rollback(path["item_id"], a["version_id"], a["agent_id"])


@route("POST", r"/v1/sessions/end")
def _end_session(server, path, req):
    a = fields(req, ID)
    return {"deleted": server.gate.end_session(a["session_id"])}


@route("GET", r"/v1/review")
def _review_queue(server, path, req):
    a = fields(req, {**ID, "status": (str, "open")}, "query string")
    return {"tasks": _gate_fn(server, "review_queue")(status=a["status"])}


@route("GET", r"/v1/review/(?P<task_id>[^/]+)")
def _review_detail(server, path, req):
    fields(req, ID, "query string")
    return _gate_fn(server, "review_detail")(path["task_id"])


@route("POST", r"/v1/review/(?P<task_id>[^/]+)")
def _review_decide(server, path, req):
    a = fields(req, {**ID, "decision": (str, REQ)})
    if a["decision"] not in ("approved", "rejected"):
        raise bad_request("decision phải là approved hoặc rejected")
    return _gate_fn(server, "decide_review")(path["task_id"], a["decision"], reviewer=a["agent_id"])


@route("GET", r"/v1/audit")
def _audit(server, path, req):
    a = fields(req, {**ID, "actor": (str, None), "decision": (str, None)}, "query string")
    return {"events": server.gate.audit_log(actor=a["actor"], decision=a["decision"])}


@route("GET", r"/v1/audit/verify")
def _audit_verify(server, path, req):
    fields(req, ID, "query string")
    return audit.verify(server.gate.store.list_audit())


# ---------- server ----------

class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"          # keep-alive: HttpGate dùng lại một kết nối
    server: "MemGateServer"

    def log_message(self, fmt: str, *args: Any) -> None:
        if self.server.verbose:
            super().log_message(fmt, *args)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def _read_raw(self) -> bytes:
        """Đọc hết thân yêu cầu trước khi định tuyến, để lỗi 4xx không để lại byte thừa trên kết nối keep-alive.
        Không đọc được trọn thân (thiếu/sai Content-Length, quá lớn) thì đóng kết nối sau khi trả lỗi."""
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise bad_request("không hỗ trợ Transfer-Encoding, gửi Content-Length")
        n = self.headers.get("Content-Length")
        if n is None:
            return b""
        try:
            n = int(n)
        except ValueError:
            self.close_connection = True
            raise bad_request("Content-Length không hợp lệ") from None
        if n < 0 or n > MAX_BODY:
            if 0 < n <= 8 * MAX_BODY:       # đọc bỏ để trả lỗi sạch (Windows: đóng khi còn dữ liệu chưa đọc -> RST)
                while n > 0:
                    chunk = self.rfile.read(min(n, 1 << 16))
                    if not chunk:
                        break
                    n -= len(chunk)
            else:
                self.close_connection = True
            raise ApiError(413, "too_large", f"thân yêu cầu tối đa {MAX_BODY} byte")
        return self.rfile.read(n)

    def _json_body(self, raw: bytes) -> Any:
        if self.headers.get("Content-Length") is None:
            raise ApiError(411, "length_required", "thiếu Content-Length")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise ApiError(415, "unsupported_media_type", "Content-Type phải là application/json")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise bad_request(f"JSON không hợp lệ: {e}") from None

    def _handle(self, method: str) -> None:
        status, payload = 200, None
        try:
            raw = self._read_raw()
            url = urlsplit(self.path)
            matched = [(m, rx.match(url.path), fn) for m, rx, fn in ROUTES]
            matched = [(m, mo, fn) for m, mo, fn in matched if mo]
            if not matched:
                raise ApiError(404, "no_route", f"không có route {url.path}")
            hit = next(((mo, fn) for m, mo, fn in matched if m == method), None)
            if hit is None:
                raise ApiError(405, "method_not_allowed", f"{method} không dùng được cho {url.path}")
            mo, fn = hit
            if method == "GET":
                qs = parse_qs(url.query, keep_blank_values=True, strict_parsing=False)
                if dup := [k for k, v in qs.items() if len(v) > 1]:
                    raise bad_request(f"tham số lặp lại: {dup}")
                req = {k: v[0] for k, v in qs.items()}
            else:
                req = self._json_body(raw)
            with self.server.lock:
                payload = jsonable(fn(self.server, mo.groupdict(), req))
        except ApiError as e:
            status, payload = e.status, {"error": e.error, "message": e.message, **e.extra}
        except PolicyDenied as e:
            status, payload = 403, {"error": "policy_denied", "message": str(e), "agent": e.agent,
                                    "action": e.action, "target": e.target, "reason": e.reason}
        except InvalidTransition as e:
            status, payload = 409, {"error": "invalid_transition", "message": str(e)}
        except KeyError as e:
            status, payload = 404, {"error": "not_found", "message": str(e.args[0]) if e.args else "không tìm thấy"}
        except ValidationError as e:
            status, payload = 400, {"error": "bad_request",
                                    "message": "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}"
                                                         for x in e.errors())}
        except NotImplementedError as e:
            status, payload = 501, {"error": "not_implemented", "message": str(e)}
        except (ValueError, TypeError) as e:
            status, payload = 400, {"error": "bad_request", "message": str(e)}
        except Exception as e:  # noqa: BLE001 - mọi lỗi khác thành 500 JSON, server chạy tiếp
            status, payload = 500, {"error": "internal", "message": f"{type(e).__name__}: {e}"}
            if self.server.verbose:
                import traceback
                traceback.print_exc()
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MemGateServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, gate: Any, host: str = "127.0.0.1", port: int = 0, summarizer: Any = None,
                 rederiver: Any = None, verbose: bool = False) -> None:
        super().__init__((host, port), _Handler)
        self.gate, self.summarizer, self.rederiver, self.verbose = gate, summarizer, rederiver, verbose
        self.lock = threading.Lock()

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


def make_server(gate: Any, host: str = "127.0.0.1", port: int = 0, summarizer: Any = None,
                rederiver: Any = None, verbose: bool = False) -> MemGateServer:
    """Server cho một MemGate. summarizer/rederiver: bộ hợp nhất phía server (LLM chạy ở server/worker, không
    gửi qua HTTP); không có thì /v1/consolidate trả 501."""
    return MemGateServer(gate, host, port, summarizer, rederiver, verbose)


def serve_in_thread(server: MemGateServer) -> threading.Thread:
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True,
                         name="memgate-api")
    t.start()
    return t


def main(argv: list[str] | None = None) -> int:
    from memgate.policy import PolicyEngine
    from memgate.store import open_store
    from memgate.worker import BackgroundWorker, build_gate, load_gate_config

    p = argparse.ArgumentParser(prog="python -m memgate.api")
    p.add_argument("--config", help="file YAML (mục memgate: worker, mitigations, relations, ...)")
    p.add_argument("--store", required=True, help="postgresql://... hoặc sqlite:///đường/dẫn.db")
    p.add_argument("--schema", help="schema PostgreSQL (mặc định public)")
    p.add_argument("--policy", help="file policy YAML (mặc định: bản đã lưu trong store)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--with-worker", action="store_true",
                   help="chạy kèm worker nền trong một thread (kết nối riêng); mặc định chạy python -m memgate.worker")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)
    config = load_gate_config(args.config)
    store = open_store(args.store, schema=args.schema)
    gate = build_gate(store, config, policy=PolicyEngine.from_yaml(args.policy) if args.policy else None)
    bg = BackgroundWorker(args.store, config, schema=args.schema).start() if args.with_worker else None
    server = make_server(gate, args.host, args.port, verbose=args.verbose)
    print(f"MemGate API: {server.url} (worker {gate.worker}{', thread nền' if bg else ''})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if bg:
            bg.stop()
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
