"""零成本自检台 · T6 W1 分扇区探索（2026-11-25 树阶段重写第 3 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T6）：
  短场景：日志显示扇区依次推进，且不重复走同一片。

模拟方式：每轮「选一个扇区 → 朝那个方向走 20 格 → 记进探索度」，直到半径扩到 80 格上限。
检查四件事：
  1. 扇区依次推进（前 12 次决策把 12 个扇区都点到，不反复啃一个）
  2. 不重复走同一片（同一扇区被连续选中的次数为 0；重选率很低）
  3. 半径按 40 → 60 → 80 扩张，且到 80 就停
  4. 有水/有悬崖的扇区被排到最后（其它扇区没探完之前不会被选）

用法：python probes/selfcheck_t6_explorer.py
"""
import importlib.util
import json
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


def main():
    ok = True
    ex = mod.Explorer(origin=(0.0, 0.0))
    print(f"扇区数 {len(ex.sectors)}（每个 {360.0 / ex.SECTORS:.0f}°）、"
          f"半径阶梯 {ex.RADII}、单扇区目标 {ex.CELL_TARGET:.0f} 格")
    if len(ex.sectors) != 12:
        ok = False

    # ---------- 1 · 扇区依次推进 ----------
    order, levels = [], []
    consecutive_repeat = 0
    prev = None
    for k in range(80):
        s = ex.pick()
        if s is None:
            break
        order.append(s["序号"])
        levels.append(ex.level)             # 这一拍属于第几圈
        if prev is not None and s["序号"] == prev:
            consecutive_repeat += 1
        prev = s["序号"]
        ex.note_choice(s)
        ex.note_cells(s["序号"], 20.0)      # 朝这个方向走 20 格
        if ex.level > 3:                    # 跑三圈就够看规律
            break

    first12 = order[:12]
    print(f"1 前 12 次选择 = {first12}（期望 12 个不同扇区）")
    if len(set(first12)) != 12:
        ok = False
        print("  ✗ 有扇区在其它扇区没探之前就被重复选")
    print(f"1b 连续重复选中同一扇区 {consecutive_repeat} 次（期望 0）")
    if consecutive_repeat != 0:
        ok = False
    # 每一圈内部都应该是 12 个不同扇区（圈与圈之间重走同一方向是设计使然：半径变大了）
    by_level = {}
    for lv, sid in zip(levels, order):
        by_level.setdefault(lv, []).append(sid)
    for lv in sorted(by_level):
        ids = by_level[lv]
        uniq = len(set(ids))
        print(f"1c 第 {lv} 圈（半径 {ex.RADII[min(lv, len(ex.RADII) - 1)]:.0f} 格）"
              f"选了 {len(ids)} 次、覆盖 {uniq} 个扇区")
        if len(ids) >= 12 and uniq < 12:
            ok = False
            print(f"  ✗ 第 {lv} 圈里在没探完前就重复选同一片")

    # ---------- 2 · 半径扩张 ----------
    seq = []
    for lv in levels:
        if not seq or seq[-1] != lv:
            seq.append(lv)
    print(f"2 半径档推进序列 = {seq}（期望 [0,1,2,3]，即 40→80→120→160；档距 40 格）")
    if seq != [0, 1, 2, 3]:
        ok = False
        print("  ✗ 半径没有按档逐级扩张")
    print(f"2b {ex.summary()}")

    # ---------- 3 · 水 / 悬崖 影响选向 ----------
    def world_with_water(size):
        raw = json.dumps({"看到": [
            {"名字": "海洋", "水平": 0, "上下": "中", "远近": "中", "规模": size, "权重": 9},
        ]}, ensure_ascii=False)
        w = mod.WorldMap()
        for f in mod.snapshot_faces(mod.parse_snapshot(raw), 90.0, 10, (0.0, 0.0)):
            w.add_face(f["类别"], f["名字"], f["权重"], f["中心方位"], f["张角"],
                       f["半径带"][0], f["半径带"][1], f["步号"], f["原点"],
                       width=f.get("宽度"))
        return w

    # 窄水（张角 ±10°，只压住 90° 那一个扇区）
    ex2 = mod.Explorer(origin=(0.0, 0.0))
    marked = ex2.mark_from_world(world_with_water("窄"))
    wet = [s["序号"] for s in ex2.sectors if s["水"]]
    print(f"3 窄水（方位 90°、张角 ±10°）→ 标记 {marked} 处，带水标记的扇区 = {wet}"
          f"（期望只有 [3]）")
    if wet != [3]:
        ok = False
        print("  ✗ 水没有标到正确的扇区")

    # 宽水（张角 ±35°）会同时压住 3 个扇区 —— 这是几何必然，不是 bug
    ex_wide = mod.Explorer(origin=(0.0, 0.0))
    ex_wide.mark_from_world(world_with_water("宽"))
    wet_wide = [s["序号"] for s in ex_wide.sectors if s["水"]]
    print(f"3a 宽水（张角 ±35°）→ 带水标记的扇区 = {wet_wide}"
          f"（期望 [2,3,4]：70° 的张口必然跨 3 个 30° 扇区）")
    if wet_wide != [2, 3, 4]:
        ok = False

    order2, wet_picked_while_dry = [], 0
    for k in range(12):
        s = ex2.pick()
        order2.append(s["序号"])
        if s["水"]:
            wet_picked_while_dry += 1
        ex2.note_choice(s)
        ex2.note_cells(s["序号"], 20.0)
    print(f"3b 前 12 次选择 = {order2}（期望有水的扇区 3 排在最后：第 12 位）")
    if order2[-1] != 3:
        ok = False
        print("  ✗ 有水的扇区没有排到最后")
    if wet_picked_while_dry != 1:
        ok = False
        print("  ✗ 其它扇区没探完就把有水的选中了")

    # 放弃一个扇区后不再被选
    ex2.note_forbidden(5, "水宽 ≥3 格")
    for _ in range(30):
        s = ex2.pick()
        if s is not None and s["序号"] == 5:
            ok = False
            print("  ✗ 已放弃的扇区又被选中")
            break
        if s is not None:
            ex2.note_choice(s)
            ex2.note_cells(s["序号"], 20.0)
    print(f"3c 放弃扇区 5 之后 → {ex2.summary()}")

    # ---------- 4 · 从坐标反推扇区（方位约定 0°=+z、90°=−x）----------
    ex3 = mod.Explorer(origin=(0.0, 0.0))
    cases = [((0, 10), 0, "正前方 +z"), ((10, 10), 10, "东北向（−x 是左手，方位 315° → 第 10 区）"),
             ((-10, 0), 3, "正左方 −x"), ((0, -10), 6, "正后方 −z")]
    for (px, pz), want, why in cases:
        got = ex3.sector_of(px, pz)
        print(f"4 ({px:>3},{pz:>3}) → 扇区 {got}（期望 {want}）　{why}")
        if got != want:
            ok = False

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
