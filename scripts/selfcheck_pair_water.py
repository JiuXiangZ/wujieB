"""水里脱困自检（0 成本，假观测，不占环境步、不调模型）。

覆盖 [我] 2026-12-05 定的判据（照原话）：
  **低头 90° 看自己脚下**：命中的是**脚层**水 = 人正处在一格水里 → 转身朝来路返回；
  命中的是**头层**水 = 已泡深水 → 不救，等死重来。
重放 run/tun46-out/world-ipo697fw 步 7946 那个现场（人站 (147.50,62.00,185.48)、脚下是水）。

跑法：python probes/selfcheck_pair_water.py    （退出码 0 = 全过）
"""
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
sys.path.append(os.path.join(_here, "..", "wujie-world-starter"))   # model_api
import agent as A      # noqa: E402

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
BAD = []


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


def make_agent():
    ag = A.Agent.__new__(A.Agent)
    ag.step = 7946
    ag.map = A.WorldMap()
    ag.pos_hist = [(144.5, 185.5), (145.5, 185.5), (146.5, 185.5), (147.5, 185.5)]
    ag.water_checked = False
    ag.water_resc_left = 0
    ag.water_resc_tgt = None
    ag.water_resc_stuck = 0
    ag.water_resc_pos = None
    return ag


def obs(pos=(147.5, 62.0, 185.5), yaw=180.0, pitch=0.0, name="water", d=0.75,
        cell=(147, 62, 185)):
    return {
        "position": list(pos),
        "orientation": {"yaw": yaw, "pitch": pitch},
        "crosshair_hit": {"block_name": name, "block_distance": d,
                          "traced_block_x": cell[0], "traced_block_y": cell[1],
                          "traced_block_z": cell[2]},
        "inventory": [], "image_jpeg_base64": "", "step": 7946,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": {"action": NOOP},
    }


print("① 平视 → 先低头 90°")
ag = make_agent()
act = ag.water_rescue_step(obs(pitch=0.0))
check("这一拍是低头（第 4 个域 = 18）", act is not None and act[3] == 18, f"act={act}")

print("② 低头 90° 读到【脚层】水 → 转身朝来路")
ag = make_agent()
act = ag.water_rescue_step(obs(pitch=90.0, cell=(147, 62, 185)))
check("这一拍不动作", act == NOOP, f"act={act}")
check("目标换来路格 (146,185)", ag.water_resc_tgt == (146, 185), f"tgt={ag.water_resc_tgt}")
check("进入脱困（left>0）", ag.water_resc_left > 0, f"left={ag.water_resc_left}")
check("这一格记成水", ag.map.cell(147, 185)["水置信"] == 3)

print("③ 低头 90° 读到【头层】水 → 不救，等死重来")
ag = make_agent()
out = ag.water_rescue_step(obs(pitch=90.0, cell=(147, 63, 185)))
check("不启动脱困（left=0）", ag.water_resc_left == 0, f"left={ag.water_resc_left}")
check("返回 None（原流程照常）", out is None, f"out={out}")
check("标记自检已完成", ag.water_checked is True)

print("④ 朝来路走：先转身，再前进；3 拍没挪动就带跳")
ag = make_agent()
ag.water_rescue_step(obs(pitch=90.0))             # 启动脱困
act_turn = ag.water_rescue_step(obs(yaw=180.0))
check("转身或前进二者之一", act_turn is not None and (act_turn[4] != 12 or act_turn[0] == 1),
      f"act={act_turn}")
ag.water_resc_stuck = 3
ag.water_resc_pos = (147.5, 185.5)                # 前三拍位置没变
act_jump = ag.water_rescue_step(obs(yaw=90.0))    # 正对来路（-x 方向 = yaw 90°）
check("卡住 3 拍 → 前进+跳", act_jump[0] == 1 and act_jump[2] == 1, f"act={act_jump}")

print("⑤ 站到来路那一格 → 交回原流程")
ag = make_agent()
ag.water_rescue_step(obs(pitch=90.0))             # 启动
out = ag.water_rescue_step(obs(pos=(146.5, 62.0, 185.5), yaw=0.0))   # 已到 (146,185)
check("返回 None（交回原流程）", out is None, f"out={out}")
check("脱困状态已清", ag.water_resc_left == 0 and ag.water_resc_tgt is None)

print("⑥ 脚下不是水 → 直接放行")
ag = make_agent()
out = ag.water_rescue_step(obs(pitch=90.0, name="grass_block", d=1.62, cell=(147, 61, 185)))
check("返回 None", out is None, f"out={out}")
check("标记自检已完成", ag.water_checked is True)

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
