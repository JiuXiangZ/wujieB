"""全流程「顺承 + 分叉」总树 + 完备性审计。

和之前那版（docs/树状流程图.html）的区别：
  · 这次主线是一条竖线（顺承：完成 → 下一步），分叉才横着排，读起来就是一条路走到底；
  · 节点上加了 ①②③ 步骤号，方便对着讲；
  · 新增两种标记：红框「！未处理」= 代码里没有这条分支；灰虚线「✕ 走不到」= 写了但进不去。
"""
import html
import sys
from pathlib import Path

CW, LH, PAD_X, PAD_Y = 14.5, 19, 14, 8
SGAP, LGAP, FS = 20, 62, 13

COLORS = {
    "start": ("#2f6f5e", "#eef7f2", "#1d4a3e"),
    "step":  ("#3f4a58", "#3f4a58", "#ffffff"),
    "ask":   ("#b5791f", "#fdf3e2", "#2b2318"),
    "act":   ("#5a6b7c", "#ffffff", "#22303d"),
    "stop":  ("#b3402f", "#fbeae7", "#4a1d17"),
    "done":  ("#1f5f8b", "#e9f3fa", "#123449"),
    "loop":  ("#8a7a5a", "#f8f4ec", "#3a3225"),
    "dead":  ("#8d867a", "#f1f0eb", "#5d584f"),
    "gap":   ("#b3402f", "#fdeceb", "#7d271a"),
}
BREAK_AT = "，、 /→）)]】"


class N:
    def __init__(self, text, kind="act", edge=None, children=None):
        self.text, self.kind, self.edge = text, kind, edge
        self.children = children or []
        self.lines = []
        self.w = self.h = self.sw = 0
        self.x = self.y = 0


def wrap(text, max_chars=15):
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
    if n.kind in ("gap", "dead") and not n.text[0] in "！✕":
        n.text = ("！" if n.kind == "gap" else "✕ ") + n.text
    n.lines = wrap(n.text, max_chars)
    n.w = max(len(l) for l in n.lines) * CW + PAD_X * 2 + (16 if n.kind == "ask" else 0)
    n.h = len(n.lines) * LH + PAD_Y * 2
    if not n.children:
        n.sw = n.w
        return n.sw
    total = sum(widths(c, max_chars) for c in n.children) + SGAP * (len(n.children) - 1)
    n.sw = max(n.w, total)
    return n.sw


def assign(n, left, depth, ys):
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


