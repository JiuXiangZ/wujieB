"""统一任务链（实验模块 · 2026-11-12 · 未接线）

一句话：给它一个背包，它说出「下一步该干什么」。全项目只有这一处做这个判断。

为什么单独一个文件
    主流程（auto_phase / next_craft / cobble_need / table_needed）现在能跑通科技树 8/11，
    所以这个模块**不接线、不改 agent.py**。等自检台全绿、经 [我] 批准，才考虑替换。

三条设计约束
    1) 纯逻辑：不读 self、不发动作、不写状态。只吃「背包 dict + 附近有没有工作台/熔炉」。
    2) 表驱动：配方、产出、是否要工作台、要什么工具，全在 RECIPES 里；函数体里不写死数量。
    3) 可单测：probes/selfcheck_taskchain.py 用假背包验证，0 Docker / 0 token。

和旧实现的差别（为什么值得换）
    旧的「下一步做什么」被切在四个函数里：auto_phase（按木镐分两个时代）、cobble_need（写死 +3 +8）、
    table_needed（三个 or 串起来，还兼管"该不该拆工作台"）、next_craft（7 段 if，木板→木棍贴补逻辑复制两遍）。
    加铁器要在 4 处同时改，漏一处不报错、只空转。这里改成一张表 + 一次展开。
"""

from math import ceil

# ---------------------------------------------------------------------------
# 一、配方表（唯一的事实来源）
#   src  : "craft" 合成 / "mine" 采集 / "smelt" 熔炼
#   out  : 每批产出几个
#   table: 是否必须靠近工作台（3x3 配方）
#   tool : 采集该物品至少需要的工具
#   need_furnace: 熔炼必须靠近熔炉
# ---------------------------------------------------------------------------
RECIPES = {
    "log":            {"src": "mine",  "out": 1},
    "planks":         {"src": "craft", "out": 4, "in": {"log": 1}},
    "stick":          {"src": "craft", "out": 4, "in": {"planks": 2}},
    "crafting_table": {"src": "craft", "out": 1, "in": {"planks": 4}},
    "wooden_pickaxe": {"src": "craft", "out": 1, "in": {"planks": 3, "stick": 2}, "table": True},
    "cobblestone":    {"src": "mine",  "out": 1, "tool": "wooden_pickaxe"},
    "stone_pickaxe":  {"src": "craft", "out": 1, "in": {"cobblestone": 3, "stick": 2}, "table": True},
    "furnace":        {"src": "craft", "out": 1, "in": {"cobblestone": 8}, "table": True},
    "iron_ore":       {"src": "mine",  "out": 1, "tool": "stone_pickaxe"},
    "iron_ingot":     {"src": "smelt", "out": 1, "in": {"iron_ore": 1}, "need_furnace": True},
    "iron_pickaxe":   {"src": "craft", "out": 1, "in": {"iron_ingot": 3, "stick": 2}, "table": True},
}

GOAL = "iron_pickaxe"


# ---------------------------------------------------------------------------
# 二、唯一对外接口
# ---------------------------------------------------------------------------
def count(inv, item):
    """背包里有几个。原木把 log / log2 合并计数（赛题两个标识符都算里程碑）。"""
    if item == "log":
        return int(inv.get("log", 0)) + int(inv.get("log2", 0))
    return int(inv.get(item, 0))


def next_goal(inv, table_ok=False, furnace_ok=False):
    """返回下一步该做的动作，形如 ("mine","log") / ("craft","planks") /
    ("place","crafting_table") / ("smelt","iron_ingot")；终局已达成返回 None。

    table_ok / furnace_ok = 当前身边是否已经有可用的工作台 / 熔炉。
    """
    seq = plan(inv, GOAL, 1, table_ok, furnace_ok)
    if not seq:
        return None
    kind, item = seq[0][0], seq[0][1]
    return (kind, item)


def plan(inv, item, qty, table_ok=False, furnace_ok=False):
    """把「得到 qty 个 item」展开成按顺序执行的动作列表。

    返回 [(kind, item, 数量), ...]，kind ∈ {"mine","craft","smelt","place"}，
    数量 = 这一次动作要执行几遍（挖几块 / 合成几批 / 熔炼几个）。
    展开时会**模拟背包变化**，所以同一批原料不会被重复算两遍。
    """
    ctx = {
        "inv": {k: int(v) for k, v in inv.items()},
        "table": bool(table_ok),
        "furnace": bool(furnace_ok),
        "seq": [],
    }
    _ensure(ctx, item, int(qty), depth=0)
    return _merge(ctx["seq"])


def _merge(seq):
    """把相邻的同类动作合并（连挖 3 个原木 → 一次「挖 3 个」），少几次往返。"""
    out = []
    for kind, item, q in seq:
        if out and out[-1][0] == kind and out[-1][1] == item:
            out[-1] = (kind, item, out[-1][2] + q)
        else:
            out.append((kind, item, q))
    return out


# ---------------------------------------------------------------------------
# 三、递归展开（内部）
# ---------------------------------------------------------------------------
def _add(ctx, item, n):
    ctx["inv"][item] = int(ctx["inv"].get(item, 0)) + int(n)


def _take(ctx, item, n):
    """从模拟背包里扣掉 n 个（原料是会被消耗的，不扣就会低估需求）。"""
    left = int(n)
    if item == "log":
        for key in ("log", "log2"):
            if left <= 0:
                break
            got = min(left, int(ctx["inv"].get(key, 0)))
            ctx["inv"][key] = int(ctx["inv"].get(key, 0)) - got
            left -= got
    else:
        ctx["inv"][item] = int(ctx["inv"].get(item, 0)) - left


def _ensure(ctx, item, qty, depth):
    if depth > 12:
        raise RecursionError(f"依赖展开过深：{item}")
    if item not in RECIPES:
        return
    need = qty - count(ctx["inv"], item)
    if need <= 0:
        return

    spec = RECIPES[item]
    src = spec["src"]

    # ---- 采集 ----
    if src == "mine":
        tool = spec.get("tool")
        if tool:
            _ensure(ctx, tool, 1, depth + 1)      # 没有合格工具就先做工具
        _add(ctx, item, need)
        ctx["seq"].append(("mine", item, need))
        return

    # ---- 熔炼 ----
    if src == "smelt":
        for ing, n in spec["in"].items():
            _ensure(ctx, ing, n * need, depth + 1)
            _take(ctx, ing, n * need)
        if spec.get("need_furnace") and not ctx["furnace"]:
            _ensure(ctx, "furnace", 1, depth + 1)
            ctx["seq"].append(("place", "furnace", 1))
            ctx["furnace"] = True
        _add(ctx, item, need)
        ctx["seq"].append(("smelt", item, need))
        return

    # ---- 合成 ----
    batches = ceil(need / spec["out"])
    for ing, n in spec["in"].items():
        _ensure(ctx, ing, n * batches, depth + 1)
        _take(ctx, ing, n * batches)

    if spec.get("table") and not ctx["table"]:
        if count(ctx["inv"], "crafting_table") < 1:
            _ensure(ctx, "crafting_table", 1, depth + 1)
        _add(ctx, "crafting_table", -1)            # 放下去 = 从背包消失（放置成功的判据）
        ctx["seq"].append(("place", "crafting_table", 1))
        ctx["table"] = True

    _add(ctx, item, spec["out"] * batches)
    ctx["seq"].append(("craft", item, batches))
