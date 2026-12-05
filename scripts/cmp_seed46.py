import io
import os
import sys

KEYS = ("感知入图", "两次都没报出树", "选树", "放弃这棵树", "卡住", "判摔落",
        "命中 water", "树阶段收手", "W2 模型选", "本地对准")


def stat(path, label):
    if not os.path.exists(path):
        print(f"{label:26s} <missing>")
        return
    lines = io.open(path, encoding="utf-8", errors="replace").read().splitlines()
    c = {k: sum(1 for L in lines if k in L) for k in KEYS}
    calls = sum(1 for L in lines if "[TREE] step=" in L and "用量" in L)
    print(f"{label:26s} 行={len(lines):5d} 树阶段调用={calls:3d} "
          f"感知入图={c['感知入图']:3d} 没报出树={c['两次都没报出树']:3d} 选树={c['选树']:2d} "
          f"放弃={c['放弃这棵树']:2d} 卡住={c['卡住']:3d} 判摔落={c['判摔落']:3d} "
          f"命中水={c['命中 water']:2d} 收手={c['树阶段收手']}")


base = "run"
stat(os.path.join(base, "s5-out/world-hl8tp4ve/evidence/1/agent.log"), "s5  seed46 铁镐成功")
stat(os.path.join(base, "p2-out/world-uuy1btjy/evidence/1/agent.log"), "p2  seed46 铁镐成功")
stat(os.path.join(base, "s6-out/world-5q8pzvlr/evidence/1/agent.log"), "s6  seed46 今日11:03")
stat(os.path.join(base, "tr10-out/world-bb300_wd/evidence/1/agent.log") if os.path.exists(os.path.join(base, "tr10-out/world-bb300_wd")) else "", "")
for d in sorted(os.listdir(os.path.join(base, "tr10-out")) if os.path.isdir(os.path.join(base, "tr10-out")) else []):
    p = os.path.join(base, "tr10-out", d, "evidence", "1", "agent.log")
    stat(p, f"tr10 {d}")
stat(os.path.join(base, "_live_tr11.log"), "tr11 本局(实时)")
