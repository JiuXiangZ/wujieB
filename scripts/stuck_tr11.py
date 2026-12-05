import glob
import io
import json
import sys

# 1) tr11 卡住点：从 steps.jsonl 找"连续 10 拍水平位移 < 0.3 格"的段
p = glob.glob(sys.argv[1])[0]
rows = [json.loads(l) for l in io.open(p, encoding="utf-8", errors="replace") if l.strip()]
print("steps:", len(rows))
runs = []
cur = None
last = None
still = 0
for r in rows:
    a = r.get("after") or {}
    pos = a.get("position") or [0, 0, 0]
    st = r.get("step")
    if last is not None:
        d = ((pos[0] - last[0]) ** 2 + (pos[2] - last[2]) ** 2) ** 0.5
        still = still + 1 if d < 0.05 else 0
    if still >= 8:
        cell = (int(pos[0] // 1), int(pos[1] // 1), int(pos[2] // 1))
        if cur is None:
            cur = [st, cell, 0]
        cur[2] += 1
    else:
        if cur is not None and cur[2] >= 12:
            runs.append(cur)
        cur = None
    last = pos
if cur is not None and cur[2] >= 12:
    runs.append(cur)
print("卡住段（连续≥8 拍几乎不动，段长≥12）:", len(runs))
agg = {}
for (st, cell, n) in runs:
    agg.setdefault(cell, []).append((st, n))
for cell, v in sorted(agg.items(), key=lambda kv: -sum(x[1] for x in kv[1]))[:12]:
    print(f"  格 {cell}: {len(v)} 次, 共 {sum(x[1] for x in v)} 拍, 起始步 {[x[0] for x in v][:6]}")
