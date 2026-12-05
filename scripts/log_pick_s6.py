import io, re

p = r"run\s6-out\world-5q8pzvlr\evidence\1\agent.log"
lines = io.open(p, encoding="utf-8", errors="replace").read().splitlines()

def num(L):
    m = re.search(r"step=(\d+)", L)
    return int(m.group(1)) if m else -1

print("===== lines mentioning 镐 (pickaxe) =====")
for L in lines:
    if "镐" in L:
        print(num(L), L[:190])

print("\n===== log window 7550..7650 (pick break) =====")
for L in lines:
    n = num(L)
    if 7550 <= n <= 7650:
        print(L[:190])

print("\n===== log window 8700..8800 (wooden break) =====")
for L in lines:
    n = num(L)
    if 8700 <= n <= 8800:
        print(L[:190])

print("\n===== log window 9400..9500 (freeze start) =====")
for L in lines:
    n = num(L)
    if 9400 <= n <= 9500:
        print(L[:190])

print("\n===== distinct message templates after step 9000 =====")
seen = {}
for L in lines:
    n = num(L)
    if n < 9000:
        continue
    t = re.sub(r"\d+", "#", L)[:120]
    seen[t] = seen.get(t, 0) + 1
for t, c in sorted(seen.items(), key=lambda kv: -kv[1])[:25]:
    print(c, "|", t)
