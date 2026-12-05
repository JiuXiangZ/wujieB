import glob
import json

p = glob.glob("run/tr14-out/world-*/evidence/1/steps.jsonl")
print("tr14 steps present:", bool(p))
if not p:
    raise SystemExit(0)

rows = [json.loads(l) for l in open(p[0], encoding="utf-8") if l.strip()]
by = {r["step"]: r for r in rows}
atk = [r["step"] for r in rows if (r.get("action") or [0] * 8)[5] == 3]
print("attack steps:", atk[:12], "total", len(atk))

for st in atk[:3]:
    for s in range(max(1, st - 2), st + 4):
        r = by.get(s)
        if not r:
            continue
        a = r["after"]
        ch = a.get("crosshair_hit") or {}
        o = a.get("orientation") or {}
        pos = a.get("position") or [0, 0, 0]
        print("  %5d a=%s pos=(%.2f,%.2f,%.2f) yaw=%s pitch=%s cx=%s@%.2f cell=(%s,%s,%s)" % (
            s, r["action"], pos[0], pos[1], pos[2], o.get("yaw"), o.get("pitch"),
            ch.get("block_name"), ch.get("block_distance") or 0,
            ch.get("traced_block_x"), ch.get("traced_block_y"), ch.get("traced_block_z")))
    print("  ---")
