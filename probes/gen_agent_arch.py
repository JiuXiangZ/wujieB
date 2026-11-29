"""画「整体架构图 / 单步决策循环 / 目标分解树」，并配上 agent 术语对照表。

- 架构图与循环图：手写 SVG（坐标固定，便于控制版面）
- 目标分解树：复用 gen_flow_tree 的整齐树排版
"""
import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_flow_tree import N, render as render_tree  # noqa: E402

INK = "#1f2630"
INK2 = "#4a5260"
MUT = "#7b8494"
LINE = "#ddd8cc"
PANEL = "#fbf9f4"
ACC = "#8a5a2b"
GREEN = "#2f6f5e"
BLUE = "#1f5f8b"
ORANGE = "#b5791f"
GREY = "#8d867a"


def esc(t):
    return html.escape(str(t), quote=True)


def multiline(cx, y, lines, size=12.5, fill=INK, weight="400", lh=17):
    out = []
    for i, ln in enumerate(lines):
        out.append(f'<text x="{cx:.1f}" y="{y + i * lh:.1f}" font-size="{size}" fill="{fill}" '
                   f'text-anchor="middle" font-weight="{weight}" '
                   f'font-family="inherit">{esc(ln)}</text>')
    return "".join(out)


# ---------------------------------------------------------------- 分层架构图
ROWS = [
    ("外部奖励（评分函数）", "reward",
     [["科技树 55 + 支线 5 + 效率 40 − 死亡 2/次", "看的是步数：token 不计分，模型调用不计步"]]),
    ("终局目标", "goal",
     [["合出 iron_pickaxe", "首次合法获得 → 本局立即结束"]]),
    ("感知与记忆", "perception / working memory",
     [["观测 12 字段 → 事实", "位置·朝向·准心命中格·背包计数"],
      ["工作记忆（目标登记表）", "树干 / 工作台 / 熔炉 / 最后一块矿 / 出生点 / 回退路径"]]),
    ("任务分解", "task decomposition",
     [["木制段", "原木 → 木镐"], ["石器段", "圆石 → 石镐×2 + 熔炉"],
      ["铁器段", "铁矿 → 铁锭 → 铁镐"], ["支线", "煤/木炭 → 火把 → 放置"]]),
    ("子任务调度", "reactive planner",
     [["每步用背包事实重选「下一件大事」", "没有全局计划树、不做搜索：条件变了就立刻换"]]),
    ("技能层（可复用宏动作）", "skill library / options",
     [["找树与靠近", "LLM 视觉定位"], ["采集与合成", "配方依赖顺序"],
      ["两格交界下井", "站位即安全"], ["水平矿道", "七向读数"],
      ["矿脉跟随", "脚本化技能"], ["熔炼与收尾", "技能编排"]]),
    ("执行层", "action space",
     [["8 整数动作 → env.step", "每步只做一件事；下一步再读观测"]]),
    ("校验与恢复", "verification / recovery",
     [["后置条件核对", "背包增量 · 准心坐标 · 实际位移"], ["看门狗", "40 步动作与位置都没变"],
      ["上限与重试预算", "单块 / 单段 / 单局各自封顶"]]),
    ("LLM 的两个窄接口", "LLM as sub-policy（不是控制器）",
     [["视觉定位", "只输出「树在哪个方位」"], ["脱困裁决", "从 12 个固定动作里选 1 个"]]),
]


