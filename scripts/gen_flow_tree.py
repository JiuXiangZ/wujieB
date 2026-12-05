"""把 Agent 的逻辑画成「树状流程图」（纯 SVG，无外部依赖）。

- 节点：判断口（问）/ 动作 / 停手 / 完成 / 回到上一步
- 边上的小字 = 分支条件（是 / 否 / 条件描述）
- 排版：自顶向下的整齐树（父节点居中于子节点之上），层次清楚，能整张缩放到页面宽度
"""
import html
import sys
from pathlib import Path

CW = 14.5    # 每个汉字的近似宽度（px）—— 宁可靠宽，别让字溢出方块
LH = 19      # 行高
PAD_X = 14
PAD_Y = 8
SGAP = 20    # 兄弟节点间距
LGAP = 62    # 层间距
FS = 13

COLORS = {
    "start": ("#2f6f5e", "#2f6f5e", "#ffffff"),
    "ask":   ("#b5791f", "#fdf3e2", "#2b2318"),
    "act":   ("#5a6b7c", "#ffffff", "#22303d"),
    "stop":  ("#b3402f", "#fbeae7", "#4a1d17"),
    "done":  ("#1f5f8b", "#e9f3fa", "#123449"),
    "loop":  ("#8a7a5a", "#f8f4ec", "#3a3225"),
    "dead":  ("#8d867a", "#f1f0eb", "#5d584f"),
}

BREAK_AT = "，、 /→）)]】"


class N:
    def __init__(self, text, kind="act", edge=None, children=None):
        self.text = text
        self.kind = kind
        self.edge = edge          # 从父节点下来的分支条件（写在箭头上）
        self.children = children or []
        self.lines = []
        self.w = self.h = self.sw = 0
        self.x = self.y = 0
        self.depth = 0


def wrap(text, max_chars):
    """按字数折行，但优先在「，、空格/→）」这些好断的地方断开，避免把词切一半。"""
    out = []
    for seg in str(text).split("\n"):
        seg = seg.strip()
        while len(seg) > max_chars:
            cut = max_chars
            for i in range(max_chars, max(1, max_chars - 7), -1):
                if seg[i - 1] in BREAK_AT:
                    cut = i
                    break
            out.append(seg[:cut].rstrip())
            seg = seg[cut:].strip()
        out.append(seg)
    return out or [""]


def widths(n, max_chars=15):
    if n.kind == "dead" and not n.text.startswith("✕"):
        n.text = "✕ " + n.text
    n.lines = wrap(n.text, max_chars)
    n.w = max(len(l) for l in n.lines) * CW + PAD_X * 2
    if n.kind == "ask":
        n.w += 16          # 给左边的「?」留位，免得压到字
    n.h = len(n.lines) * LH + PAD_Y * 2
    if not n.children:
        n.sw = n.w
        return n.sw
    total = sum(widths(c, max_chars) for c in n.children) + SGAP * (len(n.children) - 1)
    n.sw = max(n.w, total)
    return n.sw


def assign(n, left, depth, ys):
    n.depth = depth
    n.x = left + n.sw / 2
    n.y = ys[depth]
    if not n.children:
        return
    total = sum(c.sw for c in n.children) + SGAP * (len(n.children) - 1)
    x = left + (n.sw - total) / 2
    for c in n.children:
        assign(c, x, depth + 1, ys)
        x += c.sw + SGAP


def levels(root):
    """每一层的 y（保证够高，且层间距一致）。"""
    hs = {}

    def walk(n, d):
        hs[d] = max(hs.get(d, 0), n.h)
        for c in n.children:
            walk(c, d + 1)

    walk(root, 0)
    ys, y = {}, 0.0
    for d in sorted(hs):
        ys[d] = y
        y += hs[d] + LGAP
    return ys, y


def collect(n, out):
    out.append(n)
    for c in n.children:
        collect(c, out)


def esc(t):
    return html.escape(str(t), quote=True)


