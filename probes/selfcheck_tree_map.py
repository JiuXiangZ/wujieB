"""零成本自检台 · T1 世界地图（2026-11-25 树阶段重写第 1 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T1）：
  给定 3 个面，查询 10 个点全对。

三个面（原点都在 (0,0)，方位约定 0°=+z、90°=−x）：
  F1 群系「森林」 方位 0°  张角 ±20°  半径 12~28
  F2 水「河流」   方位 90° 张角 ±35°  半径 5~12
  F3 地形「山脊」 方位 270° 张角 ±10° 半径 28~60

用法：python probes/selfcheck_tree_map.py
"""
import importlib.util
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


def build():
    m = mod.WorldMap()
    m.add_face("群系", "森林", 7, 0.0, mod.WorldMap.SPAN["中"],
               *mod.WorldMap.BAND["中"], 100, ORIGIN)
    m.add_face("水", "河流", 8, 90.0, mod.WorldMap.SPAN["宽"],
               *mod.WorldMap.BAND["近"], 100, ORIGIN)
    m.add_face("地形", "山脊", 6, 270.0, mod.WorldMap.SPAN["窄"],
               *mod.WorldMap.BAND["远"], 100, ORIGIN)
    return m


def main():
    ok = True

    # ---------- 1 · 几何查询：3 个面 10 个点 ----------
    m = build()
    cases = [
        ((0, 20), "森林", "正前方 20 格、落在森林带内"),
        ((0, 5), None, "太近，森林带从 12 格起"),
        ((10, 10), None, "方位 315°，偏出森林 ±20°"),
        ((0, -20), None, "反方向 180°，不落在森林"),
        ((-8, 0), "河流", "正左方 8 格，落在河流带内"),
        ((-3, 0), None, "河流带从 5 格起，3 格太近"),
        ((-8, 8), None, "方位 45°，偏出河流 ±35°"),
        ((40, 0), "山脊", "正右方 40 格，落在山脊带内"),
        ((30, 6), None, "方位 281.3°，偏出山脊 ±10°"),
        ((60, 0), "山脊", "正好压在 60 格外沿，算在带内"),
    ]
    for (px, pz), want, why in cases:
        got = [f["候选"].keys() for f in m.faces_at(px, pz)]
        names = sorted(n for group in got for n in group)
        hit = names[0] if names else None
        good = (hit == want)
        print(f"({px:>3},{pz:>3}) → {names or '无'}（期望 {want or '无'}）"
              f"{'✓' if good else '✗'}  {why}")
        if not good:
            ok = False

    # ---------- 2 · 类别过滤 ----------
    got = m.faces_at(0, 20, category="水")
    print(f"(0,20) 只查「水」类 → {len(got)} 个（期望 0）")
    if got:
        ok = False

    # ---------- 3 · 权重融合 0.6 新 / 0.4 旧 ----------
    m2 = mod.WorldMap()
    m2.add_face("群系", "森林", 7, 0.0, 20, 12, 28, 100, ORIGIN)
    f = m2.add_face("群系", "森林", 3, 5.0, 20, 12, 28, 140, ORIGIN)
    want_w = int(round(0.6 * 3 + 0.4 * 7))
    print(f"融合 7 与 3 → 权重 {f['候选']['森林']}（期望 {want_w}）、"
          f"同向次数 {f['同向次数']}（期望 2）、面数 {len(m2.faces)}（期望 1）")
    if f["候选"]["森林"] != want_w or f["同向次数"] != 2 or len(m2.faces) != 1:
        ok = False

    # 方位差超 15° → 不认成同一个对象，另起一个面
    m2.add_face("群系", "森林", 5, 30.0, 20, 12, 28, 150, ORIGIN)
    print(f"方位差 30° 的第二个「森林」→ 面数 {len(m2.faces)}（期望 2）")
    if len(m2.faces) != 2:
        ok = False

    # ---------- 4 · 保质期 200 步 ----------
    # 注意：第二次确认会**刷新步号**（140），所以保质期从 140 起算 —— 这是有意的：
    # 复核过就算「又看了一眼」，不该还按第一次的步号算过期。
    t_ref = m2.faces[0]["步号"]
    print(f"面最后一次被确认的步号 = {t_ref}（期望 140，第二次融合刷新过）")
    if t_ref != 140:
        ok = False
    print(f"step {t_ref + 200} 查 = {mod.WorldMap.fresh(m2.faces[0], t_ref + 200)}（期望 True）")
    print(f"step {t_ref + 201} 查 = {mod.WorldMap.fresh(m2.faces[0], t_ref + 201)}（期望 False）")
    if not mod.WorldMap.fresh(m2.faces[0], t_ref + 200) or \
            mod.WorldMap.fresh(m2.faces[0], t_ref + 201):
        ok = False
    # 查点用 (0,15)：第二次确认会把半径带收缩到 8.4~19.6（T3 的多轮收缩），
    # (0,20) 那时已经落到带外了，用 15 格才在收缩前后都属于这个面。
    before = len(m2.faces_at(0, 15, step=t_ref + 201))
    after = len(m2.faces_at(0, 15, step=t_ref + 201, include_expired=True))
    print(f"过期面查询：不带过期={before}（期望 0）、带过期={after}（期望 1）")
    if before != 0 or after != 1:
        ok = False
    n = m2.expire(t_ref + 201)
    print(f"过期降级：降级 {n} 个面（期望 1）、置信变成 {m2.faces[0]['置信']}（期望 3，从 5 降 2）")
    if n != 1:
        ok = False
    if m2.faces[0]["置信"] != 3:
        ok = False
    # 再往后走：第二个面（步号 150）这时也过期了，会被降一次；但第一个面**不许**再降一次
    conf_before = m2.faces[0]["置信"]
    n2 = m2.expire(400)
    print(f"step 400 再降级：又是 {n2} 个面（第二个面此刻才过期），"
          f"第一个面置信仍为 {m2.faces[0]['置信']}（期望 {conf_before}，不许反复降）")
    if n2 != 1 or m2.faces[0]["置信"] != conf_before:
        ok = False
        print("  ✗ 同一个面被反复降级")
    if m2.expire(500) != 0:
        ok = False
        print("  ✗ 已降级过的面又被降级")

    # ---------- 5 · 格层字段 ----------
    c = m2.note_cell(3, 4, 500, floor_y=64, water=2, water_type="湖泊",
                     slope="平", biome="森林", mark="树")
    m2.visit(3, 4, 501)
    m2.visit(3, 4, 502)
    got = m2.cell(3, 4)
    print(f"格层 (3,4) → {got}")
    if (got["地板"] != 64 or got["水置信"] != 2 or got["水类型"] != "湖泊"
            or got["坡度"] != "平" or got["群系"] != "森林"
            or got["标记"] != ["树"] or got["访问次数"] != 2 or got["步号"] != 502):
        ok = False
        print("  ✗ 格层字段不对")
    # 只写非空字段：再记一次不带任何事实，不能把旧值冲掉
    m2.note_cell(3, 4, 503)
    got = m2.cell(3, 4)
    if got["地板"] != 64 or got["水类型"] != "湖泊" or got["标记"] != ["树"]:
        ok = False
        print("  ✗ 空字段把已有事实冲掉了")
    print(f"补记空字段后 → 地板={got['地板']} 水类型={got['水类型']} 标记={got['标记']}（期望不变）")

    # ---------- 6 · 精度红线 ----------
    face = m2.faces[0]
    print(f"距原点 5 格 = 事实？{m2.sure(0, 5, face)}（期望 True）"
          f" / 20 格 = 事实？{m2.sure(0, 20, face)}（期望 False）")
    if not m2.sure(0, 5, face) or m2.sure(0, 20, face):
        ok = False

    print("=" * 60)
    print(m2.summary())
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
