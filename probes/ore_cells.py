"""只读诊断 2：把指定区域里所有矿石的**绝对坐标**导出，供离线比对。

不启动 agent、不调模型；读 Malmo 的 voxel 网格（ObservationFromGrid），
把 iron ore / coal ore 等方块的绝对坐标写成 JSON。
"""
import json
import sys

import minedojo

SEED = 44
XMIN, XMAX = -16, 16
ZMIN, ZMAX = -16, 16
YMIN, YMAX = -31, 0
OUT = "/workspace/run/ore_cells.json"
WANT = ("iron ore", "coal ore", "gold ore", "redstone ore", "lapis ore",
        "diamond ore", "emerald ore")


def main():
    env = minedojo.make(
        task_id="open-ended", image_size=(400, 640), world_seed=SEED,
        fast_reset=False, use_lidar=True, lidar_rays=[(0.0, 0.0, 10.0)],
        use_voxel=True,
        voxel_size={"xmin": XMIN, "xmax": XMAX, "ymin": YMIN, "ymax": YMAX,
                    "zmin": ZMIN, "zmax": ZMAX},
        generate_world_type="default", start_time=6000,
        allow_mob_spawn=False, allow_time_passage=False, seed=SEED,
    )
    obs = env.reset()
    pos = (obs.get("location_stats") or {}).get("pos")
    names = obs["voxels"]["block_name"]
    px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
    bx, by, bz = int(px) + XMIN, int(py) + YMIN, int(pz) + ZMIN
    nx, ny, nz = names.shape
    out = {k: [] for k in WANT}
    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                n = str(names[ix][iy][iz])
                if n in out:
                    out[n].append([bx + ix, by + iy, bz + iz])
    out["_meta"] = {"spawn": [px, py, pz], "base": [bx, by, bz],
                    "shape": [nx, ny, nz],
                    "volume": [XMIN, XMAX, YMIN, YMAX, ZMIN, ZMAX]}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f)
    print("[PROBE2] 写出", OUT, flush=True)
    print("[PROBE2] 铁块数 =", len(out["iron ore"]),
          " 煤块数 =", len(out["coal ore"]), flush=True)
    print("[PROBE2] 铁块样例 =", out["iron ore"][:5], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