def render(root, title):
    root.sw = widths(root)
    ys, total_h = levels(root)
    assign(root, 0, 0, ys)
    nodes = []
    collect(root, nodes)
    W = max(n.x + n.w / 2 for n in nodes) + 24
    H = total_h + 10

    parts = [f'<svg class="flow" viewBox="0 0 {W:.0f} {H:.0f}" width="100%" '
             f'style="max-width:{W:.0f}px" '
             f'preserveAspectRatio="xMidYMin meet" role="img" aria-label="{esc(title)}">']
    parts.append('<defs>'
                 '<marker id="arw" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" '
                 'markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#9aa2ad"/>'
                 '</marker></defs>')

    # 先画线，后画方块（线在下面）
    for n in nodes:
        for c in n.children:
            x1, y1 = n.x + n.w / 2, n.y + n.h
            x2, y2 = c.x, c.y
            mid = y1 + (y2 - y1) / 2
            dash = ' stroke-dasharray="5 4"' if c.kind in ("loop", "dead") else ""
            parts.append(f'<path d="M{x1:.1f},{y1:.1f} V{mid:.1f} H{x2:.1f} V{y2 - 3:.1f}" '
                         f'fill="none" stroke="#9aa2ad" stroke-width="1.4"{dash} '
                         f'marker-end="url(#arw)"/>')
            if c.edge:
                ly = mid + 13
                lx = x2 + 6
                tw = len(str(c.edge)) * 11 + 10
                parts.append(f'<rect x="{lx - 3:.1f}" y="{mid + 1:.1f}" width="{tw}" '
                             f'height="16" rx="3" fill="#ffffff" opacity="0.92"/>')
                parts.append(f'<text x="{lx:.1f}" y="{ly:.1f}" font-size="11" '
                             f'fill="#a2681f" font-family="inherit">{esc(c.edge)}</text>')

    for n in nodes:
        stroke, fill, ink = COLORS[n.kind]
        x = n.x - n.w / 2
        rx = n.h / 2 if n.kind in ("start",) else 7
        dash = ' stroke-dasharray="6 4"' if n.kind == "dead" else ""
        parts.append(f'<rect x="{x:.1f}" y="{n.y:.1f}" width="{n.w:.1f}" height="{n.h:.1f}" '
                     f'rx="{rx:.1f}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{dash}/>')
        # 左侧色条（除了胶囊型）
        if n.kind not in ("start",):
            parts.append(f'<rect x="{x:.1f}" y="{n.y:.1f}" width="5" height="{n.h:.1f}" '
                         f'rx="2" fill="{stroke}"/>')
        if n.kind == "ask":
            parts.append(f'<text x="{x + 11:.1f}" y="{n.y + n.h / 2 + 5:.1f}" font-size="12" '
                         f'fill="{stroke}" font-weight="700">?</text>')
        tx = n.x + (8 if n.kind == "ask" else 0)
        for i, line in enumerate(n.lines):
            ty = n.y + PAD_Y + LH * i + LH / 2 + 4
            weight = "700" if n.kind in ("ask", "start", "done") else "400"
            parts.append(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="{FS}" fill="{ink}" '
                         f'text-anchor="middle" font-weight="{weight}" '
                         f'font-family="inherit">{esc(line)}</text>')
    parts.append("</svg>")
    return "".join(parts), W, H


# ============================================================ 图 1 总览
def chart_overview():
    return N("空手开局", "start", children=[
        N("准心 6 格内\n打到树干了？", "ask", edge="每步都先看", children=[
            N("找树 → 朝树走\n（问模型方位，走 8~15 步\n再复核一次）", "act", edge="否", children=[
                N("↩ 回到「准心打到树干」", "loop"),
            ]),
            N("锁住这块木头 → 对准 → 砍", "act", edge="是", children=[
                N("原木到 5 根了？", "ask", edge="砍的过程中", children=[
                    N("↩ 继续砍同一棵", "loop", edge="否（接着砍）"),
                    N("合成：木板 → 木棍\n→ 工作台 → 木镐", "act", edge="是"),
                ]),
            ]),
        ]),
    ])