def layer_diagram():
    W, pad = 1240, 26
    y = 10
    parts, arrows = [], []
    rows_geo = []
    for title, term, boxes in ROWS:
        n = len(boxes)
        h = 70 if n == 1 else 86
        rows_geo.append((y, h, title, term, boxes, n))
        y += h + 30
    H = y
    for i, (y0, h, title, term, boxes, n) in enumerate(rows_geo):
        parts.append(f'<rect x="{pad}" y="{y0}" width="{W - pad * 2}" height="{h}" rx="10" '
                     f'fill="{PANEL}" stroke="{LINE}" stroke-width="1.4"/>')
        parts.append(f'<text x="{pad + 14}" y="{y0 + 21}" font-size="13" fill="{ACC}" '
                     f'font-weight="700" font-family="inherit">{esc(title)}</text>')
        parts.append(f'<text x="{W - pad - 14}" y="{y0 + 20}" font-size="11.5" fill="{MUT}" '
                     f'text-anchor="end" font-family="inherit">{esc(term)}</text>')
        inner_w = (W - pad * 2 - 28 - (n - 1) * 14) / n
        for j, lines in enumerate(boxes):
            bx = pad + 14 + j * (inner_w + 14)
            by = y0 + (30 if n > 1 else 34)
            bh = h - (44 if n > 1 else 40)
            parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{inner_w:.1f}" height="{bh:.1f}" '
                         f'rx="7" fill="#ffffff" stroke="#cfc9bb" stroke-width="1.2"/>')
            parts.append(multiline(bx + inner_w / 2, by + 21, lines, 12.5 if n > 1 else 13,
                                   INK, "700" if n == 1 else "400"))
        if i + 1 < len(rows_geo):
            y1 = y0 + h
            y2 = rows_geo[i + 1][0]
            parts.append(f'<path d="M{W / 2:.0f},{y1} V{y2 - 5}" fill="none" stroke="{GREY}" '
                         f'stroke-width="1.4" marker-end="url(#arw)"/>')
    svg = (f'<svg class="flow" viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px" '
           f'preserveAspectRatio="xMidYMin meet" role="img" aria-label="分层架构图">'
           '<defs><marker id="arw" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" '
           'markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#8d867a"/>'
           '</marker></defs>' + "".join(parts) + "</svg>")
    return svg, W, H


# ---------------------------------------------------------------- 单步循环图
LOOP_TOP = [
    ("观测 observation", ["12 字段：位置/朝向/背包/准心"]),
    ("抽事实 state repr.", ["位置·朝向·准心命中的格·物品计数"]),
    ("选任务 subtask", ["背包事实 → 现在该干哪件大事"]),
    ("选技能 + 前置条件", ["够得着？有工具？有站位？"]),
]
LOOP_BOTTOM = [
    ("写回记忆 memory", ["更新坐标登记表 / 目标 / 计数器"]),
    ("后置校验 verify", ["背包有没有变？方块还在不在？"]),
    ("环境 env.step", ["游戏推进一个 tick"]),
    ("发动作 act", ["8 整数；一次一个"]),
]


