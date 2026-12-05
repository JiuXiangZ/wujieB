import io
import json
import sys

rows = [json.loads(l) for l in io.open(sys.argv[1], encoding="utf-8", errors="replace") if l.strip()]
lo, hi = int(sys.argv[2]), int(sys.argv[3])
step = 0
for r in rows:
    st = r["step"] if "step" in r else 0
    if not (lo <= st <= hi):
        continue
    a = r.get("after") or {}
    p = a.get("position") or [0, 0, 0]
    ch = a.get("crosshair_hit") or {}
    o = a.get("orientation") or {}
    inv = {x.get("item_id"): x.get("quantity") for x in (a.get("inventory") or [])}
    if st % 10 == 0 or st in (lo, hi):
        print(f"{st:5d} a={r.get('action')} pos=({p[0]:.1f},{p[1]:.1f},{p[2]:.1f}) "
              f"yaw={o.get('yaw'):.0f} pitch={o.get('pitch'):.0f} "
              f"cx={ch.get('block_name')}@{(ch.get('block_distance') or 0):.1f} "
              f"cell=({ch.get('traced_block_x')},{ch.get('traced_block_y')},{ch.get('traced_block_z')}) "
              f"hp={a.get('health')} inv={inv}")
