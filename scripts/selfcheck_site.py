"""零成本自检台 · PAIR 前置保障 SITE（砍完树 → 先站进「能自由横移的 2 格空腔」）

不开 Docker、不调模型、0 token，用假世界把 site_step 的 8 个子状态走一遍：
  CENTER（居中）→ PITCH（平视）→ YAW（按轴对齐）→ FACE（顺时针转向）
  → HEAD（读头层）→ FEET（读脚层+地板）→ CLEAR（打掉非实体）→ MOVE（走到交界）

四个用例（[我] 2026-11-18 口述的判据逐条对应）：
  A 四面开阔      → 第一时间选「前」（+Z），并一路走到交界交 ALIGN
  B 前/右/后都堵死 → 顺时针跳过三个，选「左」（+X）
  C 前方脚层有地板但**地板缺一格** → 判「下方没地板」舍弃，选「右」（−X）
  D 前方脚层是无碰撞方块（草）→ 先打掉，再选中该方向

假世界规则（只求自洽）：
  · by <= FLOOR_TOP 全是实心地面（可用 holes 挖掉某格）
  · walls 里的格是实心墙；nosolid 里的格会被射线命中但不挡路（模拟草/花）
  · 射线：从眼睛沿 (yaw, pitch) 0.02 格步进，撞到实心格或 nosolid 格即命中

用法：python probes/selfcheck_site.py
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

FLOOR_TOP = 62          # by <= 62 实心地面；玩家脚底 y = 63.0
FEET_Y, HEAD_Y = 63, 64
BREAK_HITS = 3
STEP_MOVE = 0.216
LIMITS = [3, 3, 4, 25, 25, 8, 244, 36]


class World:
    def __init__(self, x=46.0, z=88.0, yaw=0.0, walls=None, holes=None, nosolid=None):
        self.broken = set()
        self.hp = {}
        self.walls = set(walls or ())
        self.holes = set(holes or ())
        self.nosolid = dict(nosolid or {})      # (x,y,z) -> 方块名
        self.pos = [float(x), float(y) if False else 63.0, float(z)]
        self.yaw = float(yaw)
        self.pitch = 0.0
        self.step = 0
        self.invalid = 0
        self.last_action = None

    # ---------- 世界查询 ----------
    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.broken:
            return False
        if (bx, by, bz) in self.walls:
            return True
        if by <= FLOOR_TOP and (bx, by, bz) not in self.holes:
            return True
        return False

    def ray(self):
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
            if (bx, by, bz) in self.broken:
                pass
            elif (bx, by, bz) in self.nosolid:
                return self.nosolid[(bx, by, bz)], t, (bx, by, bz)
            elif self.solid(bx, by, bz):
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
                self.hp[tgt] = self.hp.get(tgt, 0) + 1
                if self.hp[tgt] >= BREAK_HITS:
                    self.broken.add(tgt)
                    self.hp.pop(tgt, None)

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
                          {"slot": 0, "item_id": "cobblestone",
                           "variant": "", "quantity": 0}],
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


def run(tag, world, max_steps=400):
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["cobblestone"]})
    ag.phase = "PAIR"
    ag.dig_probe, ag.dig_steps = 0, 0
    trail, chosen, clears = [], None, 0
    for _ in range(max_steps):
        obs = world.observation()
        act = ag.act(obs)
        st = ag.pair_stage
        if st == "SITE":
            sub = ag.site_stage
            if not trail or trail[-1] != sub:
                trail.append(sub)
            if ag.site_stage == "CLEAR":
                clears += 1
        elif chosen is None and ag.pair_stage != "SITE":
            chosen = ag.site_dir
        world.apply(act)
        if ag.pair_stage in ("MINE", "LOOK", "ALIGN") and len(trail) > 0 and st == "SITE" is False:
            pass
        if chosen is not None:
            break
    return {
        "tag": tag,
        "trail": trail,
        "dir": chosen,
        "clears": clears,
        "stage": ag.pair_stage,
        "base_yaw": ag.pair_base_yaw,
        "pos": [round(v, 3) for v in world.pos],
        "invalid": world.invalid,
    }


def main():
    cx, cz = 46, 88
    ok = True

    # ---------- A 四面开阔：应立刻选「前」(+Z) ----------
    r = run("A 四面开阔", World(cx + 0.0, cz + 0.0))
    print(f"A 四面开阔     → 方向={r['dir']} 基准yaw={r['base_yaw']} 子状态={'→'.join(r['trail'])}")
    if r["dir"] != (0, 1):
        ok = False
        print("  ✗ 期望选 (0,+1) 前")
    if "MOVE" not in r["trail"]:
        ok = False
        print("  ✗ 没走到 MOVE（交界）")

    # ---------- B 前/右/后都堵死：应选「左」(+X) ----------
    walls = {(cx, FEET_Y, cz + 1), (cx, HEAD_Y, cz + 1),
             (cx - 1, FEET_Y, cz), (cx - 1, HEAD_Y, cz),
             (cx, FEET_Y, cz - 1), (cx, HEAD_Y, cz - 1)}
    r = run("B 三面堵死", World(cx + 0.0, cz + 0.0, walls=walls))
    print(f"B 三面堵死     → 方向={r['dir']} 基准yaw={r['base_yaw']} 子状态={'→'.join(r['trail'])}")
    if r["dir"] != (1, 0):
        ok = False
        print("  ✗ 期望选 (+1,0) 左")

    # ---------- C 前方地板缺一格：应舍弃「前」，选「右」(−X) ----------
    r = run("C 前方没地板", World(cx + 0.0, cz + 0.0, holes={(cx, FLOOR_TOP, cz + 1)}))
    print(f"C 前方没地板   → 方向={r['dir']} 基准yaw={r['base_yaw']} 子状态={'→'.join(r['trail'])}")
    if r["dir"] != (-1, 0):
        ok = False
        print("  ✗ 期望选 (-1,0) 右（前方地板缺一格应被舍弃）")

    # ---------- D 前方脚层是草：应先 CLEAR 再选中「前」 ----------
    r = run("D 前方有草", World(cx + 0.0, cz + 0.0,
                              nosolid={(cx, FEET_Y, cz + 1): "tallgrass"}))
    print(f"D 前方有草     → 方向={r['dir']} 打掉次数={r['clears']} "
          f"子状态={'→'.join(r['trail'])}")
    if r["dir"] != (0, 1) or r["clears"] == 0:
        ok = False
        print("  ✗ 期望「打掉草后选 (0,+1)」")

    print("=" * 60)

    # ---------- E 前方头层是树叶，右侧开阔 → 直接选右（不去清树叶）----------
    r = run("E 前方树叶/右侧空", World(cx + 0.0, cz + 0.0,
                                   nosolid={(cx, HEAD_Y, cz + 1): "leaves"}))
    print(f"E 前方树叶     → 方向={r['dir']} 打掉次数={r['clears']} "
          f"子状态={'→'.join(r['trail'])}")
    if r["dir"] != (-1, 0):
        ok = False
        print("  ✗ 期望直接选 (-1,0) 右（扫描期不清树叶）")
    if r["clears"] != 0:
        ok = False
        print("  ✗ 扫描期不该去打树叶")

    # ---------- F 三面堵死 + 前方只被树叶挡着 → 扫完回头清树叶，选中前方 ----------
    walls = {(cx - 1, FEET_Y, cz), (cx - 1, HEAD_Y, cz),
             (cx, FEET_Y, cz - 1), (cx, HEAD_Y, cz - 1),
             (cx + 1, FEET_Y, cz), (cx + 1, HEAD_Y, cz)}
    r = run("F 只剩树叶方向", World(cx + 0.0, cz + 0.0, walls=walls,
                                nosolid={(cx, HEAD_Y, cz + 1): "leaves"}))
    print(f"F 只剩树叶方向 → 方向={r['dir']} 打掉次数={r['clears']} "
          f"子状态={'→'.join(r['trail'])}")
    if r["dir"] != (0, 1) or r["clears"] == 0:
        ok = False
        print("  ✗ 期望「回头清树叶后选 (0,+1)」")

    # ---------- G 两个树叶方向：前方清完没地板 → 按顺序换左，选中左 ----------
    walls = {(cx - 1, FEET_Y, cz), (cx - 1, HEAD_Y, cz),
             (cx, FEET_Y, cz - 1), (cx, HEAD_Y, cz - 1)}
    r = run("G 两个树叶方向", World(cx + 0.0, cz + 0.0, walls=walls,
                               holes={(cx, FLOOR_TOP, cz + 1)},
                               nosolid={(cx, HEAD_Y, cz + 1): "leaves",
                                        (cx + 1, HEAD_Y, cz): "leaves"}))
    print(f"G 两个树叶方向 → 方向={r['dir']} 打掉次数={r['clears']} "
          f"子状态={'→'.join(r['trail'])}")
    if r["dir"] != (1, 0) or r["clears"] == 0:
        ok = False
        print("  ✗ 期望「前方向没地板 → 换左侧树叶方向并选中 (1,0)」")

    # ---------- H 树叶在两格之外（更远处）→ 不算挡路，直接选前、不清树叶 ----------
    r = run("H 远处树叶", World(cx + 0.0, cz + 0.0,
                              nosolid={(cx, HEAD_Y, cz + 2): "leaves"}))
    print(f"H 远处树叶     → 方向={r['dir']} 打掉次数={r['clears']} "
          f"子状态={'→'.join(r['trail'])}")
    if r["dir"] != (0, 1) or r["clears"] != 0:
        ok = False
        print("  ✗ 期望直接选 (0,+1)、不清远处树叶")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
