import io
import re
import sys

p, lo, hi = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
L = io.open(p, encoding="utf-8", errors="replace").read().splitlines()


def num(s):
    m = re.search(r"step=(\d+)", s)
    return int(m.group(1)) if m else -1


last = -1
for s in L:
    n = num(s)
    if n >= 0:
        last = n
    if lo <= (n if n >= 0 else last) <= hi:
        print(s[:180])
