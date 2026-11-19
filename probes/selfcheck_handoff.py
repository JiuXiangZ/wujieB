"""零成本自检台 · PAIR → 水平矿道 的「交接三步」

背景（[我] 2026-11-18 定）：PAIR 结束时人按要求**停在两格交界上**（身体跨两列），
而水平矿道的前提是「站在某一列正中，floor() 就是唯一那一列」。衔接不统一时
矿道只挖一侧那列，另一侧还站着墙 → 前进被挡（真机实测烧了 6046 步）。

交接三步：① 横移回 floor() 那格中心 → ② 平视 → ③ 朝向吸附 90° 倍数。

两个用例：
  A 交界轴 = z（真机 `world-exrirb89` 的原样：x=-6.5 格中心、z=244.0 交界、低头 90°）
    → 交接后必须 z≈244.5（单列中心）、pitch=0、yaw 为 90° 倍数、身体不再跨列
  B 交界轴 = x（压在 x 边界上、z 在格中心、朝 +Z）
    → 交接后必须 x≈格中心、且掘进方向仍是 +Z（朝向只吸附不改方向）

用法：python probes/selfcheck_handoff.py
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

FLOOR_TOP = 50          # by <= 50 实心；人脚底 y = 51.0（已降到目标深度 52 以下一点）
FEET_Y, HEAD_Y = 51, 52
STEP_MOVE = 0.216
LIMITS = [3, 3, 4, 25, 25, 8, 244, 36]


class World:
    def __init__(self, x, z, y=51.0, yaw=90.0, pitch=90.0):
        self.broken = set()
        self.pos = [float(x), float(y), float(z)]
        self.yaw = float(yaw)
        self.pitch = float(pitch)
        self.step = 0
        self.invalid = 0
        self.last_action = None

    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.broken:
            return False
        return by <= FLOOR_TOP

    def ray(self):
        ex, ey, ez = self.pos[0], self.pos[1] + mod.EYE_H, self.pos[2]
        p, y = math.radians(self.pitch), math.radians(self.yaw)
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
        return self.solid(int(math.floor(self.pos[0])),
                          int(math.floor(self.pos[1])) - 1,
                          int(math.floor(self.pos[2])))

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

        fx, fz = -math.sin(math.radians(self.yaw)), math.cos(math.radians(self.yaw))
        rx, rz = -math.cos(math.radians(self.yaw)), -math.sin(math.radians(self.yaw))
        mvx = mvz = 0.0
        if a[0] == 1:
            mvx, mvz = fx * STEP_MOVE, fz * STEP_MOVE
        elif a[0] == 2:
            mvx, mvz = -fx * STEP_MOVE, -fz * STEP_MOVE
        elif a[1] == 1:
            mvx, mvz = -rx * STEP_MOVE, -rz * STEP_MOVE
        elif a[1] == 2:
            mvx, mvz = rx * STEP_MOVE, rz * STEP_MOVE
        if mvx or mvz:
            nx, nz = self.pos[0] + mvx, self.pos[2] + mvz
            if (not self.solid(int(math.floor(nx)), FEET_Y, int(math.floor(nz)))
                    and not self.solid(int(math.floor(nx)), HEAD_Y, int(math.floor(nz)))):
                self.pos[0], self.pos[2] = nx, nz
        if a[5] == 3:
            _, _, tgt = self.ray()
            if tgt is not None:
                self.broken.add(tgt)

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
            "inventory": [{"slot": "mainhand", "item_id": "stone_pickaxe",
                           "variant": "", "quantity": 1, "equipped": True},
                          {"slot": 0, "item_id": "cobblestone", "variant": "",
                           "quantity": 14}],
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


def run(tag, w, max_steps=60):
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    ag.phase = "PAIR"
    ag.dig_probe, ag.dig_steps = 1, 0      # 已在下挖中途（跳过 SITE）
    ag.pair_stage = "DROP"
    trail = []
    for _ in range(max_steps):
        obs = w.observation()
        act = ag.act(obs)
        key = (ag.phase, ag.pair_stage)
        if not trail or trail[-1] != key:
            trail.append(key)
        w.apply(act)
        if ag.phase == "TUNNEL":
            break
    return {
        "tag": tag,
        "trail": trail,
        "phase": ag.phase,
        "pos": [round(v, 3) for v in w.pos],
        "yaw": round(w.yaw % 360, 1),
        "pitch": round(w.pitch, 1),
        "steps": w.step,
        "invalid": w.invalid,
    }


def single_col(pos_coord):
    """身体（半宽 0.3）是否只占一列：小数部分落在 [0.3, 0.7] 就不会跨边界。"""
    frac = pos_coord - math.floor(pos_coord)
    return 0.3 - 1e-9 <= frac <= 0.7 + 1e-9, frac


def main():
    ok = True

    # ---- A：交界轴 z（真机原样）----
    r = run("A 交界在 z", World(-6.5, 244.0, yaw=90.0, pitch=90.0))
    print(f"A 交界在 z   → 位置={r['pos']} yaw={r['yaw']} pitch={r['pitch']} "
          f"步数={r['steps']} 阶段={r['phase']}")
    print(f"   轨迹={r['trail']}")
    one, frac = single_col(r["pos"][2])
    if not one:
        ok = False
        print(f"  ✗ 期望 z 落到单列中心区（实际小数 {frac:.2f}，身体仍跨列）")
    if abs(r["pos"][0] - (-6.5)) > 0.02:
        ok = False
        print("  ✗ x 不该变")
    if r["pitch"] != 0.0:
        ok = False
        print("  ✗ 期望平视 pitch=0")
    if r["yaw"] % 90 != 0:
        ok = False
        print("  ✗ 期望朝向吸附到 90° 倍数")
    if r["phase"] != "TUNNEL":
        ok = False
        print("  ✗ 期望交接完进入 TUNNEL")
    if r["steps"] > 10:
        ok = False
        print(f"  ✗ 交接步数 {r['steps']} 太多（应 ≤10）")

    # ---- B：交界轴 x，朝 +Z ----
    r = run("B 交界在 x", World(244.0, -6.5, yaw=0.0, pitch=90.0))
    print(f"B 交界在 x   → 位置={r['pos']} yaw={r['yaw']} pitch={r['pitch']} "
          f"步数={r['steps']} 阶段={r['phase']}")
    print(f"   轨迹={r['trail']}")
    one, frac = single_col(r["pos"][0])
    if not one:
        ok = False
        print(f"  ✗ 期望 x 落到单列中心区（实际小数 {frac:.2f}，身体仍跨列）")
    if r["yaw"] != 0.0:
        ok = False
        print("  ✗ 期望朝向仍是 0°（+Z），只吸附不改方向")
    if r["phase"] != "TUNNEL":
        ok = False
        print("  ✗ 期望交接完进入 TUNNEL")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
