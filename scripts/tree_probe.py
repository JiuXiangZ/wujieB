"""只读诊断 · 树在哪一圈（2026-11-25）

目的：回答「探索半径要扩到多大才找到树」——直接读世界方块，数**出生点周围每一圈有多少原木/树叶**。
不启动 agent、不调模型、不计步、不计分。

统计口径：
  · 原木 = `log` 或 `log2`（这两样就是能砍的树干）
  · 树叶 = `leaves`（用来判断"树冠在这一圈"，远处先看见树叶也算线索）
  · 环带 = 水平距离（x/z 平面），10 格一圈：0-10、10-20 …

用法（容器里跑）：
  python probes/tree_probe.py [seed]
默认 seed 42（就是真机那两局用的场景种子）。
"""
import sys
from collections import Counter

import numpy as np


SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 42
SPAN = 70            # 水平读 ±70 格（足够覆盖第 1 圈 40 格 + 第 2 圈开头）
YMIN, YMAX = -38, 18  # 相对脚下：往上 18 层（树高最多十几格），往下 38 层

LOGS = ("log", "log2", "wood")   # 体素里树干名是 `wood`（准心读数才是 `log`）——2026-11-25 实测
LEAVES = ("leaves",)


def main():
    import minedojo

    env = minedojo.make(
        task_id="open-ended",
        image_size=(200, 320),
        world_seed=SEED,
        fast_reset=False,
        use_lidar=False,
        use_voxel=True,
        voxel_size={"xmin": -SPAN, "xmax": SPAN, "ymin": YMIN, "ymax": YMAX,
                    "zmin": -SPAN, "zmax": SPAN},
        generate_world_type="default",
        start_time=6000,
        allow_mob_spawn=False,
        allow_time_passage=False,
        seed=SEED,
    )
    obs = env.reset()
    loc = obs.get("location_stats") or {}
    pos = loc.get("pos")
    if pos is None:
        pos = obs.get("pos")
    vox = obs.get("voxels")
    if vox is None:
        print("[TREE-PROBE] 没有 voxels 观测，退出", flush=True)
        env.close()
        return 1
    names = np.asarray(vox["block_name"] if isinstance(vox, dict) else vox)
    px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
    print(f"[TREE-PROBE] seed={SEED} 出生位置=({px:.1f},{py:.1f},{pz:.1f}) "
          f"voxel 形状={names.shape}", flush=True)

    nx, ny, nz = names.shape
    # 每格的相对坐标（中心到中心）
    xs = np.arange(nx) - SPAN + (int(px) - int(px))   # 相对出生格的偏移
    zs = np.arange(nz) - SPAN
    dist = np.hypot(xs[:, None], zs[None, :])         # (nx, nz)
    flat = names.reshape(-1)
    values, counts = np.unique(flat, return_counts=True)
    total = dict(zip(values.tolist(), counts.tolist()))
    print("\n[TREE-PROBE] 全部方块名（按块数排序，前 30）", flush=True)
    for k, v in sorted(total.items(), key=lambda kv: -kv[1])[:30]:
        print(f"    {str(k):<20} {v}", flush=True)
    interesting = {k: v for k, v in total.items()
                   if any(t in str(k) for t in ("log", "wood", "leaf", "leaves"))}
    print("\n[TREE-PROBE] 疑似木头/树叶的方块名", flush=True)
    for k, v in sorted(interesting.items(), key=lambda kv: -kv[1]):
        print(f"    {str(k):<20} {v}", flush=True)

    # 环带统计：把 (nx,ny,nz) 里每一格的方块名按环带累计
    edges = np.arange(0, SPAN + 10, 10)
    ring_idx = np.digitize(dist, edges) - 1        # (nx,nz) → 环带序号
    is_log = np.isin(flat, LOGS).reshape(names.shape)
    is_leaf = np.isin(flat, LEAVES).reshape(names.shape)
    print("\n[TREE-PROBE] 每 10 格环带内的原木/树叶（y 从脚下 %d 到 %d）" % (YMIN, YMAX),
          flush=True)
    print(f"    {'环带':<10}{'原木块':>8}{'树叶块':>8}", flush=True)
    first_log = None
    rows = []
    for i in range(len(edges) - 1):
        mask = (ring_idx == i)
        if not mask.any():
            continue
        logs = int(np.count_nonzero(is_log & mask[:, None, :]))
        leaves = int(np.count_nonzero(is_leaf & mask[:, None, :]))
        rows.append((edges[i], edges[i + 1], logs, leaves))
        if logs > 0 and first_log is None:
            first_log = (edges[i], edges[i + 1])
        print(f"    {edges[i]:>3}-{edges[i + 1]:<6}{logs:>8}{leaves:>8}", flush=True)

    # 最近一棵原木的距离（精确值）
    if np.count_nonzero(is_log):
        idx = np.argwhere(is_log)
        # 取每一格的中心坐标
        dx = idx[:, 0] - SPAN + 0.5
        dz = idx[:, 2] - SPAN + 0.5
        d = np.hypot(dx, dz)
        print(f"\n[TREE-PROBE] 最近一棵原木在 {float(d.min()):.1f} 格处"
              f"（这一格 y 偏移 {idx[d.argmin(), 1] + YMIN}）", flush=True)
        print(f"[TREE-PROBE] 原木块总数 = {int(np.count_nonzero(is_log))}，"
              f"最近的原木环带 = {first_log}", flush=True)
        for r in (40, 80, 120):
            n = int(np.count_nonzero(is_log & (dist < r)[:, None, :]))
            print(f"[TREE-PROBE] 半径 {r:>3} 格内原木块 = {n}", flush=True)
    else:
        print(f"\n[TREE-PROBE] ±{SPAN} 格内**一块原木都没有**", flush=True)

    # 树冠（树叶）分布 —— 远处先看到树叶也算线索
    if np.count_nonzero(is_leaf):
        idx = np.argwhere(is_leaf)
        d = np.hypot(idx[:, 0] - SPAN + 0.5, idx[:, 2] - SPAN + 0.5)
        print(f"[TREE-PROBE] 最近一片树叶在 {float(d.min()):.1f} 格处", flush=True)

    env.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
