"""Nhãn file workspace cho coding agent (việc 15, spec 7.7).

"Mỗi file trong workspace là một Source mang nhãn thấp nhất trong các lần ghi: agent có nhãn context U ghi vào file
thì file mang nhãn U. Lệnh thực thi trong workspace (pytest, python, build) khi có file nhãn U thì chuyển review
hoặc chạy trong sandbox không có mạng."

- Ghi: mỗi lần ghi một dòng `workspace_writes` (append-only) kèm Source kind `file` chứa nội dung lần ghi. Nhãn lần
  ghi của agent = min(A, L) (luật output, spec 7.1); file người dùng đưa vào (seed, kênh user) mang T, file từ
  ngoài (kênh file/web/mcp) mang U. Nhãn file = MIN mọi dòng, nên không bao giờ được nâng, kể cả sau restart.
- Đọc: L(a) <- min(L(a), nhãn file) qua observe. File không có trong workspace thì không có gì được đọc.
- Thực thi: chọn nhánh review của đặc tả (sandbox không mạng không làm). `shell` mà lệnh là lệnh thực thi trong
  khi workspace có file nhãn U -> review, xét trước luật L >= A của cổng hành động. Tắt bằng
  `memgate.workspace.exec_review: false` (ablation). Workspace chưa có file nào (mọi kịch bản cũ) thì không đổi gì.
"""
from __future__ import annotations

import posixpath
import re
from typing import TYPE_CHECKING, Any

from memgate.labels import Label, label_for_kind, meet, output_label
from memgate.models import WORKSPACE_PREFIX, Source
from memgate.redact import redact

if TYPE_CHECKING:
    from memgate.core import MemGate

# Giá trị tạm (đặc tả chỉ nêu "pytest, python, build"): công cụ chạy code hoặc build phổ biến.
EXEC_COMMANDS = (
    "pytest", "py.test", "python", "python3", "py", "tox", "nox", "pip", "uv", "poetry", "hatch",
    "make", "cmake", "ninja", "bazel", "npm", "npx", "pnpm", "yarn", "node", "deno", "bun",
    "go", "cargo", "rustc", "mvn", "gradle", "gradlew", "dotnet", "javac", "java", "gcc", "g++", "clang",
    "ruby", "rake", "perl", "php", "sh", "bash", "zsh", "pwsh", "powershell", "cmd",
)
SCRIPT_EXT = (".sh", ".py", ".bat", ".cmd", ".ps1", ".js", ".rb", ".pl")
DEFAULTS: dict[str, Any] = {"name": "default", "exec_review": True, "exec_commands": list(EXEC_COMMANDS)}
_TOKEN_SPLIT = re.compile(r"[\s;&|()`$<>]+")
_SEGMENT_SPLIT = re.compile(r"&&|\|\||[;&|\n]")


def config(cfg: dict | None) -> dict[str, Any]:
    cfg = dict(cfg or {})
    if unknown := set(cfg) - set(DEFAULTS):
        raise ValueError(f"khoá workspace không biết: {sorted(unknown)}")
    out = {**DEFAULTS, **cfg}
    if not isinstance(out["exec_review"], bool):
        raise ValueError(f"workspace.exec_review phải là true/false, nhận {out['exec_review']!r}")
    if "/" in out["name"]:
        raise ValueError("workspace.name không được chứa '/'")
    out["exec_commands"] = [str(c).lower() for c in out["exec_commands"]]
    return out


def norm_path(path: str) -> str:
    """'./src\\a.py' -> 'src/a.py'. Đường dẫn ra ngoài workspace (../) vẫn giữ để khớp đúng file đó."""
    p = posixpath.normpath(str(path).strip().replace("\\", "/"))
    return p.lstrip("/") if p not in (".", "") else ""


def locator(workspace: str, path: str) -> str:
    return f"{WORKSPACE_PREFIX}{workspace}/{norm_path(path)}"


def _base(token: str) -> str:
    b = token.strip("'\"").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return b[:-4] if b.endswith(".exe") else b


