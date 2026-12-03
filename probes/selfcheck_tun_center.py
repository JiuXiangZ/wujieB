"""零成本自检台 · 矿道「居中」在朝向与要修的轴平行时也要能收敛（[我] 2026-12-03 批准）

真机现场（world-yg75y6sn，24000 步局）：
  人 (-18.62, 52.00, 301.65)，yaw = −180（正朝 −Z）；目标格中心 (-18.50, 301.50)。
  x 差 −0.12（正好等于门槛，算居中）；z 差 +0.15 → 要**前后**挪。
  但老代码只会发横移（action[1]），横移永远是左右、改不了 z：
  于是每步只在 x 上晃 0.06，动作 [0,1]/[0,2] 交替，从步 4613 磨到 24000。

修法：要修的轴 == 朝向轴 → 发前进/后退（action[0]）；否则才横移。

用法：python probes/selfcheck_tun_center.py
"""
import math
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
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "agent.py")
spec = importlib.util.spec_from_file_location("agent_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

TOL = 0.12


def obs(x, z, yaw):
    return {
        "image_jpeg_base64": "", "inventory": [],
        "position": [float(x), 52.0, float(z)],
        "orientation": {"yaw": float(yaw), "pitch": 0.0},
        "health": 20.0, "noop_action": list(mod.NOOP), "step": 0,
        "step_limit": None,
        "crosshair_hit": {"block_name": "stone", "block_distance": 1.0,
                          "traced_block_x": None, "traced_block_y": None,
                          "traced_block_z": None, "harvest_level": 0,
                          "is_tool_not_required": True, "range_meters": 10},
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "last_action": None,
    }


def new_agent():
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    ag.tree_v3 = None
    return ag


def step_pos(o, act, first=True):
    """按动作推进位置（1 步 ≈ 0.216 格；起步那步 0.098）。"""
    x, y, z = o["position"]
    mv = 0.098 if first else 0.216
    yaw = math.radians(o["orientation"]["yaw"])
    fx, fz = -math.sin(yaw), math.cos(yaw)
    rx, rz = -math.cos(yaw), -math.sin(yaw)
    if act[0] == 1:
        x, z = x + fx * mv, z + fz * mv
    elif act[0] == 2:
        x, z = x - fx * mv, z - fz * mv
    if act[1] == 1:
        x, z = x - rx * mv, z - rz * mv
    elif act[1] == 2:
        x, z = x + rx * mv, z + rz * mv
    o["position"] = [x, y, z]
    return o


def main():
    ag = new_agent()
    ok = 0
    total = 0

    # A · 真机那一幕：朝 −Z、z 差 0.15 → 必须是前进/后退，不能再横移
    total += 1
    o = obs(-18.62, 301.65, 180)
    a = ag._tun_center_move(o, -18.50, 301.50)
    cond = a is not None and a[1] == 0 and a[0] in (1, 2)
    print(f"[A] 朝 −Z、z 差 +0.15：动作={a}（期望 [1] 或 [2]）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # B · 同一幕真的能收敛：连续走几步，两轴都进 ±0.12
    total += 1
    o = obs(-18.62, 301.65, 180)
    steps = 0
    for i in range(6):
        a = ag._tun_center_move(o, -18.50, 301.50)
        if a is None:
            break
        o = step_pos(o, a, first=(i == 0))
        steps += 1
    gx = abs(o["position"][0] - (-18.50))
    gz = abs(o["position"][2] - 301.50)
    cond = a is None and gx <= TOL + 1e-9 and gz <= TOL + 1e-9 and steps <= 3
    print(f"[B] 走 {steps} 步后 x 差 {gx:.3f}、z 差 {gz:.3f} -> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # C · 侧面差（轴 ⊥ 朝向）仍然用横移
    total += 1
    o = obs(-18.20, 301.50, 180)
    a = ag._tun_center_move(o, -18.50, 301.50)
    cond = a is not None and a[0] == 0 and a[1] in (1, 2)
    print(f"[C] 朝 −Z、x 差 0.30（侧向）：动作={a}（期望 [0,1] 或 [0,2]）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # D · 朝 +X 时同理（x 是"前向轴"）
    total += 1
    o = obs(-18.20, 301.50, -90)
    a = ag._tun_center_move(o, -18.50, 301.50)
    cond = a is not None and a[1] == 0 and a[0] in (1, 2)
    print(f"[D] 朝 +X、x 差 0.30（前向）：动作={a}（期望 [1] 或 [2]）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # E · 已经居中 → 返回 None（不要原地抖）
    total += 1
    o = obs(-18.48, 301.53, 180)
    a = ag._tun_center_move(o, -18.50, 301.50)
    cond = a is None
    print(f"[E] 已居中：动作={a}（期望 None）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
