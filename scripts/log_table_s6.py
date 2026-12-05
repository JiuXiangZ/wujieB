import io

p = r"run\s6-out\world-5q8pzvlr\evidence\1\agent.log"
lines = io.open(p, encoding="utf-8", errors="replace").read().splitlines()

def dump(kw, before=8, after=16, limit=2):
    n = 0
    for i, L in enumerate(lines):
        if kw in L:
            n += 1
            if n > limit:
                return
            print(f"\n===== [{kw}] line {i} =====")
            for j in range(max(0, i - before), min(len(lines), i + after)):
                print((">> " if j == i else "   ") + lines[j][:190])

dump("退出矿道补合成（第 3 次）", 10, 12)
dump("TABLE", 3, 12, limit=3)
dump("工作台", 2, 6, limit=6)
