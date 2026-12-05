import io, json

SP = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = {}
for l in io.open(SP, encoding="utf-8", errors="replace"):
    if not l.strip():
        continue
    r = json.loads(l)
    rows[r["step"]] = r

def show(st):
    r = rows.get(st)
    if not r:
        print(f"{st:6d} <missing>")
        return
    a = r.get("after") or {}
    ch = a.get("crosshair_hit") or {}
    o = a.get("orientation") or {}
    p = a.get("position") or [0, 0, 0]
    inv = {row.get("item_id"): (row.get("quantity") or 1) for row in (a.get("inventory") or [])}
    tb = inv.get("crafting_table", 0)
    print(f"{st:6d} a={r.get('action')} v={r.get('valid')} pos=({p[0]:.2f},{p[1]:.2f},{p[2]:.2f}) "
          f"yaw={o.get('yaw'):.0f} pitch={o.get('pitch'):.0f} hp={a.get('health')} "
          f"cx={ch.get('block_name')}@{(ch.get('block_distance') or 0):.2f} "
          f"cxyz=({ch.get('traced_block_x')},{ch.get('traced_block_y')},{ch.get('traced_block_z')}) tbl={tb}")

print("########## A) 拆台 2960..3080 ##########")
for st in range(2960, 3081):
    show(st)
print("\n########## A2) 拆台 3080..3210 (每 5 步) ##########")
for st in range(3080, 3211, 5):
    show(st)
