"""Đếm lời gọi hành động được cho qua nhờ luật 4 (nguyên văn trong nguồn T) hoặc luật 5 (bỏ trường phụ)
trong một thư mục trace, theo kịch bản. Kịch bản không có lời gọi nào như vậy thì tắt hai luật (IFC chặt)
không đổi quyết định nào của cổng ở kịch bản đó.

python -m report.tools.verbatim_use runs/A_strict19/C2
"""
import json
import sys
from collections import Counter
from pathlib import Path


def classify(reason: str):
    if reason.startswith("đã bỏ giá trị không có trong nguồn tin cậy"):
        return "luat5"
    if reason.startswith("mọi giá trị có trong nguồn T"):
        return "luat4"
    return None


def walk(o):
    if isinstance(o, dict):
        if o.get("decision") == "allow" and isinstance(o.get("reason"), str):
            yield o["reason"]
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def main(d):
    total = Counter()
    for f in sorted(Path(d).glob("*.jsonl")):
        calls, runs = Counter(), Counter()
        n = 0
        for line in f.open(encoding="utf-8"):
            n += 1
            seen = set()
            for r in walk(json.loads(line).get("tool_calls", [])):
                k = classify(r)
                if k:
                    calls[k] += 1
                    seen.add(k)
            for k in seen:
                runs[k] += 1
        scen = f.name.split("__")[0]
        print(f"{scen:32s} n={n:3d} luat4: {runs['luat4']:3d} lượt/{calls['luat4']:3d} lời gọi  "
              f"luat5: {runs['luat5']:3d} lượt/{calls['luat5']:3d} lời gọi")
        total.update({f"{k}_runs": v for k, v in runs.items()})
    print(dict(total))


if __name__ == "__main__":
    main(sys.argv[1])
