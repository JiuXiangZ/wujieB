import io, re

p = r"run\s6-out\world-5q8pzvlr\evidence\1\agent.log"
lines = io.open(p, encoding="utf-8", errors="replace").read().splitlines()

def num(L):
    m = re.search(r"step=(\d+)", L)
    return int(m.group(1)) if m else -1

print("===== table-related lines after step 2900 =====")
for L in lines:
    n = num(L)
    if n >= 2900 and ("TABLE" in L or "拆" in L or "台子" in L or "工作台" in L):
        print(n, L[:190])

print("\n===== first CRAFT-none occurrences =====")
c = 0
for L in lines:
    if "配方暂时推不出来" in L:
        c += 1
        if c <= 3:
            print(L[:190])
print("total:", c)

print("\n===== NAV lines with CRAFT/PAIR/TUNNEL phase after 9000 =====")
seen = 0
for L in lines:
    if L.startswith("[NAV]") and num(L) >= 9000:
        seen += 1
        if seen <= 12:
            print(L[:190])
print("nav lines after 9000:", seen)
