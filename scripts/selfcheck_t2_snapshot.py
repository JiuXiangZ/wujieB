"""零成本自检台 · T2 环境快照（2026-11-25 树阶段重写第 1 批）

验收标准（docs/会话交接-20261120-树阶段重写.md 的 T2）：
  用假 JSON 测 20 次解析，100% 成功；换算结果与手算一致。

用法：python probes/selfcheck_t2_snapshot.py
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


def snap(seen, border=None, rel=None, prio=None):
    d = {"看到": seen}
    if border is not None:
        d["交界"] = border
    if rel is not None:
        d["关系"] = rel
    if prio is not None:
        d["优先级"] = prio
    return d


VALID = [
    # 10 个基础项：每种名字各来一个
    ("树", 0.5, "中", "近", "中", 8),
    ("平地", 0, "中", "近", "中", 7),
    ("森林", -0.5, "中", "中", "宽", 9),
    ("悬崖边", 1, "下", "中", "中", 6),
    ("河流", -1, "下", "近", "宽", 8),
    ("山脊", 0.5, "上", "中", "窄", 7),
    ("岩浆", 0, "下", "近", "窄", 9),
    ("海洋", 1, "中", "远", "宽", 5),
    ("洞穴口", 0, "下", "中", "中", 4),
    ("台地", -0.5, "上", "远", "宽", 6),
]

texts = []
for k in range(20):
    n = 1 + (k % len(VALID))
    seen = [{"名字": nm, "水平": h, "上下": u, "远近": b, "规模": s, "权重": w}
            for nm, h, u, b, s, w in VALID[:n]]
    body = snap(seen)
    if k % 3 == 0:
        body["交界"] = {"有": True, "群系": ["森林", "平原"], "方位": 45}
    if k % 4 == 0:
        body["关系"] = {"对象": "树", "参照": "坡顶", "关系": "上面"}
    if k % 5 == 0:
        body["优先级"] = {"类型": "树", "方位": 0, "远近": "近"}
    txt = json.dumps(body, ensure_ascii=False)
    if k % 2 == 0:                      # 一半套 markdown 代码块 + 前后废话
        txt = "好的，我看了一下：\n```json\n" + txt + "\n```\n以上。"
    texts.append(txt)


def main():
    ok = True

    # ---------- 1 · 20 次解析 100% 成功 ----------
    good = 0
    for k, txt in enumerate(texts):
        r = mod.parse_snapshot(txt)
        if r is not None:
            good += 1
        else:
            print(f"  ✗ 第 {k + 1} 段解析失败：{txt[:60]!r}")
    print(f"20 段假 JSON 解析成功 {good}/20（期望 20/20）")
    if good != 20:
        ok = False

    # ---------- 2 · 换算与手算一致 ----------
    # 2a：yaw=90，水平 +0.5 → 90+17.5 = 107.5；上下=上把「中」外扩成「远」；宽 → ±35°
    p = mod.parse_snapshot(json.dumps(snap(
        [{"名字": "树", "水平": 0.5, "上下": "上", "远近": "中", "规模": "宽", "权重": 7}]
    ), ensure_ascii=False))
    f = mod.snapshot_faces(p, 90.0, 10, (0, 0))[0]
    print(f"2a 方位 {f['中心方位']}（手算 107.5）、半径带 {f['半径带']}（手算 远 28~60）、"
          f"张角 {f['张角']}（手算 35）")
    if abs(f["中心方位"] - 107.5) > 1e-6 or f["半径带"] != (28.0, 60.0) or f["张角"] != 35.0:
        ok = False

    # 2b：yaw=0，水平 −1 → −35 → 325；远近远 + 上下=下 → 内收成「中」；窄 → ±10°
    p = mod.parse_snapshot(json.dumps(snap(
        [{"名字": "悬崖边", "水平": -1, "上下": "下", "远近": "远", "规模": "窄", "权重": 9}]
    ), ensure_ascii=False))
    f = mod.snapshot_faces(p, 0.0, 10, (0, 0))[0]
    print(f"2b 方位 {f['中心方位']}（手算 325）、半径带 {f['半径带']}（手算 中 12~28）、"
          f"张角 {f['张角']}（手算 10）")
    if abs(f["中心方位"] - 325.0) > 1e-6 or f["半径带"] != (12.0, 28.0) or f["张角"] != 10.0:
        ok = False

    # 2c：yaw=350，水平 +1 → 385 → 25（跨 360 要回绕）
    p = mod.parse_snapshot(json.dumps(snap(
        [{"名字": "树", "水平": 1, "上下": "中", "远近": "近", "规模": "中", "权重": 8}]
    ), ensure_ascii=False))
    f = mod.snapshot_faces(p, 350.0, 10, (0, 0))[0]
    print(f"2c 方位 {f['中心方位']}（手算 25，跨 360 回绕）、半径带 {f['半径带']}（手算 近 5~12）")
    if abs(f["中心方位"] - 25.0) > 1e-6 or f["半径带"] != (5.0, 12.0):
        ok = False

    # 2d：上下=中 不改档；三档边界（近内收仍是近、远外扩仍是远）
    tri = [mod.shift_band("近", "下"), mod.shift_band("远", "上"), mod.shift_band("中", "中"),
           mod.shift_band("近", "上"), mod.shift_band("远", "下")]
    print(f"2d 档位挪动 = {tri}（期望 ['近','远','中','中','中']）")
    if tri != ["近", "远", "中", "中", "中"]:
        ok = False

    # ---------- 3 · 交界额外生成一个「交界带」面 ----------
    p = mod.parse_snapshot(json.dumps(snap(
        [{"名字": "森林", "水平": 0, "上下": "中", "远近": "中", "规模": "宽", "权重": 7}],
        border={"有": True, "群系": ["森林", "平原"], "方位": 45},
    ), ensure_ascii=False))
    faces = mod.snapshot_faces(p, 0.0, 10, (0, 0))
    kinds = [(x["类别"], x["名字"], x.get("交界", False)) for x in faces]
    print(f"3 面数 {len(faces)}（期望 2）、第二条={kinds[-1]}")
    if len(faces) != 2 or not faces[-1].get("交界") or abs(faces[-1]["中心方位"] - 45.0) > 1e-6:
        ok = False

    # ---------- 4 · 越界只丢那一项，不整段作废 ----------
    bad = snap([{"名字": "自造的树", "水平": 0, "上下": "中", "远近": "近", "规模": "中", "权重": 5},
                {"名字": "河", "水平": 0, "上下": "中", "远近": "近", "规模": "中", "权重": 5},
                {"名字": "树", "水平": 0.3, "上下": "中", "远近": "近", "规模": "中", "权重": 5},
                {"名字": "树", "水平": 0.5, "上下": "偏上", "远近": "近", "规模": "中", "权重": 5},
                {"名字": "树", "水平": -0.5, "上下": "中", "远近": "近", "规模": "中", "权重": 99}])
    p = mod.parse_snapshot(json.dumps(bad, ensure_ascii=False))
    print(f"4 5 项里丢 {p['丢弃']}（期望 4）、留下 {len(p['看到'])}（期望 1）"
          f"、权重被夹到 {p['看到'][0]['权重']}（期望 10）")
    if p["丢弃"] != 4 or len(p["看到"]) != 1 or p["看到"][0]["权重"] != 10:
        ok = False

    # ---------- 5 · 参照物封闭 5 个 ----------
    p = mod.parse_snapshot(json.dumps(snap(
        [], rel={"对象": "树", "参照": "大树左边那棵树", "关系": "上面"}
    ), ensure_ascii=False))
    print(f"5 自造参照物 → 关系={p['关系']}（期望 None）")
    if p["关系"] is not None:
        ok = False

    # ---------- 6 · 结构性坏掉返回 None（调用方沿用旧图）----------
    # 注意：空对象 "{}" 是**合法结构**（什么都没看见），必须返回空结果而不是 None，
    # 否则「这一帧真的什么都没有」会被当成解析失败。
    for txt, label, want_none in [("对不起我没看清", "纯文本", True),
                                  ('{"看到": "树"}', "字段类型错", True),
                                  ("", "空串", True),
                                  ("{}", "空对象", False)]:
        r = mod.parse_snapshot(txt)
        good = (r is None) == want_none
        print(f"6 {label} → {'None' if r is None else '有结果'}（期望 "
              f"{'None' if want_none else '有结果'}）{'✓' if good else '✗'}")
        if not good:
            ok = False

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
