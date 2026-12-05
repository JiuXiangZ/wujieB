"""只读诊断 · 某个坐标周围的方块（2026-11-25）

用途：验证「机器人卡住是因为头顶有树叶/树冠挡住跳跃」这类猜测。
直接读世界体素，把指定位置上下几层、3×3 范围打印成一张表。

用法（容器里）：
  python probes/block_probe.py <seed> <x> <y> <z>
例：python probes/block_probe.py 42 -259 62 -125
"""
import sys
from collections import Counter

import numpy as np

SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 42
CX = int(float(sys.argv[2])) if len(sys.argv) > 2 else None
CY = int(float(sys.argv[3])) if len(sys.argv) > 3 else None
CZ = int(float(sys.argv[4])) if len(sys.argv) > 4 else None
SPAN = int(sys.argv[5]) if len(sys.argv) > 5 else 24   # 第 5 个参数可放大读取窗口
YMIN, YMAX = -20, 8  # 相对 y：往下 20 层、往上 8 层


def main():
    import minedojo

    if CX is None:
        print("需要给 x y z", flush=True)
        return 2
    env = minedojo.make(
        task_id="open-ended", image_size=(200, 320), world_seed=SEED,
        fast_reset=False, use_lidar=False, use_voxel=True,
        voxel_size={"xmin": -SPAN, "xmax": SPAN, "ymin": YMIN, "ymax": YMAX,
                    "zmin": -SPAN, "zmax": SPAN},
        generate_world_type="default", start_time=6000,
        allow_mob_spawn=False, allow_time_passage=False, seed=SEED,
    )
    obs = env.reset()
    loc = obs.get("location_stats") or {}
    pos = loc.get("pos")
    if pos is None:
        pos = obs.get("pos")
    px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
    print(f"[BLOCK-PROBE] 出生位置=({px:.1f},{py:.1f},{pz:.1f})　"
          f"询问点=({CX},{CY},{CZ})", flush=True)
    vox = obs.get("voxels")
    if vox is None:
        print("没有 voxels", flush=True)
        env.close()
        return 1
    names = np.asarray(vox["block_name"] if isinstance(vox, dict) else vox)
    # voxel 窗口以出生点为中心：索引 = 目标 - 出生 + SPAN
    ox, oy, oz = int(px), int(py), int(pz)
    dx, dy, dz = CX - ox, CY - oy, CZ - oz
    if not (-SPAN <= dx <= SPAN and -SPAN <= dz <= SPAN and YMIN <= dy <= YMAX - 1):
        print(f"[BLOCK-PROBE] 目标点超出读取窗口（相对 {dx},{dy},{dz}），"
              f"窗口是 ±{SPAN} 水平 / {YMIN}~{YMAX} 垂直", flush=True)
        env.close()
        return 1

    print("\n=== 以询问点为中心的 3×3、逐层（↑上方 / ↓下方）===", flush=True)
    for yy in range(YMAX - 1, YMIN - 1, -1):
        layer = []
        for ddx in (-1, 0, 1):
            row = []
            for ddz in (-1, 0, 1):
                i = (dx + ddx + SPAN, dy + yy + SPAN, dz + ddz + SPAN)
                try:
                    row.append(str(names[i[0]][i[1]][i[2]]))
                except IndexError:
                    row.append("?")
            layer.append(" | ".join(f"{n:<12}" for n in row))
        tag = "← 站立层" if yy == 0 else ""
        print(f"y={CY + yy:>4} (相对 {yy:+d}) {tag}", flush=True)
        for r in layer:
            print(f"      {r}", flush=True)

    # 统计头顶（相对 +1、+2、+3）那 3×3 是什么
    print("\n=== 头顶统计 ===", flush=True)
    for yy in (1, 2, 3):
        c = Counter()
        for ddx in (-1, 0, 1):
            for ddz in (-1, 0, 1):
                i = (dx + ddx + SPAN, dy + yy + SPAN, dz + ddz + SPAN)
                try:
                    c[str(names[i[0]][i[1]][i[2]])] += 1
                except IndexError:
                    pass
        print(f"  相对 +{yy} 层：{dict(c)}", flush=True)
    env.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
