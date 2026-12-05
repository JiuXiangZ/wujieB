import io, json

SP = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = {}
for l in io.open(SP, encoding="utf-8", errors="replace"):
    if l.strip():
        r = json.loads(l)
        rows[r["step"]] = r

def key(st):
    a = rows[st]["after"]
    ch = a.get("crosshair_hit") or {}
    o = a.get("orientation") or {}
    p = a.get("position") or [0, 0, 0]
    return (tuple(rows[st].get("action") or []), round(p[0], 1), round(p[1], 1), round(p[2], 1),
            round(a.get("health") or 0, 1), ch.get("block_name"), round(ch.get("block_distance") or 0, 2),
            int(o.get("yaw") or 0), int(o.get("pitch") or 0))

print("RLE 480..890 of (action,x,y,z,hp,crosshair,yaw,pitch)")
start = 480
prev = key(start)
cnt = 1
for st in range(481, 891):
    k = key(st)
    if k == prev:
        cnt += 1
    else:
        print(f"{start:5d}..{st-1:5d} x{cnt:4d} {prev}")
        start, prev, cnt = st, k, 1
print(f"{start:5d}..  890 x{cnt:4d} {prev}")
