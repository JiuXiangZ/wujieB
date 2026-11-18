"""零成本自检台 · 熔炉放置（落点算法，不跑真机）

在假世界里模拟「要先放熔炉」的两种真实地形：
  A · 两格空腔（矿脉挖出来的那种）：目标格 T 的邻居大多实心/部分空
  B · 墙里挖一格（收尾兜底路径）：T 只有少数几个面能看见

对每个候选面 F（T 的 6 个邻居）：
  ① 用 EnvPerception.aim_at 求转头的档位，按 15° 量化后得到「实际朝向」；
  ② 用假世界射线求出真正命中的格子；
  ③ 用 hit_face_normal 求命中面的法线；
  ④ 判定 落点 = 命中格 + 法线 是否正好等于 T。

只有④成立的方案才算可用；预期全部落在 T 上（这就是"坐标反推"的判据）。

用法：python probes/selfcheck_furnace_place.py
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
    def __init__(self, air, x_wall=1):
        self.air = set(air)
        self.x_wall = x_wall

    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.air:
            return False
        if abs(bx) >= self.x_wall or bz < 0 or bz >= 8:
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


def settle_aim(obs, cell, rounds=14):
    """模拟 ag.aim_at 反复转 15° 档，直到对准 cell 中心（返回真实的量化朝向）。"""
    yaw = obs["orientation"]["yaw"]
    pitch = obs["orientation"]["pitch"]
    cur = {"position": obs["position"], "orientation": {"yaw": yaw, "pitch": pitch}}
    for _ in range(rounds):
        yb, pb = mod.EnvPerception.aim_at(cur, *cell)
        if yb == 0 and pb == 12:
            break
        # yb 是「偏航档位增量」（0=不动）；pb 是「俯仰动作号」（12=不动）
        pitch = max(0.0, min(90.0, pitch + (pb - 12) * 15))
        yaw = (yaw + yb * 15) % 360
        cur = {"position": obs["position"],
               "orientation": {"yaw": yaw, "pitch": pitch}}
    return cur


def try_place(world, obs, target):
    """按新算法挑一个可行面；返回 (face, normal) 或 (None, None)。"""
    tx, ty, tz = target
    body = mod.Agent.body_cells(obs)
    if target in body:
        print(f"      目标格 {target} 是人自己身体占的格子 → 直接判不可放")
        return None, None
    for n in ((0, 0, -1), (0, 0, 1), (-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0)):
        f = (tx + n[0], ty + n[1], tz + n[2])
        if not world.solid(*f):          # 必须瞄一个实心方块
            continue
        o2 = settle_aim(obs, f)
        eye = (o2["position"][0], o2["position"][1] + EYE, o2["position"][2])
        hit = world.ray(eye, o2["orientation"]["yaw"], o2["orientation"]["pitch"])
        if hit != f:                     # 量化后没打到这一格
            continue
        nrm = mod.Agent.hit_face_normal(o2, f)
        land = (f[0] + nrm[0], f[1] + nrm[1], f[2] + nrm[2])
        print(f"      候选面 {f}: 命中={hit} 法线={nrm} → 落点={land} "
              f"{'√ 等于目标' if land == target else '× 偏了'}")
        if land == target:
            return f, nrm
    return None, None


def run(tag, air, pos, target, yaw=0.0, pitch=0.0, expect_ok=True):
    w = World(air)
    obs = {"position": list(pos), "orientation": {"yaw": yaw, "pitch": pitch}}
    print(f"  [{tag}] 人={tuple(round(v,2) for v in pos)} 目标格={target}")
    face, nrm = try_place(w, obs, target)
    ok = (face is not None) == expect_ok
    print(f"     → 采用面={face} 法线={nrm} {'通过' if ok else '不通过'}")
    return ok


if __name__ == "__main__":
    results = []

    # A · 两格空腔：矿格 T=(0,51,4)，同列上格 (0,52,4) 也是空（矿脉挖出来的两格高）
    air_a = {(0, 51, z) for z in range(0, 8)} | {(0, 52, z) for z in range(0, 8)}
    print("=== A · 两格空腔里把熔炉放进矿格 ===")
    results.append(run("A", air_a, (0.5, 51.0, 2.5), (0, 51, 4)))

    # B · 墙里挖一格：T=(0,51,4) 是空的，但左右前后都实心，只有下方地板能瞄
    air_b = {(0, 51, 4), (0, 52, 4)}
    air_b |= {(0, 51, z) for z in range(0, 4)} | {(0, 52, z) for z in range(0, 4)}
    print("=== B · 墙里挖一格（兜底路径）把熔炉放进 T ===")
    results.append(run("B", air_b, (0.5, 51.0, 2.5), (0, 51, 4)))

    # C · 负例：目标格就是人自己站的那一格 → 应当判「放不进」
    air_c = {(0, 51, z) for z in range(0, 8)} | {(0, 52, z) for z in range(0, 8)}
    print("=== C · 目标格＝自己脚下（负例，应判不可放） ===")
    results.append(run("C", air_c, (0.5, 51.0, 4.5), (0, 51, 4), expect_ok=False))

    print(f"\n合计：{sum(1 for r in results if r)}/{len(results)} 通过")
    sys.exit(0 if all(results) else 1)
