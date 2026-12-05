import io, re, json

LP = r"run\s6-out\world-5q8pzvlr\evidence\1\agent.log"
SP = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
lines = io.open(LP, encoding="utf-8", errors="replace").read().splitlines()

def num(L):
    m = re.search(r"step=(\d+)", L)
    return int(m.group(1)) if m else -1

print("########## A) 拆台段 2960..3210 ##########")
for L in lines:
    n = num(L)
    if 2960 <= n <= 3210:
        print(L[:200])

print("\n########## B) 淹死段日志 200..900 ##########")
for L in lines:
    n = num(L)
    if 200 <= n <= 900 and not L.startswith("[USAGE]"):
        print(L[:200])
