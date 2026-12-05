"""卡住判据自检（0 成本，假观测，不占环境步、不调模型）。

覆盖 [我] 2026-12-05 定的改动：**老链路只数「在走路」的拍**。
  ① 上一拍不是移动动作（转向 / 低头核对 / 破叶 / 等背包）→ 连续拍原地也不算卡住
  ② 上一拍是前进、且 6 拍没挪动 → 第 2 次判卡住
  ③ 上一拍是前进、且正常走动 → 不判卡住
  ④ 上一拍只跳不移动 → 不算走路，不判卡住
依据：tr21（world-vr9xromk）步 4054/4089 误判时人正在转向+核对。

跑法：python probes/selfcheck_stuck_walk.py    （退出码 0 = 全过）
"""
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
# model_api 在 wujie-world-starter 里，但那边也有个同名 agent.py，所以只能放**最后**
sys.path.append(os.path.join(_here, "..", "wujie-world-starter"))
import agent as A      # noqa: E402

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FWD = [1, 0, 0, 12, 12, 0, 0, 0]
FWD_JUMP = [1, 0, 1, 12, 12, 0, 0, 0]
TURN_L = [0, 0, 0, 12, 18, 0, 0, 0]
JUMP_ONLY = [0, 0, 1, 12, 12, 0, 0, 0]

BAD = []


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


def make_agent():
    ag = A.Agent.__new__(A.Agent)      # 不跑 __init__，不建模型客户端
    ag.stuck = 0
    ag.escapes = 0
    ag.push = 0
    ag.prev_act_list = None
    ag.pos_hist = []
    return ag


def tick(ag, act, hist):
    """模拟一拍：给定上一拍动作 + 6 拍位置历史，问 blocked()。"""
    ag.prev_act_list = list(act)
    ag.pos_hist = list(hist)
    return ag.blocked()


STILL = [(10.0, 20.0)] * 6              # 6 拍原地没动
MOVED = [(10.0, 20.0), (10.0, 20.0), (10.0, 20.0),
         (10.6, 20.0), (11.2, 20.0), (11.8, 20.0)]   # 6 拍走了 1.8 米

print("① 上一拍不是移动动作 → 原地也不算卡住")
ag = make_agent()
res = [tick(ag, TURN_L, STILL) for _ in range(5)]
check("转向 5 拍都不判卡住", not any(res), f"5 拍结果={res}")
check("stuck 被清零", ag.stuck == 0, f"stuck={ag.stuck}")

ag = make_agent()
res = [tick(ag, NOOP, STILL) for _ in range(5)]
check("NOOP 5 拍都不判卡住", not any(res), f"5 拍结果={res}")

ag = make_agent()
res = [tick(ag, JUMP_ONLY, STILL) for _ in range(5)]
check("只跳不移动 5 拍都不判卡住", not any(res), f"5 拍结果={res}")

print("② 上一拍是前进、6 拍没挪动 → 第 2 次判卡住")
ag = make_agent()
r1 = tick(ag, FWD, STILL)
r2 = tick(ag, FWD, STILL)
check("第 1 次不判", r1 is False, f"r1={r1}")
check("第 2 次判卡住", r2 is True, f"r2={r2}")

print("③ 上一拍是前进、正常走动 → 不判卡住")
ag = make_agent()
res = [tick(ag, FWD, MOVED) for _ in range(4)]
check("一路走不误判", not any(res), f"4 拍结果={res}")
check("stuck 一直是 0", ag.stuck == 0, f"stuck={ag.stuck}")

print("④ 前进+跳 仍算走路")
ag = make_agent()
r1 = tick(ag, FWD_JUMP, STILL)
r2 = tick(ag, FWD_JUMP, STILL)
check("第 2 次能判卡住", r2 is True, f"r1={r1} r2={r2}")

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
