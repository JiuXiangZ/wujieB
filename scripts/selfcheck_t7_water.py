"""零成本自检台 · T7 水的判定部分（2026-11-25 树阶段重写第 3 批）

验收标准（设计稿 §7 三条规则 + 交接文档 T7 的「判定」那一半）：
  ① 不靠近：水面周围 2 格禁走
  ② 不过：水宽 ≥3 格 → 该扇区永久放弃
  ③ 不绕边：撞到水只回报「后退 2 格 + 换扇区」，不做沿岸侧移
  （真正的动作在 T4 动作组里执行，本用例只测判定）

用法：python probes/selfcheck_t7_water.py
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

ORIGIN = (0.0, 0.0)


def build(size="中", band="中", yaw=0.0):
    """按快照造一块水：方位 yaw、半径带 band、规模 size。"""
    raw = json.dumps({"看到": [{"名字": "河流", "水平": 0, "上下": "中",
                                "远近": band, "规模": size, "权重": 8}]},
                     ensure_ascii=False)
    parsed = mod.parse_snapshot(raw)
    world = mod.WorldMap()
    for f in mod.snapshot_faces(parsed, yaw, 10, ORIGIN):
        world.add_face(f["类别"], f["名字"], f["权重"], f["中心方位"], f["张角"],
                       f["半径带"][0], f["半径带"][1], f["步号"], f["原点"],
                       width=f.get("宽度"))
    return world


def main():
    ok = True

    # ---------- ① 不靠近：2 格缓冲 ----------
    # 水占 方位 0°、半径 12~28、张角 ±20° → 水区在正前方 12~28 格
    world = build(size="中", band="中")
    cases = [
        ((0.0, 20.0), False, "站在水面区域内"),
        ((0.0, 10.5), False, "在水带近边（12 格）外 1.5 格 → 缓冲内禁走"),
        ((0.0, 9.5), True, "离水 2.5 格 → 缓冲外可走"),
        ((0.0, 5.0), True, "离水 7 格 → 可走"),
        ((0.0, 30.0), False, "在水带远边（28 格）外 2 格 → 缓冲内禁走"),
    ]
    for (px, pz), want, why in cases:
        v = mod.WaterGuard.verdict(px, pz, world)
        good = v["可走"] == want
        print(f"① ({px:>4},{pz:>5}) → 可走={v['可走']}（期望 {want}）"
              f" 距水 {v['到水距离']:.2f} 格　{why}{'✓' if good else '✗'}")
        if not good:
            ok = False

    # 侧向（切向）也吃缓冲：方位偏出张角一点点
    v = mod.WaterGuard.verdict(0.0, 20.0, build(yaw=90.0))
    print(f"①b 水在右侧、人站在正前方 → 可走={v['可走']}（期望 True）")
    if not v["可走"]:
        ok = False

    # ---------- ② 不过：宽 ≥3 格 → 永久放弃 ----------
    wide = build(size="宽")
    face = [f for f in wide.faces if f["类别"] == "水"][0]
    print(f"② 宽水：宽度槽记录 = {face['宽度']} 格（规模「宽」→ 10 格）")
    if face["宽度"] != 10.0:
        ok = False
    v = mod.WaterGuard.verdict(0.0, 10.0, wide)      # 缓冲内
    print(f"② 靠近宽水 → 可走={v['可走']}、宽水={v['宽水']}、原因={v['原因']}")
    if v["可走"] or not v["宽水"]:
        ok = False
    if not mod.WaterGuard.abandoned(wide):
        ok = False
        print("  ✗ 宽水没有被标记为「永久放弃」")

    narrow = build(size="窄")
    v = mod.WaterGuard.verdict(0.0, 10.0, narrow)
    print(f"②b 窄水（2 格）靠近 → 可走={v['可走']}、宽水={v['宽水']}"
          f"、被放弃的水面 = {len(mod.WaterGuard.abandoned(narrow))}（期望 0：窄水不永久放弃）")
    if v["可走"] or v["宽水"] or mod.WaterGuard.abandoned(narrow):
        ok = False

    # ---------- ③ 不绕边：只回报事实 ----------
    b = mod.WaterGuard.bump(0.0, 10.5, face)
    print(f"③ 撞到水 → {b}")
    if b["后退格数"] != 2 or not b["换扇区"]:
        ok = False
        print("  ✗ 撞到水应该回报「后退 2 格 + 换扇区」")

    # ---------- 视野内没有水 ----------
    v = mod.WaterGuard.verdict(0.0, 20.0, mod.WorldMap())
    print(f"④ 面层里没有水 → 可走={v['可走']}、原因={v['原因']}")
    if not v["可走"]:
        ok = False

    # ---------- 距离公式手算对照 ----------
    # 水带 12~28、方位 0°、张角 ±20°
    w = build()
    f = [x for x in w.faces if x["类别"] == "水"][0]
    d1 = mod.WaterGuard.distance_to(0.0, 12.0, f)      # 正好在水带近边 → 0
    d2 = mod.WaterGuard.distance_to(0.0, 8.0, f)       # 径向差 4
    d3 = mod.WaterGuard.distance_to(0.0, 32.0, f)      # 径向差 4（远边外）
    d4 = mod.WaterGuard.distance_to(8.0, 8.0, f)       # 方位 315°，超角 25°、距离 11.3
    print(f"距离公式：(0,12)={d1:.2f}（期望 0）、(0,8)={d2:.2f}（期望 4）、"
          f"(0,32)={d3:.2f}（期望 4）、(8,8)={d4:.2f}"
          f"（手算 {11.31 * __import__('math').sin(__import__('math').radians(25)):.2f} 左右）")
    if abs(d1) > 1e-6 or abs(d2 - 4.0) > 1e-6 or abs(d3 - 4.0) > 1e-6:
        ok = False
        print("  ✗ 径向距离算错")
    if abs(d4 - 11.3137 * 0.4226) > 0.05:
        ok = False
        print("  ✗ 切向距离算错")

    # ---------- ⑤ 线段求交（[我] 2026-11-25：判「这条路穿不穿水」，不是「这个方向有没有水」）----------
    w = build()                                  # 水：方位 0°、半径 12~28、张角 ±20°
    f = [x for x in w.faces if x["类别"] == "水"][0]
    # 正面直穿 → 应该判穿水
    a = mod.WaterGuard.segment_hits(0.0, 0.0, 0.0, 30.0, w)
    # 侧面绕开（方位 60°，远离 ±20° 张角）→ 不该判穿水
    b = mod.WaterGuard.segment_hits(0.0, 0.0, 26.0, 15.0, w)
    # 只走 8 格（还没到水带近边 12 格）→ 不该判穿水
    c = mod.WaterGuard.segment_hits(0.0, 0.0, 0.0, 8.0, w)
    print(f"⑤ 线段求交：正面直穿={a is f}（期望 True）、侧面绕行={b is None}（期望 True）、"
          f"只走 8 格={c is None}（期望 True）")
    if a is not f or b is not None or c is not None:
        ok = False
        print("  ✗ 线段求交判错了")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
