"""零成本自检台 · 矿脉收尾（背包实得 3 块 → 停挖 → 在矿格放熔炉）

场景：平直矿道（y 51/52 两格高），尽头有一个两格高空腔，矿格 = (0, 52, 5)。
验证三件事：
  A 还没走进空腔 → 直接对准「背面」放置 → 熔炉落在矿格 (0,52,5)
  B 已经走进空腔 → 先后退退出、回原列中心 → 再放置 → 熔炉落在矿格
  C 四个面都用不了 → 不硬试、不卡死，记日志后干净回矿道

用法：python probes/selfcheck_veincap.py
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
FLOOR_TOP = 50          # by <= 50 实心（矿道地面在 y=51 那层）
CEIL_BOTTOM = 53        # by >= 53 实心（矿道天花板）
ORE = (0, 52, 5)        # 最后打掉的那块矿（熔炉目标格）


class World:
    """矿道：x=0 一列、z 0..(z_end−1)、y 51/52 两格高；两侧是石头。"""

    def __init__(self, inventory, x=0.5, y=51.0, z=3.5, yaw=0.0, end_open=False,
                 pit=None):
        self.named = {}
        self.broken = set()
        self.hp = {}
        self.pos = [float(x), float(y), float(z)]
        self.yaw = float(yaw)
        self.pitch = 0.0
        self.inv = dict(inventory)
        self.step = 0
        self.invalid = 0
        self.placed = []
        self.pit = set(pit) if pit else None    # 井：只有这些格子是空的，其余全实心
        self.z_end = 8 if end_open else 6      # z >= z_end 是实心尽头
        if self.pit is not None:
            self.broken |= self.pit
        else:
            for bz in range(0, self.z_end):
                for by in (51, 52):
                    self.broken.add((0, by, bz))

    def solid(self, bx, by, bz):
        if (bx, by, bz) in self.named:
            return True
        if (bx, by, bz) in self.broken:
            return False
        if self.pit is not None:
            return True
        if abs(bx) >= 1 or bz < 0 or bz >= self.z_end:   # 侧壁 + 尽头
            return True
        return by <= FLOOR_TOP or by >= CEIL_BOTTOM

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
                return self.name_at((bx, by, bz)), t, (bx, by, bz), (dx, dy, dz)
            t += 0.02
        return "none_in_range", None, None, (dx, dy, dz)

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
            if not self.solid(int(math.floor(nx)), by, int(math.floor(nz))):
                self.pos[0], self.pos[2] = nx, nz

        if a[5] == 3:                                    # 攻击（砸方块）
            _, _, tgt, d = self.ray()
            if tgt is not None:
                self.hp[tgt] = self.hp.get(tgt, 0) + 1
                if self.hp[tgt] >= 3:
                    self.broken.add(tgt)
                    self.hp.pop(tgt, None)

        if a[5] == 6:                                    # 放置
            nm = self.slot_items.get(int(a[7]))
            if nm and self.inv.get(nm, 0) > 0:
                _, _, tgt, d = self.ray()
                if tgt is not None:
                    parts = [abs(d[0]), abs(d[1]), abs(d[2])]
                    ax = parts.index(max(parts))
                    n = [0, 0, 0]
                    n[ax] = -1 if d[ax] > 0 else 1
                    tgt2 = (tgt[0] + n[0], tgt[1] + n[1], tgt[2] + n[2])
                    # 真机会拒绝「目标格被玩家自己占着」（熔炉/工作台都有碰撞箱），
                    # 自检台必须一起模拟，否则真机上的失败会被误判成通过。
                    cx, cy, cz = (int(math.floor(self.pos[0])),
                                  int(math.floor(self.pos[1])),
                                  int(math.floor(self.pos[2])))
                    body = {(cx, cy, cz), (cx, cy + 1, cz)}
                    if not self.solid(*tgt2) and tgt2 not in body:
                        self.named[tgt2] = nm
                        self.inv[nm] -= 1
                        self.placed.append(tgt2)

        guard = 0
        while not self.supported() and guard < 40:
            self.pos[1] -= 1.0
            guard += 1

    def observation(self):
        name, dist, tgt, d = self.ray()
        inv_rows, self.slot_items = [], {}
        slot_id = 0
        for k, v in self.inv.items():
            if v > 0:
                inv_rows.append({"slot": slot_id, "item_id": k, "variant": "",
                                 "quantity": v, "equipped": False})
                self.slot_items[slot_id] = k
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


def new_agent(hdir=(0, 1)):
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    ag.tun_hdir = hdir
    ag._vein_init()
    return ag


def run_case(tag, world, hdir=(0, 1), expect_place=True, expected=None):
    ag = new_agent(hdir)
    obs = world.observation()
    ag.vein_last_ore = ORE
    ag._vein_enter_cap(obs, ORE)
    stages = []
    for _ in range(200):
        obs = world.observation()
        act = ag.vein_step(obs)
        cur = ag.vein["stage"] if ag.vein else "DONE"
        if not stages or stages[-1] != cur:
            stages.append(cur)
        world.apply(act)
        if ag.vein is None:
            break
    got = world.named.get(expected or ORE)
    print(f"  [{tag}] 步={world.step} invalid={world.invalid} "
          f"落点={world.placed} 目标格={got} 背包熔炉={world.inv.get('furnace', 0)} "
          f"末位置=({world.pos[0]:.2f},{world.pos[1]:.2f},{world.pos[2]:.2f})")
    print(f"     子状态：{' → '.join(stages)}")
    ok = (got == "furnace") if expect_place else (not world.placed)
    print(f"     判定：{'通过' if ok else '不通过'}")
    return ok


if __name__ == "__main__":
    base_inv = {"stone_pickaxe": 1, "iron_ore": 3, "furnace": 1}
    results = []

    print("=== A · 还没走进空腔（人在 z=3，矿格 z=5）→ 直接放 ===")
    results.append(run_case("A", World(base_inv, z=3.5)))

    print("=== B · 已走进空腔（人站在矿格那一列 z=5）→ 先退出再放 ===")
    results.append(run_case("B", World(base_inv, z=5.5)))

    print("=== C · 背面/左/右/天花板都瞄不到（新流程会先走进矿格，仍可放）===")
    results.append(run_case("C", World(base_inv, z=3.5, end_open=True)))

    print("=== D · 一格深的井里、人就在矿格里且退不出去 → 改放「面前挖开那一格」===")
    # [我] 2026-12-03：真机里熔炉有碰撞箱，放不进自己站的那格；退不出去时
    # 走 CAP_LOW（面前挖一格 → 把熔炉放进去），落点是 z=6 那一格，不是矿格本身。
    pit_world = World(base_inv, z=5.5, pit={(0, 51, 5), (0, 52, 5)})
    results.append(run_case("D", pit_world, expected=(0, 52, 6)))

    print(f"\n合计：{sum(1 for r in results if r)}/{len(results)} 通过")
    sys.exit(0 if all(results) else 1)
