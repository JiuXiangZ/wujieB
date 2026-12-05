"""水门兜底自检（0 成本，假观测，不占环境步、不调模型）。

覆盖 [我] 2026-12-05 定的改动：**水门前绕行两侧都开不起来 → 后退 + 放弃这棵树**。
  ① 场景重放（f1 / world-5fz7fb2a 步 2143~5999）：有锁定树、面前那一列核过是水、
     左右两侧都在 b_det_bad 里 → 这一拍必须**给出后退动作**，并且**放弃这棵树**
  ② 原路够长时 → 进入"沿原路退"模式（动作还是 NOOP，但 retreat_left > 0）
  ③ 兜底要打日志（以前整整 3855 拍一行日志都没有）

跑法：python probes/selfcheck_water_bailout.py    （退出码 0 = 全过）
"""
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
import tree_stage as T      # noqa: E402

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FWD = [1, 0, 0, 12, 12, 0, 0, 0]
BAD = []


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


def make_stage():
    said = []
    st = T.TreeStage(ask=lambda *a, **k: [], log_count=lambda obs: 0,
                     say=lambda m: said.append(str(m)))
    st.said = said
    return st


def water_obs(pos=(64.5, 63.0, 250.5), yaw=0.0):
    """准心命中 1.9 米外的水（和 f1 那一拍同一个几何）。"""
    return {
        "position": list(pos),
        "orientation": {"yaw": yaw, "pitch": 0.0},
        "crosshair_hit": {"block_name": "water", "block_distance": 1.9,
                          "traced_block_x": 64, "traced_block_y": 62,
                          "traced_block_z": 251},
        "inventory": [], "image_jpeg_base64": "", "step": 2143,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": {"action": FWD},
    }


def arm_deadlock(st, obs):
    """摆出"当前格左右都走不通"的现场：已锁树、面前那一列已核过是水、当前格左右都试过不行。

    注意（[我] 2026-12-05 定）：判断只看**当前格的左右**（side_bad_memo），
    不再看 b_det_bad 那本跟位置无关的旧账 —— 旧账标死也不再影响（见用例 ④）。
    """
    st.has_tree = True
    st.lock_target = (64, 66, 251)
    st.near_locked = False
    st.b_det_base = 0.0
    st.b_det_ang = None
    st.b_det_bad = set()            # 旧账为空：旧账已不参与判断
    st.insp_on = False
    pos = obs["position"]
    yaw = obs["orientation"]["yaw"]
    fx, fz = T.front_cell(pos, yaw)
    st.map.cell(fx, fz)["mark"].add("验")   # 面前那一列=已核过的水
    st.side_bad_memo = {st._cell_key(pos): {"左", "右"}}   # 当前格左右都试过不行


print("① 死锁现场 → 必须后退 + 弃树（原路太短，发后退+跳）")
st = make_stage()
obs = water_obs()
arm_deadlock(st, obs)
act = st._water_gate(obs, list(FWD))
check("动作是后退（第 1 个域 = 2）", act[0] == 2, f"act={act}")
check("同时带跳（第 3 个域 = 1，防退进下坡爬不上来）", act[2] == 1, f"act={act}")
check("放弃这棵树（has_tree=False）", st.has_tree is False)
check("绕行状态清空", st.b_det_ang is None and not st.b_det_bad)
check("打了日志", any("后退" in s and "放弃这棵树" in s for s in st.said), str(st.said[-1:]))

print("② 同一拍反复问 → 每拍都必须有动作 + 有日志（不许静默 NOOP）")
st = make_stage()
obs = water_obs()
arm_deadlock(st, obs)
acts = [st._water_gate(obs, list(FWD)) for _ in range(5)]
noop_n = sum(1 for a in acts if a == NOOP)
check("5 拍里没有一拍是 NOOP", noop_n == 0, f"NOOP={noop_n} acts={acts}")
check("每拍都是后退+跳", all(a[0] == 2 and a[2] == 1 for a in acts), f"acts={acts}")
check("每拍都有日志", len(st.said) >= 5, f"日志 {len(st.said)} 条，最后一条={st.said[-1:]}")
check("已经弃树后不再判'面前是水'（has_tree=False）", st.has_tree is False)

print("③ 原路够长 → 进入「沿原路退」模式")
st = make_stage()
obs = water_obs()
arm_deadlock(st, obs)
st.trail = [(64, 250), (64, 249), (64, 248), (64, 247)]
st.prev = (64.5, 250.5)
act = st._water_gate(obs, list(FWD))
check("进入退路模式（retreat_left > 0）", st.retreat_left > 0, f"retreat_left={st.retreat_left}")
check("也放弃了这棵树", st.has_tree is False)
check("日志说'沿原路'", any("沿原路" in s for s in st.said), str(st.said[-2:]))

print("④ 关键回归：旧账标死左右、但当前格没标 → 绕行必须能开起来（不许弃树）")
st = make_stage()
obs = water_obs()
arm_deadlock(st, obs)
st.b_det_bad = {-1, 1}              # 旧账：左右都试过不行（跟位置无关那本）
st.side_bad_memo = {}               # 当前格：左右都没试过
ok_start = st._b_detour_start(0.0, obs["position"])
check("能开绕行（返回 True）", ok_start is True)
check("绕行方向已设好", st.b_det_ang is not None, f"b_det_ang={st.b_det_ang}")
act = st._water_gate(obs, list(FWD))
check("没有弃树", st.has_tree is True)

print("⑤ A 链（没有锁定树）两侧都不行 → 不许原地 NOOP，要换扇区")
st = make_stage()
obs = water_obs()
st.has_tree = False
st.insp_on = False
pos = obs["position"]
yaw = obs["orientation"]["yaw"]
fx, fz = T.front_cell(pos, yaw)
st.map.cell(fx, fz)["mark"].add("验")      # 面前那一列=已核过的水
st.side_bad_memo = {st._cell_key(pos): {"左", "右"}}   # 当前格左右都试过
st.sector = 0
st.sectors = [{"fail": 0}]
st.sector_pos = None
act = st._water_gate(obs, list(FWD))
check("这一拍给后退+跳（不是 NOOP）", act[0] == 2 and act[2] == 1, f"act={act}")
check("扇区作废、让 pick 重选", st.sector is None, f"sector={st.sector}")
check("打了日志", len(st.said) > 0, str(st.said[-1:]))

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