def chart_overview2():
    return N("木镐到手之后", "start", children=[
        N("缺圆石吗？\n（2 把石镐 6 + 熔炉 8）", "ask", children=[
            N("下挖：先找两格空腔\n→ 两格交界竖井", "act", edge="缺", children=[
                N("圆石够了，\n而且这一轮刚挖完？", "ask", children=[
                    N("就地合成石镐 / 熔炉\n（工作台放下 → 用 → 拆掉）", "act", edge="是", children=[
                        N("↩ 回到「竖井降到 y=52」", "loop"),
                    ]),
                    N("↩ 继续往下挖", "loop", edge="否"),
                ]),
            ]),
            N("竖井降到 y=52\n→ 交接三步：回一格中心、平视、朝向摆正", "act", edge="够了", children=[
                N("平着挖矿道：\n每进一格转 7 下看铁", "act", children=[
                    N("看到铁矿？", "ask", edge="每格", children=[
                        N("跟矿脉：按口诀挖\n凑够 3 块铁矿石", "act", edge="是", children=[
                            N("背包实得 3 块？", "ask", edge="每挖完一块", children=[
                                N("收口：熔炉放进\n最后那块矿的格子", "done", edge="是", children=[
                                    N("熔 3 个铁锭", "act", children=[
                                        N("先过火把门：有煤→合火把，\n只有原木→烧木炭", "ask", children=[
                                            N("脚下插一根火把\n→ 瞄准工作台合铁镐", "act", edge="合出来了", children=[
                                                N("铁镐到手 → 本局结束", "done"),
                                            ]),
                                            N("跳过支线，直接合铁镐", "loop", edge="都没料"),
                                        ]),
                                    ]),
                                ]),
                                N("↩ 继续跟这一窝\n（没矿了就换方向）", "loop", edge="否"),
                            ]),
                        ]),
                        N("↩ 继续往前挖一格", "loop", edge="否"),
                    ]),
                ]),
            ]),
        ]),
    ])


# ============================================================ 图 2 找树 / 靠近 / 砍
def chart_tree():
    return N("问模型 4 件事：有没有树 / 偏左偏右 / 上平下 / 远近", "ask", children=[
        N("右转 30°，同时换俯仰档\n（仰30° → 平 → 低20°）", "act", edge="说没树", children=[
            N("问满 200 次 / 总配额用完？", "ask", children=[
                N("本地三档扫描：\n每档转一整圈", "act", edge="是", children=[
                    N("三档都没树 → 边走边看\n（走 90 步没命中就再扫）", "loop"),
                ]),
                N("↩ 接着问", "loop", edge="否"),
            ]),
        ]),
        N("把「偏左偏右」换成绝对方位角", "act", edge="说看见树", children=[
            N("方向差 >30°？", "ask", children=[
                N("先转身再走", "act", edge="是"),
                N("边走边修", "act", edge="否"),
            ]),
            N("走了 8~15 步？", "ask", edge="走着", children=[
                N("再问一次；方位一致\n就把复核间隔缩短到 15 步", "act", edge="到点了", children=[
                    N("连续 2 次说没树？", "ask", children=[
                        N("右转 30° 换方向找", "act", edge="是"),
                        N("↩ 继续走", "loop", edge="否"),
                    ]),
                ]),
            ]),
            N("准心 6 格内打到树干？", "ask", edge="一直走", children=[
                N("锁住这块木头", "act", edge="是", children=[
                    N("距离 ≤3.5 格？", "ask", children=[
                        N("开砍", "act", edge="是", children=[
                            N("砍的过程中", "ask", children=[
                                N("准心被近处树叶挡住？", "ask", children=[
                                    N("先打树叶\n（一片打完再转圈看）", "act", edge="是"),
                                    N("准心滑开 → 20 步内重瞄\n砍 90 步还没断 → 去捡", "act", edge="否"),
                                ]),
                            ]),
                        ]),
                        N("按坐标对准 → 前进", "act", edge="否", children=[
                            N("60 步还够不到？", "ask", children=[
                                N("回「问模型」\n并 40 步内不再锁这棵", "loop", edge="是"),
                                N("↩ 继续对准", "loop", edge="否"),
                            ]),
                        ]),
                    ]),
                ]),
                N("单次走满 120 步\n或累计 200 步？", "ask", edge="否", children=[
                    N("回「问模型」重新找", "loop", edge="是"),
                    N("↩ 继续走", "loop", edge="否"),
                ]),
            ]),
        ]),
    ])


