"""零成本自检台 · 矿道「居中」只修横轴（[我] 2026-12-03 批准）

真机现场（world-0y2vfb1l，seed 46，步 23980~23999，卡死 9700 步）：
  人 (163.30, 51.00, 60.227)，yaw = −270（正对 −X），掘进方向 (−1, 0)，下一格 (162, 60)。
  格中心 z = 60.5，人 z = 60.227 → 横轴差 0.273。
  身体半宽 0.30 → 探进 z=59 那一格 0.073 格，被那格石壁挡住，往前怎么走都不动。
  同一时刻准心平视打到 (158,52,60) @4.30 米、地板核对命中 (162,50,60)
  → 说明前方头格/脚格都是空的，唯一原因就是身体贴边。

旧居中把目标设成「下一格中心」：前后差 0.8 永远超门槛 → 12 拍全用来撞前墙，
横轴 0.273 一次都没修。修法：矿道前进前的这次居中只修横轴（lateral_only=True），
前后轴交给「前进」阶段；其余 4 处调用保持原行为。

用法：python probes/selfcheck_tun_lateral.py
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


def obs(x, z, yaw, y=51.0):
    return {
        "image_jpeg_base64": "", "inventory": [],
        "position": [float(x), float(y), float(z)],
        "orientation": {"yaw": float(yaw), "pitch": 0.0},
        "health": 20.0, "noop_action": list(mod.NOOP), "step": 0,
        "step_limit": None,
        "crosshair_hit": {"block_name": "stone", "block_distance": 4.30,
                          "traced_block_x": 158, "traced_block_y": 52,
                          "traced_block_z": 60, "harvest_level": 0,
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

    # A · 真机那一幕：朝 −X、横轴 z 差 0.273 → 必须是横移，不许再发前进
    total += 1
    o = obs(163.30, 60.227, -270)
    a = ag._tun_center_move(o, 162.5, 60.5, lateral_only=True)
    cond = a is not None and a[0] == 0 and a[1] in (1, 2)
    print(f"[A] seed46 现场：动作={a}（期望 [0,1] 或 [0,2]，不许前进）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # B · 同一幕连走几步，横轴必须收敛进 ±0.12
    total += 1
    o = obs(163.30, 60.227, -270)
    steps = 0
    a = None
    for i in range(8):
        a = ag._tun_center_move(o, 162.5, 60.5, lateral_only=True)
        if a is None:
            break
        o = step_pos(o, a, first=(i == 0))
        steps += 1
    gz = abs(o["position"][2] - 60.5)
    cond = a is None and gz <= TOL + 1e-9 and steps <= 4
    print(f"[B] 走 {steps} 步后 z 差 {gz:.3f}（期望 ≤0.12 且 ≤4 步）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # C · 横轴已居中、只有前后差 0.8 → 直接结束居中，交给前进（不许再撞前墙）
    total += 1
    o = obs(163.30, 60.50, -270)
    a = ag._tun_center_move(o, 162.5, 60.5, lateral_only=True)
    cond = a is None
    print(f"[C] 横轴已居中、前后差 0.8：动作={a}（期望 None）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # D · 默认参数（其余 4 处调用）行为不变：前后差仍发前进/后退
    total += 1
    o = obs(163.30, 60.50, -270)
    a = ag._tun_center_move(o, 162.5, 60.5)
    cond = a is not None and a[1] == 0 and a[0] in (1, 2)
    print(f"[D] 默认调用（vertical 场景）：动作={a}（期望 [1] 或 [2]）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # E · 横轴换成 x（朝 −Z 时）也要横移
    total += 1
    o = obs(163.30, 60.50, 180)
    a = ag._tun_center_move(o, 163.5, 60.5, lateral_only=True)
    cond = a is not None and a[0] == 0 and a[1] in (1, 2)
    print(f"[E] 朝 −Z、x 差 0.20（横轴）：动作={a}（期望 [0,1]/[0,2]）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # F · 已经在容差内 → None（不要原地抖）
    total += 1
    o = obs(163.44, 60.44, -270)
    a = ag._tun_center_move(o, 162.5, 60.5, lateral_only=True)
    cond = a is None
    print(f"[F] 已在容差内：动作={a}（期望 None）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
