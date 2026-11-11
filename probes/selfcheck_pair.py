"""零成本自检台 · PAIR（两格交界下挖法）状态机

目的：不开 Docker、不调模型、0 token，用**假世界**把 dig_pair 的九个
      子状态完整走一遍，验证三件事：
        1. 每个动作都是合法的 8 整数（越界会像真机一样被记无效）
        2. 状态机能真正往下走（不静默空转、不来回弹）
        3. 每挖一格都先低头复核脚下，遇到空洞就停手

假世界的规则（故意做得很粗，只求自洽，不求像 MC）：
  · by <= FLOOR_TOP 的格全是实心石头；玩家站在 FLOOR_TOP+1 的高度
  · 射线：从眼睛沿 (yaw, pitch) 方向 0.02 格步进，撞到实心格即命中
  · 支撑：脚下方 0.6×0.6 的 AABB 覆盖到的任意一格实心 = 站得住
  · 挖：命中格连打 BREAK_HITS 次就消失；消失的若是 y<=FLOOR_TOP 算圆石 +1

用法：python probes/selfcheck_pair.py [起始x] [起始z]
"""
import math
import sys
import types

# agent.py 里 `from model_api import ModelClient`，本地没有这个模块 → 打个桩
_stub = types.ModuleType("model_api")


class _StubClient:
    def __init__(self, *a, **kw):
        self.calls = 0

    def ask(self, *a, **kw):              # 万一有人调用，立刻暴露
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

FLOOR_TOP = 62          # by <= 62 全实心；玩家脚底 y = 63.0
BREAK_HITS = 3          # 打 3 下破一格（真机木头/石头更慢，这里只为跑通）
STEP_MOVE = 0.216       # 实测稳态前进 0.216 格/步
LIMITS = [3, 3, 4, 25, 25, 8, 244, 36]
NEED_COBBLE = mod.STONE_NEED + mod.FURNACE_NEED     # 3 + 8 = 11


