import io, json

SP = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = {}
for l in io.open(SP, encoding="utf-8", errors="replace"):
    if l.strip():
        r = json.loads(l)
        rows[r["step"]] = r

print("confirmed samples (2966, 2980, 3000, 3100, 3200):")
for st in (2966, 2980, 3000, 3100, 3200):
    r = rows[st]
    print(st, "action=", r.get("action"), "valid=", r.get("valid"))
    print("   confirmed=", json.dumps(r.get("confirmed"), ensure_ascii=False)[:400])
    a = r["after"]
    print("   last_action=", json.dumps(a.get("last_action"), ensure_ascii=False)[:300])
    print("   craftable=", a.get("craftable"), "nearby_tools=", a.get("nearby_tools"))

# any inventory delta at all in 2965..3205?
print("\n--- inventory changes 2965..3205 ---")
prev = None
for st in range(2965, 3206):
    r = rows[st]
    inv = sorted([(row.get("item_id"), row.get("quantity") or 1) for row in (r["after"].get("inventory") or [])])
    if prev is not None and inv != prev:
        print(st, inv)
    prev = inv

# crosshair readings variety in that window
print("\n--- crosshair variety 2965..3205 ---")
ch = {}
for st in range(2965, 3206):
    h = rows[st]["after"].get("crosshair_hit") or {}
    key = (h.get("block_name"), round(h.get("block_distance") or 0, 2))
    ch[key] = ch.get(key, 0) + 1
for k, v in sorted(ch.items(), key=lambda kv: -kv[1]):
    print(k, v)
