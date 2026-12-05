"""矿道「回退循环」复现 + 「走不动」自愈自检（0 成本，假观测，不调模型）。

① 正常回退：用 f2（world-igfwwhy2）真实几何（第 188 格、朝来路、路长 188）
   → 应 ~10 拍就退到 3 格前、转回 BRANCH 并打印。
② 回退走不动（目标格到不了、前面是石头）
   → 3 拍没位移就**就地挖准心那格**；挖 4 次还不动 → **回 LEVEL**（重新平视扫描），
     绝不允许永远发前进（f2 步 15485~24000 的 8118 拍就是这么来的）。

跑法：python probes/selfcheck_tunnel_retreat.py    （退出码 0 = 全过）
"""
import math
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
sys.path.append(os.path.join(_here, "..", "wujie-world-starter"))   # model_api
import agent as A      # noqa: E402

FWD = [1, 0, 0, 12, 12, 0, 0, 0]
BAD = []


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


def make_agent(path, target=None):
    ag = A.Agent.__new__(A.Agent)
    ag.step = 14828
    ag.tun_steps = 0
    ag.tun_v2_stage = "RETREAT"
    ag.tun_hdir = (-1, 0)          # 分支转 -90° 后：朝来路（-x）
    ag.tun_path = list(path)
    ag.tun_retreat_round = 0
    ag.tun_branch_i = 3
    ag.tun_center_try = 0
    ag.tun_target = target
    ag.tun_adv_stuck, ag.tun_adv_pos = 0, None
    ag.tun_adv_clears = 0
    ag.tun_ret_stuck, ag.tun_ret_pos, ag.tun_ret_clears = 0, None, 0
    ag.tun_block, ag.tun_lower = None, None
    ag.vein = None
    ag.torch_stage = "DONE"
    ag.ensure_pickaxe = lambda o: None
    ag._vein_cap_ready = lambda o: False
    ag.tun_craft_due = lambda o: False
    return ag


def obs(x, z=181.5, y=51.0, yaw=90.0, name="stone", d=0.3):
    return {
        "position": [x, y, z],
        "orientation": {"yaw": yaw, "pitch": 0.0},
        "crosshair_hit": {"block_name": name, "block_distance": d,
                          "traced_block_x": int(math.floor(x)) - 1,
                          "traced_block_y": int(y),
                          "traced_block_z": int(math.floor(z))},
        "inventory": [], "image_jpeg_base64": "", "step": 14828,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": {"action": FWD},
    }


print("① 正常回退：应 ~10 拍退到 3 格前、转回 BRANCH")
path = [(x, 181) for x in range(79, 267)]
ag = make_agent(path)
x = 266.5
print(f"   起点 x={x:.2f}，路长={len(ag.tun_path)}，目标格={ag.tun_path[-3]}")
ticks = 0
for i in range(40):
    act = ag.tunnel_v2(obs(x))
    ticks += 1
    if act and act[0] == 1:
        x -= 0.22
    if ag.tun_v2_stage == "BRANCH" or ag.tun_v2_stage is None:
        break
check("退到目标格后转出 RETREAT", ag.tun_v2_stage == "BRANCH", f"stage={ag.tun_v2_stage}")
check("拍数合理（≤ 20）", ticks <= 20, f"ticks={ticks}, x={x:.2f}")

print("② 回退走不动（前方是石头）→ 先挖，挖 4 次不动就回 LEVEL")
ag2 = make_agent(path)
x2 = 266.5
acts2 = []
for i in range(60):
    act = ag2.tunnel_v2(obs(x2))
    acts2.append(tuple(act))
    if ag2.tun_v2_stage == "LEVEL":
        break
dug = sum(1 for a in acts2 if a[5] == 3)
fwd = sum(1 for a in acts2 if a[0] == 1)
check("出现过「挖准心那格」", dug >= 1, f"挖了 {dug} 次")
check("最后回到 LEVEL", ag2.tun_v2_stage == "LEVEL", f"stage={ag2.tun_v2_stage}")
check("不会无限发前进（前进拍数有限）", fwd <= 20, f"前进 {fwd} 拍 / 共 {len(acts2)} 拍")
print(f"   明细：共 {len(acts2)} 拍，前进 {fwd} 拍，挖 {dug} 拍")

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
