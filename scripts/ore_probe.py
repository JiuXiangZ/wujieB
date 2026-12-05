"""只读诊断：直接读世界的方块数据，统计真实矿石密度（不启动 agent、不调模型）

做法：用与练习完全相同的世界设置（seed 44、generate_world_type=default）启动一次，
开启 voxel 观测（Malmo 的 ObservationFromGrid，直接给每一格的方块名），
统计一块 32×32 水平、y≈35~66 体积内每种方块的块数与按 Y 的分布。

目的：验证「每区块 20 团铁、Y 0~64 均匀」这个理论参数在本环境是否成立。
"""
import json
import sys
from collections import Counter, defaultdict

import minedojo

SEED = 44
XMIN, XMAX = -16, 16
ZMIN, ZMAX = -16, 16
YMIN, YMAX = -31, 0          # 相对脚下，往下取 31 层

ORE_KEYS = ("iron ore", "coal ore", "gold ore", "redstone ore", "lapis ore",
            "diamond ore", "emerald ore")


def main():
    env = minedojo.make(
        task_id="open-ended",
        image_size=(400, 640),
        world_seed=SEED,
        fast_reset=False,
        use_lidar=True,
        lidar_rays=[(0.0, 0.0, 10.0)],
        use_voxel=True,
        voxel_size={"xmin": XMIN, "xmax": XMAX, "ymin": YMIN, "ymax": YMAX,
                    "zmin": ZMIN, "zmax": ZMAX},
        generate_world_type="default",
        start_time=6000,
        allow_mob_spawn=False,
        allow_time_passage=False,
        seed=SEED,
    )
    obs = env.reset()
    keys = list(obs.keys())
    print("[PROBE] obs keys:", keys, flush=True)
    loc = obs.get("location_stats") or {}
    pos = loc.get("pos")
    if pos is None:
        pos = obs.get("pos")
    print(f"[PROBE] 出生位置 = {pos}", flush=True)

    vox = obs.get("voxels")
    if vox is None:
        print("[PROBE] 没有 voxels 观测，退出", flush=True)
        env.close()
        return 1
    names = vox["block_name"] if isinstance(vox, dict) else vox
    print(f"[PROBE] voxel 形状 = {getattr(names, 'shape', None)}", flush=True)

    px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
    base_x, base_y, base_z = int(px) + XMIN, int(py) + YMIN, int(pz) + ZMIN
    nx, ny, nz = names.shape
    per_y = defaultdict(Counter)
    total = Counter()
    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                n = str(names[ix][iy][iz])
                if not n or n in ("unloaded", "unknown"):
                    continue
                total[n] += 1
                per_y[base_y + iy][n] += 1

    print("\n[PROBE] 总体统计（体积 %d 格）" % (nx * ny * nz), flush=True)
    for n, c in total.most_common(14):
        print(f"    {n:<18} {c}", flush=True)

    print("\n[PROBE] 各矿石按 Y 分布", flush=True)
    for y in sorted(per_y):
        row = per_y[y]
        ores = {k: row.get(k, 0) for k in ORE_KEYS if row.get(k, 0) > 0}
        stone = row.get("stone", 0)
        if ores or (48 <= y <= 58):
            print(f"    y={y}: stone={stone} " +
                  " ".join(f"{k}={v}" for k, v in ores.items()), flush=True)

    print("\n[PROBE] 矿石合计：" + json.dumps(
        {k: total.get(k, 0) for k in ORE_KEYS}, ensure_ascii=False), flush=True)
    env.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

