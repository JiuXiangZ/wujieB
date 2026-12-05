import io, re, sys

p = r"run\s6-out\world-5q8pzvlr\evidence\1\agent.log"
lines = io.open(p, encoding="utf-8", errors="replace").read().splitlines()
print("log lines:", len(lines))

def around(step, before=6, after=14):
    out = []
    hit = False
    for L in lines:
        m = re.search(r"step=(\d+)", L)
        if m and int(m.group(1)) == step:
            hit = True
        if hit:
            out.append(L[:200])
            if len(out) >= before + after:
                break
    print(f"\n===== around step {step} =====")
    for L in out:
        print(L)

for s in (3700, 7579, 8755, 9447):
    around(s)

print("\n===== first 40 lines =====")
for L in lines[:40]:
    print(L[:200])
