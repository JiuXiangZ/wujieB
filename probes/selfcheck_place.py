"""零成本自检台 · 放置落点算法（落点 = 命中格 + 命中面法线）

验证 hit_face_normal()：给眼位与朝向，算「准心命中某格时命中的是哪个面」，
并用「落点 = 命中格 + 法线」反推新方块会落到哪一格。

用法：python probes/selfcheck_place.py
"""
import math
import os
import sys
import types

_stub = types.ModuleType("model_api")


class _StubClient:
    def __init__(self, *a, **kw):
        self.calls = 0

    def ask(self, *a, **kw):
        raise RuntimeError("自检台不该调用模型")


_stub.ModelClient = _StubClient
sys.modules.setdefault("model_api", _stub)

import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "agent.py")
spec = importlib.util.spec_from_file_location("agent_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

EYE = 1.62
FLOOR_TOP = 50
CEIL_BOTTOM = 53


class World:
    """x=0 一列、z 0..5、y 51/52 是空的矿道；两侧墙、上下板都是实心。"""

    def __init__(self, air):
        self.air = set(air)

    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.air:
            return False
        if abs(bx) >= 1 or bz < 0 or bz >= 6:
            return True
        return by <= FLOOR_TOP or by >= CEIL_BOTTOM

    def ray(self, eye, yaw, pitch, limit=10.0):
        p, y = math.radians(pitch), math.radians(yaw)
        dx = -math.sin(y) * math.cos(p)
        dy = -math.sin(p)
        dz = math.cos(y) * math.cos(p)
        t = 0.02
        while t <= limit:
            bx = int(math.floor(eye[0] + dx * t))
            by = int(math.floor(eye[1] + dy * t))
            bz = int(math.floor(eye[2] + dz * t))
            if self.solid(bx, by, bz):
                return (bx, by, bz)
            t += 0.02
        return None


def make_obs(pos, yaw, pitch):
    return {"position": list(pos),
            "orientation": {"yaw": float(yaw), "pitch": float(pitch)}}


def check(tag, world, pos, yaw, pitch, expect_cell, expect_normal):
    eye = (pos[0], pos[1] + EYE, pos[2])
    hit = world.ray(eye, yaw, pitch)
    norm = mod.Agent.hit_face_normal(make_obs(pos, yaw, pitch), hit) if hit else None
    ok_hit = (hit == expect_cell)
    ok_n = (norm == expect_normal)
    print(f"  [{tag}] 命中={hit} 法线={norm} 期望={(expect_cell, expect_normal)} "
          f"→ {'通过' if ok_hit and ok_n else '不通过'}")
    return ok_hit and ok_n


if __name__ == "__main__":
    air = {(0, 51, z) for z in range(0, 6)} | {(0, 52, z) for z in range(0, 6)}
    w = World(air)
    results = []

    print("=== 1 · 面朝 +Z 平视，命中正前方那格 → 法线应是 −Z ===")
    results.append(check("平视", w, (0.5, 51.0, 1.5), 0, 0,
                         (0, 52, 6), (0, 0, -1)))

    print("=== 2 · 抬头看天花板 → 法线应是 −Y（底面） ===")
    results.append(check("抬头", w, (0.5, 51.0, 1.5), 0, -60,
                         (0, 53, 1), (0, -1, 0)))

    print("=== 3 · 低头看脚下 → 法线应是 +Y（顶面），落点=命中格上方 ===")
    results.append(check("低头", w, (0.5, 51.0, 1.5), 0, 60,
                         (0, 50, 2), (0, 1, 0)))

    print("=== 4 · 侧面命中 → 法线应是 +X ===")
    results.append(check("左侧", w, (0.5, 51.0, 1.5), 90, 0,
                         (-1, 52, 1), (1, 0, 0)))

    print("=== 5 · 回归：真机 world-m7cfqhkc 步 4678 的几何 ===")
    # 人 (-5.7, 51.62, 291.39)，yaw -90 / pitch 60，命中目标格下面那格 (-5,49,291)
    # 手算：x 轴 t_near=1.4、y 轴 t_near=1.87 → 应从「顶面」进入 → 法线 (0,1,0)
    obs5 = {"position": [-5.7, 50.0, 291.39],
            "orientation": {"yaw": -90.0, "pitch": 60.0}}
    nrm5 = mod.Agent.hit_face_normal(obs5, (-5, 49, 291))
    ok5 = (nrm5 == (0, 1, 0))
    print(f"  [回归] 法线={nrm5} 期望=(0, 1, 0) → {'通过' if ok5 else '不通过'}")
    results.append(ok5)

    print(f"\n合计：{sum(1 for r in results if r)}/{len(results)} 通过")
    sys.exit(0 if all(results) else 1)
