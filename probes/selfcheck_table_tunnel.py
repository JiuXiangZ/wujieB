"""零成本自检台 · 工作台事务的「矿道模式」（[我] 2026-12-03 批准）

场景：1 格宽、2 格高的水平矿道，人在 (0.5, 58.0, 11.5) 朝 +Z 掘进；
来时路那格是 (0, 10)（地板 y=57、上方两格已挖空）。
背包：木镐 + 20 木棍 + 11 圆石 + 1 张工作台。

验证（这就是「矿道里补合成」必须能走通的那条路）：
  1. 转身朝身后那一格 → 低头 60° → 准心命中它的地板 → 台子落在来时路 (0, 58, 10)
  2. 台子从背包消失 → 进 CRAFT → 合出石镐（11 圆石 → 3 把）
  3. 合完自动把身后那张台子拆掉 → 转回 +Z → 回 TUNNEL，世界里不留台子

用法：python probes/selfcheck_table_tunnel.py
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

LIMITS = [3, 3, 4, 25, 25, 8, 244, 36]
STEP_MOVE = 0.216
FLOOR_TOP = 57          # by <= 57 实心 → 地板顶面 = 58，人脚 y = 58.0
COL = 0                 # 矿道只有这一列（1 格宽）
BEHIND_Z = 10           # 来时路那一格
HERE_Z = 11
FLOOR_Y = FLOOR_TOP + 1          # 58：地板格之上的那一层 = 台子落点


class World:
    def __init__(self, inventory, x=COL + 0.5, y=58.0, z=HERE_Z + 0.5, yaw=0.0):
        self.named = {}
        self.broken = set()
        self.hp = {}
        self.pos = [float(x), float(y), float(z)]
        self.yaw = float(yaw)
        self.pitch = 0.0
        self.inv = inventory
        self.step = 0
        self.invalid = 0
        self.placed = []
        for bz in (BEHIND_Z - 2, BEHIND_Z - 1, BEHIND_Z, HERE_Z):
            for by in (FLOOR_Y, FLOOR_Y + 1):
                self.broken.add((COL, by, bz))

    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.named:
            return True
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
                return self.named.get((bx, by, bz), "stone"), t, (bx, by, bz), (dx, dy, dz)
            t += 0.02
        return "none_in_range", None, None, (dx, dy, dz)

    def apply(self, action):
        self.step += 1
        if (not isinstance(action, list) or len(action) != 8
                or any(not isinstance(v, int) for v in action)
                or any(abs(v) >= lim for v, lim in zip(action, LIMITS))):
            self.invalid += 1
            action = list(mod.NOOP)
        a = action
        self.yaw = (self.yaw + (a[4] - 12) * 15) % 360
        self.pitch = max(0.0, min(90.0, self.pitch + (a[3] - 12) * 15))
        fx, fz = -math.sin(math.radians(self.yaw)), math.cos(math.radians(self.yaw))
        mvx = mvz = 0.0
        if a[0] == 1:
            mvx, mvz = fx * STEP_MOVE, fz * STEP_MOVE
        elif a[0] == 2:
            mvx, mvz = -fx * STEP_MOVE, -fz * STEP_MOVE
        if mvx or mvz:
            nx, nz = self.pos[0] + mvx, self.pos[2] + mvz
            by = int(math.floor(self.pos[1]))
            if not self.solid(int(math.floor(nx)), by, int(math.floor(nz))):
                self.pos[0], self.pos[2] = nx, nz

        if a[5] == 3:                       # 攻击：3 拍打掉
            name, dist, tgt, d = self.ray()
            if tgt is not None and tgt in self.named:
                self.hp[tgt] = self.hp.get(tgt, 0) + 1
                if self.hp[tgt] >= 3:
                    self.broken.add(tgt)
                    self.hp.pop(tgt, None)
                    nm = self.named.pop(tgt, None)
                    if nm:
                        self.inv[nm] = self.inv.get(nm, 0) + 1
        elif a[5] == 6:                     # 放置：落点 = 命中格 + 法线
            if self.inv.get("crafting_table", 0) > 0:
                name, dist, tgt, d = self.ray()
                if tgt is not None:
                    parts = [abs(d[0]), abs(d[1]), abs(d[2])]
                    ax = parts.index(max(parts))
                    n = [0, 0, 0]
                    n[ax] = -1 if d[ax] > 0 else 1
                    tgt2 = (tgt[0] + n[0], tgt[1] + n[1], tgt[2] + n[2])
                    if not self.solid(*tgt2):
                        self.named[tgt2] = "crafting_table"
                        self.inv["crafting_table"] -= 1
                        self.placed.append(tgt2)
        elif a[5] == 4:                     # 合成
            idx = a[6]
            name = next((k for k, v in mod.CRAFT_INDEX.items() if v == idx), None)
            need = {"planks": {"log": 1}, "stick": {"planks": 2},
                    "crafting_table": {"planks": 4},
                    "wooden_pickaxe": {"planks": 3, "stick": 2},
                    "stone_pickaxe": {"cobblestone": 3, "stick": 2},
                    "furnace": {"cobblestone": 8}}.get(name)
            if name and need and all(self.inv.get(k, 0) >= v for k, v in need.items()):
                for k, v in need.items():
                    self.inv[k] -= v
                self.inv[name] = self.inv.get(name, 0) + 1

    def observation(self):
        name, dist, tgt, d = self.ray()
        rows = []
        slot = 0
        for k, v in self.inv.items():
            if v > 0:
                rows.append({"slot": slot, "item_id": k, "variant": "",
                             "quantity": v, "equipped": k == "wooden_pickaxe"})
                slot += 1
        return {
            "image_jpeg_base64": "", "inventory": rows,
            "position": list(self.pos),
            "orientation": {"yaw": self.yaw, "pitch": self.pitch},
            "health": 20.0, "noop_action": list(mod.NOOP), "step": self.step,
            "step_limit": None,
            "crosshair_hit": {"block_name": name, "block_distance": dist,
                              "traced_block_x": tgt[0] if tgt else None,
                              "traced_block_y": tgt[1] if tgt else None,
                              "traced_block_z": tgt[2] if tgt else None,
                              "harvest_level": 0, "is_tool_not_required": True,
                              "range_meters": 10},
            "craftable": [], "nearby_tools": {"table": False, "furnace": False},
            "last_action": None,
        }


def new_agent():
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    ag.tree_v3 = None                  # 自检只测矿道里的台子事务，树阶段摘掉
    ag.tun_v2_stage = "LEVEL"          # 人在矿道里（= 走矿道模式）
    ag.iron_done = True                # 真机里矿道只在降到 y≤52 之后才有
    ag.tun_path = [(COL, HERE_Z - 2), (COL, HERE_Z - 1)]   # 真实走过的格（来时路）
    ag.tun_hdir = (0, 1)
    ag.phase = "TABLE"
    ag.tbl_stage = "ALIGN"
    return ag


def main():
    print("=== 自检：矿道里把台子放到「来时路那一格」→ 合成 → 拆掉 → 回矿道 ===")
    inv = {"wooden_pickaxe": 1, "stick": 20, "planks": 4, "cobblestone": 11,
           "crafting_table": 1}
    w = World(inv)
    ag = new_agent()
    stages = []
    for _ in range(400):
        act = ag.act(w.observation())
        if not stages or stages[-1] != ag.tt_stage:
            stages.append(ag.tt_stage)
        w.apply(act)
        if ag.phase not in ("TABLE", "CRAFT"):
            break
    print(f"  步={w.step} invalid={w.invalid} phase={ag.phase} "
          f"石镐={w.inv.get('stone_pickaxe', 0)} 熔炉={w.inv.get('furnace', 0)} "
          f"圆石={w.inv.get('cobblestone', 0)} 背包台子={w.inv.get('crafting_table', 0)}")
    print(f"  子状态：{' → '.join(str(s) for s in stages)}")
    print(f"  台子落点：{w.placed}；世界里残留：{list(w.named.items())}")

    ok = True
    # [我] 2026-12-03：台子放「身后第 2 格」——离身体 ≥1.5 格，不会被自己的碰撞箱挡住
    if w.placed[:1] != [(COL, FLOOR_Y, HERE_Z - 2)]:
        print(f"  ✗ 期望台子落在身后第 2 格 {(COL, FLOOR_Y, HERE_Z - 2)}，实际 {w.placed}")
        ok = False
    else:
        print("  ✓ 台子落在身后第 2 格（离身体够远，不会被挡）")
    if w.inv.get("stone_pickaxe", 0) < 1:
        print("  ✗ 没合出石镐")
        ok = False
    else:
        print(f"  ✓ 合出石镐 ×{w.inv['stone_pickaxe']}")
    # 两批口径（[我] 2026-12-03）：料够 11 块时，第 1 把石镐之后就该轮到熔炉，
    # 不许被「剩下的 6 把石镐」堵在后面。
    if w.inv.get("furnace", 0) < 1:
        print("  ✗ 有 8 圆石却没合出熔炉（第一批顺序不对）")
        ok = False
    else:
        print("  ✓ 熔炉紧跟在第 1 把石镐之后合出来了（第一批顺序正确）")
    if w.named:
        print(f"  ✗ 世界里还留着台子：{list(w.named.items())}")
        ok = False
    else:
        print("  ✓ 台子已拆掉，世界干净")
    if ag.phase != "TUNNEL":
        print(f"  ✗ 期望回 TUNNEL，实际 {ag.phase}")
        ok = False
    else:
        print("  ✓ 已转回矿道")
    if w.invalid:
        print(f"  ✗ 出现无效动作 {w.invalid} 次")
        ok = False

    print("全部通过" if ok else "有失败用例")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