def loop_diagram():
    W = 1240
    bw, bh, gap = 272, 74, 24
    x0 = (W - (bw * 4 + gap * 3)) / 2
    y_top, y_bot = 44, 214
    parts = []
    pos = {}
    for i, (a, b) in enumerate(LOOP_TOP):
        x = x0 + i * (bw + gap)
        parts.append(f'<rect x="{x:.0f}" y="{y_top}" width="{bw}" height="{bh}" rx="8" '
                     f'fill="#ffffff" stroke="#cfc9bb" stroke-width="1.4"/>')
        parts.append(multiline(x + bw / 2, y_top + 27, [a], 13, INK, "700"))
        parts.append(multiline(x + bw / 2, y_top + 49, [b], 11.5, INK2))
        pos[f"t{i}"] = (x, y_top)
    for i, (a, b) in enumerate(LOOP_BOTTOM):
        x = x0 + i * (bw + gap)
        parts.append(f'<rect x="{x:.0f}" y="{y_bot}" width="{bw}" height="{bh}" rx="8" '
                     f'fill="#ffffff" stroke="#cfc9bb" stroke-width="1.4"/>')
        parts.append(multiline(x + bw / 2, y_bot + 27, [a], 13, INK, "700"))
        parts.append(multiline(x + bw / 2, y_bot + 49, [b], 11.5, INK2))

    def arrow(x1, y1, x2, y2, dash=""):
        parts.append(f'<path d="M{x1:.0f},{y1:.0f} L{x2:.0f},{y2:.0f}" fill="none" '
                     f'stroke="#8d867a" stroke-width="1.5"{dash} marker-end="url(#arw)"/>')

    for i in range(3):
        x1 = x0 + i * (bw + gap) + bw
        arrow(x1 + 4, y_top + bh / 2, x1 + gap - 5, y_top + bh / 2)
    # 顶右 → 底右（转折）
    xr = x0 + 3 * (bw + gap) + bw / 2
    parts.append(f'<path d="M{xr:.0f},{y_top + bh} V{(y_top + bh + y_bot) / 2:.0f} '
                 f'H{xr:.0f} V{y_bot - 5:.0f}" fill="none" stroke="#8d867a" '
                 f'stroke-width="1.5" marker-end="url(#arw)"/>')
    for i in range(3, 0, -1):
        x1 = x0 + i * (bw + gap)
        arrow(x1 - 4, y_bot + bh / 2, x1 - gap + 5, y_bot + bh / 2)
    # 底左 → 顶左（回到观测）：先向下出框，再沿左边绕回
    xl = x0 + bw / 2
    yb2 = y_bot + bh + 16
    parts.append(f'<path d="M{xl:.0f},{y_bot + bh:.0f} V{yb2:.0f} H{x0 - 34:.0f} '
                 f'V{y_top + bh / 2:.0f} H{x0 - 5:.0f}" fill="none" stroke="{GREEN}" '
                 f'stroke-width="1.6" marker-end="url(#arw)"/>')
    parts.append(f'<text x="{x0 + bw / 2:.0f}" y="{yb2 + 16:.0f}" font-size="12" '
                 f'fill="{GREEN}" text-anchor="middle" font-family="inherit">'
                 f'回到第一步（重新读观测）</text>')

    # 侧出口
    sx = x0 + 1 * (bw + gap)
    parts.append(f'<path d="M{sx + bw / 2:.0f},{y_bot + bh} V{y_bot + bh + 26}" '
                 f'fill="none" stroke="{ORANGE}" stroke-width="1.4" '
                 f'marker-end="url(#arw)"/>')
    parts.append(f'<rect x="{sx:.0f}" y="{y_bot + bh + 32}" width="{bw}" height="60" rx="8" '
                 f'fill="#fdf3e2" stroke="{ORANGE}" stroke-width="1.4"/>')
    parts.append(multiline(sx + bw / 2, y_bot + bh + 54,
                           ["校验不通过 → 恢复策略", "换目标 / 重试 / 停手（有上限）"], 12, INK))

    sx2 = x0 + 3 * (bw + gap)
    parts.append(f'<path d="M{sx2 + bw / 2:.0f},{y_bot + bh} V{y_bot + bh + 26}" '
                 f'fill="none" stroke="{GREY}" stroke-width="1.4" '
                 f'marker-end="url(#arw)"/>')
    parts.append(f'<rect x="{sx2:.0f}" y="{y_bot + bh + 32}" width="{bw}" height="60" rx="8" '
                 f'fill="#f1f0eb" stroke="{GREY}" stroke-width="1.4"/>')
    parts.append(multiline(sx2 + bw / 2, y_bot + bh + 54,
                           ["状态没变化 / 超预算 → 记账", "看门狗与预算判据在这里"], 12, INK))

    H = y_bot + bh + 100
    svg = (f'<svg class="flow" viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px" '
           f'preserveAspectRatio="xMidYMin meet" role="img" aria-label="单步决策循环">'
           '<defs><marker id="arw" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" '
           'markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#8d867a"/>'
           '</marker></defs>' + "".join(parts) + "</svg>")
    return svg, W, H


# ---------------------------------------------------------------- 目标分解树
def goal_tree():
    return N("本局目标：合出铁镐\n（首次合法获得 → 本局结束）", "start", children=[
        N("木制段", "act", edge="先做", children=[
            N("原木 5 根\n（树干 = wood / log / log2）", "act", children=[
                N("木板 → 木棍 12 根", "act", children=[
                    N("工作台 ×2（一张带下井）", "act", children=[
                        N("木镐（3×1 + 2×1，也要工作台）", "done"),
                    ]),
                ]),
            ]),
        ]),
        N("石器段", "act", edge="再做", children=[
            N("圆石 14 个\n（石镐 6 + 熔炉 8）", "act", children=[
                N("石镐 ×2", "act", children=[
                    N("熔炉（8 圆石）", "done"),
                ]),
            ]),
        ]),
        N("铁器段", "act", edge="最后", children=[
            N("铁矿 3 块\n（平着挖到；跟矿脉凑够）", "act", children=[
                N("铁锭 3 个\n（熔炉 + 木板当燃料）", "act", children=[
                    N("铁镐（3 锭 + 2 棍，3×3）", "done"),
                ]),
            ]),
        ]),
        N("支线：火把", "act", edge="插在中间", children=[
            N("煤（挖矿时顺手）\n或 木炭（烧原木）", "act", children=[
                N("火把 → 在脚下放一根", "done", children=[
                    N("必须在铁镐之前完成", "stop"),
                ]),
            ]),
        ]),
    ])


