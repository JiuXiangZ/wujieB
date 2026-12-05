import io, json

SP = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = {}
for l in io.open(SP, encoding="utf-8", errors="replace"):
    if l.strip():
        r = json.loads(l)
        rows[r["step"]] = r

def key(st):
    r = rows[st]
    a = r["after"]
    ch = a.get("crosshair_hit") or {}
    o = a.get("orientation") or {}
    return (tuple(r.get("action") or []), ch.get("block_name"), round(ch.get("block_distance") or 0, 2),
            int(o.get("yaw") or 0), int(o.get("pitch") or 0),
            round((a.get("position") or [0,0,0])[0], 2), round((a.get("position") or [0,0,0])[2], 2))

print("step | run-length of (action, crosshair, dist, yaw, pitch, x, z)  2960..3210")
start = 2960
prev = key(start)
count = 1
for st in range(2961, 3211):
    k = key(st)
    if k == prev:
        count += 1
    else:
        print(f"{start:6d}..{st-1:6d} x{count:4d}  {prev}")
        start, prev, count = st, k, 1
print(f"{start:6d}..{3210:6d} x{count:4d}  {prev}")
