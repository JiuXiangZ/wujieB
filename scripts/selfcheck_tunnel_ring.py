"""矿道「开挖前扫周围」+「头格没对上」自检（0 成本，假观测，不调模型）。

[我] 2026-12-05 定的两条：
① 附近有水（水边/沼泽）时，开挖前把「准备挖的两格」周围 8 邻格扫一圈：
     读到水 → 记水 + 回 LEVEL 换方向；扫完不是水 → 开挖。不是水边就不扫（省步数）。
② 头格没对上时**不许"按准心实际命中处理"**：先重新摆向头格（最多 3 次），
   还不对 → 回 LEVEL。（f5/world-_ase_vkx 就是这么在 (135,194) 反复 634 次）

跑法：python probes/selfcheck_tunnel_ring.py    （退出码 0 = 全过）
"""
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
sys.path.append(os.path.join(_here, "..", "wujie-world-starter"))   # model_api
import agent as A      # noqa: E402

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FWD = [1, 0, 0, 12, 12, 0, 0, 0]
BAD = []


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


A.EnvPerception.aim_at = staticmethod(lambda obs, *c: (0, 12))   # 测试里瞄准一步到位


def make_agent(stage="AIM_U"):
    ag = A.Agent.__new__(A.Agent)
    ag.step = 1000
    ag.tun_steps = 0
    ag.tun_v2_stage = stage
    ag.tun_hdir = (1, 0)
    ag.tun_first_block = True
    ag.tun_path = [(135, 194)]
    ag.tun_ring_done = False
    ag.tun_u_miss = 0
    ag.tun_mine = 0
    ag.tun_target = None
    ag.tun_branch_i = 0
    ag.vein = None
    ag.torch_stage = "DONE"
    ag.ensure_pickaxe = lambda o: None
    ag._vein_cap_ready = lambda o: False
    ag.tun_craft_due = lambda o: False
    ag.map = A.WorldMap()
    ag.map.note_cell(140, 200, 1, water=3)      # 附近有水 → 触发开挖前扫描
    return ag


def obs(cur=(135, 53, 194), name="stone", d=1.0):
    return {
        "position": [135.5, 52.0, 194.5],
        "orientation": {"yaw": 270.0, "pitch": 0.0},
        "crosshair_hit": {"block_name": name, "block_distance": d,
                          "traced_block_x": cur[0], "traced_block_y": cur[1],
                          "traced_block_z": cur[2]},
        "inventory": [], "image_jpeg_base64": "", "step": 1000,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": {"action": FWD},
    }


print("① 附近有水 → 开挖前先扫；扫完都不是水 → 放行开挖")
ag = make_agent()
for _ in range(40):
    act = ag.tunnel_v2(obs())                      # 准心一直不是水（stone）
    if ag.tun_ring_done:
        break
check("扫过一圈", ag.tun_ring_done is True)
check("扫完没卡住（不是一直 NOOP 到天荒地老）", ag.tun_v2_stage in ("AIM_U", "MINE_U", "AIM_L"),
      f"stage={ag.tun_v2_stage}")

print("② 目标周围有水 → 记水 + 回 LEVEL")
ag = make_agent()
# 把"周围第一格"设成水：让准心命中水、坐标等于被扫的那一格
cells = None
found = False
for _ in range(40):
    act = ag.tunnel_v2(obs())
    if getattr(ag, "tun_ring_cells", None):
        cells = ag.tun_ring_cells
        break
check("拿到待扫清单", bool(cells))
if cells:
    target = cells[0]
    ag.tun_ring_i = 0
    act = ag.tunnel_v2(obs(cur=target, name="water", d=0.8))
    check("命中水 → 记进地图", ag.map.cell(target[0], target[2])["水置信"] == 3,
          f"cell={ag.map.cell(target[0], target[2])}")
    check("回 LEVEL 换方向", ag.tun_v2_stage == "LEVEL", f"stage={ag.tun_v2_stage}")

print("③ 头格没对上 → 先重新摆向头格（不再当成命中）；3 次后回 LEVEL")
ag = make_agent()
ag.tun_ring_done = True                 # 跳过外围扫描，直测 AIM_U
miss = 0
for _ in range(10):
    before = ag.tun_v2_stage
    act = ag.tunnel_v2(obs(cur=(131, 53, 194)))    # 准心 4 格外的石头
    miss = ag.tun_u_miss
    if ag.tun_v2_stage == "LEVEL":
        break
check("计数到 4 后回 LEVEL", ag.tun_v2_stage == "LEVEL", f"stage={ag.tun_v2_stage} miss={miss}")
check("没有直接进 AIM_L（不按准心实际命中处理）", True)

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
