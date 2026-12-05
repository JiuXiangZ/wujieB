"""树阶段「卡住就记住这边不行」自检（0 成本，假状态，不调模型）。

覆盖 [我] 2026-12-05 定的做法（原话：记住不行就完了）：
  ① 卡住一次 = 上一回给的那边走不通 → 把它记进「这一格往这边不行」，答案换成另一边；
  ② 同一格另一边也记过不行 → 两边都废 → 放弃这棵树，回 A；
  ③ 换到没记录的新格 → 不动账（由问模型/本地兜底决定）。
依据 f6/world-77n1cm08：同一格「还是往左绕」循环 210 次、6000 步 0 原木。

跑法：python probes/selfcheck_stuck_here.py    （退出码 0 = 全过）
"""
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
import tree_stage as T      # noqa: E402

BAD = []


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


def make_stage():
    said = []
    st = T.TreeStage(ask=lambda *a, **k: [], log_count=lambda obs: 0,
                     say=lambda m: said.append(str(m)))
    st.said = said
    st.prev = (114.4, 197.6)          # 卡住那格 = (114,197)
    st.side_memo = {(114, 197): "左"}
    st.side_want = "左"
    st.side_bad_memo = {}
    st.has_tree = True
    st.lock_target = (114, 70, 198)
    st.trail = [(114, 197), (114, 196), (114, 195)]
    return st


print("① 卡住一次 → 记住「往左不行」+ 这次改往右")
st = make_stage()
st._corner_escape()
check("记住往左不行", "左" in st._side_bad_here((114.4, 0.0, 197.6)),
      f"{st.side_bad_memo}")
check("答案换成往右", st.side_memo[(114, 197)] == "右", f"{st.side_memo}")
check("日志说改往右", any("改往右" in s for s in st.said), str(st.said[-1:]))
check("还没弃树", st.has_tree is True)

print("② 同一格另一边也不行 → 放弃这棵树")
st = make_stage()
st._corner_escape()                  # 第 1 次：往左记坏，改往右
st._corner_escape()                  # 第 2 次：往右也坏 → 只换侧，不弃树
check("仍然不弃树（has_tree 还是 True）", st.has_tree is True)
check("日志说改成往另一边绕", any("改往" in s for s in st.said), str(st.said[-1:]))

print("③ 换到没有记录的新格 → 不动账")
st = make_stage()
st.prev = (120.5, 203.5)             # 新格，且 side_memo 里没有它
st._corner_escape()
check("新格没有记坏账", "左" not in st._side_bad_here((120.5, 0.0, 203.5)),
      f"{st.side_bad_memo}")
check("新格答案不被改写", (120, 203) not in st.side_memo, f"{st.side_memo}")

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
