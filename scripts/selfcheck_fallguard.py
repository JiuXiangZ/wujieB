"""零成本自检台 · T8 防摔底线（2026-11-25 树阶段重写第 1 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T8）：
  伪造三种读数（平 / 坑 / 空），动作符合预期。

对照表（game-reference §16，g = 1.62 − d/√2）：
  d≈2.29 → g=0     平地   → ok   可走
  d≈3.96 → g≈−1.2  一格下坡 → warn 可走
  d≈7.95 → g≈−4.0  4 格断崖 → cliff 禁行
  none_in_range    深谷     → void  禁行 + 打空报警

用法：python probes/selfcheck_fallguard.py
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


def obs(d=None, name="grass", pos=(-6.5, 64.0, 244.5), pitch=45.0):
    hit = {"block_name": ("none_in_range" if d is None else name),
           "block_distance": d, "harvest_level": 0,
           "is_tool_not_required": True, "range_meters": 10}
    return {
        "position": list(pos),
        "orientation": {"yaw": 90.0, "pitch": pitch},
        "crosshair_hit": hit,
        "inventory": [],
        "step": 1,
    }


def main():
    ok = True
    guard = mod.FallGuard

    cases = [
        ("平 地", 2.29, "ok", True),
        ("一格下坡", 3.96, "warn", True),
        ("4 格断崖", 7.95, "cliff", False),
        # [我] 2026-11-26 纠正：**低头看脚下**还打空 → 前面是深谷 → 禁行
        ("低头打空（深谷）", None, "void", False),
    ]
    for label, d, want_v, want_walk in cases:
        r = guard.check(obs(d, pitch=45.0))
        good = (r["结论"] == want_v and r["可走"] == want_walk)
        print(f"{label:<12} d={d} → 结论={r['结论']} 可走={r['可走']} "
              f"（期望 {want_v}/{want_walk}）{'✓' if good else '✗'}")
        if not good:
            ok = False

    # 平视打空 = 常态：不危险、可走、不要求复核
    r = guard.check(obs(None, pitch=0.0))
    print(f"平视打空 → 结论={r['结论']} 可走={r['可走']} 报警={r['打空报警']} "
          f"需复核={r['需复核']}（期望 no_reading / True / False / False）")
    if r["结论"] != "no_reading" or not r["可走"] or r["打空报警"] or r["需复核"]:
        ok = False
        print("  ✗ 平视打空被当成危险了（这正是空转 5629 步的原因）")

    # 低头打空 → 报警；但不需要"再低头复核"（已经低头了）
    r = guard.check(obs(None, pitch=45.0))
    print(f"低头打空 → 报警={r['打空报警']}（期望 True）、需复核={r['需复核']}（期望 False）")
    if not r["打空报警"] or r["需复核"]:
        ok = False
        print("  ✗ 低头打空的处理不对")

    # 平视打空 + 脚下正常 → 必须允许继续走
    r = guard.check(obs(None, pitch=0.0, pos=(-6.5, 63.0, 244.5)), prev_y=64.0)
    walk_ok = r["可走"] and abs(r["掉落格数"] - 1.0) < 1e-6 and not r["踩空事故"]
    print(f"平视打空 + 脚下掉 1 格（正常下坡）→ 可走={r['可走']}、踩空事故={r['踩空事故']}"
          f"（期望 True/False）{'✓' if walk_ok else '✗'}")
    if not walk_ok:
        ok = False
        print("  ✗ 打空把走路拦死了（旧 bug 复现）")

    # 「脚下」：本步 y 掉了几格 —— 掉 1 格是正常下坡，掉 ≥2 格算踩空事故
    r1 = guard.check(obs(2.29, pos=(-6.5, 63.0, 244.5)), prev_y=64.0)
    r2 = guard.check(obs(2.29, pos=(-6.5, 61.0, 244.5)), prev_y=64.0)
    print(f"脚下掉 1 格 → 掉落={r1['掉落格数']} 踩空事故={r1['踩空事故']}（期望 1.0/False）")
    print(f"脚下掉 3 格 → 掉落={r2['掉落格数']} 踩空事故={r2['踩空事故']}（期望 3.0/True）")
    if abs(r1["掉落格数"] - 1.0) > 1e-6 or r1["踩空事故"]:
        ok = False
    if abs(r2["掉落格数"] - 3.0) > 1e-6 or not r2["踩空事故"]:
        ok = False

    # 阈值边界：g 正好 −3.0 必须判悬崖（设计稿写的是「≤ −3」）
    edge = guard.verdict(-3.0)
    print(f"g = −3.0 边界 → {edge}（期望 cliff）")
    if edge != "cliff":
        ok = False

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
