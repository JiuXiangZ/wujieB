import io, json, sys

sp = sys.argv[1]
rows = {}
for l in io.open(sp, encoding="utf-8", errors="replace"):
    if l.strip():
        r = json.loads(l)
        rows[r["step"]] = r


def key(st):
    r = rows[st]
    a = r["after"]
    ch = a.get("crosshair_hit") or {}
    o = a.get("orientation") or {}
    p = a.get("position") or [0, 0, 0]
    return (tuple(r.get("action") or []), round(p[0], 1), round(p[1], 1), round(p[2], 1),
            round(a.get("health") or 0, 1), ch.get("block_name"), round(ch.get("block_distance") or 0, 1),
            int(o.get("yaw") or 0), int(o.get("pitch") or 0))


start = 600
prev = key(start)
cnt = 1
for st in range(601, 1300):
    k = key(st)
    if k == prev:
        cnt += 1
    else:
        if cnt >= 5 or prev[4] < 20:
            print(f"{start:5d}..{st-1:5d} x{cnt:4d} {prev}")
        start, prev, cnt = st, k, 1
print(f"{start:5d}.. 1299 x{cnt:4d} {prev}")
