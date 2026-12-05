"""零成本自检台 · TABLE（井里放工作台事务）

场景：井已挖到两层宽（a 列 -6 / b 列 -7），人站在交界，背包有 11 圆石 + 1 张工作台 + 2 根木棍。
验证：
  1. 站到 a 格中心 → 转头朝 b → 按坐标对准 b 下方的地面 → 放置成功
  2. 工作台从背包消失 → 退出到 CRAFT（可合成石镐）
  3. 置 need_teardown 后能把工作台打掉、回到原位与原朝向

用法：python probes/selfcheck_table.py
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
FLOOR_TOP = 58          # by <= 58 实心；井底人在 y = 59.0
A_COL, B_COL = -6, -7
Z_COL = 242


class World:
    def __init__(self, inventory, x=A_COL + 0.0, y=59.0, z=Z_COL + 0.5, yaw=0.0):
        self.named = {}          # (bx,by,bz) -> 名字（工作台等）
        self.broken = set()
        self.hp = {}
        self.pos = [float(x), float(y), float(z)]
        self.yaw = float(yaw)
        self.pitch = 90.0   # 已低头到底（land_step 的"看脚下"一步在测试里先满足）
        self.inv = inventory     # {name: count}
        self.step = 0
        self.invalid = 0
        self.placed = []
        # 井：a/b 两列在 y 59..62 已挖空，其余实心
        for bx in (A_COL, B_COL):
            for by in range(59, 63):
                self.broken.add((bx, by, Z_COL))

    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.named:      # 工作台等放置出来的方块也是实心的
            return True
        if (bx, by, bz) in self.broken:
            return False
        return by <= FLOOR_TOP

    def name_at(self, key):
        return self.named.get(key, "stone")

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
                return self.name_at((bx, by, bz)), t, (bx, by, bz), (dx, dy, dz), t
            t += 0.02
        return "none_in_range", None, None, (dx, dy, dz), None

    def supported(self):
        px, py, pz = self.pos
        by = int(math.floor(py)) - 1
        cols = {(int(math.floor(px + ox)), int(math.floor(pz + oz)))
                for ox in (-0.3, 0.3) for oz in (-0.3, 0.3)}
        return any(self.solid(cx, by, cz) for cx, cz in cols)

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
            by = int(math.floor(self.pos[1]))
            # 井壁挡住（只有 a/b 两列是空的）
            if not self.solid(int(math.floor(nx)), by, int(math.floor(nz))):
                self.pos[0], self.pos[2] = nx, nz

        if a[5] == 3:                                    # 攻击
            name, dist, tgt, d, t = self.ray()
            if tgt is not None:
                self.hp[tgt] = self.hp.get(tgt, 0) + 1
                if self.hp[tgt] >= 3:
                    self.broken.add(tgt)
                    self.hp.pop(tgt, None)
                    nm = self.named.pop(tgt, None)
                    if nm:
                        self.inv[nm] = self.inv.get(nm, 0) + 1
                    elif tgt[1] <= FLOOR_TOP:
                        self.inv["cobblestone"] = self.inv.get("cobblestone", 0) + 1

        elif a[5] == 6:                                  # 放置
            nm = "crafting_table"
            if self.inv.get(nm, 0) > 0:
                _, _, tgt, d, t = self.ray()
                if tgt is not None:
                    # 真实 MC 是在「命中面的外侧」放：取射线主导轴，法线 = −sign(d)
                    parts = [abs(d[0]), abs(d[1]), abs(d[2])]
                    ax = parts.index(max(parts))
                    n = [0, 0, 0]
                    n[ax] = -1 if d[ax] > 0 else 1
                    tgt2 = (tgt[0] + n[0], tgt[1] + n[1], tgt[2] + n[2])
                    if not self.solid(*tgt2):
                        self.named[tgt2] = nm
                        self.inv[nm] -= 1
                        self.placed.append(tgt2)

        elif a[5] == 4:                                  # 合成
            idx = a[6]
            name = next((k for k, v in mod.CRAFT_INDEX.items() if v == idx), None)
            need = {"planks": {"log": 1}, "stick": {"planks": 2},
                    "crafting_table": {"planks": 4}, "wooden_pickaxe": {"planks": 3, "stick": 2},
                    "stone_pickaxe": {"cobblestone": 3, "stick": 2},
                    "furnace": {"cobblestone": 8}}.get(name)
            if name and need and all(self.inv.get(k, 0) >= v for k, v in need.items()):
                for k, v in need.items():
                    self.inv[k] -= v
                self.inv[name] = self.inv.get(name, 0) + 1

        guard = 0
        while not self.supported() and guard < 40:
            self.pos[1] -= 1.0
            guard += 1

    def observation(self):
        name, dist, tgt, d, t = self.ray()
        inv_rows = []
        slot_id = 0
        for k, v in self.inv.items():
            if v > 0:
                # 动作第 8 位必须是 0~35 的整数槽位（填物品名会被判无效动作）
                inv_rows.append({"slot": slot_id, "item_id": k, "variant": "",
                                 "quantity": v, "equipped": k == "wooden_pickaxe"})
                slot_id += 1
        return {
            "image_jpeg_base64": "", "inventory": inv_rows,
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
    ag.tree_v3 = None                  # 自检只测井里那套台子事务，树阶段摘掉
    return ag


def run_place():
    inv = {"wooden_pickaxe": 1, "cobblestone": 11, "stick": 2, "crafting_table": 1}
    w = World(inv)
    ag = new_agent()
    ag.phase = "TABLE"
    ag.tbl_stage = "ALIGN"
    stages = []
    for _ in range(200):
        obs = w.observation()
        act = ag.act(obs)
        if not stages or stages[-1] != ag.tbl_stage:
            stages.append(ag.tbl_stage)
        w.apply(act)
        if ag.phase != "TABLE":
            break
    print(f"  放置：步={w.step} invalid={w.invalid} 工作台落地={w.placed} "
          f"背包工作台={w.inv.get('crafting_table', 0)} phase={ag.phase} "
          f"need_teardown={ag.need_teardown}")
    print(f"  子状态：{' → '.join(str(s) for s in stages)}")
    return w, ag


def run_break(w, ag):
    ag.phase = "TABLE"
    ag.tbl_stage = "BREAK"
    ag.tbl_a = None
    stages = []
    for _ in range(200):
        obs = w.observation()
        act = ag.act(obs)
        if not stages or stages[-1] != ag.tbl_stage:
            stages.append(ag.tbl_stage)
        w.apply(act)
        if ag.phase != "TABLE":
            break
    print(f"  拆除：步={w.step} invalid={w.invalid} 井内残留={list(w.named.items())} "
          f"背包工作台={w.inv.get('crafting_table', 0)} 末位置=({w.pos[0]:.2f},{w.pos[1]:.2f},"
          f"{w.pos[2]:.2f}) yaw={w.yaw:.0f}°")
    print(f"  子状态：{' → '.join(str(s) for s in stages)}")


if __name__ == "__main__":
    print("=== 自检：井里放工作台 → 拆掉 → 复位 ===")
    w, ag = run_place()
    if not w.placed:
        print("  !! 放置没成功，跳过拆除")
        sys.exit(1)
    run_break(w, ag)
