"""放置算法对拍：熔炉原算法 vs 新算法（落点 = 命中格 + 法线）

原算法（现在用于熔炉）：对目标格固定几个候选面（下方地面 / 左 / 右 / 上方天花板），
      瞄准它、只要准心命中就发放置 —— 不校验命中的是哪一面。
新算法：枚举 6 个邻居，用真实量化朝向算命中面法线，只有「命中格 + 法线 == 目标格」才放置。

统计三类结果：
  · 正确：落点 == 目标格
  · 放偏：放出去了但落点 != 目标格（最危险，会白丢方块）
  · 拒绝：没有可用面，不发放置（安全，但可能要多挖一格）

用法：python probes/compare_place.py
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


class World:
    def __init__(self, air):
        self.air = set(air)

    def solid(self, bx, by, bz):
        return (bx, by, bz) not in self.air

    def ray(self, eye, yaw, pitch, limit=8.0):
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


def settle(obs, cell, rounds=14):
    yaw = obs["orientation"]["yaw"]
    pitch = obs["orientation"]["pitch"]
    cur = {"position": obs["position"], "orientation": {"yaw": yaw, "pitch": pitch}}
    n = 0
    for _ in range(rounds):
        yb, pb = mod.EnvPerception.aim_at(cur, *cell)
        if yb == 0 and pb == 12:
            break
        pitch = max(0.0, min(90.0, pitch + (pb - 12) * 15))
        yaw = (yaw + yb * 15) % 360
        cur = {"position": obs["position"],
               "orientation": {"yaw": yaw, "pitch": pitch}}
        n += 1
    return cur, n


def land_of(world, obs, face):
    """瞄准 face 放置时，实际落在哪一格（= 命中格 + 法线）。"""
    o2, steps = settle(obs, face)
    eye = (o2["position"][0], o2["position"][1] + EYE, o2["position"][2])
    hit = world.ray(eye, o2["orientation"]["yaw"], o2["orientation"]["pitch"])
    if hit != face:
        return None, steps
    nrm = mod.Agent.hit_face_normal(o2, face)
    return (face[0] + nrm[0], face[1] + nrm[1], face[2] + nrm[2]), steps


def old_algo(world, obs, target, u=(0, 1)):
    """原算法（忠实版）：固定面序 背面 / 左 / 右 / 垂直面，命中就放，不校验法线。"""
    tx, ty, tz = target
    ux, uz = u
    faces = [(tx + ux, ty, tz + uz),        # 背面
             (tx + uz, ty, tz - ux),        # 左
             (tx - uz, ty, tz + ux),        # 右
             (tx, ty - 1, tz)]              # 垂直面（下层矿 → 地板）
    total = 0
    for f in faces:
        if not world.solid(*f):
            continue
        land, steps = land_of(world, obs, f)
        total += steps
        if land is None:
            continue
        return land, total
    return None, total


def new_algo(world, obs, target):
    """新算法：由「人→目标格」方向推算面顺序 + 法线校验，只放能落准的。"""
    total = 0
    for f, _n in mod.Agent.place_face_order(None, obs, target):
        if not world.solid(*f):
            continue
        land, steps = land_of(world, obs, f)
        total += steps
        if land == target:
            return land, total
    return None, total


def scenario(name, air, player, target):
    w = World(air)
    obs = {"position": list(player), "orientation": {"yaw": 0.0, "pitch": 0.0}}
    lo, so = old_algo(w, obs, target)
    ln, sn = new_algo(w, obs, target)
    def tag(land):
        if land is None:
            return "拒绝"
        return "正确" if land == target else f"放偏到{land}"
    print(f"  {name:<28} 原算法: {tag(lo):<22} ({so} 次瞄准)   "
          f"新算法: {tag(ln):<10} ({sn} 次瞄准)")
    return lo, ln


if __name__ == "__main__":
    T = (0, 51, 4)
    cases = []
    # 1 两格空腔，人从南边来
    air = {(0, y, z) for y in (51, 52) for z in range(0, 8)}
    cases.append(("空腔·正对面", air, (0.5, 51.0, 2.5)))
    # 2 斜着接近（脚踩实心地板，人在目标格的斜后方一格）
    air2 = set(air) | {(1, 51, 3), (1, 52, 3)}
    cases.append(("空腔·斜后方（合法站位）", air2, (1.5, 51.0, 3.5)))
    # 3 目标格左右都被挖空（矿脉常见）
    air3 = set(air) | {(-1, 51, 4), (-1, 52, 4), (1, 51, 4), (1, 52, 4)}
    cases.append(("左右都挖空", air3, (0.5, 51.0, 2.5)))
    # 4 墙里挖一格：只有地板可用
    air4 = {(0, 51, z) for z in range(0, 4)} | {(0, 52, z) for z in range(0, 4)}
    air4 |= {(0, 51, 4), (0, 52, 4)}
    cases.append(("墙里一格·只有地板", air4, (0.5, 51.0, 2.5)))
    # 6 从侧面接近（矿道从旁边挖过去），固定面序里的「背面」会被侧着打到侧面
    air6 = {(0, 51, 4), (0, 52, 4)}
    air6 |= {(x, y, z) for x in (1, 2, 3) for y in (51, 52) for z in (4, 5)}
    cases.append(("侧面接近（关键用例）", air6, (2.5, 51.0, 4.5)))
    # 5 目标格上方也是空的（天花板没了）
    air5 = set(air) | {(0, 53, 4)}
    cases.append(("天花板被挖开", air5, (0.5, 51.0, 2.5)))

    print("=== 原算法 vs 新算法（落点是否等于目标格）===")
    bad_old = bad_new = 0
    for name, air, player in cases:
        lo, ln = scenario(name, air, player, T)
        if lo is not None and lo != T:
            bad_old += 1
        if ln is not None and ln != T:
            bad_new += 1
    print(f"\n放偏次数：原算法 {bad_old} / 新算法 {bad_new}（越低越好）")
