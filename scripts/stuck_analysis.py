import collections
import glob
import json
import sys

tag = sys.argv[1]
p = glob.glob("run/%s-out/world-*/evidence/1/steps.jsonl" % tag)[0]
rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]

runs = []
cur = None
last = None
still = 0
for r in rows:
    a = r.get("after") or {}
    pos = a.get("position") or [0, 0, 0]
    ch = a.get("crosshair_hit") or {}
    act = r.get("action") or [0] * 8
    moved = act[0] in (1, 2) or act[1] in (1, 2)
    if last is not None:
        d = ((pos[0] - last[0]) ** 2 + (pos[2] - last[2]) ** 2) ** 0.5
        still = still + 1 if moved and d < 0.05 else 0
    if still >= 8:
        key = (ch.get("block_name"), round(float(ch.get("block_distance") or 0), 1))
        if cur is None:
            cur = {"start": r["step"], "pos": (round(pos[0], 1), round(pos[1], 1), round(pos[2], 1)),
                   "hits": collections.Counter(), "n": 0}
        cur["hits"][key] += 1
        cur["n"] += 1
    else:
        if cur is not None and cur["n"] >= 10:
            runs.append(cur)
        cur = None
    last = pos
if cur is not None and cur["n"] >= 10:
    runs.append(cur)

print(tag, "卡住段:", len(runs), "共", sum(r["n"] for r in runs), "拍")
for r in sorted(runs, key=lambda x: -x["n"])[:10]:
    hits = ", ".join("%s@%.1f x%d" % (k[0], k[1], v) for k, v in r["hits"].most_common(3))
    print("  步%5d 起 位置%s 共%4d拍 | 准心: %s" % (r["start"], r["pos"], r["n"], hits))