class World:
    def __init__(self, x, z, y=63.0, yaw=0.0):
        self.broken = set()
        self.hp = {}
        self.pos = [float(x), float(y), float(z)]
        self.yaw = float(yaw)  # 0 = 朝 +Z
        self.pitch = 0.0        # 正 = 低头
        self.cobble = 0
        self.step = 0
        self.invalid = 0
        self.last_action = None

    # ---------- 世界查询 ----------
    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.broken:
            return False
        return by <= FLOOR_TOP

    def ray(self):
        """返回 (block_name, distance, (bx,by,bz))；没打到返回 (none_in_range, None, None)。"""
        ex, ey, ez = self.pos[0], self.pos[1] + mod.EYE_H, self.pos[2]
        p = math.radians(self.pitch)
        y = math.radians(self.yaw)
        dx = -math.sin(y) * math.cos(p)
        dy = -math.sin(p)
        dz = math.cos(y) * math.cos(p)
        t = 0.02
        while t <= 10.0:
            bx = int(math.floor(ex + dx * t))
            by = int(math.floor(ey + dy * t))
            bz = int(math.floor(ez + dz * t))
            if self.solid(bx, by, bz):
                return "stone", t, (bx, by, bz)
            t += 0.02
        return "none_in_range", None, None

    def supported(self):
        px, py, pz = self.pos
        by = int(math.floor(py)) - 1
        cols = set()
        for ox in (-0.3, 0.3):
            for oz in (-0.3, 0.3):
                cols.add((int(math.floor(px + ox)), int(math.floor(pz + oz))))
        return any(self.solid(cx, by, cz) for cx, cz in cols)

    # ---------- 环境一步 ----------
    def apply(self, action):
        self.step += 1
        if (not isinstance(action, list) or len(action) != 8
                or any(not isinstance(v, int) for v in action)
                or any(abs(v) >= lim for v, lim in zip(action, LIMITS))):
            self.invalid += 1
            action = list(mod.NOOP)
        a = action
        self.last_action = list(a)
        self.yaw = (self.yaw + (a[4] - 12) * 15) % 360
        self.pitch = max(0.0, min(90.0, self.pitch + (a[3] - 12) * 15))

        # 移动（走路不受俯仰影响）
        fx, fz = -math.sin(math.radians(self.yaw)), math.cos(math.radians(self.yaw))
        rx, rz = -math.cos(math.radians(self.yaw)), -math.sin(math.radians(self.yaw))
        mvx = mvz = 0.0
        if a[0] == 1:
            mvx, mvz = fx * STEP_MOVE, fz * STEP_MOVE
        elif a[0] == 2:
            mvx, mvz = -fx * STEP_MOVE, -fz * STEP_MOVE
        elif a[1] == 1:                       # 左
            mvx, mvz = -rx * STEP_MOVE, -rz * STEP_MOVE
        elif a[1] == 2:                       # 右
            mvx, mvz = rx * STEP_MOVE, rz * STEP_MOVE
        if mvx or mvz:
            nx, nz = self.pos[0] + mvx, self.pos[2] + mvz
            by = int(math.floor(self.pos[1]))
            if not self.solid(int(math.floor(nx)), by, int(math.floor(nz))):
                self.pos[0], self.pos[2] = nx, nz

        # 挖
        if a[5] == 3:
            _, _, tgt = self.ray()
            if tgt is not None:
                self.hp[tgt] = self.hp.get(tgt, 0) + 1
                if self.hp[tgt] >= BREAK_HITS:
                    self.broken.add(tgt)
                    self.hp.pop(tgt, None)
                    if tgt[1] <= FLOOR_TOP:
                        self.cobble += 1

        # 重力
        guard = 0
        while not self.supported() and guard < 40:
            self.pos[1] -= 1.0
            guard += 1

    def observation(self):
        name, dist, tgt = self.ray()
        hit = {"block_name": name, "block_distance": dist,
               "traced_block_x": tgt[0] if tgt else None,
               "traced_block_y": tgt[1] if tgt else None,
               "traced_block_z": tgt[2] if tgt else None,
               "harvest_level": 0, "is_tool_not_required": True, "range_meters": 10}
        return {
            "image_jpeg_base64": "",
            "inventory": [{"slot": "mainhand", "item_id": "wooden_pickaxe",
                           "variant": "", "quantity": 1, "equipped": True},
                          {"slot": 0, "item_id": "cobblestone",
                           "variant": "", "quantity": self.cobble}],
            "position": list(self.pos),
            "orientation": {"yaw": self.yaw, "pitch": self.pitch},
            "health": 20.0,
            "noop_action": list(mod.NOOP),
            "step": self.step,
            "step_limit": None,
            "crosshair_hit": hit,
            "craftable": [],
            "nearby_tools": {"table": False, "furnace": False},
            "last_action": self.last_action,
        }


def run(x0, z0, max_steps=900, yaw0=0.0):
    w = World(x0, z0, yaw=yaw0)
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["cobblestone"]})
    ag.phase = "PAIR"
    ag.dig_probe, ag.dig_steps = 0, 0
    stages = []
    for _ in range(max_steps):
        obs = w.observation()
        act = ag.act(obs)
        st = ag.pair_stage
        if not stages or stages[-1][0] != st:
            stages.append((st, w.step, round(obs["position"][1], 2)))
        w.apply(act)
        if w.cobble >= NEED_COBBLE:
            print(f"  圆石够了 {w.cobble}/{NEED_COBBLE}，第 {w.step} 步收工")
            break
    print(f"  结果：步={w.step} 圆石={w.cobble}/{NEED_COBBLE} invalid={w.invalid} "
          f"末位置=({w.pos[0]:.2f},{w.pos[1]:.2f},{w.pos[2]:.2f}) 子状态={ag.pair_stage}")
    print(f"  子状态轨迹：{' → '.join(f'{s}@{stp}(y{yv})' for s, stp, yv in stages)}")
    return w


if __name__ == "__main__":
    x0 = float(sys.argv[1]) if len(sys.argv) > 1 else 46.0
    z0 = float(sys.argv[2]) if len(sys.argv) > 2 else 88.5
    print(f"=== 自检 A：已站好（交界 x={x0}，格中心 z={z0}）===")
    run(x0, z0)
    print("=== 自检 B：歪着站 + 朝向没摆正（x=46.37 / z=88.71 / yaw=37°）===")
    run(46.37, 88.71, yaw0=37.0)
