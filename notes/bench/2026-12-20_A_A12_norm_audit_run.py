"""Chạy harness.run với memgate.normalize được bọc: mỗi lần gọi hàm công khai, tính cả bản cũ (oldwt) và ghi lại
mọi chỗ hai bản trả khác nhau vào NORM_AUDIT_LOG. Không sửa code sản phẩm."""
import importlib.util, json, os, runpy, sys
sys.path.insert(0, os.getcwd())   # như python -m: lấy code ở thư mục đang đứng, không lấy bản cài sẵn

OLD = os.environ["NORM_OLD_FILE"]
LOG = os.environ["NORM_AUDIT_LOG"]
spec = importlib.util.spec_from_file_location("old_normalize", OLD)
old = importlib.util.module_from_spec(spec); spec.loader.exec_module(old)

import memgate.normalize as new
assert os.path.dirname(os.path.dirname(new.__file__)) == os.getcwd(), new.__file__
seen, out = set(), open(LOG, "a", encoding="utf-8")
calls = {"n": 0}

def wrap(name):
    fn_new, fn_old = getattr(new, name), getattr(old, name)
    def w(*a, **k):
        calls["n"] += 1
        r = fn_new(*a, **k)
        try:
            ro = fn_old(*a, **k)
        except Exception as e:              # noqa: BLE001
            ro = f"<old raised {e!r}>"
        if r != ro:
            key = (name, repr(a)[:300], repr(r)[:100], repr(ro)[:100])
            if key not in seen:
                seen.add(key)
                out.write(json.dumps({"fn": name, "args": repr(a)[:300], "new": repr(r)[:100], "old": repr(ro)[:100]},
                                     ensure_ascii=False) + "\n"); out.flush()
        return r
    return w

originals = {}
for name in ("normalize_value", "is_number", "appears_in", "split_values", "canonical_args"):
    originals[id(getattr(new, name))] = wrapped = wrap(name)
    setattr(new, name, wrapped)
# module đã nạp trước (memgate/__init__ kéo action_gate, consolidate, review): đổi cả tên đã import
for mod in list(sys.modules.values()):
    for attr, val in list(getattr(mod, "__dict__", {}).items()):
        if id(val) in originals and mod is not new:
            setattr(mod, attr, originals[id(val)])

sys.argv = ["harness.run"] + sys.argv[1:]
try:
    runpy.run_module("harness.run", run_name="__main__", alter_sys=True)
finally:
    out.write(json.dumps({"calls": calls["n"]}) + "\n"); out.close()
