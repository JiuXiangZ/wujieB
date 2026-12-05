import io, json, collections

p = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = [json.loads(l) for l in io.open(p, encoding="utf-8", errors="replace") if l.strip()]

def inv(r):
    d = collections.Counter()
    for row in (r.get("after") or {}).get("inventory") or []:
        d[row.get("item_id")] += (row.get("quantity") or row.get("count") or 1)
    return d

for st in (881, 1000, 1664, 2000, 2960, 3700, 5000, 7579, 8749, 9500, 12000, 24000):
    r = rows[st - 1]
    a = r.get("after") or {}
    d = inv(r)
    keep = {k: v for k, v in d.items() if k in ("log", "log2", "planks", "stick", "cobblestone",
            "dirt", "coal", "torch", "furnace", "crafting_table", "wooden_pickaxe", "stone_pickaxe",
            "iron_ore", "iron_ingot", "gravel")}
    ch = a.get("crosshair_hit") or {}
    print(f"step {st:6d} hp={a.get('health')} pos={[round(x,1) for x in a.get('position') or []]} "
          f"act={r.get('action')} crosshair={ch.get('block_name')}@{round(ch.get('block_distance') or 0,2)}")
    print("        inv:", keep)

# health timeline
print("\n--- health drops ---")
prev_h = None
for r in rows:
    h = (r.get("after") or {}).get("health")
    st = r.get("step")
    if h is not None and prev_h is not None and h != prev_h:
        if h <= prev_h:
            print(f"  step={st} {prev_h} -> {h}")
    if h is not None:
        prev_h = h