# ============================================================ 图 3 卡住脱困
def chart_escape():
    return N("6 步里挪不到 0.15 米\n连续两次 → 判定卡住", "ask", children=[
        N("先把视角摆平\n（低头会把地面误当墙）", "act", children=[
            N("准心 0.8 格内\n贴着实体墙？", "ask", children=[
                N("树在上方？\n削台阶还没满 4 组？", "ask", edge="是", children=[
                    N("削掉头上一格 → 起跳", "act", edge="都是", children=[
                        N("跳完 8 步 y 涨 ≥1？", "ask", children=[
                            N("算上去了，回原阶段", "done", edge="是"),
                            N("右转 30° 换路", "act", edge="否"),
                        ]),
                    ]),
                    N("交给模型选动作", "act", edge="否"),
                ]),
                N("硬走还没走满 8 步？", "ask", edge="否", children=[
                    N("先硬走 8 步\n（可能只是小台阶）", "act", edge="是"),
                    N("交给模型选动作", "act", edge="否"),
                ]),
            ]),
            N("交给模型：报 4 条事实\n准心方块 / 距离 / 上次挪了多远 / 方块还在不在", "act", children=[
                N("模型从 12 个动作挑 1 个\n（含挖掉准心那块、左右转 90°）", "ask", children=[
                    N("挖 → 连做 26 步\n其它动作 → 连做 8 步", "act"),
                ]),
                N("做完算一次「这次有用没」\n下次问它时带上", "act"),
                N("问满 120 次 / 调用用尽？", "ask", children=[
                    N("退化成本地右转 30°", "stop", edge="是"),
                    N("↩ 回到主线", "loop", edge="否"),
                ]),
            ]),
        ]),
    ])


# ============================================================ 图 4 合成
def chart_craft():
    root = N("每步看一次背包，只做「下一件」", "start", children=[
        N("有能用的镐吗？\n（木/石/铁都算）", "ask", children=[
            N("木板 → 工作台 →（放下）\n→ 木棍 → 木镐", "act", edge="没有", children=[
                N("3x3 的东西要先对准工作台\n否则环境不认", "ask", children=[
                    N("一次只发一个动作\n下一步看背包确认", "act"),
                ]),
            ]),
            N("木棍备到 12 根？", "ask", edge="有", children=[
                N("合木棍（2 木板 → 4 棍）", "act", edge="不够", children=[
                    N("↩ 回来再看背包", "loop"),
                ]),
                N("石镐够 2 把？", "ask", edge="够了", children=[
                    N("圆石 ≥3 → 合石镐", "act", edge="不够", children=[
                        N("↩ 缺料 → 去挖圆石", "loop"),
                    ]),
                    N("熔炉有了？", "ask", edge="够了", children=[
                        N("圆石 ≥8 → 合熔炉", "act", edge="没有", children=[
                            N("↩ 缺料 → 去挖圆石", "loop"),
                        ]),
                        N("只在还真的要 3x3 时\n才放工作台；用完必拆", "act", edge="都有了"),
                    ]),
                ]),
            ]),
        ]),
        N("任何一件连败 6 次 → 放弃这件，去补料", "stop"),
        N("放不下工作台 → 身体挪开一格再试（3 次）", "stop"),
    ])
    return root


