import io, json, collections

p = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
KEYS = ("wooden_pickaxe", "stone_pickaxe", "iron_pickaxe", "cobblestone",
        "furnace", "iron_ore", "iron_ingot", "log", "log2", "planks", "stick",
        "crafting_table", "torch", "coal")

prev = {}
first_seen = {}
last_seen = {}
deaths = []
stuck = []
lastpos = None
zero_moves = 0
line = 0
inv_history = []
for raw in io.open(p, encoding="utf-8", errors="replace"):
    line += 1
    try:
        r = json.loads(raw)
    except Exception:
        continue
    a = r.get("after") or {}
    st = r.get("step")
    inv = a.get("inventory") or []
    cnt = collections.Counter()
    for row in inv:
        nm = row.get("item_id")
        cnt[nm] += 1
    for k in KEYS:
        c = cnt.get(k, 0)
        if c and k not in first_seen:
            first_seen[k] = st
        if c:
            last_seen[k] = st
        if c != prev.get(k, 0):
            inv_history.append((st, k, prev.get(k, 0), c))
        prev[k] = c
    h = a.get("health")
    if h is not None and h <= 0:
        deaths.append(st)
    pos = a.get("position")
    if pos:
        if lastpos and abs(pos[0]-lastpos[0]) < 1e-6 and abs(pos[2]-lastpos[2]) < 1e-6:
            zero_moves += 1
        lastpos = pos

print("steps lines:", line)
print("first_seen:", dict(sorted(first_seen.items(), key=lambda kv: kv[1])))
print("last_seen:", dict(sorted(last_seen.items(), key=lambda kv: kv[1])))
print("deaths at:", deaths)
print("total zero-move steps:", zero_moves)

# trim noisy history: only report first appearance / disappearance of picks, ore, ingot
print("\n--- inventory changes (picks/ore/ingot/cobble/furnace/coal/torch) ---")
watch = ("wooden_pickaxe", "stone_pickaxe", "cobblestone", "furnace",
         "iron_ore", "iron_ingot", "coal", "torch")
for (st, k, o, n) in inv_history:
    if k in watch:
        print(f"  step={st:6d} {k:16s} {o} -> {n}")
