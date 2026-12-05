import io, json

SP = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = {}
for l in io.open(SP, encoding="utf-8", errors="replace"):
    if l.strip():
        r = json.loads(l)
        rows[r["step"]] = r

for st in range(234, 262):
    r = rows[st]
    a = r["after"]
    ch = a.get("crosshair_hit") or {}
    o = a.get("orientation") or {}
    p = a.get("position") or [0, 0, 0]
    print(f"{st:4d} a={r.get('action')} pos=({p[0]:.2f},{p[1]:.2f},{p[2]:.2f}) "
          f"eye_y={p[1]+1.62:.2f} yaw={o.get('yaw'):.0f} pitch={o.get('pitch'):.0f} "
          f"cx={ch.get('block_name')}@{(ch.get('block_distance') or 0):.2f} "
          f"cell=({ch.get('traced_block_x')},{ch.get('traced_block_y')},{ch.get('traced_block_z')})")
