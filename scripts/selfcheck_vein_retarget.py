"""矿脉「反推站位」自检（0 成本，假观测，不占环境步、不调模型）。

覆盖 [我] 2026-12-05 定的两条：
  ① 换一块矿 → 反推站位作废（`_vein_reset_stand`）；
  ② 对不准不许一次就弃窝 → 先重新反推站位重试一次，第二次才对不准才换下一处。

依据 f2 / world-igfwwhy2 步 5590：第三块矿准心偏 3 格就直接弃窝，只拿到 2 块。

跑法：python probes/selfcheck_vein_retarget.py    （退出码 0 = 全过）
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
    ag.vein = {"stage": "MINE", "target": (129, 50, 177), "u": (0, -1), "rule": "FRONT",
               "i": 0, "aim": 0, "cands": [], "next": None, "moves": 0, "pending": [],
               "stand_done": False, "stand_th": None, "stand_n": 0,
               "aim_retry": 0, "atk": 0}
    ag.vein_cap_failed = False
    ag.furnace_ready = False
    ag.vein_last_ore = None
    ag.VEIN_NEED = 3
    ag.vein_open = set()
    ag.vein_mined = 0
    ag.tun_path = [(129, 181)]
    ag.tun_hdir = (1, 0)
    ag.step = 5590
    ag.said = []
    # 站不到"算得出射线"的位置（模拟 f2 那种被挡的情况）→ 直接判对不准
    ag._vein_pick_stand = lambda *a, **k: None
    return ag


def obs():
    return {
        "position": [129.5, 51.0, 181.5],
        "orientation": {"yaw": 0.0, "pitch": 0.0},
        "crosshair_hit": {"block_name": "stone", "block_distance": 1.0,
                          "traced_block_x": 129, "traced_block_y": 50,
                          "traced_block_z": 180},
        "inventory": [], "image_jpeg_base64": "", "step": 5590,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": {"action": NOOP},
    }


print("① 换矿 → 反推站位必须作废")
v = {"stand_done": True, "stand_th": 60, "stand_n": 7, "aim_retry": 1}
A.Agent._vein_reset_stand(v)
check("stand_done 清零", v["stand_done"] is False)
check("stand_th 清空", v["stand_th"] is None)
check("stand_n 清零", v["stand_n"] == 0)
check("aim_retry 清零（新矿有自己的重试机会）", v["aim_retry"] == 0)

print("② 第一次对不准 → 重新反推站位再试（不弃窝）")
ag = make_agent()
for _ in range(40):                      # 先对准（每拍转一格），再走到「对不准」分支
    ag.vein_step(obs())
    if ag.vein is None or ag.vein["aim_retry"] == 1:
        break
check("走到重试分支（aim_retry=1）", ag.vein is not None and ag.vein["aim_retry"] == 1,
      f"vein={None if ag.vein is None else ag.vein['aim_retry']}")
check("反推站位已作废（下一拍会重算）", ag.vein is not None and ag.vein["stand_done"] is False)
check("没有弃窝（vein 还在）", ag.vein is not None)

print("③ 第二次仍对不准 → 才换下一处 / 回矿道")
ag2 = make_agent()
ag2.vein["aim_retry"] = 1            # 模拟"重试已用过"
for _ in range(40):
    ag2.vein_step(obs())
    if ag2.vein is None:
        break
check("弃窝后回矿道（vein=None）", ag2.vein is None)
check("阶段切到 RESTORE_TUN", getattr(ag2, "tun_v2_stage", None) == "RESTORE_TUN",
      f"stage={getattr(ag2, 'tun_v2_stage', None)}")

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
