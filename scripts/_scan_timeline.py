# -*- coding: utf-8 -*-
"""只读扫描 run/ 下所有 result.json → run/_timeline.json
字段：世界名 / 日期 / 目标 / 是否达成（objectives 全部完成）/ 步数 / 调用
"""
import json, os, glob, datetime
from collections import Counter

ROOT = r"E:\Competition\AI edgeless cup\B\run"
rows = []

for p in glob.glob(os.path.join(ROOT, "**", "result.json"), recursive=True):
    world = os.path.basename(os.path.dirname(p))
    dte = datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d")
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception:
        rows.append({"w": world, "d": dte, "ok": 0, "goal": "?", "err": 1})
        continue
    eps = d.get("episodes") or [{}]
    e = eps[0]
    m = e.get("metrics") or {}
    obj = e.get("objectives") or []
    done = bool(obj) and all(o.get("completed") for o in obj)
    goal = ",".join(o.get("id", "?") for o in obj) if obj else "?"
    rows.append({
        "w": world, "d": dte,
        "ok": 1 if done else 0,
        "goal": goal,
        "steps": m.get("action_count") or 0,
        "calls": (e.get("api") or {}).get("calls") or 0,
        "ms": sum(1 for o in obj if o.get("completed")),
        "mst": len(obj),
        "status": e.get("status"),
        "term": e.get("termination"),
    })

json.dump({"n": len(rows), "rows": rows}, open(os.path.join(ROOT, "_timeline.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

c = Counter((r["d"], r["ok"]) for r in rows)
print("runs:", len(rows), " 成功:", sum(1 for r in rows if r["ok"]))
for (dte, ok), k in sorted(c.items()):
    print(dte, "成功" if ok else "失败", k)
print("---- 成功局样例 ----")
for r in [r for r in rows if r["ok"]][:12]:
    print(r["d"], r["w"], r["goal"], r["steps"])
