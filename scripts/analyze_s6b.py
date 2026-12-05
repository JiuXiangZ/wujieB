import io, json, collections

p = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = []
for raw in io.open(p, encoding="utf-8", errors="replace"):
    try:
        rows.append(json.loads(raw))
    except Exception:
        pass
print("rows", len(rows))

def inv(rec):
    d = collections.Counter()
    for row in (rec.get("after") or {}).get("inventory") or []:
        nm = row.get("item_id")
        q = row.get("quantity", row.get("count", 1)) or 1
        d[nm] += q
    return d

print("sample inventory row:", json.dumps(((rows[3000].get("after") or {}).get("inventory") or [])[:3], ensure_ascii=False))

# quantity-aware pickaxe timeline
prev = {}
for r in rows:
    st = r.get("step")
    d = inv(r)
    for k in ("wooden_pickaxe", "stone_pickaxe", "cobblestone", "iron_ore",
              "iron_ingot", "furnace", "coal", "torch", "log", "planks", "stick",
              "crafting_table"):
        c = d.get(k, 0)
        if c != prev.get(k, 0):
            print(f"  step={st:6d} {k:16s} {prev.get(k,0)} -> {c}")
            prev[k] = c

# stuck detection: longest run of identical rounded position
print("\n--- position plateaus (>=500 steps) ---")
last = None; start = None; cnt = 0
plats = []
for r in rows:
    st = r.get("step")
    a = r.get("after") or {}
    pos = a.get("position")
    key = None if not pos else (round(pos[0], 1), round(pos[1], 1), round(pos[2], 1))
    if key == last:
        cnt += 1
    else:
        if cnt >= 500:
            plats.append((start, prev_key, cnt))
        start = st; cnt = 0; last = key
    prev_key = key
if cnt >= 500:
    plats.append((start, last, cnt))
for (s, k, n) in plats:
    print(f"  from step {s} pos {k} for {n} steps")
