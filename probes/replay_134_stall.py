"""离线复现（乙）· 134 那种"原地四周全被挡"的局面（2026-12-03）

134 卡住时的实况：位置一直不动（步 500~699、1200~1387 净位移 0.0 格），
准心一直是 water 0.30，判摔落 28 次，扇区一路数到 57 个，每换一个扇区拍一张照。

这里**直接造出那个局面**：把人钉在 (0.5, 62, 0.5)，四周 30×30 格全部标成"核对过是水"，
准心也一直报 water；模型回答固定"没报出树"。然后看新旧两版各烧多少调用 / 换多少扇区。

局限：位置是钉死的，新逻辑"后退一格"不会真的挪开 —— 量的是**开销**，不是"能不能走出来"。

用法：python probes/replay_134_stall.py
"""
import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
NEW_SRC = os.path.join(ROOT, "agent", "exp-craft", "tree_stage.py")
OLD_SRC = os.path.join(ROOT, "run", "old_tree_stage.py")

NO_TREE = '{"树":"无","水":"水","危险":"无","群系":"森林","交界":"无","地形":"平地"}'
TICKS = 400


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fixed_obs(step, yaw=0.0, pitch=0.0):
    """位置钉死（模拟 134 的"净位移 0.0 格"），但朝向/俯仰按它自己的动作变 ——
    不然连"建初图 16 拍"都转不完。准心一律是水（134 卡住时准心恒为 water 0.30）。"""
    dist = 0.40 if pitch >= 45.0 else 3.00
    return {"position": [0.5, 62.0, 0.5],
            "orientation": {"yaw": yaw % 360.0, "pitch": pitch},
            "crosshair_hit": {"block_name": "water", "block_distance": dist,
                              "traced_block_x": 0, "traced_block_y": 61,
                              "traced_block_z": 1},
            "inventory": [], "step": step, "image_jpeg_base64": "",
            "last_action": {"action": [1, 0, 0, 12, 12, 0, 0, 0]},
            "craftable": [], "nearby_tools": {}}


def run(mod, ticks=TICKS):
    said = []
    calls = {"n": 0}

    def ask(prompt, image=None):
        calls["n"] += 1
        return NO_TREE

    st = mod.TreeStage(ask=ask, log_count=lambda o: 0, say=said.append)
    for x in range(-15, 16):                       # 四周全标成"核对过是水"
        for z in range(-15, 16):
            st._mark_unwalkable((x, 61, z), "water")
    acts = {}
    yaw, pitch = 0.0, 0.0
    for i in range(1, ticks + 1):
        act = st.step(fixed_obs(i, yaw, pitch))
        if act is None:
            break
        yaw += (act[4] - 12) * 15.0
        pitch = max(-90.0, min(90.0, pitch + (act[3] - 12) * 15.0))
        key = (act[0], act[1], act[2], act[5])
        acts[key] = acts.get(key, 0) + 1
    stat = {
        "模型调用": calls["n"],
        "感知张数": sum(1 for l in said if "感知入图" in l),
        "重问": sum(1 for l in said if "重问（第" in l),
        "扇区切换": sum(1 for l in said if "开始扇区" in l),
        "触发器拍照": sum(1 for l in said if "快照触发器" in l),
        "原地被挡(②/③)": sum(1 for l in said if "人在原地" in l),
        "后退拍数": acts.get((2, 0, 0, 0), 0),
        "站住不动": acts.get((0, 0, 0, 0), 0),
    }
    return stat


def main():
    print("局面：人钉在 (0.5,62,0.5)，四周全标\"核对过是水\"，准心一直 water 0.30，%d 拍\n" % TICKS)
    out = {}
    for tag, src in (("旧版（12-02）", OLD_SRC), ("新版（今天改完）", NEW_SRC)):
        if not os.path.exists(src):
            print("缺文件：", src)
            continue
        stat = run(load(src, "stage_%d" % len(out)))
        out[tag] = stat
        print("=== %s ===" % tag)
        for k, v in stat.items():
            print("   %-14s %s" % (k, v))
        print()
    if len(out) == 2:
        old, new = list(out.values())
        print("对比（同样 %d 拍）：" % TICKS)
        print("   模型调用 %d → %d" % (old["模型调用"], new["模型调用"]))
        print("   扇区切换 %d → %d" % (old["扇区切换"], new["扇区切换"]))
        print("   感知张数 %d → %d" % (old["感知张数"], new["感知张数"]))


if __name__ == "__main__":
    main()