CSS = """
:root{--ink:#1f2630;--ink2:#4a5260;--mut:#7b8494;--line:#e3ded4;--paper:#fbfaf7;
--card:#fff;--accent:#8a5a2b}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);
font:16px/1.7 "Songti SC","Noto Serif SC","Microsoft YaHei",serif}
header{position:sticky;top:0;z-index:9;background:rgba(251,250,247,.96);
border-bottom:2px solid var(--line);padding:12px 22px 8px}
h1{font-size:19px;margin:0 0 4px}
.sub{font-size:13px;color:var(--mut);line-height:1.65}
.sub b{color:var(--accent)}
nav{margin-top:7px;display:flex;flex-wrap:wrap;gap:6px}
nav a{font-size:12.5px;color:var(--ink2);text-decoration:none;background:#f3efe6;
border:1px solid var(--line);border-radius:20px;padding:2px 10px}
nav a:hover{background:#efe6d8}
main{padding:18px 22px 90px;max-width:1500px;margin:0 auto}
h2{font-size:16px;margin:32px 0 8px;color:var(--accent);
border-bottom:2px solid var(--accent);display:inline-block;padding-bottom:3px}
.cap{font-size:13.5px;color:var(--ink2);margin:0 0 10px;max-width:1020px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:10px;margin-bottom:24px;overflow:auto;box-shadow:0 1px 0 #00000006}
svg.flow{display:block;height:auto;max-width:none}
table{border-collapse:collapse;width:100%;margin:8px 0 18px;font-size:13.8px;
background:var(--card)}
th,td{border-bottom:1px solid var(--line);padding:7px 10px;text-align:left;
vertical-align:top;line-height:1.6}
th{background:#f3efe6;color:var(--ink2);font-size:13.2px;font-weight:600}
td.term{color:#1f5f8b;font-weight:600;white-space:nowrap}
td.zh{white-space:nowrap;color:var(--ink2)}
code{font-family:ui-monospace,Consolas,monospace;font-size:12.6px;background:#f3efe6;
padding:0 4px;border-radius:4px;color:#5c4a34}
.lead{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:14px 16px;margin:10px 0}
.tip{font-size:13px;color:var(--mut);margin-top:6px}
@media print{header{position:static}.card{break-inside:avoid}}
"""

