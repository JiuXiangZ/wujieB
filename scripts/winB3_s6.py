import io, json

LP = r"run\s6-out\world-5q8pzvlr\evidence\1\agent.log"
lines = io.open(LP, encoding="utf-8", errors="replace").read().splitlines()
idx = None
for i, L in enumerate(lines):
    if "命中 water" in L:
        idx = i
        break
print("first water-gate line index:", idx)
for j in range(idx - 3, min(len(lines), idx + 70)):
    print((">> " if j == idx else "   ") + lines[j][:180])

print("\n===== steps 240..300 (compact) =====")
SP = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
rows = {}
for l in io.open(SP, encoding="utf-8", errors="replace"):
    if l.strip():
        r = json.loads(l)
        rows[r["step"]] = r
for st in range(240, 301):
    r = rows[st]
    a = r["after"]
    ch = a.get("crosshair_hit") or {}
    o = a.get("orientation") or {}
    p = a.get("position") or [0, 0, 0]
    print(f"{st:4d} a={r.get('action')} p=({p[0]:.2f},{p[1]:.2f},{p[2]:.2f}) yaw={o.get('yaw'):.0f} pitch={o.get('pitch'):.0f} "
          f"cx={ch.get('block_name')}@{(ch.get('block_distance') or 0):.2f} hp={a.get('health')}")
