"""零成本自检台 · T4 动作组（2026-11-25 树阶段重写第 2 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T4）：
  每组的前置 / 终止 / 判据都能被伪造观测触发一次；另加一条「走一半被挡就中止」。

这里带一个极简模拟器：把 Agent 返回的 8 整数动作真的作用到 yaw / pitch / 位置上
（转头 15°/格、走动 0.216 格/步，都按 game-reference 的实测值），因此测的是**闭环**，
不是「函数返回值对不对」。

用法：python probes/selfcheck_t4_skills.py
"""
import importlib.util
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

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "agent.py")
spec = importlib.util.spec_from_file_location("agent_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class Sim:
    """极简闭环模拟器：动作 → yaw/pitch/位置。"""

    def __init__(self, x=0.0, z=0.0, yaw=0.0, pitch=0.0, stride=0.216, y=64.0):
        self.x, self.z, self.yaw, self.pitch = x, z, yaw, pitch
        self.stride, self.y = stride, y

    def obs(self, block=None, cell=None, dist=2.3):
        hit = {"block_name": block, "block_distance": dist if block else None,
               "traced_block_x": None if cell is None else cell[0],
               "traced_block_y": None if cell is None else cell[1],
               "traced_block_z": None if cell is None else cell[2]}
        return {"position": [self.x, self.y, self.z],
                "orientation": {"yaw": self.yaw % 360, "pitch": self.pitch},
                "crosshair_hit": hit, "inventory": [], "step": 1}

    def apply(self, act):
        if act[4] != 12:
            self.yaw = (self.yaw + (act[4] - 12) * 15.0) % 360.0
        if act[3] != 12:
            self.pitch = max(-90.0, min(90.0, self.pitch + (act[3] - 12) * 15.0))
        rad = math.radians(self.yaw)
        fx, fz = -math.sin(rad), math.cos(rad)
        if act[0] == 1:
            self.x += fx * self.stride
            self.z += fz * self.stride
        elif act[0] == 2:
            self.x -= fx * self.stride
            self.z -= fz * self.stride


def run_group(sk, sim, obs_kw=None, limit=200):
    """持续喂观测直到这一组结束，返回（回报, 用了多少步）。"""
    obs_kw = obs_kw or {}
    for i in range(limit):
        act, rep = sk.step(sim.obs(**obs_kw))
        if rep is not None:
            return rep, i + 1
        sim.apply(act)
    return None, limit


def main():
    ok = True

    # ---------- 1 · Turn_to：转到 90°，再转 100°（吸附到 105° 后容差内）----------
    for target, label in ((90.0, "整 90°"), (100.0, "100°（吸附到 105° 后差 5°）")):
        sk = mod.Skills()
        sim = Sim(yaw=0.0)
        started = sk.start("Turn_to", sim.obs(), 方位=target)
        rep, n = run_group(sk, sim)
        print(f"1 Turn_to {label}: 启动={started} 结果={rep['结果']} 步数={rep['步数']} "
              f"末朝向={sim.yaw:.0f}° 终点误差={rep['终点误差']}°")
        if not started or rep["结果"] != "成功" or rep["终点误差"] > mod.Skills.TURN_TOL:
            ok = False
            print("  ✗ 转不到位")
    # 前置：缺参数不许启动
    if mod.Skills().start("Turn_to", Sim().obs()):
        ok = False
        print("  ✗ 缺参数也启动了")

    # ---------- 2 · Walk_forward：走 4 格 ----------
    sk = mod.Skills()
    sim = Sim()
    sk.start("Walk_forward", sim.obs(), 格数=4)
    rep, n = run_group(sk, sim)
    print(f"2 Walk_forward 4 格: 结果={rep['结果']} 步数={rep['步数']} 实际走格={rep['实际走格']}"
          f"（4 格 × 4.6 步 ≈ 19 步）")
    if rep["结果"] != "成功" or rep["实际走格"] < 3.2:
        ok = False
        print("  ✗ 没走到 0.8 倍格数")
    # 前置：格数 0 不许启动
    if mod.Skills().start("Walk_forward", Sim().obs(), 格数=0):
        ok = False
        print("  ✗ 格数 0 也启动了")

    # ---------- 3 · Walk_forward 走一半被挡 → 中止 ----------
    sk = mod.Skills()
    sim = Sim()
    sk.start("Walk_forward", sim.obs(), 格数=12)

    class Fixed(Sim):
        def apply(self, act):
            pass                       # 怎么走都不动（前面是墙）

    stuck = Fixed()
    acts_stuck = []
    for i in range(30):
        act, rep = sk.step(stuck.obs())
        acts_stuck.append(list(act))
        if rep is not None:
            break
    jumped = sum(1 for a in acts_stuck if a[2] == 1)
    print(f"3 前进被挡: 结果={rep['结果']} 被挡={rep['被挡']} 步数={rep['步数']}"
          f"、其中跳了 {jumped} 次（期望 >0：走不动先跳，[我] 2026-11-25）")
    if rep["结果"] != "中止" or not rep["被挡"]:
        ok = False
        print("  ✗ 被挡没有及时中止")
    if jumped == 0:
        ok = False
        print("  ✗ 走不动时没有尝试跳跃")

    # ---------- 4 · Walk_to_point：从 (0,0) 走到 (8,0) ----------
    sk = mod.Skills()
    sim = Sim()
    sk.start("Walk_to_point", sim.obs(), x=8.0, z=0.0)
    rep, n = run_group(sk, sim)
    print(f"4 Walk_to_point (8,0): 结果={rep['结果']} 步数={rep['步数']} "
          f"终点误差={rep['终点误差']}（期望 成功 / ≤1.5）")
    if rep["结果"] != "成功" or rep["终点误差"] > mod.Skills.TO_POINT_TOL:
        ok = False
        print("  ✗ 没走到点")

    # ---------- 5 · Look_round：4 向 × 2 档 ----------
    sk = mod.Skills()
    sim = Sim()
    sk.start("Look_round", sim.obs())
    rep, n = run_group(sk, sim, obs_kw={"block": "grass", "cell": (5, 63, 5)})
    print(f"5 Look_round: 结果={rep['结果']} 读数={len(rep['读数'])} 条 步数={rep['步数']}"
          f"（期望 8 条，末朝向回到原方向 {sim.yaw:.0f}°）")
    if rep["结果"] != "成功" or len(rep["读数"]) != len(mod.Skills.SCAN_RAYS):
        ok = False
        print("  ✗ 读数条数不对")
    dirs = [x["方位档"] for x in rep["读数"]]
    if dirs != [0, 0, 6, 6, 12, 12, 18, 18]:
        ok = False
        print(f"  ✗ 扫描方位序列不对：{dirs}")
    if abs(sim.yaw % 360) > 1e-6:
        ok = False
        print("  ✗ 扫完没有回到原朝向")

    # ---------- 6 · Clear_one ----------
    sk = mod.Skills()
    sim = Sim()
    if sk.start("Clear_one", sim.obs()):        # 准心什么都没有
        ok = False
        print("  ✗ 准心没指方块也启动了")

    sk = mod.Skills()
    sim = Sim()
    started = sk.start("Clear_one", sim.obs(block="gravel", cell=(1, 63, 1)))
    hits = 5
    for i in range(40):
        blocking = i < hits
        act, rep = sk.step(sim.obs(block="gravel" if blocking else None,
                                   cell=(1, 63, 1) if blocking else None))
        if rep is not None:
            print(f"6 Clear_one 打 5 下后消失: 启动={started} 结果={rep['结果']} "
                  f"步数={rep['步数']} 说明={rep['说明']}")
            if rep["结果"] != "成功" or rep["步数"] > 8:
                ok = False
                print("  ✗ 方块消失后没有立刻收工")
            break

    # 永远打不掉 → 26 步超时
    sk = mod.Skills()
    sk.start("Clear_one", Sim().obs(block="stone", cell=(2, 63, 2)))
    for i in range(40):
        act, rep = sk.step(Sim().obs(block="stone", cell=(2, 63, 2)))
        if rep is not None:
            print(f"6b 一直打不掉: 结果={rep['结果']} 步数={rep['步数']}（期望 超时 / 27）")
            if rep["结果"] != "超时" or rep["步数"] > mod.Skills.CLEAR_MAX + 2:
                ok = False
                print("  ✗ 清不掉时没有按上限停手")
            break

    # ---------- 7 · 前置无水（只认格级证据；扇形不封路）----------
    world = mod.WorldMap()
    # [我] 定的规矩：能不能走只看格级证据（准心确认/走过），扇形只做方向降权
    world.note_cell(0, 10, 10, water=3)
    sk = mod.Skills(world)
    sim = Sim(z=0.0)
    before = sk.start("Walk_forward", sim.obs(), 格数=4)      # 起点在缓冲外，可以走
    sk.run = None
    sk2 = mod.Skills(world)
    sim2 = Sim(z=10.0)                                        # 站在水里/缓冲内
    after = sk2.start("Walk_forward", sim2.obs(), 格数=4)
    print(f"7 前置无水：起点可走时启动={before}（期望 True）"
          f"、站在水缓冲里启动={after}（期望 False）")
    if not before or after:
        ok = False
        print("  ✗ 水的「前置无水」没生效")

    # ---------- 3b · 跳不上去 → **先瞄一眼确认是树叶**才挖（[我] 2026-11-26）----------
    def obs_at(yaw, pitch, cell, block):
        o = Sim().obs()
        o["orientation"] = {"yaw": yaw, "pitch": pitch}
        o["crosshair_hit"].update({"block_name": block, "block_distance": 2.0,
                                   "traced_block_x": cell[0], "traced_block_y": cell[1],
                                   "traced_block_z": cell[2]})
        return o

    # 情况①：头顶判定的那格确实是 leaves → 应该开始攻击
    sk = mod.Skills()
    r = {"没动": 2, "跳": 0}
    cell = (3, 66, 3)                                  # 脚底 64 → 头顶 +2
    o_leaf = obs_at(315.0, -10.0, cell, "leaves")
    sk._clear_above(o_leaf, r)                         # 第一次：建候选
    a, st = sk._clear_above(o_leaf, r)                 # 第二次：已对准 → 动手
    print(f"3b 瞄准命中的是 leaves → 状态={st}（期望 mine）、攻击={a[5] == 3}（期望 True）")
    if st != "mine" or a[5] != 3:
        ok = False
        print("  ✗ 确认是树叶时没有挖")

    # 情况②：同一格是实心地形 stone → **不许挖**（不泛化）
    sk = mod.Skills()
    r = {"没动": 2, "跳": 0}
    o_stone = obs_at(315.0, -10.0, cell, "stone")
    mine_hits = 0
    status = None
    for _ in range(30):
        a, st = sk._clear_above(o_stone, r)
        if a is not None and a[5] == 3:
            mine_hits += 1
        status = st
        if st in ("none", "done"):
            break
    print(f"3b2 瞄准命中的是 stone → 攻击次数={mine_hits}（期望 0：不是树叶就不挖）、"
          f"最终状态={status}")
    if mine_hits != 0:
        ok = False
        print("  ✗ 对非树叶方块也动手了（泛化了）")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