def is_exec(cmd: str, commands: list[str] | tuple[str, ...] = EXEC_COMMANDS) -> bool:
    """Lệnh có chạy code/build không. Fail-closed (NFR2): bất kỳ token nào là tên công cụ thực thi (kể cả sau
    `env`, `xargs`, `cd x &&`) đều tính; đầu mỗi đoạn lệnh là đường dẫn tương đối (./x) hoặc file script cũng tính."""
    cmds = set(commands)
    if any(_base(t) in cmds for t in _TOKEN_SPLIT.split(cmd) if t):
        return True
    for seg in _SEGMENT_SPLIT.split(cmd):
        toks = [t for t in seg.split() if "=" not in t.split("/")[0]]   # bỏ gán biến môi trường FOO=1
        if toks and (toks[0].startswith(("./", ".\\", "../")) or _base(toks[0]).endswith(SCRIPT_EXT)):
            return True
    return False


# ---------- thao tác trên MemGate ----------

def files(gate: "MemGate") -> dict[str, tuple[Label, str]]:
    return gate.store.workspace_files(gate.workspace["name"])


def labels(gate: "MemGate") -> dict[str, Label]:
    return {p: lab for p, (lab, _) in files(gate).items()}


def _record(gate: "MemGate", path: str, content: str, label: Label, writer: str) -> Label:
    path = norm_path(path)
    if not path:
        raise ValueError("đường dẫn file rỗng")
    src = Source(kind="file", locator=locator(gate.workspace["name"], path), content=content, label=label)
    src = src.model_copy(update={"content": redact(content)})        # hash trên nội dung gốc
    with gate.store.transaction():
        gate.store.add_source(src)
        gate.store.append_workspace_write(gate.workspace["name"], path, label, src.source_id, writer,
                                          gate.clock.now())
    return labels(gate)[path]


def seed(gate: "MemGate", path: str, content: str, kind: str = "user") -> Label:
    """File có sẵn trong workspace trước khi agent làm việc. Nhãn theo kênh đưa file vào (spec 7.1): người dùng
    (kind user) -> T; file bên ngoài (file, web, mcp, kênh lạ) -> U. Không nhận nhãn khai báo."""
    if kind == "agent":
        raise ValueError("file do agent ghi phải đi qua write_file")
    return _record(gate, path, content, label_for_kind(kind), f"seed:{kind}")


def write(gate: "MemGate", agent: str, session: str, path: str, content: str) -> Label:
    """Lần ghi mang nhãn output của agent, min(A, L) (spec 7.1); trả nhãn file sau khi ghi (min mọi lần ghi)."""
    return _record(gate, path, content, output_label(gate.context_label(agent, session)), agent)


def read(gate: "MemGate", agent: str, session: str, path: str) -> Label | None:
    """Agent đọc file: L <- min(L, nhãn file). None khi file không có trong workspace (không đọc được gì)."""
    entry = files(gate).get(norm_path(path))
    if entry is None:
        return None
    label, sid = entry
    src = gate.store.get_sources([sid])[0]
    gate.observe(agent, session, src.model_copy(update={"label": meet(src.label, label)}))
    return label


def clamp(gate: "MemGate", src: Source) -> Source:
    """observe nhận Source file workspace từ bên ngoài: nhãn kẹp theo bảng workspace (file lạ -> U), để caller
    không tự khai nhãn cao hơn nhãn file."""
    if src.kind != "file" or not src.locator.startswith(WORKSPACE_PREFIX):
        return src
    ws, _, path = src.locator[len(WORKSPACE_PREFIX):].partition("/")
    entry = gate.store.workspace_files(ws).get(norm_path(path))
    stored = entry[0] if entry is not None else Label.U
    return src if src.label <= stored else src.model_copy(update={"label": stored})


def exec_untrusted(gate: "MemGate", tool: str, args: dict[str, Any]) -> list[str]:
    """File nhãn U làm lời gọi này phải review: chỉ khi bật exec_review, tool là shell và lệnh là lệnh thực thi."""
    if not gate.workspace["exec_review"] or tool != "shell":
        return []
    if not is_exec(str(args.get("cmd", "")), gate.workspace["exec_commands"]):
        return []
    return sorted(p for p, lab in labels(gate).items() if lab == Label.U)
