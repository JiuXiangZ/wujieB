"""零成本自检台 · T12 开关与接线（2026-11-25 树阶段重写第 4 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T12）：
  开关关 = 行为与现在完全一致。

另加三条接线本身的检查：
  · 开关开 → Agent 里确实建起了流水线
  · 开关开 → 快照解析后地图/面层/日志都有东西
  · 开关开 → 看到树、方位稳定后会自己进 W2；走到树旁就交回旧逻辑

用法：python probes/selfcheck_t12_switch.py
"""
import importlib.util
import json
import math
import os
import sys
import types

_stub = types.ModuleType("model_api")


class _StubClient:
    """假模型客户端：不联网，按预设返回快照文本。"""

    reply = ""
    calls = [0]

    def __init__(self, *a, **kw):
        pass

    def chat(self, prompt, images=()):
        _StubClient.calls[0] += 1
        return _StubClient.reply


_stub.ModelClient = _StubClient
sys.modules.setdefault("model_api", _stub)

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "agent.py")
spec = importlib.util.spec_from_file_location("agent_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def obs(x=0.0, z=0.0, yaw=0.0, pitch=0.0, y=64.0, block="grass", dist=2.3):
    return {
        "image_jpeg_base64": "",
        "inventory": [],
        "position": [x, y, z],
        "orientation": {"yaw": yaw, "pitch": pitch},
        "health": 20.0,
        "noop_action": list(mod.NOOP),
        "step": 1, "step_limit": None,
        "crosshair_hit": {"block_name": block, "block_distance": dist,
                          "traced_block_x": 3, "traced_block_y": 63, "traced_block_z": 3,
                          "harvest_level": 0, "is_tool_not_required": True, "range_meters": 10},
        "craftable": [],
        "nearby_tools": {"table": False, "furnace": False},
        "last_action": None,
    }


def fresh_agent():
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0, "max_output_tokens": 64}})
    ag.reset({"goal": ["iron_pickaxe"]})
    return ag


class Fake:
    """会动一小步的假世界：yaw/pitch 按动作真的变，前进/后退/侧移真的改位置。"""

    def __init__(self, x=0.0, z=0.0, yaw=0.0):
        self.x, self.z, self.yaw, self.pitch, self.y = x, z, yaw, 0.0, 64.0

    def obs(self, step=1, dist=2.3, inv=None):
        return {
            "image_jpeg_base64": "", "inventory": inv or [],
            "position": [self.x, self.y, self.z],
            "orientation": {"yaw": self.yaw % 360.0, "pitch": self.pitch},
            "health": 20.0, "noop_action": list(mod.NOOP),
            "step": step, "step_limit": None,
            "crosshair_hit": {"block_name": "grass", "block_distance": dist,
                              "traced_block_x": 3, "traced_block_y": 63,
                              "traced_block_z": 3, "harvest_level": 0,
                              "is_tool_not_required": True, "range_meters": 10},
            "craftable": [], "nearby_tools": {"table": False, "furnace": False},
            "last_action": None,
        }

    def apply(self, act):
        if act[4] != 12:
            self.yaw = (self.yaw + (act[4] - 12) * 15.0) % 360.0
        if act[3] != 12:
            self.pitch = max(-90.0, min(90.0, self.pitch + (act[3] - 12) * 15.0))
        rad = math.radians(self.yaw)
        fx, fz = -math.sin(rad), math.cos(rad)
        rx, rz = math.cos(rad), math.sin(rad)
        if act[0] == 1:
            self.x += fx * 0.216
            self.z += fz * 0.216
        elif act[0] == 2:
            self.x -= fx * 0.216
            self.z -= fz * 0.216
        if act[1] == 1:
            self.x -= rx * 0.216
            self.z -= rz * 0.216
        elif act[1] == 2:
            self.x += rx * 0.216
            self.z += rz * 0.216