def render(root, title):
    root.sw = widths(root)
    ys, H = levels(root)
    assign(root, 0, 0, ys)
    ns = []
    collect(root, ns)
    W = max(n.x + n.w / 2 for n in ns) + 24
    H += 10
    p = [f'<svg class="flow" viewBox="0 0 {W:.0f} {H:.0f}" width="100%" '
         f'style="max-width:{max(W, 900):.0f}px" preserveAspectRatio="xMidYMin meet" '
         f'role="img" aria-label="{html.escape(title)}">'
         '<defs><marker id="arw" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" '
         'markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#9aa2ad"/></marker>'
         '</defs>']
    for n in ns:
        for c in n.children:
            x1, y1 = n.x, n.y + n.h
            x2, y2 = c.x, c.y
            mid = y1 + (y2 - y1) / 2
            dash = ' stroke-dasharray="5 4"' if c.kind in ("loop", "dead", "gap") else ""
            p.append(f'<path d="M{x1:.1f},{y1:.1f} V{mid:.1f} H{x2:.1f} V{y2 - 3:.1f}" '
                     f'fill="none" stroke="#9aa2ad" stroke-width="1.4"{dash} '
                     f'marker-end="url(#arw)"/>')
            if c.edge:
                tw = len(str(c.edge)) * 11 + 10
                p.append(f'<rect x="{x2 + 3:.1f}" y="{mid + 1:.1f}" width="{tw}" height="16" '
                         f'rx="3" fill="#ffffff" opacity="0.92"/>')
                p.append(f'<text x="{x2 + 6:.1f}" y="{mid + 13:.1f}" font-size="11" '
                         f'fill="#a2681f" font-family="inherit">{html.escape(str(c.edge))}</text>')
    for n in ns:
        stroke, fill, ink = COLORS[n.kind]
        x, rx = n.x - n.w / 2, (n.h / 2 if n.kind == "start" else 7)
        dash = ' stroke-dasharray="6 4"' if n.kind in ("gap", "dead") else ""
        p.append(f'<rect x="{x:.1f}" y="{n.y:.1f}" width="{n.w:.1f}" height="{n.h:.1f}" '
                 f'rx="{rx:.1f}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{dash}/>')
        if n.kind != "start":
            p.append(f'<rect x="{x:.1f}" y="{n.y:.1f}" width="5" height="{n.h:.1f}" rx="2" '
                     f'fill="{stroke}"/>')
        if n.kind == "ask":
            p.append(f'<text x="{x + 11:.1f}" y="{n.y + n.h / 2 + 5:.1f}" font-size="12" '
                     f'fill="{stroke}" font-weight="700">?</text>')
        tx = n.x + (8 if n.kind == "ask" else 0)
        weight = "700" if n.kind in ("ask", "step", "start", "done", "gap") else "400"
        for i, line in enumerate(n.lines):
            p.append(f'<text x="{tx:.1f}" y="{n.y + PAD_Y + LH * i + LH / 2 + 4:.1f}" '
                     f'font-size="{FS}" fill="{ink}" text-anchor="middle" '
                     f'font-weight="{weight}" font-family="inherit">{html.escape(line)}</text>')
    p.append("</svg>")
    return "".join(p), W, H


