"""零成本自检台 · T9 关系航点（2026-11-25 树阶段重写第 2 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T9）：
  自检：到达参照面后下一次调度立刻触发快照。

流程：快照说「正前方 12~28 格有树，关系=树+坡顶+上面」
  → 本地在面层多出一条「地形·坡顶」并生成航点，目标点 = 原点 + 方向 × 12 格
  → 人朝正前方走；没到点前调度器按 60 格间隔不问；到点后**立刻**问、且只问一次

用法：python probes/selfcheck_t9_waypoint.py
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


def feed(world, faces):
    """把 snapshot_faces 的结果灌进地图。"""
    for f in faces:
        world.add_face(f["类别"], f["名字"], f["权重"], f["中心方位"], f["张角"],
                       f["半径带"][0], f["半径带"][1], f["步号"], f["原点"],
                       border=f.get("交界", False))


def main():
    ok = True

    raw = json.dumps({
        "看到": [{"名字": "树", "水平": 0, "上下": "中", "远近": "中",
                  "规模": "中", "权重": 8}],
        "关系": {"对象": "树", "参照": "坡顶", "关系": "上面"},
    }, ensure_ascii=False)
    parsed = mod.parse_snapshot(raw)

    world = mod.WorldMap()
    feed(world, mod.snapshot_faces(parsed, 0.0, 10, ORIGIN))
    print(f"快照写入面层：{world.summary()}")

    wp = mod.Waypoints(world)
    item = wp.add_from_relation(parsed, 10, ORIGIN)
    print(f"关系 → 航点：{None if item is None else (item['参照'], item['对象'], item['目标点'])}")
    if item is None:
        print("  ✗ 关系没转成航点")
        return 1
    if abs(item["目标点"][0]) > 1e-6 or abs(item["目标点"][1] - 12.0) > 1e-6:
        ok = False
        print(f"  ✗ 目标点不对（期望 (0,12)，实际 {item['目标点']}）")
    kinds = [(f["类别"], list(f["候选"].keys())) for f in world.faces]
    print(f"面层现在：{kinds}（期望多出一条 地形·坡顶）")
    if not any(k == "地形" and "坡顶" in names for k, names in kinds):
        ok = False
        print("  ✗ 参照物没写进面层")

    # 调度器先被压到 60 格（连续两次全空）
    sch = mod.SnapshotScheduler()
    sch.reset(ORIGIN)
    sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    sch.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    print(f"调度器间隔压到 {sch.interval:.0f} 格")

    fired_at = None
    for z in range(1, 20):
        px, pz = 0.0, float(z)
        arrived = wp.check_arrival(px, pz)
        for it in arrived:
            print(f"  步 z={z} 到达参照物「{it['参照']}」→ 无条件再问一次")
            sch.note_trigger("到达航点")
        fire, why = sch.due((px, 0.0, pz))
        if fire and fired_at is None:
            fired_at = (z, why)
            sch.note_shot((px, 0.0, pz), z, empty=False)
        if fired_at and z > fired_at[0] + 2:
            # 到点之后继续走一小段，确认不会每一步都重复触发
            again, _ = sch.due((px + 1.0, 0.0, pz))
            if again and (sch.anchor is None or
                          abs(px + 1.0 - sch.anchor[0]) < sch.interval):
                ok = False
                print(f"  ✗ z={z} 又触发了（已到过的航点不该重复触发）")
            break
    print(f"首次触发：{fired_at}（期望 z=9~12、原因=到达航点；"
          f"目标点 z=12、容差 3 格，所以 z≥9 就算到）")
    if fired_at is None or fired_at[1] != "到达航点":
        ok = False
        print("  ✗ 到点后没有立刻触发快照")
    elif not (9 <= fired_at[0] <= 12):
        ok = False
        print(f"  ✗ 触发位置不对（期望 z 在 9~12，实际 {fired_at[0]}）")

    # 没到点之前不该问
    sch2 = mod.SnapshotScheduler()
    sch2.reset(ORIGIN)
    sch2.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    sch2.note_shot((0.0, 0.0, 0.0), 0, empty=True)
    fire, _ = sch2.due((0.0, 0.0, 8.0))
    print(f"对照：走到 z=8（距参考航点还有 4 格）→ 问={fire}（期望 False）")
    if fire:
        ok = False
        print("  ✗ 还没到点就问快照了")

    # 对象不在面层 → 放弃这条关系
    empty_world = mod.WorldMap()
    wp2 = mod.Waypoints(empty_world)
    r = wp2.add_from_relation(parsed, 10, ORIGIN)
    print(f"对象不在面层时 = {r}（期望 None）")
    if r is not None:
        ok = False

    print("=" * 60)
    print(f"航点汇总：{wp.summary()}")
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