def chart_table():
    return N("要放工作台了", "start", children=[
        N("站到格子正中心、朝向摆正", "act", children=[
            N("转头朝邻格", "act", children=[
                N("对准邻格下面的地面\n（有草先打、那格有东西先挖空）", "act", children=[
                    N("放下（只发一次）", "act", children=[
                        N("背包里台子少了吗？", "ask", children=[
                            N("才算真放成功 → 合成", "act", edge="少了", children=[
                                N("合成完：把台子打掉（≤240 步）", "act", children=[
                                    N("转回原朝向 → 挪回原位（≤20 步）", "act", children=[
                                        N("↩ 交给下井阶段继续", "loop"),
                                    ]),
                                ]),
                            ]),
                            N("没少 → 再试（共 3 次失败\n本局不再放台子）", "stop", edge="没少"),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("站不到中心（残差 3 次不变）\n→ 放弃这次，别硬放", "stop"),
    ])


# ============================================================ 图 5 竖井
def chart_shaft():
    return N("先找站位：脚下那格 +\n顺时针邻格 = 两格空地", "start", children=[
        N("那个方向（头层空 / 脚层空 /\n再往下一格实心）成立吗？", "ask", children=[
            N("换下一个方向（共 4 个）\n都不行 → 原地重测", "act", edge="不成立", children=[
                N("只有树叶挡着 → 先记下来\n4 个方向看完再回头清", "act"),
                N("↩ 重新看", "loop"),
            ]),
            N("挪到两格交界（容差 0.16 格）", "act", edge="成立", children=[
                N("对齐稳定了吗？", "ask", children=[
                    N("再来一轮（≤3 轮）\n仍不行 → 停手，绝不硬挖", "stop", edge="不稳"),
                    N("低头看脚下那块 → 砍掉", "act", edge="稳了", children=[
                        N("它正下方是实心吗？", "ask", children=[
                            N("停手：岩浆 / 水 / 空\n不往空洞里降", "stop", edge="不是"),
                            N("转头挖隔壁那一格\n（歪了先清挡路块，≤4 块）", "act", edge="是", children=[
                                N("视角摆回 → 等自己掉下去一格", "act", children=[
                                    N("掉下去了吗？", "ask", children=[
                                        N("还站在交界上？", "ask", edge="掉了", children=[
                                            N("直接下一层（省一次对齐）", "act", edge="是"),
                                            N("重新对齐", "act", edge="漂了"),
                                        ]),
                                        N("重新对齐再挖（≤3 次）\n仍不行 → 停手", "stop", edge="没掉"),
                                    ]),
                                ]),
                            ]),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("降到 y ≤52 了吗？", "ask", children=[
            N("交接三步：回一格中心 → 平视\n→ 朝向摆正 → 进矿道", "done", edge="是"),
            N("↩ 继续逐层往下", "loop", edge="否"),
        ]),
        N("一段下井超过 1400 步 → 停手", "stop"),
    ])


# ============================================================ 图 6 矿道
def chart_tunnel():
    return N("平视挖掉「头格」，再挖「脚格」", "start", children=[
        N("原地转 7 下读数：正平 / 左平 / 左下 /\n右平 / 右下 / 正下 / 脚下", "ask", children=[
            N("看到铁矿？", "ask", children=[
                N("先去不在脚下的那块\n（脚下矿只当备选）", "act", edge="是", children=[
                    N("进「矿脉」那张图", "act", children=[
                        N("↩ 挖完 / 换向，回矿道继续", "loop"),
                    ]),
                    N("矿道自带的那套「自己挖侧壁矿」\n（ORE_AIM → ORE_MINE）", "dead",
                      edge="走不到", children=[
                        N("现在由「矿脉」接手\n所以这套永远进不去", "dead"),
                    ]),
                ]),
                N("验地板：前方脚下那格\n正好是它、且实心？", "ask", edge="否", children=[
                    N("居中 → 平视走进去\n→ 进入下一格", "act", edge="是", children=[
                        N("↩ 回到「转 7 下读数」", "loop"),
                    ]),
                    N("+90° → −180° → −90°\n依次换向重试", "act", edge="否", children=[
                        N("都不行：沿来路退 3 格\n（最多 4 轮）", "act", children=[
                            N("还不行 → 停手", "stop"),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("前进卡住 3 步？（自己没挪动）", "ask", children=[
            N("清头格 → 清脚格 → 换回镐\n→ 再验地板（同处 ≤12 次）", "act", edge="是", children=[
                N("挡路的是沙砾 / 沙子？\n先把手里的镐换成泥土再挖", "ask"),
            ]),
            N("↩ 继续前进", "loop", edge="否"),
        ]),
        N("矿道累计 6000 步 → 停手", "stop"),
    ])


# ============================================================ 图 7 矿脉
def chart_vein():
    return N("① 对准 → 破坏那块矿", "start", children=[
        N("这块矿在自己脚下？", "ask", children=[
            N("不做两格空、不前移\n直接进 ④", "act", edge="是"),
            N("②a 破坏同列「上/下剩的那格」\n→ 变成两格高、和矿道接上", "act", edge="否", children=[
                N("这两格下方是实心吗？", "ask", children=[
                    N("停手：岩浆 / 水 / 空", "stop", edge="不是"),
                    N("③ 走进刚挖出的空腔，把掉落物捡了", "act", edge="是", children=[
                        N("④b 核对新露出的邻格", "ask", children=[
                            N("垂直那格是天花板（矿在头层）？\n→ 不碰（上面可能是沙砾）", "stop", edge="是"),
                            N("④b 候选：第一块矿分「正面 4 格 /\n侧面 2 格」，之后一律正面 4 格", "act", edge="否", children=[
                                N("邻格命中铁矿？（背面那格、\n垂直那格若也是矿就挖）", "ask", children=[
                                    N("⑤ 前移到空腔中央 → 对准 → 破坏\n→ 回到 ①", "act", edge="是", children=[
                                        N("背包实得 3 块？", "ask", children=[
                                            N("收口：熔炉放进\n最后那块矿的格子", "done", edge="是", children=[
                                                N("退不出空腔时的「破墙放炉」兜底\n（CAP_NICHE）", "dead",
                                                  edge="走不到", children=[
                                                    N("只有判断、没有入口\n所以收口只剩两条路", "dead"),
                                                ]),
                                            ]),
                                            N("这一窝还有矿？\n有 → 回 ①；没有 → 换排队里的下一处", "loop", edge="否"),
                                        ]),
                                    ]),
                                    N("这窝挖完：试排队里的下一处\n都没有 → 回矿道", "loop", edge="否"),
                                ]),
                            ]),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("地板矿特殊：先退出一格再挖\n挖完核它正下方实心，通过才进去捡", "act"),
    ])


# ============================================================ 图 8 收口 + 熔炼
def chart_smelt():
    return N("背包实得 3 块铁矿石\n→ 立刻停挖", "start", children=[
        N("拿「最后打掉的那块矿」\n的格子当熔炉位", "act", children=[
            N("最后那块矿在地板层？", "ask", children=[
                N("改走另一条：居中 → 平视 → 对齐轴\n→ 挖开面前那格 → 熔炉放进那格", "act", edge="是"),
                N("走进矿格捡掉落 →\n退到后面一格（规范站位）", "act", edge="否", children=[
                    N("逐个面试放：算准「瞄哪个面、\n落点是不是这一格」，不对就换面", "act", children=[
                        N("准心真的打在矿格的熔炉上？", "ask", children=[
                            N("记下坐标 → 立刻转熔炼\n（不让矿道把人带走）", "act", edge="是"),
                            N("熔炉放不下 → 记录收口失败\n回矿道继续挖", "stop", edge="否"),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("对准熔炉（环境认这张炉子的前提）", "act", children=[
            N("背包里还有工作台？", "ask", children=[
                N("先放下它（不放下会被当燃料烧掉）\n放不下就挖熔炉正下方那格再放", "act", edge="有"),
                N("把木板换到最前当燃料\n（原木、木镐一律不动）", "act", edge="没有", children=[
                    N("一次发一次熔炼", "act", children=[
                        N("铁锭 ≥3 了吗？", "ask", children=[
                            N("先合木棍（备 2 根）", "act", edge="是"),
                            N("矿用完 / 燃料不够 200 tick？", "ask", edge="否", children=[
                                N("也去合木棍", "act", edge="是"),
                                N("↩ 继续熔（连续 4 次没反应 → 放弃）", "loop", edge="否"),
                            ]),
                        ]),
                    ]),
                    N("熔炼完「破坏熔炉回收」那一步\n（BREAK）", "dead", edge="走不到", children=[
                        N("熔炉不会被拆 → 工作台只能\n放到它旁边，不是熔炉那一格", "dead"),
                    ]),
                ]),
            ]),
        ]),
        N("火把门：有火把 → 过；有煤 → 合；\n只有原木 → 烧木炭；都没有 → 跳过", "ask", children=[
            N("对准脚下那格，插一根火把", "act", children=[
                N("瞄准工作台 → 合铁镐（被上方熔炉挡住\n就压低 15°，最多 6 档）", "act", children=[
                    N("铁镐到手 → 本局结束", "done"),
                ]),
            ]),
        ]),
        N("熔炼段超过 300 步 → 放弃这一段", "stop"),
    ])


# ============================================================ 图 11/12 死路清单
def chart_dead():
    return N("死路清单（一）：熔炼 → 合成 → 收口", "start", children=[
        N("破坏熔炉回收（L4978）", "dead", edge="①", children=[
            N("本来要做：对准熔炉连打 ≤120 步 → 打不掉就直接去放工作台", "act", edge="若可达"),
            N("真因：没有任何一行设成 BREAK；BURN 直接跳去合木棍\n影响：熔炉不会被拆，工作台只能放到它旁边", "dead", edge="为什么不进"),
        ]),
        N("没工作台就自己合一张（L4994）", "dead", edge="②", children=[
            N("本来要做：4 木板合台子 / 只有原木先解板 / 都不行才放弃", "act", edge="若可达"),
            N("真因：没有任何一行设成 TABLE_CRAFT\n影响：真没台子时熔炼段直接「放弃」", "dead", edge="为什么不进"),
        ]),
        N("退不出空腔就破墙放炉（L2707）", "dead", edge="③", children=[
            N("本来要做：居中 → 平视朝外 → 破正前方那格 → 熔炉放进去", "act", edge="若可达"),
            N("真因：只有判断、没有赋值\n影响：收口只剩「进矿格放」和「地板层例外」两条", "dead", edge="为什么不进"),
        ]),
    ])


def chart_dead2():
    return N("死路清单（二）：矿道 → 阶段名 → 只写不读", "start", children=[
        N("矿道自带挖侧壁矿（L1863 / L1876）", "dead", edge="④", children=[
            N("本来要做：读到侧壁铁矿 → 对准 → 打掉 → 回去继续扫", "act", edge="若可达"),
            N("真因：扫描分支已交给「矿脉」模块；ORE_AIM 无赋值，\nORE_MINE 只能由它进入", "dead", edge="为什么不进"),
        ]),
        N("三个只在分派表里的阶段名：DIG / WIDEN / IRON", "dead", edge="⑤", children=[
            N("DIG＝老的「低头 90° 挖脚下」竖井；WIDEN＝把 1 格竖井挖宽；\nIRON＝到深度后原地等待的占位", "act", edge="若可达"),
            N("真因：没有任何一行把阶段设成这三个名字\n（只在分派表 L794 / L796 出现）", "dead", edge="为什么不进"),
        ]),
        N("两个「只写不读」的标记（不算死路）", "act", edge="⑥", children=[
            N("CAP_VERIFY：赋值了却没人判断 → 实际核对靠函数末尾的默认块", "act", edge="说明"),
            N("wide_stage = \"mine\"：只赋值没人读 → widen 是顺序走下来的", "act", edge="说明"),
        ]),
    ])


CHARTS = [
    ("图 1 · 一局总览（上半：从空手到木镐）", "从开局开始，每一步先看「准心有没有打到树干」——没有就去问模型、朝树走；有就锁住砍到 5 根原木，然后开始合成。",
     chart_overview),
    ("图 2 · 一局总览（下半：从木镐到铁镐）", "有木镐之后缺圆石就下井；降到 y=52 转成平着挖；看到矿就按口诀跟一窝，凑够 3 块铁矿石就收口放熔炉，熔 3 锭后合铁镐，本局立刻结束。",
     chart_overview2),
    ("图 3 · 找树 → 靠近 → 对准 → 砍", "模型只说「树在哪个方位」，剩下的走路、修方向、判定够不够得着，全是本地按坐标算的；每个循环出口都写了上限。",
     chart_tree),
    ("图 4 · 卡住了怎么办", "本地只负责报事实（卡住了、准心是什么、上次动作有用没），动作由模型从 12 个固定动作里挑；问不到就退化成右转 30°。",
     chart_escape),
    ("图 5 · 合成顺序", "只做「下一件」：一次一个动作，下一步看背包确认；3x3 的东西必须先让环境认到工作台。",
     chart_craft),
    ("图 6 · 工作台事务（放下 → 用 → 拆 → 回原位）", "你的规矩：所有情况合成完都拆掉回收；「背包里台子少了」才算真放成功。",
     chart_table),
    ("图 7 · 竖井：站两格交界，挖成两格宽，降到 y=52", "先确认站位、再对齐、再动工；每挖一层都先看下方是不是实心，绝不往空洞里降。",
     chart_shaft),
    ("图 8 · 矿道：每进一格转 7 下找铁", "七向读数（左下/右下必须低头 60°）；看不到矿就挖头格、脚格，走进去之前必须验地板。",
     chart_tunnel),
    ("图 9 · 矿脉：按你的口诀跟一窝", "①对准破坏 → ②a 同列另一格成两格高 → ③验坠落 → ③捡掉落 → ④b 核邻格 → ⑤前移破下一块 → 回到 ①。不挖天花板。",
     chart_vein),
    ("图 10 · 收口放熔炉 → 熔 3 锭 → 合铁镐", "最后那块矿的格子就是熔炉位；熔完拆熔炉、原地放工作台；铁镐一到手整局结束，所以火把必须抢在它前面。"
     "注意右边那条灰色的「破坏熔炉回收」—— 代码里有，但走不到。",
     chart_smelt),
    ("图 11 · 死路清单（一）：熔炼 → 合成 → 收口", "这三条都是「代码里写着、看着像能用，但没有入口」。"
     "画出来是为了让你在报告/答辩里说清楚：哪条路真在用、哪条是遗留，也别再指望它们救场。",
     chart_dead),
    ("图 12 · 死路清单（二）：矿道 → 阶段名 → 只写不读", "第 ④⑤ 条同样是走不到；第 ⑥ 条不是死路，只是「设置了却没人读」的标记，"
     "留着不会出错，但看代码时容易误以为它在起作用。", chart_dead2),
]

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
nav{margin-top:7px;display:flex;flex-wrap:wrap;gap:6px}
nav a{font-size:12.5px;color:var(--ink2);text-decoration:none;background:#f3efe6;
border:1px solid var(--line);border-radius:20px;padding:2px 10px}
nav a:hover{background:#efe6d8}
main{padding:18px 22px 80px;max-width:1500px;margin:0 auto}
h2{font-size:16px;margin:30px 0 6px;color:var(--accent)}
.cap{font-size:13.5px;color:var(--ink2);margin:0 0 10px;max-width:1000px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:10px 10px 4px;margin-bottom:26px;overflow:auto;box-shadow:0 1px 0 #00000006}
svg.flow{display:block;height:auto;max-width:none}
.legend{display:flex;gap:18px;flex-wrap:wrap;font-size:13px;color:var(--ink2);
background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px}
.legend b{font-weight:700}
.legend i{display:inline-block;width:14px;height:14px;border-radius:4px;
vertical-align:-2px;margin-right:5px;font-style:normal}
.tip{font-size:13px;color:var(--mut);margin-top:6px}
@media print{header{position:static}.card{break-inside:avoid;page-break-inside:avoid}}
"""


def main():
    sections, stats = [], []
    for title, cap, fn in CHARTS:
        root = fn()
        svg, w, h = render(root, title)
        stats.append((title, w, h, root))
        sections.append(f'<h2 id="{title.split(" ")[1]}">{html.escape(title)}</h2>'
                        f'<p class="cap">{html.escape(cap)}</p>'
                        f'<div class="card">{svg}</div>')
    nav = "".join(f'<a href="#{t.split(" ")[1]}">{t.split(" · ")[0]}</a>'
                  for t, _c, _f in CHARTS)
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Agent 树状流程图（人话版）</title><style>{CSS}</style></head><body>
<header><h1>Agent 树状流程图 · 人话版</h1>
<div class="sub">方块 = 一步；箭头上的小字 = 走这条路要满足的条件。
带 <b>?</b> 的浅黄方块是「判断口」，一个判断口下面会分叉出几条路，每条路都有条件。
<b>灰虚线方块 = 代码里写着、但永远走不到的死路</b>（单独见「图 11」）。
这张图的每一支都能在 <code>agent/exp-craft/agent.py</code> 里找到对应语句。</div>
<nav>{nav}</nav></header><main>
<div class="legend">
  <span><i style="background:#eef7f2;border:1px solid #2f6f5e"></i><b>开场</b></span>
  <span><i style="background:#fdf3e2;border:1px solid #b5791f"></i><b>判断口（?）</b></span>
  <span><i style="background:#fff;border:1px solid #5a6b7c"></i><b>动作</b></span>
  <span><i style="background:#e9f3fa;border:1px solid #1f5f8b"></i><b>完成/收尾</b></span>
  <span><i style="background:#fbeae7;border:1px solid #b3402f"></i><b>停手 / 放弃</b></span>
  <span><i style="background:#f8f4ec;border:1px dashed #8a7a5a"></i><b>↩ 回到前面某步（循环）</b></span>
  <span><i style="background:#f1f0eb;border:1px dashed #8d867a"></i><b>✕ 死路：代码里有、走不到</b></span>
</div>
<p class="tip">读图顺序：从上往下；同一个判断口下面的几支并排，箭头上写着「是 / 否 / 条件」。
想换成文字版看，见同一目录的 <code>docs/我的agent在干什么.html</code>；想逐行核对代码，见 <code>docs/分支结构树.html</code>。</p>
{''.join(sections)}
</main></body></html>"""
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/树状流程图.html")
    out.write_text(doc, encoding="utf-8")
    print("OK", out, out.stat().st_size, "bytes")
    for title, w, h, root in stats:
        n = []

        def cnt(x):
            n.append(1)
            for c in x.children:
                cnt(c)

        cnt(root)
        dead = []

        def find_dead(x):
            if x.kind == "dead":
                dead.append(1)
            for c in x.children:
                find_dead(c)

        find_dead(root)
        print(f"  {len(n):3d} 方块（其中死路 {len(dead)}）  尺寸 {w:5.0f}x{h:5.0f}  {title}")


if __name__ == "__main__":
    main()
