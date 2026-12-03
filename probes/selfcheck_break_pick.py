"""零成本自检台 · 拆台段「打掉之后必须捡回来」（[我] 2026-12-03 批准）

背景（真机 world-j7gl7mob，24000 步局）：
  步 2685~2761 连着打台子 → 步 2762 台子打掉、只剩掉落物；
  步 2764~2769 朝那格走了 6 拍，停在 **0.68 格**；
  之后 2770~24000（2.1 万步）只转头、不打、不走、零日志。

真因（代码层）：
  「±1 档轮换」的 7 个偏移里相邻两档永远不相等 → 「已对准 (0,12)」永不成立
  → 计数器永不增长 → 「打不破」和「没捡回」两个超时都是死代码。

本自检台验证的修法：
  1. 打掉台子后走到「离那一格中心 ≤0.5 格」→ 原地等自动入包（掉落物 1 格内才吸）
  2. 入包了 → 判据成立（背包台子涨回）→ 进 RESTORE → 回 TUNNEL
  3. 掉落物**永远吸不到**时 → 240 步硬预算内收手（绝不重演 2.1 万步）
  4. 全程 ≤ 400 步，且不打日志 = 失败

用法：python probes/selfcheck_break_pick.py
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
import io
import os
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "agent.py")
spec = importlib.util.spec_from_file_location("agent_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

LIMITS = [3, 3, 4, 25, 25, 8, 244, 36]
STEP_MOVE = 0.216
FLOOR_TOP = 57
COL = 0
TABLE_Z = 10
HERE_Z = 11
FLOOR_Y = FLOOR_TOP + 1          # 58


class World:
    """1 格宽矿道 + 「掉落物要走到 PICK_R 内才入包」的简化物理。"""

    def __init__(self, inventory, pick_r=0.6, give_drop=True, pre_broken=False,
                 x=COL + 0.5, y=58.0, z=HERE_Z + 0.5, yaw=0.0):
        self.named = {} if pre_broken else {(COL, FLOOR_Y, TABLE_Z): "crafting_table"}
        self.broken = set()
        self.hp = {}
        self.drops = []
        self.pick_r = pick_r
        self.give_drop = give_drop
        self.pos = [float(x), float(y), float(z)]
        self.yaw = float(yaw)
        self.pitch = 0.0
        self.inv = inventory
        self.step = 0
        self.invalid = 0
        for bz in (TABLE_Z - 2, TABLE_Z - 1, TABLE_Z, HERE_Z):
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

    def _try_pick(self):
        if not self.drops:
            return
        keep = []
        for d in self.drops:
            dx = d[0] - self.pos[0]
            dy = d[1] - self.pos[1]
            dz = d[2] - self.pos[2]
            if math.sqrt(dx * dx + dy * dy + dz * dz) <= self.pick_r:
                self.inv[d[3]] = self.inv.get(d[3], 0) + 1
            else:
                keep.append(d)
        self.drops = keep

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
        if a[5] == 3:                       # 攻击：3 拍打掉，掉落物落在方块中心
            name, dist, tgt, d = self.ray()
            if tgt is not None and tgt in self.named:
                self.hp[tgt] = self.hp.get(tgt, 0) + 1
                if self.hp[tgt] >= 3:
                    self.broken.add(tgt)
                    self.hp.pop(tgt, None)
                    nm = self.named.pop(tgt, None)
                    if nm and self.give_drop:
                        self.drops.append([tgt[0] + 0.5, tgt[1] + 0.3,
                                           tgt[2] + 0.5, nm])
        self._try_pick()

    def observation(self):
        name, dist, tgt, d = self.ray()
        rows = []
        slot = 0
        for k, v in self.inv.items():
            if v > 0:
                rows.append({"slot": slot, "item_id": k, "variant": "",
                             "quantity": v, "equipped": k == "stone_pickaxe"})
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


def new_agent(tt_break):
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    ag.tree_v3 = None
    ag.tun_v2_stage = "LEVEL"
    ag.iron_done = True
    ag.tun_path = [(COL, HERE_Z - 2), (COL, HERE_Z - 1)]
    ag.tun_hdir = (0, 1)
    ag.phase = "TABLE"
    ag.tbl_stage = "BREAK"
    ag.tt_table = (COL, FLOOR_Y, TABLE_Z)
    ag.tt_cell = (COL, FLOOR_Y - 1, TABLE_Z)
    ag.tt_before = 1
    ag.tt_break = tt_break
    ag.tt_brk_step = None
    return ag


def run(give_drop, pick_r, tt_break, cap=400, pre_broken=False):
    inv = {"stone_pickaxe": 1, "planks": 2, "cobblestone": 5}
    w = World(inv, pick_r=pick_r, give_drop=give_drop, pre_broken=pre_broken)
    if pre_broken and give_drop:
        # 台子已经被打掉、掉落物就落在那一格（真机 world-j7gl7mob 步 2762 那一刻）
        w.drops.append([COL + 0.5, FLOOR_Y + 0.3, TABLE_Z + 0.5, "crafting_table"])
    ag = new_agent(tt_break)
    log = io.StringIO()
    picked_at = None
    with redirect_stdout(log):
        for i in range(cap):
            act = ag.act(w.observation())
            w.apply(act)
            if picked_at is None and w.inv.get("crafting_table", 0) >= 1:
                picked_at = w.step
            if ag.phase not in ("TABLE", "CRAFT"):
                break
    return w, ag, log.getvalue(), picked_at


def main():
    ok = 0
    total = 0

    # A · 台子已被打掉、掉落物就在那一格：走近 → 等 → 入包 → 回矿道
    total += 1
    w, ag, txt, picked = run(give_drop=True, pick_r=0.6, tt_break=50, pre_broken=True)
    cond = (picked is not None and picked <= 60
            and ag.phase == "TUNNEL" and ag.tbl_stage is None
            and "已拆并捡回" in txt)
    print(f"[A] 掉落物存在（要走到 0.6 格内才吸）：入包步={picked} 结束阶段={ag.phase} "
          f"-> {'OK' if cond else 'FAIL'}")
    if not cond:
        print(txt[-1200:])
    ok += 1 if cond else 0

    # B · 掉落物**永远吸不到**：必须在 240 步硬预算内收手，不许重演 2.1 万步
    total += 1
    w, ag, txt, picked = run(give_drop=False, pick_r=0.0, tt_break=50, cap=2000)
    cond = (picked is None and w.step <= mod.TBL_BREAK_BUDGET + 30
            and ag.phase == "TUNNEL" and ("拆台超时" in txt or "收手回掘进" in txt))
    print(f"[B] 掉落物永远没有：走了 {w.step} 步收手（预算 {mod.TBL_BREAK_BUDGET}）"
          f" 结束阶段={ag.phase} -> {'OK' if cond else 'FAIL'}")
    if not cond:
        print(txt[-1200:])
    ok += 1 if cond else 0

    # C · 台子还立着（准心一开始没在它上面）：必须能继续打到它，而不是误判「已打掉」
    total += 1
    inv = {"stone_pickaxe": 1}
    w = World(inv, pick_r=0.6, give_drop=True, yaw=90.0)      # 先背对台子
    ag = new_agent(0)
    log = io.StringIO()
    with redirect_stdout(log):
        for i in range(300):
            act = ag.act(w.observation())
            w.apply(act)
            if ag.phase not in ("TABLE", "CRAFT"):
                break
    txt = log.getvalue()
    cond = (w.inv.get("crafting_table", 0) >= 1 and ag.phase == "TUNNEL"
            and "已拆并捡回" in txt)
    print(f"[C] 台子还立着（初始背对）：背包台子={w.inv.get('crafting_table', 0)} "
          f"结束阶段={ag.phase} 步数={w.step} -> {'OK' if cond else 'FAIL'}")
    if not cond:
        print(txt[-1500:])
    ok += 1 if cond else 0

    # D · 台子其实还在（只是准心飘开了、tt_break>0）：会被人挡住 → 必须先低头打到它，再捡回
    total += 1
    inv = {"stone_pickaxe": 1}
    w = World(inv, pick_r=0.6, give_drop=True)
    ag = new_agent(50)
    log = io.StringIO()
    with redirect_stdout(log):
        for i in range(300):
            act = ag.act(w.observation())
            w.apply(act)
            if ag.phase not in ("TABLE", "CRAFT"):
                break
    txt = log.getvalue()
    cond = (w.inv.get("crafting_table", 0) >= 1 and ag.phase == "TUNNEL"
            and "已拆并捡回" in txt)
    print(f"[D] 台子还在、准心飘开（tt_break>0）：背包台子={w.inv.get('crafting_table', 0)} "
          f"结束阶段={ag.phase} 步数={w.step} -> {'OK' if cond else 'FAIL'}")
    if not cond:
        print(txt[-1500:])
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1

if __name__ == "__main__":
    sys.exit(main())
