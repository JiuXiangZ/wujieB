"""零成本自检台 · T10 路线日志（2026-11-25 树阶段重写第 1 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T10）：
  拿旧的一局日志生成一张路径图，能看出有没有来回。

⚠ 事实：11-18 以前那批日志**只在个别行打过坐标**（整份最多 2~5 个 pos=），
  没有逐格位置，画不出完整路线。所以这里改成：用 RouteLog 自己走两条**合成轨迹**，
  把它的输出写成一份真日志，再用 probes/plot_route.py 画图 —— 工具链是同一个。

轨迹 A（来回）：向东 40 格 → 原路走回起点 → 向北 40 格
  期望：路线点约 120/8 = 15 个；重复率明显 > 0（原路走过两次）
轨迹 B（八向星形）：八个方向各走 30 格再回中心
  期望：扇区覆盖率 8/12 ≈ 66.7%

用法：python probes/selfcheck_route_log.py（会写 run/_route_demo.log 供画图）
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


def obs_at(x, z, y=64.0, block="grass"):
    return {"position": [float(x), float(y), float(z)],
            "crosshair_hit": {"block_name": block, "block_distance": 2.3}}


def walk(rlog, path, step_start=0, collect=None):
    """沿给定格子路径一步一格走，返回结束步号。"""
    step = step_start
    for (x, z) in path:
        step += 1
        for line in rlog.tick(obs_at(x, z), step):
            if collect is not None:
                collect.append(line)
    return step


def main():
    ok = True

    # ---------- 轨迹 A：来回 ----------
    # 起点挪到 (10,10)，避免轨迹穿过原点时方位角不稳定
    rlog = mod.RouteLog()
    lines = []
    east = [(x, 10) for x in range(11, 31)]          # 向东 20 格
    west = [(x, 10) for x in range(29, 9, -1)]       # 原路走回起点（多走一格）
    north = [(10, z) for z in range(11, 31)]         # 向北 20 格
    step = walk(rlog, east, 0, lines)
    step = walk(rlog, west, step, lines)
    step = walk(rlog, north, step, lines)
    total = len(east) + len(west) + len(north)
    print(f"A 走过 {total} 格 / {step} 步 → 路线点 {len(rlog.points)} 个"
          f"（期望约 {total // 8}）、走过格 {len(rlog.cells)}")
    if not (total // 8 - 2 <= len(rlog.points) <= total // 8 + 2):
        ok = False
        print("  ✗ 路线点数量不对（应该每 8 格一个点）")

    # 注意：路线点之间比的是「**走了多远**」而不是直线位移 —— 原地掉头时
    # 两个点的直线距离可以只有 6 格，但中间确实走过 8 格，这是对的。
    rep = rlog.repeat_rate()
    cov = rlog.coverage()
    print(f"A 重复率 {rep * 100:.1f}%（期望 30%~60%，因为原路走了两遍）"
          f"、扇区序号 {sorted(rlog.sectors)}（期望 [0,1,3,9]："
          f"0=向北 3=向西 9=向东，1=向东掉头拐向北那一步的 45°）")
    if not (0.30 < rep < 0.60):
        ok = False
        print("  ✗ 重复率不在预期区间（原路来回应该算得出重复）")
    if sorted(rlog.sectors) != [0, 1, 3, 9]:
        ok = False
        print("  ✗ 扇区覆盖算错")

    # ---------- 轨迹 B：八向星形 ----------
    rlog2 = mod.RouteLog()
    star = []
    for k in range(8):
        ang = k * 45.0
        import math as _m
        dx = _m.sin(_m.radians(ang))
        dz = _m.cos(_m.radians(ang))
        out = [(round(dx * r, 3), round(dz * r, 3)) for r in range(1, 31)]
        back = list(reversed([(round(dx * r, 3), round(dz * r, 3)) for r in range(1, 31)]))
        star += out
        star += back
        star.append((0.0, 0.0))
    walk(rlog2, star, 0)
    cov2 = rlog2.coverage()
    print(f"B 八向星形 → 扇区 {len(rlog2.sectors)}/12 = {cov2 * 100:.1f}%"
          f"（期望 ≥8，穿过原点时方位会有点抖，所以只卡下限）")
    if len(rlog2.sectors) < 8:
        ok = False
        print("  ✗ 八个方向只覆盖了 %d 个扇区" % len(rlog2.sectors))

    # ---------- 汇总行格式 ----------
    line = rlog.summary(step)
    print(f"汇总行：{line}")
    if "重复率=" not in line or "覆盖率=" not in line or "[ROUTE-SUM]" not in line:
        ok = False
        print("  ✗ 汇总行缺少必要字段")

    # ---------- 群系改间隔 ----------
    r = mod.RouteLog()
    a1 = r.set_biome("森林")
    a2 = r.set_biome("沙漠")
    a3 = r.set_biome("平原")
    print(f"群系换间隔：森林={a1} 沙漠={a2} 平原={a3}（期望 6.0 / 12.0 / 8.0）")
    if (a1, a2, a3) != (6.0, 12.0, 8.0):
        ok = False

    # ---------- 写一份真日志，交给画图工具 ----------
    demo = os.path.join(HERE, "..", "run", "_route_demo.log")
    os.makedirs(os.path.dirname(demo), exist_ok=True)
    with open(demo, "w", encoding="utf-8") as f:
        f.write("# 合成轨迹（RouteLog 自检产出，用于验证 probes/plot_route.py）\n")
        f.write("\n".join(lines) + "\n")
        f.write(line + "\n")
    print(f"已写演示日志：{os.path.normpath(demo)}（{len(lines)} 行）")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
