"""自检 · 判摔落只临时拦、永不永久封（2026-12-03 [我] 批准）

规则：判摔落 → 只写临时期限（FALL_TMP_TICKS 拍后自动解封），永远不会写"步号 0 = 永久有效"。

用法：python probes/selfcheck_falltmp.py
"""
import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "tree_stage.py")
spec = importlib.util.spec_from_file_location("tree_stage_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILS.append(name)


def stage():
    logs = []
    st = mod.TreeStage(ask=lambda *a, **k: "", log_count=lambda o: 0, say=logs.append)
    st.step_no = 1000
    return st, logs


POS = (0.5, 62.0, 0.5)
TGT = (0, 61, 1)

print("判摔落第 1 次：临时拦、不永久封")
st, logs = stage()
st._fall_verdict(TGT)
c = st.map.cell(0, 1)
check("没记水/危险（不进永久地图）", c["water"] == 0 and c["danger"] == 0, (c["water"], c["danger"]))
check("没有「验」标记", "验" not in c["mark"], c["mark"])
check("写了临时期限", c["tmp"] == 1000 + mod.FALL_TMP_TICKS, c["tmp"])
check("临时期内不能走", st.map.blocked(0.5, 1.5, 1000, POS))
check("日志说只临时拦", any("只临时拦" in s for s in logs), logs[-1:])

print("同一格第 3 次：封 200 步（有限封，仍然不永久）")
for _ in range(2):
    st.step_no += 10
    st._fall_verdict(TGT)
c = st.map.cell(0, 1)
check("仍然没记水/危险", c["water"] == 0 and c["danger"] == 0, (c["water"], c["danger"]))
check("没有「验」标记（不是永久封）", "验" not in c["mark"], c["mark"])
check("封 200 步", c["tmp"] == st.step_no + mod.FALL_BLOCK_TICKS, c["tmp"])
check("日志说封 200 步", any("封 %d 步" % mod.FALL_BLOCK_TICKS in s for s in logs), logs[-1:])

print("封的这 200 步里不能走，到期自动解封")
check("封期内不能走", st.map.blocked(0.5, 1.5, st.step_no + 100, POS))
st.step_no += mod.FALL_BLOCK_TICKS + 1
check("到期后又能走", not st.map.blocked(0.5, 1.5, st.step_no, POS), st.map.cell(0, 1))

print("临时拦到期后自动解封")
st.step_no += mod.FALL_TMP_TICKS + 1
check("到期后这格可以走", not st.map.blocked(0.5, 1.5, st.step_no, POS),
      st.map.cell(0, 1))

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
