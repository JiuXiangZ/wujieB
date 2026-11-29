"""零成本自检台 · T3 快照调度（2026-11-25 树阶段重写第 2 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T3）：
  自检：模拟走 500 格，打印每次间隔与收缩，人工核对。

覆盖四件事：
  1. 自适应间隔：25 → 40（第一次全空）→ 60（连续两次全空，上限）
  2. 5 个触发器：任一触发 → 立刻问、且间隔拉回 25
  3. 一旦「有东西/有变化」→ 间隔立刻回 25
  4. 多轮收缩：第 2、3 次同向确认 → 半径带 ×0.7、张角 ×0.8，第三次标「实」；矛盾方位不收窄

用法：python probes/selfcheck_t3_scheduler.py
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


def main():
    ok = True

    # ---------- 1 · 走 500 格：自适应间隔 ----------
    sch = mod.SnapshotScheduler()
    sch.reset((0.0, 0.0))
    fires = []
    for step in range(1, 501):
        pos = (float(step), 0.0, 0.0)
        fire, why = sch.due(pos)
        if fire:
            fires.append((step, why))
            sch.note_shot(pos, step, empty=True)     # 假设一路全空
    print("1 走 500 格、一路全空 —— 每次快照：")
    for step, why in fires:
        print(f"   step={step:>3}  {why}")
    ivs = [h[2] for h in sch.history]
    # 注意：history 记的是「这一次之后的下次间隔」，所以第一条是 40 而不是 25；
    # 「第一次快照发生在第 25 格」由下面的触发步号卡。
    print(f"   间隔序列 = {ivs}（期望 40 → 60 → 60 …，第一次隔 25 格由触发步号验证）")
    if ivs[0] != 40.0 or any(x != 60.0 for x in ivs[1:]):
        ok = False
        print("  ✗ 自适应间隔不对")
    expect_fires = [25, 65, 125, 185, 245, 305, 365, 425, 485]
    got_fires = [f[0] for f in fires]
    print(f"   触发步号 = {got_fires}（手算 {expect_fires}）")
    if got_fires != expect_fires:
        ok = False
        print("  ✗ 触发步号与手算不一致")

    # ---------- 2 · 5 个触发器：立刻问、间隔回基准 ----------
    for name in mod.SnapshotScheduler.TRIGGERS:
        sch = mod.SnapshotScheduler()
        sch.reset((0.0, 0.0))
        sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)     # 先变成 40
        sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)     # 再变成 60
        fire, why = sch.due((5.0, 0.0, 0.0))              # 才走 5 格，本不该问
        before = fire
        sch.note_trigger(name)
        fire, why = sch.due((5.0, 0.0, 0.0))
        print(f"2 触发「{name}」：触发前问={before} → 触发后问={fire}（原因={why}）、"
              f"间隔回 {sch.interval:.0f}（期望 False→True / 25）")
        if before or not fire or why != name or sch.interval != 25.0:
            ok = False
            print("  ✗ 触发器没生效")

    # 卡住 2 步才触发
    sch = mod.SnapshotScheduler()
    sch.reset((0.0, 0.0))
    a = sch.note_stuck(1)
    b = sch.note_stuck(2)
    print(f"2b 卡住 1 步={a}（期望 False）、卡住 2 步={b}（期望 True）")
    if a or not b:
        ok = False

    # ---------- 3 · 有东西 / 有变化 → 间隔回 25 ----------
    sch = mod.SnapshotScheduler()
    sch.reset((0.0, 0.0))
    sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    mid = sch.interval
    sch.note_shot((30.0, 0.0, 0.0), 30, empty=False)
    print(f"3 连续全空后间隔 {mid:.0f} → 看见东西后 {sch.interval:.0f}（期望 60 → 25）")
    if mid != 60.0 or sch.interval != 25.0:
        ok = False
    sch = mod.SnapshotScheduler()
    sch.reset((0.0, 0.0))
    sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    sch.note_shot((30.0, 0.0, 0.0), 30, empty=True, changed=True)
    print(f"3b 全空但「有变化」→ 间隔 {sch.interval:.0f}（期望 25）")
    if sch.interval != 25.0:
        ok = False

    # ---------- 4 · 多轮收缩 ----------
    m = mod.WorldMap()
    print("4 同一方向连续确认三次 —— 半径带 / 张角 / 是否标「实」：")
    for i in range(4):
        f = m.add_face("群系", "森林", 7, 0.0, 20.0, 12.0, 28.0, 100 + i * 10, (0, 0))
        print(f"   第 {i + 1} 次：同向={f['同向次数']} 半径带={f['半径带']} "
              f"张角={f['张角']} 实={f.get('实', False)} 面数={len(m.faces)}")
    f = m.faces[0]
    if f["同向次数"] != 4 or len(m.faces) != 1:
        ok = False
        print("  ✗ 同方向被拆成了多个面")
    if f["半径带"] != (5.88, 13.72) or f["张角"] != 12.8:
        ok = False
        print("  ✗ 收缩比例不对（期望 12~28 → 8.4~19.6 → 5.88~13.72；张角 20→16→12.8）")
    if not f.get("实"):
        ok = False
        print("  ✗ 三次同向应标「实」")

    # 矛盾方位（>15°）不算同向 → 另起一面，且原面不收缩
    before_band = m.faces[0]["半径带"]
    m.add_face("群系", "森林", 7, 40.0, 20.0, 12.0, 28.0, 200, (0, 0))
    print(f"4b 方位差 40° → 面数 {len(m.faces)}（期望 2）、原面半径带 {m.faces[0]['半径带']}"
          f"（期望不变 {before_band}）")
    if len(m.faces) != 2 or m.faces[0]["半径带"] != before_band:
        ok = False
        print("  ✗ 矛盾方位不该收窄原面")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