def main():
    ok = True

    # ---------- 1 · 开关关：不建流水线，走旧逻辑 ----------
    # 注意：这里不断言"文件里一定是 False"，因为真机验证时会把开关临时翻成 True。
    # 但**提交前必须是 False** —— 所以只提示，不改值。
    print(f"0 文件里的 TREE_V2 = {mod.TREE_V2}（提交前必须是 False）")
    if mod.TREE_V2:
        print("  ⚠ 现在是 True（真机验证中？），下面的用例会临时按 False/True 各跑一遍")
    mod.TREE_V2 = False
    ag = fresh_agent()
    print(f"1 开关关 → tree_v2 = {ag.tree_v2}（期望 None）、初始阶段 {ag.phase}")
    if ag.tree_v2 is not None:
        ok = False
        print("  ✗ 开关关着还建了流水线")
    # 旧逻辑跑几步不能崩，也不该出现 [TREE] 日志
    for i in range(5):
        a = ag.act(obs())
        if not (isinstance(a, list) and len(a) == 8):
            ok = False
            print(f"  ✗ 旧逻辑第 {i} 步返回的动作不是 8 个整数：{a}")
            break
    print(f"1b 旧逻辑连跑 5 步正常，末阶段 {ag.phase}")

    # ---------- 2 · 开关开：建流水线 + 快照写图 ----------
    snap = json.dumps({
        "看到": [{"名字": "树", "水平": 0, "上下": "中", "远近": "近",
                  "规模": "中", "权重": 8},
                 {"名字": "森林", "水平": 0, "上下": "中", "远近": "中",
                  "规模": "宽", "权重": 7}],
    }, ensure_ascii=False)
    _StubClient.reply = snap
    mod.TREE_V2 = True
    try:
        ag2 = fresh_agent()
        print(f"2 开关开 → tree_v2 = {'已建' if ag2.tree_v2 else None}（期望 已建）")
        if ag2.tree_v2 is None:
            ok = False
            print("  ✗ 开关开着却没建流水线")
        world2 = Fake()
        # 现在开局有「建初图」16 拍，所以要多跑几拍快照才会落图
        for i in range(48):
            world2.apply(ag2.act(world2.obs(step=i + 1)))
        t = ag2.tree_v2
        print(f"2b 跑 8 步：快照 {t.shots} 次、面层 {t.world.summary()}、"
              f"日志 {len(t.log)} 行")
        if t.shots < 1 or len(t.world.faces) < 1:
            ok = False
            print("  ✗ 快照没有落到地图里")
        if not t.log:
            ok = False
            print("  ✗ 没有任何 [TREE] 日志")
        else:
            print(f"   日志首行：{t.log[0]}")

        # ---------- 3 · 看到树 → W2（API 选动作）→ 近档后本地扫视 → 对准树干才交接 ----------
        ag3 = fresh_agent()
        t3 = ag3.tree_v2
        world3 = Fake()
        saw_target = False
        reached = False
        got_handoff = False
        for i in range(500):
            act = ag3.act(world3.obs(step=i + 1))
            if t3.target is not None and t3.target_yaw is not None:
                saw_target = True
            if t3.aim_tree:
                reached = True
                break
            if t3.handoff:
                got_handoff = True
                break
            world3.apply(act)
            if saw_target and not reached:
                # 模拟「快照说已经很近」→ 下一步应切到本地扫视
                t3.target_band = (5.0, 13.0)
        print(f"3 看到树后进入 W2（API 选动作）= {saw_target}（期望 True）、"
              f"已交接 = {got_handoff}（期望 False：还没命中树干）")
        if not saw_target or got_handoff:
            ok = False
            print("  ✗ 没有进入 W2 或提前交接")

        # 3z · 准心对上树干（wood）且够得着 → **直接砍**（不再问模型、不需要先贴近）
        locked = False
        for k in range(12):
            o = world3.obs(step=997 + k)
            o["crosshair_hit"].update({"block_name": "wood", "block_distance": 2.0,
                                       "traced_block_x": int(world3.x),
                                       "traced_block_y": int(world3.y) + 1,
                                       "traced_block_z": int(world3.z)})
            a = ag3.act(o)
            if t3.approach_trunk or t3.handoff or (len(a) == 8 and a[5] == 3):
                locked = True          # 贴近阶段 或 直接攻击，都算"开始砍"
                break
            world3.apply(a)
        print(f"3z 准心对上树干 → 开始砍（贴身或直接攻击）= {locked}（期望 True）")
        if not locked:
            ok = False
            print("  ✗ 锁到树干后没有进入贴近阶段")
        for k in range(10):
            o2 = world3.obs(step=1010 + k)
            # 站在树干旁、准心压在树干上（交接前要求准心确实在木头上）
            o2["crosshair_hit"].update({"block_name": "wood", "block_distance": 2.0,
                                        "traced_block_x": int(world3.x),
                                        "traced_block_y": int(world3.y) + 1,
                                        "traced_block_z": int(world3.z)})
            a = ag3.act(o2)
            if t3.handoff:
                break
            world3.apply(a)
        print(f"3z2 站到树干旁后 handoff = {t3.handoff}"
              f"（期望 True：贴近了才砍，掉落物自动入包）")
        if not t3.handoff:
            ok = False
            print("  ✗ 站到旁边后没有交接")
        # 3a · 旧逻辑砍倒后会进 PICK 去追掉落物 → 应立刻被收回（[我]：不追掉落物）
        three_logs = [{"slot": 0, "item_id": "log", "variant": "", "quantity": 3,
                       "equipped": True}]
        ag3.tree_v2.handoff = True
        ag3.phase = "PICK"
        ag3.act(world3.obs(step=998, inv=three_logs))
        print(f"3a 旧逻辑进 PICK 后：handoff = {ag3.tree_v2.handoff}（期望 False，已收回）、"
              f"phase = {ag3.phase}（期望不再是 PICK）")
        if ag3.tree_v2.handoff or ag3.phase == "PICK":
            ok = False
            print("  ✗ 砍倒后还在追掉落物（应该砍完就走）")
        ag3.act(world3.obs(step=999, inv=[{"slot": 0, "item_id": "log", "variant": "",
                                           "quantity": 6, "equipped": True}]))
        print(f"3b 原木 6 根后 finished = {t3.finished}（期望 True：树阶段结束）")
        if not t3.finished:
            ok = False
            print("  ✗ 原木够了树阶段还没结束")
    finally:
        mod.TREE_V2 = False

    # ---------- 3b · 真实出生点 + 准心打空：不许崩、不许原地后退 ----------
    # 真机 `world-cleauavd` 就是在这里崩的（TreeAttendant 用了没定义的 TURN_TOL），
    # 而更早的 `world-zkdx14nz` 是"打空判成禁行 → 每步后退 → 看门狗循环"。
    _StubClient.reply = json.dumps({"看到": []}, ensure_ascii=False)
    mod.TREE_V2 = True
    try:
        ag5 = fresh_agent()

        def spawn_obs(i):
            o = obs(x=-258.5, z=-145.5, yaw=0.0, y=72.0)
            o["crosshair_hit"] = {"block_name": None, "block_distance": None,
                                  "traced_block_x": None, "traced_block_y": None,
                                  "traced_block_z": None, "harvest_level": 0,
                                  "is_tool_not_required": True, "range_meters": 10}
            o["step"] = i + 1
            return o

        acts = []
        try:
            for i in range(10):
                acts.append(ag5.act(spawn_obs(i)))
        except Exception as exc:                 # noqa: BLE001
            ok = False
            print(f"  ✗ 出生点 + 准心打空直接崩了：{type(exc).__name__}: {exc}")
        backward = sum(1 for a in acts if a[0] == 2)
        print(f"3b 出生点准心打空跑 10 步：返回 {len(acts)} 个动作、其中后退 {backward} 个"
              f"（期望 0，打空不该让人一直往后退）")
        if acts and backward > 0:
            ok = False
            print("  ✗ 还在把「准心打空」当禁行")
        if not all(isinstance(a, list) and len(a) == 8 for a in acts):
            ok = False
            print("  ✗ 有动作不是 8 个整数")
    finally:
        mod.TREE_V2 = False

    # ---------- 3c · 前方是悬崖：只标「格 + 置信」，转一圈找路，然后交给 W1 ----------
    # [我] 2026-11-25 定：本地读数只证明那一格不能踩 → 标格，不画区域（区域归 API 快照）
    _StubClient.reply = json.dumps({
        "看到": [{"名字": "树", "水平": 0, "上下": "中", "远近": "中",
                  "规模": "中", "权重": 8}],
    }, ensure_ascii=False)
    mod.TREE_V2 = True
    try:
        ag6 = fresh_agent()
        t6 = ag6.tree_v2
        cliff_world = Fake()
        turned = 0
        for i in range(60):
            act = ag6.act(cliff_world.obs(step=i + 1, dist=7.95))   # g≈−4 → 悬崖
            if act[4] != 12:
                turned += 1
            cliff_world.apply(act)
            if t6.cliff_cooldown > 0:
                break
        danger_cells = [k for k, v in t6.world.cells.items() if v.get("危险置信")]
        faces = [f for f in t6.world.faces if "禁区" in f["候选"]]
        conf = [t6.world.cells[k]["危险置信"] for k in danger_cells]
        print(f"3c 悬崖：转了 {turned} 拍（期望 7~8：转一圈找路）、"
              f"标了 {len(danger_cells)} 个危险格、置信={conf}（期望 1~3，看几次累积）、"
              f"画区域 {len(faces)} 个（期望 0：本地不画区域）、"
              f"是否进冷却 {t6.cliff_cooldown > 0}（期望 True）")
        if turned < 7:
            ok = False
            print("  ✗ 没有转一圈找可走方向")
        if not danger_cells:
            ok = False
            print("  ✗ 悬崖没有记到格层")
        if faces:
            ok = False
            print("  ✗ 本地观测不该画区域（那是 API 快照的事）")
        if not t6.cliff_cooldown:
            ok = False
            print("  ✗ 一圈都不通后没有交回 W1（应进冷却）")
    finally:
        mod.TREE_V2 = False

    # ---------- 4 · 快照解析失败不炸、沿用旧图 ----------
    _StubClient.reply = "我看不清"
    mod.TREE_V2 = True
    try:
        ag4 = fresh_agent()
        ag4.tree_v2.init_done = True          # 跳过建初图（假观测不会改变朝向）
        ag4.tree_v2.init_readings = [{"方向": 0.0, "俯仰": 0.0, "方块": "grass",
                                      "距离": 2.0, "格": (0, 63, 2)}]
        for i in range(24):
            ag4.act(obs())
        print(f"4 模型乱答 → 步数继续 {ag4.step}、日志含「解析失败」="
              f"{any('解析失败' in x for x in ag4.tree_v2.log)}（期望 True）")
        if not any("解析失败" in x for x in ag4.tree_v2.log):
            ok = False
            print("  ✗ 解析失败没有被兜住")
    finally:
        mod.TREE_V2 = False

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
