"""零成本自检台 · T11 W2 直奔（2026-11-25 树阶段重写第 3 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T11）：
  短场景：从「确定树」到「走到树干 3.5 格内」。

四个场景：
  1. 正前方 30 格有树 → 走到 3.5 格内，且校正按每 3 步记一次
  2. 斜前方（20,30）有树 → 先转向再直达
  3. 中途被挡 → 左右各试一次侧移；两次都不行 → 回报「回 W1」
  4. 切换判据：连续几拍方位一致才允许进 W2；方位乱跳则不许进

用法：python probes/selfcheck_t11_approach.py
"""
import importlib.util
import math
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


class Sim:
    def __init__(self, x=0.0, z=0.0, yaw=0.0, stride=0.216, frozen=False):
        self.x, self.z, self.yaw, self.stride, self.frozen = x, z, yaw, stride, frozen
        self.y, self.pitch = 64.0, 0.0

    def obs(self):
        return {"position": [self.x, self.y, self.z],
                "orientation": {"yaw": self.yaw % 360, "pitch": self.pitch},
                "crosshair_hit": {"block_name": None, "block_distance": None,
                                  "traced_block_x": None, "traced_block_y": None,
                                  "traced_block_z": None},
                "inventory": [], "step": 1}

    def apply(self, act):
        if act[4] != 12:
            self.yaw = (self.yaw + (act[4] - 12) * 15.0) % 360.0
        rad = math.radians(self.yaw)
        fx, fz = -math.sin(rad), math.cos(rad)
        rx, rz = math.cos(rad), math.sin(rad)          # 右手方向
        if self.frozen:
            return
        if act[0] == 1:
            self.x += fx * self.stride
            self.z += fz * self.stride
        if act[1] == 1:                                 # 左移
            self.x -= rx * self.stride
            self.z -= rz * self.stride
        elif act[1] == 2:                                # 右移
            self.x += rx * self.stride
            self.z += rz * self.stride


def drive(ap, sim, limit=400):
    for i in range(limit):
        act, rep = ap.step(sim.obs())
        if rep is not None:
            return rep, i + 1
        sim.apply(act)
    return None, limit


def main():
    ok = True

    # ---------- 1 · 正前方 30 格 ----------
    ap = mod.Approach()
    sim = Sim()
    ap.start(sim.obs(), 0.0, 30.0)
    rep, n = drive(ap, sim)
    print(f"1 正前方 30 格：{rep['结果']} 步数={rep['步数']} 终点误差={rep['终点误差']}"
          f"（期望 ≤3.5）、校正记录={rep['校正次数']} 次（约 步数/3）")
    if rep["结果"] != "到达" or rep["终点误差"] > mod.Approach.ARRIVE_TOL:
        ok = False
        print("  ✗ 没走到 3.5 格内")
    if abs(rep["校正次数"] - rep["步数"] // mod.Approach.CORRECT_EVERY) > 2:
        ok = False
        print("  ✗ 校正次数与「每 3 步一次」不符")

    # ---------- 2 · 斜前方 (20,30) ----------
    ap = mod.Approach()
    sim = Sim()
    ap.start(sim.obs(), 20.0, 30.0)
    rep, n = drive(ap, sim)
    print(f"2 斜前方 (20,30)：{rep['结果']} 步数={rep['步数']} 终点误差={rep['终点误差']}"
          f" 末位置=({sim.x:.1f},{sim.z:.1f})")
    if rep["结果"] != "到达":
        ok = False
        print("  ✗ 斜向没走到")

    # ---------- 3 · 被挡：左右各试一次后回 W1 ----------
    ap = mod.Approach()
    sim = Sim(frozen=True)          # 怎么走都不动（一堵墙）
    ap.start(sim.obs(), 0.0, 30.0)
    rep, n = drive(ap, sim, limit=60)
    print(f"3 一路被挡：{rep['结果']} 试过侧移={rep['试过侧移']} 步数={rep['步数']}"
          f"（期望 回W1 / ['左','右']）")
    if rep["结果"] != "回W1" or rep["试过侧移"] != ["左", "右"]:
        ok = False
        print("  ✗ 被挡的处理不对")

    # ---------- 4 · 切换判据 ----------
    good = mod.Approach.can_start([10.0, 12.0, 8.0, 11.0])
    bad = mod.Approach.can_start([10.0, 40.0, 8.0])
    single = mod.Approach.can_start([10.0])
    wrap = mod.Approach.can_start([355.0, 2.0, 358.0])
    print(f"4 方位一致 {good}（期望 True）、乱跳 {bad}（期望 False）、"
          f"只有一拍 {single}（期望 False）、跨 360 {wrap}（期望 True）")
    if not good or bad or single or not wrap:
        ok = False
        print("  ✗ 切换判据不对")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
