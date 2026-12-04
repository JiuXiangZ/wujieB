"""下降一格本地核对的自检（0 成本，假世界）。[我] 2026-12-05 定「下降一格就开本地一下」。

跑法：python probes/selfcheck_descend.py   （退出码 0 = 全过）
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent", "exp-craft"))
import tree_stage as T   # noqa: E402


def make_stage():
    return T.TreeStage(ask=lambda *a, **k: [], log_count=lambda obs: 0, say=lambda *a, **k: None)


def main():
    st = make_stage()
    # 平地走：y 不变 → 不触发
    fired = st._descend_check(64.0)
    assert fired is False and not st.insp_on, "平地不该触发"

    # 微降 0.4 格（下一个坡，还没到一格）→ 不触发
    fired = st._descend_check(63.6)
    assert fired is False and not st.insp_on, "降 0.4 格不该触发"

    # 累计降 1.0 格（63.6 → 63.0）→ 触发
    fired = st._descend_check(63.0)
    assert fired is True and st.insp_on, "累计降满一格必须触发本地核对"

    # 正在核对中再降一格 → 不重复发起
    st.insp_on = True
    fired = st._descend_check(62.0)
    assert fired is False, "核对进行中不重复发起"

    # 爬升 → 基准重置，之后不再误判
    st2 = make_stage()
    st2._descend_check(64.0)
    st2._descend_check(66.0)          # 往上爬
    fired = st2._descend_check(65.5)  # 相对 66 只降 0.5
    assert fired is False and not st2.insp_on, "爬升后重新计基准，降 0.5 不该触发"

    print("[PASS] 平地不触发 / 降 0.4 不触发 / 累计降满 1 格触发 / 核对中不重复 / 爬升重置基准")
    print("5/5 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