# ===================================================== 图 A 主线（顺承）
def chart_main():
    return N("① 空手开局", "start", children=[
        N("② 准心 6 格内打到树干？", "ask", edge="每步先看", children=[
            N("找树 + 朝树走（图 B）", "act", edge="否", children=[
                N("↩ 回到「打到树干？」", "loop", edge="走一段再看"),
                N("！走路不许抬头：树在高台/头顶看不到", "gap", edge="缺口 G12"),
            ]),
            N("锁定 → 对准 → 砍满 5 根原木", "act", edge="是", children=[
                N("③ 合成木制（图 C）", "step", edge="原木够", children=[
                    N("④ 缺圆石 → 下挖竖井（图 D）", "step", edge="缺料", children=[
                        N("⑤ 降到位 → 交接三步 → 进矿道", "step", edge="y≤52", children=[
                            N("⑥ 矿道掘进：每格七向读数（图 E）", "step", children=[
                                N("看到铁矿？", "ask", edge="每格", children=[
                                    N("↩ 继续挖下一格", "loop", edge="否"),
                                    N("⑦ 跟矿脉（图 F）", "step", edge="是", children=[
                                        N("背包实得 3 块？", "ask", edge="每挖一块", children=[
                                            N("↩ 继续跟这一窝", "loop", edge="否"),
                                            N("⑧ 收口放熔炉（图 G）", "step", edge="是", children=[
                                                N("⑨ 熔 3 个铁锭（图 H）", "step", edge="熔炉就位", children=[
                                                    N("⑩ 火把门 → 脚下插一根", "step", edge="过门", children=[
                                                        N("⑪ 合出铁镐 → 本局结束", "done", edge="完成"),
                                                    ]),
                                                ]),
                                            ]),
                                        ]),
                                    ]),
                                ]),
                                N("！头顶那格不读 → 头顶矿看不见", "gap", edge="缺口 G1"),
                                N("！只认 iron_ore → 煤没有主动采集", "gap", edge="缺口 G5"),
                            ]),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("！全局：没有死亡检测、也没有岩浆/水守卫", "gap", edge="缺口 G17/G18"),
    ])


# ===================================================== 图 B 找树
def chart_tree():
    return N("问模型 4 件事：有没有树 / 偏左偏右 / 上平下 / 远近", "ask", children=[
        N("右转 30° + 换俯仰档（仰30/平/低20）", "act", edge="没树", children=[
            N("问满 200 次 / 配额用尽？", "ask", children=[
                N("本地三档扫描：每档转一整圈", "act", edge="是", children=[
                    N("三档都没树 → 边走边看（90 步没命中再扫）", "loop"),
                ]),
                N("↩ 接着问", "loop", edge="否"),
            ]),
        ]),
        N("换算绝对方位 → 朝它走", "act", edge="有树", children=[
            N("方向差 >30°？", "ask", children=[
                N("先转身", "act", edge="是"),
                N("边走边修", "act", edge="否"),
            ]),
            N("走 8~15 步复核一次", "act", children=[
                N("连续 2 次说没树？", "ask", children=[
                    N("右转 30° 换方向", "act", edge="是"),
                    N("↩ 继续走", "loop", edge="否"),
                ]),
            ]),
            N("准心 6 格内打到树干？", "ask", children=[
                N("锁定 → 对准 → 开砍（图 A 第②步）", "step", edge="是"),
                N("单次走满 120 / 累计 200 步？", "ask", edge="否", children=[
                    N("回「问模型」重新找", "loop", edge="是"),
                    N("↩ 继续走", "loop", edge="否"),
                ]),
            ]),
        ]),
        N("树上/平/下只用于「要不要削台阶」，靠近时不用于爬高", "gap", edge="缺口 G12"),
    ])


# ===================================================== 图 C 合成 / 工作台
def chart_craft():
    return N("每步看一次背包，只做「下一件」", "step", children=[
        N("有能用的镐吗？（木/石/铁）", "ask", children=[
            N("木板 → 工作台 →（放下）→ 木棍 → 木镐", "act", edge="没有", children=[
                N("3x3 前必须让准心对准工作台", "act", children=[
                    N("一次只发一个动作，下一步看背包", "act"),
                    N("！台子坐标只能来自「准心命中过」，回地面复用可能过期", "gap", edge="缺口 G13"),
                ]),
            ]),
            N("木棍备到 12 根", "act", edge="有", children=[
                N("石镐 2 把（各 3 圆石）", "act", children=[
                    N("熔炉（8 圆石）", "act", children=[
                        N("↩ 回主线：去下挖或熔炼", "loop"),
                    ]),
                ]),
            ]),
        ]),
        N("同一件连败 6 次 → 放弃这件去补料", "stop"),
        N("放不下 → 身体挪一格再试（≤3 次）", "stop"),
    ])


# ===================================================== 图 D 竖井
def chart_shaft():
    return N("找站位：脚下 + 顺时针邻格 = 两格空地", "step", children=[
        N("（头层空 / 脚层空 / 再下一格实心）成立？", "ask", children=[
            N("换方向（4 个）→ 都不行原地重测", "act", edge="不成立", children=[
                N("只有树叶挡着 → 记下，回头清", "act"),
            ]),
            N("挪到两格交界（容差 0.16）", "act", edge="成立", children=[
                N("对齐稳定？", "ask", children=[
                    N("再来一轮（≤3 轮）→ 停手", "stop", edge="不稳"),
                    N("低头砍脚下那块 → 转头挖隔壁那格", "act", edge="稳了", children=[
                        N("两格柱下方实心？（岩浆/水 → 停手）", "ask", children=[
                            N("停手，不往空洞里降", "stop", edge="不是"),
                            N("等自己掉下去一格", "act", edge="是", children=[
                                N("还站在交界？→ 直接下一层 / 漂了 → 重新对齐", "act"),
                            ]),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("圆石够了，但这一轮没跑完 → 不许退出合成", "gap", edge="缺口 G14"),
        N("一段下井 >1400 步 → 停手", "stop"),
    ])


# ===================================================== 图 E 矿道
def chart_tunnel():
    return N("平视挖「头格」，再挖「脚格」", "step", children=[
        N("原地转 7 下读数（正平/左平/左下/右平/右下/正下/脚下）", "act", children=[
            N("看到铁矿？", "ask", children=[
                N("先去不在脚下的那块（脚下只当备选）", "act", edge="是", children=[
                    N("进「矿脉」（图 F）", "step", children=[
                        N("↩ 挖完/换向，回矿道", "loop"),
                        N("矿道自带挖矿（ORE_AIM/ORE_MINE）", "dead", edge="走不到", children=[
                            N("已交给矿脉，所以永远进不去", "dead"),
                        ]),
                    ]),
                ]),
                N("验地板：前方脚下那格正好实心？", "ask", edge="否", children=[
                    N("居中 → 走进去 → 下一格", "act", edge="是", children=[
                        N("↩ 回七向读数", "loop"),
                    ]),
                    N("+90° → −180° → −90° 换向 → 都失败沿来路退 3 格（≤4 轮）", "act", edge="否", children=[
                        N("仍不行 → 停手", "stop"),
                    ]),
                ]),
            ]),
        ]),
        N("前进卡住 3 步 → 清头格/脚格 → 换回镐 → 再验地板（同处 ≤12 次）", "act", children=[
            N("挡路是沙砾/沙子 → 先换泥土再挖（省耐久）", "act"),
        ]),
        N("！头顶不读：头顶那格没有读数，也不在候选里", "gap", edge="缺口 G1"),
        N("！候选只认 iron_ore：coal_ore 扫到也不挖", "gap", edge="缺口 G5"),
        N("！pending 只活在同一轮扫描里，跨格就丢", "gap", edge="缺口 G6"),
        N("矿道累计 6000 步 → 停手", "stop"),
    ])


# ===================================================== 图 F 矿脉（最细）
def chart_vein():
    return N("① 对准 → 破坏这块矿", "step", children=[
        N("这块矿在哪一层？", "ask", children=[
            N("头层（脚层+1）", "act", edge="oy=y0+1", children=[
                N("②a 破坏同列下方那格 → 两格高、接上矿道", "act", children=[
                    N("候选：左 / 右 / 背面（头层不查天花板）", "act", children=[
                        N("！天花板那格若是矿：不挖、也不记「以后再说」", "gap", edge="缺口 G2"),
                    ]),
                ]),
            ]),
            N("平层 / 其它", "act", edge="oy=y0", children=[
                N("②a 破坏同列上方那格 → 两格高", "act", children=[
                    N("！若矿比脚层低两格以上，伙伴方向会算错", "gap", edge="缺口 G3"),
                ]),
            ]),
            N("脚下矿（脚层−1）", "act", edge="oy=y0−1", children=[
                N("不做两格空、不前移，直接挖 → 进候选核对", "act", children=[
                    N("！挖脚下之前没有核下方：岩浆/水/空照样挖", "gap", edge="缺口 G16"),
                ]),
            ]),
        ]),
        N("③ 这两格柱下方实心？（三条路的公共下一步）", "ask", edge="做完 ②a", children=[
            N("停手（改试本轮其它矿 / 回矿道）", "stop", edge="不是"),
            N("走进刚挖出的空腔，把掉落物捡了", "act", edge="是", children=[
                N("④b 逐格核对新露出的邻格", "ask", children=[
                    N("命中铁矿且是地板那格？", "ask", edge="kind=floor", children=[
                        N("先退出一格再挖", "act", children=[
                            N("退不出去（≤20 步）→ 直接挖", "act", children=[
                                N("！直接挖会掉下去：挖完才核下方，人已落一格", "gap", edge="缺口 G4"),
                            ]),
                            N("挖完核正下方：实心才进去捡", "act", children=[
                                N("↩ 进去捡 → 回 ④b", "loop"),
                            ]),
                        ]),
                    ]),
                    N("命中铁矿（背面/左/右）？", "ask", edge="其它", children=[
                        N("⑤ 前移到空腔中央 → 对准破坏 → 回 ①", "act", edge="是", children=[
                            N("↩ 回 ① 继续跟这一窝", "loop"),
                        ]),
                        N("这窝没矿了 → 试本轮其它矿 / 回矿道", "loop", edge="否"),
                    ]),
                ]),
            ]),
        ]),
        N("背包实得 3 块？→ 是就去收口（图 G）", "step", children=[
            N("！头顶矿：VEIN_SLOT_CASE 里没有 UP，第一块在头顶会被直接跳过", "gap", edge="缺口 G1"),
        ]),
    ])


# ===================================================== 图 G 收口
def chart_cap():
    return N("拿「最后打掉的那块矿」的格子当熔炉位", "step", children=[
        N("这块矿在地板层？", "ask", children=[
            N("例外路线：居中 → 平视 → 对齐轴 → 破面前那格 → 熔炉放进去", "act", edge="是"),
            N("走进矿格捡掉落 → 退到 u 反方向一格（规范站位）", "act", edge="否", children=[
                N("逐个面试放：算法线校验落点必须等于矿格", "act", children=[
                    N("放下后核对：背包熔炉少了 + 准心在矿格熔炉上", "ask", children=[
                        N("记坐标 → 立刻转熔炼（图 H）", "step", edge="是"),
                        N("放不下 → 记录收口失败，回矿道继续挖", "stop", edge="否"),
                        N("退不出空腔时的「破墙放炉」（CAP_NICHE）", "dead", edge="走不到", children=[
                            N("只有判断、没有赋值 → 兜底缺失", "gap"),
                        ]),
                    ]),
                ]),
            ]),
        ]),
        N("！vein_last_ore 为空（矿不是本局矿脉挖的）→ 永不收口", "gap", edge="缺口 G7"),
        N("！收口失败一次 → 整局不再尝试", "gap", edge="缺口 G7b"),
        N("！进不去矿格时只剩「直接放」，没有破墙兜底", "gap", edge="缺口 G8"),
    ])


# ===================================================== 图 H 熔炼
def chart_smelt():
    return N("对准熔炉（环境认这张炉子的前提）", "step", children=[
        N("背包里还有工作台？", "ask", children=[
            N("先放好它（不放下会被当燃料烧）", "act", edge="有", children=[
                N("放到熔炉正上/下方；都放不进 → 挖熔炉正下方一格再放", "act"),
            ]),
            N("把木板换到最前当燃料", "act", edge="没有", children=[
                N("一次发一次熔炼", "act", children=[
                    N("锭 ≥3 / 矿用完 / 燃料 <200 tick？", "ask", children=[
                        N("去合木棍（备 2 根）", "act", edge="是"),
                        N("↩ 继续熔（连续 4 次没反应 → 放弃）", "loop", edge="否"),
                    ]),
                ]),
            ]),
        ]),
        N("火把门：有火把→过；有煤→合；只有原木→烧木炭；都没有→跳过", "ask", children=[
            N("脚下插一根火把", "act", children=[
                N("瞄准工作台 → 合铁镐（被上方熔炉挡就压低 15°，≤6 档）", "act", children=[
                    N("铁镐到手 → 本局结束", "done"),
                ]),
            ]),
        ]),
        N("「破坏熔炉回收」（BREAK）", "dead", edge="走不到", children=[
            N("熔炉不拆 → 工作台只能放旁边", "gap"),
        ]),
        N("「没台子就自己合一张」（TABLE_CRAFT）", "dead", edge="走不到", children=[
            N("背包没台子 → 直接放弃熔炼段", "gap"),
        ]),
        N("！木板为 0 时燃料判定会落到原木/木棍上", "gap", edge="缺口 G15"),
    ])


CHARTS = [
    ("图 A · 主线：一条路走到底（顺承）", "从开局到铁镐，中间每步的分叉都挂在这一步下面；箭头上的字就是「往下走要满足什么」。"
     "红框是这一路里发现「没写」的地方。", chart_main),
    ("图 B · 找树与靠近", "模型的输出只有方位；剩下走路、修方向、判定够不够得着都是本地算的。", chart_tree),
    ("图 C · 合成与工作台", "只做「下一件」；3x3 必须先让环境认到工作台。", chart_craft),
    ("图 D · 竖井（两格交界）", "先找站位再动工；每挖一层都先看下方是不是实心。", chart_shaft),
    ("图 E · 矿道（七向读数）", "每进一格转 7 下；看不到矿就挖头格脚格，走进去前必须验地板。", chart_tunnel),
    ("图 F · 矿脉（最细：头层 / 平层 / 脚下 / 地板四条路）", "这张是你要的重点：矿分别出现在「头层 / 平层 / 脚下 / 地板」时各走哪条路，"
     "以及哪条路的处理不完备。红框就是缺口。注意「③ 两格柱下方实心」是三条路的**公共下一步** —— "
     "树图只能并排画，边上那行字就是顺序说明。", chart_vein),
    ("图 G · 收口（把熔炉放进最后那块矿的格子）", "最后一块矿的格子当熔炉位；放不下就没熔炉、没铁锭。", chart_cap),
    ("图 H · 熔炼 → 3 锭 → 铁镐", "只烧木板、一次一发；火把必须抢在铁镐之前。", chart_smelt),
]

GAPS = [
    ("G1", "缺口", "矿脉/矿道", "头顶那格没有读数（七向里删了「头上」），VEIN_SLOT_CASE 也没有 UP",
     "头顶的矿永远看不见；一窝矿若只在天花板方向就整窝放弃", "加一次抬头读数，并把槽位映射补上", "L1664 / L2182"),
    ("G2", "缺口", "矿脉", "头层矿的候选不含天花板，也不记录",
     "天花板那格是矿时既不挖也不记，可能只挖到 1~2 块", "记为 pending[ceiling]，本窝挖完再决定", "L2269"),
    ("G3", "缺口", "矿脉", "伙伴格只分「脚层+1 在下方 / 其它在上方」两种",
     "矿比脚层低两格以上时伙伴方向算错 → 空腔错位", "补 oy<y0−1 的分支", "L2342"),
    ("G4", "缺口", "矿脉", "地板矿退不出去时「直接挖」，挖完才核下方",
     "可能先掉进空洞/岩浆，人才发现下方危险（−2 分/次）", "退不出去就改挖侧向那格做空腔", "L2379"),
    ("G5", "缺口", "矿道/矿脉", "读数与候选只认 iron_ore，没有挖煤的路径",
     "支线 5 分靠「挖路时恰好挖到煤」，纯看运气", "扫描时把 coal_ore 记为可选目标顺手挖", "L1827 / L2480"),
    ("G6", "缺口", "矿脉", "pending 只活在同一轮扫描内",
     "跨格/跨窝就丢，见过但没挖的矿回不去", "做成持久清单（坐标+类型）", "L2214"),
    ("G7", "缺口", "收口", "收口判据依赖 vein_last_ore，且失败一次就整局不试",
     "矿不是本局挖的（或收口失败）→ 无熔炉 → 铁器段全断（丢 11 分）", "允许换格重试 + 独立判据", "L2556 / L2745"),
    ("G8", "缺口", "收口", "进不去/退不出矿格时只剩「直接放」",
     "站位不对时放不下 → 收口失败", "把 CAP_NICHE 接上（就是为这个写的）", "L2641"),
    ("G9", "死路", "收口", "CAP_NICHE 只判断、没有赋值",
     "「破墙放炉」兜底永远走不到", "在 CAP 失败分支里赋值 CAP_NICHE", "L2707"),
    ("G10", "死路", "熔炼", "BREAK（破坏熔炉回收）没有赋值",
     "熔炉不拆，工作台只能放旁边", "BURN 完成 → BREAK", "L4978"),
    ("G11", "死路", "熔炼", "TABLE_CRAFT（没台子自己合）没有赋值",
     "背包没台子时直接放弃熔炼段 → 合不出铁镐", "TABLE 前先过 TABLE_CRAFT", "L4994"),
    ("G12", "缺口", "找树", "走路时俯仰最多低头 15°（不许抬头）",
     "树在高台/头顶时走路看不到，只能靠 LOOK 补扫", "每 N 步抬头一次（成本 1 步）", "L1530"),
    ("G13", "缺口", "合成", "台子坐标只来自「准心命中过」或放置时记录",
     "回地面复用旧台子时坐标过期 → 3x3 连败", "合成前用准心实测确认，落点算法兜底", "L723 / L5496"),
    ("G14", "缺口", "竖井", "退出下井要求「整轮刚跑完」",
     "圆石早够了但轮次一直没跑完 → 永不退出，到 1400 步停手", "加「等太久强制退出」", "L4389"),
    ("G15", "缺口", "熔炼", "燃料只挑木板；木板为 0 时没有「绝不烧原木/木镐」的守卫",
     "可能把原木或木镐当燃料烧掉", "燃料判定加白名单", "L4930"),
    ("G16", "缺口", "矿脉", "脚下矿不做两格空、也不核下方就挖",
     "脚下可能是岩浆上方一格 → 直接摔进去（−2 分/次）", "挖之前低头核下方", "L2328"),
    ("G17", "缺口", "全局", "没有死亡检测与复活重整（全文件无 health/death 字段）",
     "死亡后位置瞬移、掉落物消失，状态机继续按旧坐标走", "检测位置突变/背包清空 → 清坐标记忆", "—"),
    ("G18", "缺口", "全局", "只有挖矿读数里有岩浆/水守卫；走路与合成没有",
     "走路踩进岩浆/水 → 死亡", "行走阶段遇 lava/water 即停/绕", "L1948 等"),
]


CSS = """
:root{--ink:#1f2630;--ink2:#4a5260;--mut:#7b8494;--line:#e3ded4;--paper:#fbfaf7;
--card:#fff;--accent:#8a5a2b;--red:#b3402f}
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
main{padding:18px 22px 90px;max-width:1600px;margin:0 auto}
h2{font-size:16px;margin:30px 0 8px;color:var(--accent);
border-bottom:2px solid var(--accent);display:inline-block;padding-bottom:3px}
.cap{font-size:13.5px;color:var(--ink2);margin:0 0 10px;max-width:1080px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:10px;margin-bottom:24px;overflow:auto;box-shadow:0 1px 0 #00000006}
svg.flow{display:block;height:auto;max-width:none}
table{border-collapse:collapse;width:100%;margin:8px 0 18px;font-size:13.6px;background:var(--card)}
th,td{border-bottom:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top;line-height:1.6}
th{background:#f3efe6;color:var(--ink2);font-size:13px;font-weight:600}
td.id{white-space:nowrap;font-family:ui-monospace,Consolas,monospace;color:var(--red);font-weight:700}
td.t{white-space:nowrap;color:var(--ink2)}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--ink2);
background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-bottom:8px}
.legend i{display:inline-block;width:14px;height:14px;border-radius:4px;vertical-align:-2px;margin-right:5px}
code{font-family:ui-monospace,Consolas,monospace;font-size:12.6px;background:#f3efe6;
padding:0 4px;border-radius:4px;color:#5c4a34}
.lead{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:14px 16px;margin:10px 0}
.warn{border-left:4px solid var(--red);background:#fdeceb;padding:10px 14px;border-radius:8px;
font-size:14px;margin:12px 0}
""".strip()


def main():
    secs, stats = [], []
    for i, (title, cap, fn) in enumerate(CHARTS):
        root = fn()
        svg, w, h = render(root, title)
        stats.append((title, w, h))
        secs.append(f'<h2 id="f{i}">{html.escape(title)}</h2>'
                    f'<p class="cap">{html.escape(cap)}</p>'
                    f'<div class="card">{svg}</div>')
    rows = "".join(
        f'<tr><td class="id">{esc}</td><td class="t">{kind}</td><td class="t">{where}</td>'
        f'<td>{now}</td><td>{impact}</td><td>{fix}</td><td class="t">{line}</td></tr>'
        for esc, kind, where, now, impact, fix, line in GAPS)
    nav = "".join(f'<a href="#f{i}">图 {chr(65+i)}</a>' for i in range(len(CHARTS)))
    doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>全流程总树 + 完备性审计</title><style>{CSS}</style></head><body>
<header><h1>全流程总树（顺承 + 分叉）· 完备性审计</h1>
<div class="sub">你说得对：这几部分本来就是<b>前后顺序</b>，之前分开画只是被排版逼的（并排分开会把图撑爆）。
这一版改成<b>一条主线垂到底</b>：主线是顺承（完成 → 下一步），分叉才是并排。
<b>红框「！未处理」</b>= 代码里没有这条分支；<b>灰虚线「✕ 走不到」</b>= 写了但永远进不去。
图的编号和底下那张审计表一一对应，看图发现红框 → 去表里看影响和补法。</div>
<nav>{nav}<a href="#gaps">完备性审计表</a></nav></header><main>
<div class="legend">
  <span><i style="background:#3f4a58"></i><b>主线一步（顺承）</b></span>
  <span><i style="background:#fdf3e2;border:1px solid #b5791f"></i><b>判断口</b></span>
  <span><i style="background:#fff;border:1px solid #5a6b7c"></i><b>动作</b></span>
  <span><i style="background:#e9f3fa;border:1px solid #1f5f8b"></i><b>收尾</b></span>
  <span><i style="background:#fbeae7;border:1px solid #b3402f"></i><b>停手/放弃</b></span>
  <span><i style="background:#fdeceb;border:1px dashed #b3402f"></i><b>！未处理（缺口）</b></span>
  <span><i style="background:#f1f0eb;border:1px dashed #8d867a"></i><b>✕ 走不到（死路）</b></span>
</div>
<div class="warn"><b>图能看出什么</b>：如果一条路上某个判断口只有「是」的分支、没有「否」，
或者某个状态写到一半就断了（比如矿脉里「头层矿的天花板」），那格就是红框。
这次的用法是：<b>先对着图把缺口补完，再开实验</b>——因为缺口大多在真机里测不出来（要碰巧、要运气），
属于你之前说的「打补丁」。</div>
{''.join(secs)}

<h2 id="gaps">完备性审计表（18 条：15 个缺口 + 3 个死路）</h2>
<p class="cap">「类型」里 <b>缺口</b> = 代码里没这条分支；<b>死路</b> = 写了但进不去。
「行号」是 <code>agent/exp-craft/agent.py</code> 的位置，方便你让我改的时候点过去。</p>
<table><tr><th>编号</th><th>类型</th><th>在哪</th><th>现状（代码会怎么走）</th>
<th>影响</th><th>建议补法</th><th>行号</th></tr>{rows}</table>

<div class="warn"><b>我的判断（供你决定，不擅自动手）</b>：这 18 条里，真正会影响分数的只有 6 条 ——
<b>G1/G2/G16/G4</b>（矿脉完备性：头顶、天花板、脚下坠落）、<b>G7</b>（收口失败就整局没熔炉）、
<b>G11</b>（没台子直接放弃熔炼段）。其余 12 条是「会浪费步数」或「条件苛刻才触发」。
按你的规矩，我一条都没改；等你挑出要补的，我再给具体改法和验证方式。</div>

</main></body></html>"""
    doc = doc.replace('id="fX', 'id="f')
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/全流程总树与审计.html")
    out.write_text(doc, encoding="utf-8")
    print("OK", out, out.stat().st_size, "bytes")
    for t, w, h in stats:
        print(f"  {w:5.0f}x{h:5.0f}  {t}")


def esc(s):
    return html.escape(str(s), quote=True)


if __name__ == "__main__":
    main()
