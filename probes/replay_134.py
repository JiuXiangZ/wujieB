"""离线复现 · 134 那局树阶段（2026-12-03）

做法：把 `run/tree6000-out134` 树阶段（步 1~1387）的**历史观测流**原样重放给两个版本，
模型回答一律换成"没报出树"（134 里 83 次感知才 5 次报树，这是它的主导情况），
比较"同样的历史处境下，会烧多少次调用、换多少次扇区"。

局限（必须知道）：重放不改变位置 —— 位置来自历史录像，所以新逻辑"后退一格"不会真的挪开。
因此本脚本量的是**开销**（调用/拍照/扇区），不是"能不能真的走出来"。

用法：python probes/replay_134.py
"""
import glob
import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
NEW_SRC = os.path.join(ROOT, "agent", "exp-craft", "tree_stage.py")
OLD_SRC = os.path.join(ROOT, "run", "old_tree_stage.py")

NO_TREE = '{"树":"无","水":"无","危险":"无","群系":"森林","交界":"无","地形":"平地"}'
LIMIT = 1387          # 134 的树阶段在 step 1387 结束


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def obs_of(row):
    a = row["after"]
    return {"position": a["position"], "orientation": a["orientation"],
            "crosshair_hit": a["crosshair_hit"], "inventory": a.get("inventory"),
            "step": row["step"], "image_jpeg_base64": "",
            "last_action": {"action": row["action"]},
            "craftable": [], "nearby_tools": {}}


def replay(mod, rows):
    said = []
    calls = {"n": 0}

    def ask(prompt, image=None):
        calls["n"] += 1
        return NO_TREE

    st = mod.TreeStage(ask=ask, log_count=lambda o: 0, say=said.append)
    err = None
    for row in rows:
        try:
            st.step(obs_of(row))
        except Exception as exc:                      # 重放遇到没见过的观测就停下并如实报告
            err = "%s: %s" % (type(exc).__name__, exc)
            break
    stat = {
        "模型调用": calls["n"],
        "感知张数": sum(1 for l in said if "感知入图" in l),
        "重问": sum(1 for l in said if "重问（第" in l),
        "扇区切换": sum(1 for l in said if "开始扇区" in l),
        "触发器拍照": sum(1 for l in said if "快照触发器" in l),
        "原地被挡(②/③)": sum(1 for l in said if "人在原地" in l),
        "判摔落": sum(1 for l in said if "判摔落" in l),
    }
    return stat, err, said


def main():
    path = glob.glob(os.path.join(ROOT, "run", "tree6000-out134", "world-*",
                                 "evidence", "1", "steps.jsonl"))[0]
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r["step"] <= LIMIT:
                rows.append(r)
    print("重放窗口：步 1~%d，共 %d 拍（run134 树阶段）" % (LIMIT, len(rows)))
    print("模型回答固定为「没报出树」（134 的主导情况）\n")

    out = {}
    for tag, src in (("旧版（12-02，run148 用的那份）", OLD_SRC), ("新版（今天改完）", NEW_SRC)):
        if not os.path.exists(src):
            print("缺文件：", src)
            continue
        mod = load(src, "stage_%s" % ("old" if "old" in tag else "new"))
        stat, err, said = replay(mod, rows)
        out[tag] = stat
        print("=== %s ===" % tag)
        for k, v in stat.items():
            print("   %-14s %s" % (k, v))
        if err:
            print("   重放到 %d 拍时停下：%s" % (len(said), err))
        print()

    if len(out) == 2:
        old, new = list(out.values())
        print("对比：")
        print("   模型调用 %d → %d（省 %d，%.0f%%）" % (
            old["模型调用"], new["模型调用"], old["模型调用"] - new["模型调用"],
            100.0 * (old["模型调用"] - new["模型调用"]) / max(1, old["模型调用"])))
        print("   扇区切换 %d → %d" % (old["扇区切换"], new["扇区切换"]))
        print("   感知张数 %d → %d" % (old["感知张数"], new["感知张数"]))


if __name__ == "__main__":
    main()
