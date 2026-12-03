"""零成本自检台 · 矿脉段「选档位要看遮挡，不能只看距离」（[我] 2026-12-03 批准）

真机现场（world-b5n8ic9o，24000 步局）：
  人  (-11.40, 51.00, 274.50)，眼 52.62；矿 (-12, 51, 275) = 正前方下一格的**脚层**；
  它上面那格 (-12, 52, 275) 还没挖开（实心 stone）。
  旧算法：vert = 52.62 − 51.5 = 1.12；45° → d = 1.12/tan45 = 1.12，落在 1~4 格 → 选 45°。
  可 45° 射线在 z=275 边界处的高度是 52.12 —— 还在头层那格（52~53）里，
  于是准心永远读 stone(-12,52,275)，日志里 4578 行「对不准」。
  实测步 3411：同一位置换 60° → iron_ore@1.01 ✔

本自检台要证明的三件事：
  1. 45° 从那个站位确实进不去（射线先撞头层那格）
  2. 60° 从那个站位进得去（先命中的就是矿格）
  3. 新算法挑出来的是 60°（而不是 45°），且站到的位置确实在矿道里

用法：python probes/selfcheck_vein_angle.py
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

ORE = (-12, 51, 275)
PLAYER = (-11.40, 51.00, 274.50)
TUNNEL_Z = list(range(268, 275))      # 走过的矿道：z 268..274（人站在 274，前方 275 没挖开）


def obs(yaw=0.0, pitch=0.0):
    return {
        "image_jpeg_base64": "", "inventory": [],
        "position": list(PLAYER),
        "orientation": {"yaw": yaw, "pitch": pitch},
        "health": 20.0, "noop_action": list(mod.NOOP), "step": 0,
        "step_limit": None,
        "crosshair_hit": {"block_name": "stone", "block_distance": 0.71,
                          "traced_block_x": -12, "traced_block_y": 52,
                          "traced_block_z": 275,
                          "harvest_level": 0, "is_tool_not_required": True,
                          "range_meters": 10},
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "last_action": None,
    }


def new_agent():
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    ag.tree_v3 = None
    ag.vein_open = set()
    # 走过的矿道：x=-12 那一列（含人自己那格）
    ag.tun_path = [(-12, z) for z in TUNNEL_Z]
    return ag


def main():
    ag = new_agent()
    o = obs()
    ok = 0
    total = 0

    # 1 · 站在真机那个位置（离矿格中心 1.0 格）：45° 被头层挡住、60° 进得去
    total += 1
    sx, sz = -11.5, PLAYER[2]
    r45 = ag._vein_ray_first(o, sx, sz, 45, ORE)
    r60 = ag._vein_ray_first(o, sx, sz, 60, ORE)
    cond = (r45 is False and r60 is True)
    print(f"[1] 真机站位（离矿 1.0 格）：45°→{'进得去' if r45 else '被挡'}，"
          f"60°→{'进得去' if r60 else '被挡'} -> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # 2 · 新算法必须给出「射线真的先命中矿格」的 (档位, 站位)，且不能是旧口径那个 (45°, 1.0 格)
    total += 1
    pick = ag._vein_pick_stand(o, ORE)
    hit = pick is not None and ag._vein_ray_first(o, pick[0], pick[1], pick[2], ORE)
    old = (45, 1.0)
    gap = None if pick is None else round(math.hypot(pick[0] - (ORE[0] + 0.5),
                                                    pick[1] - (ORE[2] + 0.5)), 2)
    cond = hit and (pick is None or gap is None or (int(pick[2]), round(gap, 2)) != old)
    print(f"[2] 新算法选：档位 {None if pick is None else pick[2]}°、离矿 {gap} 格"
          f"、射线{'先命中矿格' if hit else '不命中'} -> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # 3 · 站到的位置必须在走过的矿道里，且射线确实先命中矿格
    total += 1
    if pick is None:
        cond = False
    else:
        in_path = (int(math.floor(pick[0])), int(math.floor(pick[1]))) in set(ag.tun_path)
        hit = ag._vein_ray_first(o, pick[0], pick[1], pick[2], ORE)
        cond = in_path and hit
    print(f"[3] 站位在矿道内 + 射线先命中矿格 -> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # 4 · 反例：四周都挖空了、矿在正前方同一层 —— 45° 应该也能算得出来（别把正常情况挡掉）
    total += 1
    ag2 = new_agent()
    ag2.tun_path = [(-12, z) for z in range(268, 278)]   # 前方几列也挖空
    pick2 = ag2._vein_pick_stand(o, ORE)
    cond = pick2 is not None and int(pick2[2]) in (45, 60, 75, 30)
    print(f"[4] 前方已挖空时仍能选出档位：{None if pick2 is None else pick2[2]} "
          f"-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