TERMS = [
    ("单步决策循环", "agent loop / step-wise decision cycle", "每步读观测 → 出动作，一局就是几千次循环", "act() L657"),
    ("状态表征", "state representation", "把 12 字段观测压成：位置、朝向、准心命中格、背包计数", "inv_counts / crosshair_hit"),
    ("局部世界模型", "local world model", "只知道准心能打到的格 + 自己算出来的目标坐标，不是全局地图", "aim_at / traced_block"),
    ("主动感知", "active perception", "为了看见，专门转视角去读（七向读数、低头 60°）", "TUN_SCAN_SEQ L1656"),
    ("任务分解", "goal decomposition", "终局目标拆成木制/石器/铁器三段 + 支线", "auto_phase L3219"),
    ("反应式规划", "reactive planning", "不搜索、不排全局计划：每步按背包事实重选下一件事", "auto_phase 的返回值"),
    ("技能库 / 宏动作", "skill library / options", "每个技能有前置条件、后置条件、自己的退出条件", "craft / dig_pair / tunnel_v2 …"),
    ("前置条件检查", "precondition check", "够不够得着、手里有没有镐、有没有站位", "table_needed / ensure_pickaxe"),
    ("后置条件校验", "postcondition verification", "动作之后核对：背包变没变、方块还在不在、位置动没动", "「物品消失才算成功」"),
    ("异常检测 / 看门狗", "anomaly detection / watchdog", "40 步动作与位置都没变 → 判定空转，强制重决策", "L688–707"),
    ("失败恢复", "failure recovery / fallback", "重试、换方向、换目标、停手，各有上限", "mark_dig_failed / 预算常数"),
    ("重试预算", "retry budget", "对齐 3 轮、清路 12 次、挖矿重试 6 轮 —— 有界尝试", "PAIR_ALIGN_ROUNDS 等"),
    ("工作记忆", "working memory", "目标登记表：树干、工作台、熔炉、最后一块矿、出生点、回退路径", "table_pos / furnace_pos / tun_path"),
    ("无情景记忆 / 无跨局学习", "no episodic memory, no cross-episode learning", "每局 reset 清零；3 局之间不积累（这是有意的取舍）", "reset() L467"),
    ("视觉定位子策略", "LLM as vision-grounding sub-policy", "模型只看图回答「树在哪个方位」，不决定动作", "ask_side L1005"),
    ("动作裁决子策略", "LLM as action adjudicator", "卡住时模型从 12 个固定动作里选 1 个", "escape_ask L1365"),
    ("受限动作空间", "constrained action space", "8 整数动作；模型也只在 12 个预设里挑，不许自由发挥", "ESCAPE_ACTIONS L273"),
    ("预算感知", "budget-aware policy", "调用次数、步数、token 都有上限，策略按预算收缩", "max_calls 300 / TUN_MAX_STEPS"),
    ("奖励函数（外部给定）", "external reward", "官方公式：55 + 5 + 40 − 死亡；我们把「里程碑 > 效率」当内部优先级", "pdf_scoring.py"),
    ("轨迹与可复现", "trajectory / reproducibility", "每局留下 steps.jsonl、review.html、replay.mp4、日志", "run/*-out/"),
]

MISSING = [
    ("全局地图 / 空间记忆", "只有准心读数与坐标，没有持久化的地图格网（env_map 只在存档的旧下挖法里用）"),
    ("跨局学习", "3 局之间不共享经验，每局 reset 清零"),
    ("反思 / 自我批评", "没有 Reflexion 式的「回看失败→改策略」，失败只记日志与计数器"),
    ("技能自动生成", "技能是手写的，不是从轨迹里归纳出来的"),
    ("多智能体 / 工具调用协议", "单进程单 agent；模型调用是固定两个窄接口，不是 Tool Calling 循环"),
    ("ReAct 式边想边做", "没有逐步 CoT 决策：模型答一次，本地执行很多步"),
]

FILES = [
    ("docs/树状流程图.html", "12 张人话流程图：总览 / 找树 / 脱困 / 合成 / 工作台 / 竖井 / 矿道 / 矿脉 / 熔炼 / 死路清单"),
    ("docs/我的agent在干什么.html", "文字版：十阶段「什么时候进 / 干什么 / 什么时候走 / 走不了怎么办」"),
    ("docs/分支结构树.html", "机器导出的逐行分支树（695 个 if）+ 子状态集合 + 死状态清单"),
    ("probes/gen_flow_tree.py", "流程图画稿：改完代码重跑即可同步"),
    ("probes/gen_branch_tree.py", "分支树导出器：AST 直读源码，不靠记忆"),
]


def main():
    layer_svg, lw, lh = layer_diagram()
    loop_svg, ow, oh = loop_diagram()
    tree_svg, tw, th = render_tree(goal_tree(), "目标分解树")

    term_rows = "".join(
        f"<tr><td class='zh'>{esc(a)}</td><td class='term'>{esc(b)}</td>"
        f"<td>{esc(c)}</td><td>{esc(d)}</td></tr>" for a, b, c, d in TERMS)
    miss_rows = "".join(f"<tr><td class='zh'>{esc(a)}</td><td>{esc(b)}</td></tr>"
                        for a, b in MISSING)
    file_rows = "".join(f"<tr><td><code>{esc(a)}</code></td><td>{esc(b)}</td></tr>"
                        for a, b in FILES)

    doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>整体架构与 agent 术语对照</title><style>{CSS}</style></head><body>
