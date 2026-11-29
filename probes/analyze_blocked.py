"""只读分析 · 走不动到底被什么挡住（2026-11-25）

读一局的 `steps.jsonl`（每步都带完整观测，含准心命中的方块），
找出「发了前进指令但位置没变」的那些步，统计前方到底是什么方块。

用法：python probes/analyze_blocked.py run/tree6000-out13/world-gmdmywig/evidence/1/steps.jsonl
"""
import json
import sys
from collections import Counter


def main(path):
    steps = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                steps.append(json.loads(line))
            except ValueError:
                continue
    print(f"读了 {len(steps)} 步")

    blocked = Counter()
    distances = []
    samples = []
    prev_pos = None
    for rec in steps:
        after = rec.get("after") or {}
        pos = after.get("position")
        act = rec.get("action") or []
        if pos is None:
            continue
        forward = len(act) > 0 and act[0] == 1
        moved = 0.0
        if prev_pos is not None:
            moved = abs(pos[0] - prev_pos[0]) + abs(pos[2] - prev_pos[1])
        prev_pos = (pos[0], pos[2])
        if forward and moved < 0.05:
            hit = after.get("crosshair_hit") or {}
            name = hit.get("block_name") or "(打空)"
            blocked[name] += 1
            d = hit.get("block_distance")
            if d:
                distances.append(d)
            if len(samples) < 12:
                samples.append({
                    "step": rec.get("step"), "pos": [round(v, 2) for v in pos],
                    "yaw": round((after.get("orientation") or {}).get("yaw", 0), 1),
                    "pitch": round((after.get("orientation") or {}).get("pitch", 0), 1),
                    "前方方块": name, "距离": None if d is None else round(d, 2),
                    "命中格": [hit.get("traced_block_x"), hit.get("traced_block_y"),
                               hit.get("traced_block_z")],
                })

    print("\n=== 发了前进但几乎没位移的步里，前方是什么 ===")
    for name, n in blocked.most_common(12):
        print(f"    {name:<16} {n}")
    if distances:
        distances.sort()
        print(f"\n命中距离：中位 {distances[len(distances) // 2]:.2f} 米、"
              f"最小 {distances[0]:.2f}、最大 {distances[-1]:.2f}")
    print("\n=== 前 12 个样本 ===")
    for s in samples:
        print(f"    step={s['step']} pos={s['pos']} yaw={s['yaw']} pitch={s['pitch']} "
              f"前方={s['前方方块']}@{s['距离']} 格={s['命中格']}")

    # 每一步实际走了多少（看是不是普遍走不动）
    moves = []
    prev = None
    for rec in steps:
        pos = (rec.get("after") or {}).get("position")
        if pos is None:
            continue
        if prev is not None:
            moves.append(abs(pos[0] - prev[0]) + abs(pos[2] - prev[1]))
        prev = (pos[0], pos[2])
    if moves:
        still = sum(1 for m in moves if m < 0.05)
        print(f"\n=== 全局限动率：{still}/{len(moves)} 步几乎没位移 "
              f"({still / len(moves) * 100:.0f}%) ===")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else
                  r"run/tree6000-out13/world-gmdmywig/evidence/1/steps.jsonl"))