<header><h1>我们做的到底是什么 · 整体架构与 agent 术语对照</h1>
<div class="sub">一句话：这是一个<b>分层式、规则为主干、LLM 只做两个窄接口</b>的 embodied agent ——
不是「大模型每步决策」的 ReAct 循环。下面三张图 + 两张表把它讲清楚。</div>
<nav><a href="#arch">一 分层架构</a><a href="#loop">二 单步循环</a>
<a href="#goal">三 目标分解</a><a href="#terms">四 术语对照</a>
<a href="#miss">五 我们没做的</a><a href="#files">六 今天的产出</a></nav>
</header><main>

<div class="lead"><b>先给结论（用 agent 的行话）</b>：这是一个「<b>感知 → 状态表征 → 反应式规划 → 技能库调度 → 执行 → 后置校验 → 记忆写回</b>」的闭环；
规划是<b>反应式（reactive）</b>而非搜索式；技能是<b>手写宏动作（options）</b>，每个带前置/后置条件；
LLM 只作为<b>视觉定位子策略</b>和<b>卡死时的动作裁决器</b>；
奖励是官方评分函数（外部给定），我们把它翻译成「里程碑优先、步数次之」。
用 RL 的说法：状态是部分可观测的（POMDP），我们用「绝对坐标 + 准心射线」把部分观测变成可核对的事实。</div>

<h2 id="arch">一 · 分层架构（从上到下：目标 → 技能 → 动作 → 校验）</h2>
<p class="cap">每一层只依赖下一层的接口：上面的层说「要做什么」，下面的层只管「怎么做」。右边灰字是对应的 agent 术语。</p>
<div class="card">{layer_svg}</div>

<h2 id="loop">二 · 单步决策循环（一局几千次这个循环）</h2>
<p class="cap">注意两件事：<b>① 每步都重新读观测</b>，不信任上一步的记忆；<b>② 动作发出去之后一定核对结果</b>（背包/准心/位移），
核对不过就走恢复策略，而不是继续埋头做。</p>
<div class="card">{loop_svg}</div>

<h2 id="goal">三 · 目标分解：从「合出铁镐」拆到每一块材料</h2>
<p class="cap">这张图就是「任务分解（goal decomposition）」的实际样子：终局目标 → 三段科技 → 每段的材料 → 每一步的前置条件。</p>
<div class="card">{tree_svg}</div>

<h2 id="terms">四 · 术语对照表（白话 ↔ agent 行话 ↔ 代码在哪）</h2>
<p class="cap">答辩/报告里可以直接用中间那列的词；最后一列是你想核对时看的位置。</p>
<table><tr><th>我们平时怎么说</th><th>agent 术语</th><th>在这套系统里具体指什么</th><th>代码/参数位置</th></tr>
{term_rows}</table>

<h2 id="miss">五 · 我们「没做」的 agent 能力（先说清楚，别被问住）</h2>
<p class="cap">这几项是 agent 研究里常见的卖点，我们<b>有意没做</b>：原因统一是「对分数没有帮助，却有翻车风险」。
被问到时，用「评测口径」回：步数才算分、token 不返还、网关不重试。</p>
<table><tr><th>没做的能力</th><th>现状与理由</th></tr>{miss_rows}</table>

<h2 id="files">六 · 今天理顺出来的产出</h2>
<table><tr><th>文件</th><th>是什么</th></tr>{file_rows}</table>
<p class="tip">这三份 HTML 的分工：<b>流程图</b>看「怎么走」、<b>文字版</b>看「每一步要满足什么」、
<b>分支树</b>看「代码逐行长什么样、哪些分支是死路」。三份都由脚本从代码出发生成/核对，代码改了要重跑。</p>

</main></body></html>"""
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/整体架构与术语.html")
    out.write_text(doc, encoding="utf-8")
    print("OK", out, out.stat().st_size, "bytes")
    print(f"  分层架构 {lw}x{lh}  单步循环 {ow}x{oh}  目标树 {tw:.0f}x{th:.0f}")


if __name__ == "__main__":
    main()
