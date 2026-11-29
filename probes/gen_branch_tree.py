"""从 agent/exp-craft/agent.py 机械导出「全部分支结构」并生成自包含 HTML。

不手写任何分支：分支树、状态集合、阶段分派表、常量表全部由 ast / 正则从源码导出，
因此不存在"凭记忆补出来"的节点。主干语义树是人工映射（每节标注函数名与行号，可点回源码核对）。
"""
import ast
import html
import io
import json
import re
import sys
from pathlib import Path

SRC = Path("agent/exp-craft/agent.py")
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("run/branch-tree.html")

source = SRC.read_text(encoding="utf-8")
lines = source.splitlines()
tree = ast.parse(source)

counter = {"if": 0, "elif": 0, "else": 0, "for": 0, "while": 0, "try": 0, "with": 0,
           "return": 0, "stmt": 0}

STATE_VARS = {"phase", "tun_v2_stage", "pair_stage", "site_stage", "tbl_stage",
              "smelt_stage", "torch_stage", "dig_stage", "wide_stage"}

# ---------------------------------------------------------------- 工具
def esc(s):
    return html.escape(str(s), quote=True)


def flat(s, n=150):
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def cut(node):
    """节点首个语句的源码，一行展示。"""
    try:
        seg = ast.get_source_segment(source, node) or ""
    except Exception:
        seg = ""
    return flat(seg, 150)


# ---------------------------------------------------------------- 分支树
def build(nodes, depth=0):
    out = []
    for nd in nodes:
        if isinstance(nd, ast.If):
            out.append(build_if(nd, depth, first=True))
        elif isinstance(nd, ast.For):
            counter["for"] += 1
            out.append({
                "kind": "for", "line": nd.lineno,
                "head": f"for {ast.unparse(nd.target)} in {flat(ast.unparse(nd.iter), 90)}",
                "body": build(nd.body, depth + 1),
                "orelse": build(nd.orelse, depth + 1) if nd.orelse else [],
            })
        elif isinstance(nd, ast.While):
            counter["while"] += 1
            out.append({
                "kind": "while", "line": nd.lineno,
                "head": f"while {flat(ast.unparse(nd.test), 90)}",
                "body": build(nd.body, depth + 1),
                "orelse": build(nd.orelse, depth + 1) if nd.orelse else [],
            })
        elif isinstance(nd, ast.Try):
            counter["try"] += 1
            handlers = []
            for h in nd.handlers:
                t = ast.unparse(h.type) if h.type else "全部异常"
                handlers.append({"type": t, "body": build(h.body, depth + 1),
                                 "line": h.lineno})
            out.append({"kind": "try", "line": nd.lineno,
                        "head": "try",
                        "body": build(nd.body, depth + 1),
                        "handlers": handlers,
                        "orelse": build(nd.orelse, depth + 1) if nd.orelse else [],
                        "final": build(nd.finalbody, depth + 1) if nd.finalbody else []})
        elif isinstance(nd, ast.With):
            counter["with"] += 1
            out.append({"kind": "with", "line": nd.lineno,
                        "head": "with " + flat(", ".join(ast.unparse(i.context_expr) for i in nd.items), 80),
                        "body": build(nd.body, depth + 1)})
        elif isinstance(nd, ast.Return):
            counter["return"] += 1
            expr = flat(ast.unparse(nd.value), 120) if nd.value else "（直接返回）"
            out.append({"kind": "return", "line": nd.lineno, "head": expr})
        elif isinstance(nd, ast.Expr) and isinstance(nd.value, ast.Constant) \
                and isinstance(nd.value.value, str):
            continue          # 文档字符串不画成节点，避免噪声
        elif isinstance(nd, (ast.Break, ast.Continue, ast.Pass)):
            out.append({"kind": "stmt", "line": nd.lineno, "head": type(nd).__name__.lower()})
        elif isinstance(nd, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.Raise,
                             ast.Assert, ast.Delete)):
            counter["stmt"] += 1
            out.append({"kind": "stmt", "line": nd.lineno, "head": cut(nd)})
        else:
            # 嵌套函数/类等：当叶子展示
            out.append({"kind": "stmt", "line": getattr(nd, "lineno", 0),
                        "head": type(nd).__name__})
    return out


def build_if(nd, depth, first=True):
    """if / elif / else 链：elif 是 orelse 里连续的 ast.If。"""
    kind = "if" if first else "elif"
    counter[kind] += 1
    node = {
        "kind": kind, "line": nd.lineno,
        "head": flat(ast.unparse(nd.test), 150),
        "body": build(nd.body, depth + 1),
        "orelse": [],
    }
    for sub in nd.orelse:
        node["orelse"].append(build_if(sub, depth + 1, first=False)
                              if isinstance(sub, ast.If) else None)
    if any(s is None for s in node["orelse"]):
        counter["else"] += 1
        node["else"] = build(nd.orelse, depth + 1)
        node["orelse"] = [s for s in node["orelse"] if s is not None]
    return node


def count_nodes(n):
    if not isinstance(n, dict):
        return 0
    c = 1
    for k in ("body", "orelse", "handlers"):
        for ch in n.get(k, []) or []:
            c += count_nodes(ch)
    for k in ("else", "final"):
        if isinstance(n.get(k), list):
            for ch in n[k]:
                c += count_nodes(ch)
    return c


def render(n, depth=0):
    k = n["kind"]
    ln = n["line"]
    head = esc(n.get("head", ""))
    body = n.get("body") or []
    orelse = n.get("orelse") or []
    extra = n.get("else") or n.get("final") or []
    kids = len(body) + len(orelse) + len(extra) + (len(n.get("handlers") or []))
    if k in ("return", "stmt"):
        return (f'<li class="n {k}"><span class="tag">{k}</span>'
                f'<code class="h" title="{head}">{head}</code>'
                f'<a class="ln" href="#L{ln}" target="_blank">L{ln}</a></li>')
    label = {"if": "if", "elif": "elif", "for": "for", "while": "while",
             "try": "try", "with": "with"}[k]
    openattr = " open" if depth <= 0 else ""
    buf = [f'<li class="n {k}"><details{openattr}><summary>'
           f'<span class="tag">{label}</span>'
           f'<code class="h" title="{head}">{head}</code>'
           f'<a class="ln" href="#L{ln}" target="_blank">L{ln}</a>'
           f'<span class="cnt">{kids}</span></summary><ul>']
    for ch in body:
        buf.append(render(ch, depth + 1))
    for h in n.get("handlers") or []:
        buf.append(f'<li class="n except"><details><summary><span class="tag">except</span>'
                   f'<code class="h">{esc(h["type"])}</code>'
                   f'<a class="ln" href="#L{h["line"]}" target="_blank">L{h["line"]}</a>'
                   f'<span class="cnt">{len(h["body"])}</span></summary><ul>')
        for ch in h["body"]:
            buf.append(render(ch, depth + 1))
        buf.append('</ul></details></li>')
    for ch in orelse:
        buf.append(render(ch, depth + 1))
    if n.get("else"):
        buf.append('<li class="n else"><details><summary><span class="tag">else</span>'
                   '<span class="cnt">%d</span></summary><ul>' % len(n["else"]))
        for ch in n["else"]:
            buf.append(render(ch, depth + 1))
        buf.append('</ul></details></li>')
    if n.get("final"):
        buf.append('<li class="n else"><details><summary><span class="tag">finally</span>'
                   '<span class="cnt">%d</span></summary><ul>' % len(n["final"]))
        for ch in n["final"]:
            buf.append(render(ch, depth + 1))
        buf.append('</ul></details></li>')
    buf.append('</ul></details></li>')
    return "".join(buf)


functions = []
for node in tree.body:
    if isinstance(node, ast.FunctionDef):
        functions.append(("", node))
    elif isinstance(node, ast.ClassDef):
        for sub in node.body:
            if isinstance(sub, ast.FunctionDef):
                functions.append((node.name, sub))

fn_rows = []
for cls, fn in functions:
    body_tree = build(fn.body)
    n = sum(count_nodes(x) for x in body_tree)
    fn_rows.append({
        "cls": cls, "name": fn.name, "line": fn.lineno,
        "end": getattr(fn, "end_lineno", fn.lineno),
        "nodes": n, "body": body_tree,
        "args": ", ".join(a.arg for a in fn.args.args),
    })

# ---------------------------------------------------------------- 状态集合
states = {}
def note(var, val, line, is_write):
    states.setdefault(var, {}).setdefault(val, {"write": [], "test": []})
    states[var][val]["write" if is_write else "test"].append(line)


def attr_name(t):
    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
        return t.attr
    return None


for node in ast.walk(tree):
    if isinstance(node, ast.Assign):
        pairs = []
        if isinstance(node.targets[0], ast.Tuple) and isinstance(node.value, ast.Tuple):
            t = node.targets[0].elts
            v = node.value.elts
            for i in range(min(len(t), len(v))):
                pairs.append((t[i], v[i]))
        else:
            pairs.append((node.targets[0], node.value))
        for tgt, val in pairs:
            a = attr_name(tgt)
            # a = "S0" if cond else "S1" 这种条件赋值：两支都算「会被进入」
            vals = ([val.body, val.orelse] if isinstance(val, ast.IfExp) else [val])
            for vv in vals:
                if a in STATE_VARS and isinstance(vv, ast.Constant) and isinstance(vv.value, str):
                    note("self." + a, vv.value, node.lineno, True)
                if (isinstance(tgt, ast.Subscript) and isinstance(tgt.value, ast.Name)
                        and tgt.value.id == "v" and isinstance(tgt.slice, ast.Constant)
                        and tgt.slice.value == "stage"
                        and isinstance(vv, ast.Constant) and isinstance(vv.value, str)):
                    note('v["stage"]', vv.value, node.lineno, True)
    elif isinstance(node, ast.Dict):
        for k, val in zip(node.keys, node.values):
            if (isinstance(k, ast.Constant) and k.value == "stage"
                    and isinstance(val, ast.Constant) and isinstance(val.value, str)):
                note('v["stage"]', val.value, node.lineno, True)
    elif isinstance(node, ast.Compare):
        left = node.left
        a = attr_name(left)
        for op, comp in zip(node.ops, node.comparators):
            if a in STATE_VARS and isinstance(comp, ast.Constant) and isinstance(comp.value, str):
                note("self." + a, comp.value, node.lineno, False)
            # x in ("A", "B") / x not in (...)：集合判断同样算「被判断过」
            if a in STATE_VARS and isinstance(op, (ast.In, ast.NotIn)) \
                    and isinstance(comp, (ast.Tuple, ast.Set, ast.List)):
                for e in comp.elts:
                    if isinstance(e, ast.Constant) and isinstance(e.value, str):
                        note("self." + a, e.value, node.lineno, False)
            if (isinstance(left, ast.Subscript) and isinstance(left.value, ast.Name)
                    and left.value.id == "v" and isinstance(left.slice, ast.Constant)
                    and left.slice.value == "stage"
                    and isinstance(comp, ast.Constant) and isinstance(comp.value, str)):
                note('v["stage"]', comp.value, node.lineno, False)

# ---------------------------------------------------------------- 阶段分派表
dispatch = []
for node in ast.walk(tree):
    if isinstance(node, ast.Assign) and len(node.targets) == 1 \
            and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "handler":
        val = node.value
        # 形如 {"S0": self.s0, ...}[self.phase] —— 先剥掉下标，再取字典
        if isinstance(val, ast.Subscript):
            val = val.value
        if isinstance(val, ast.Dict):
            for k, v in zip(val.keys, val.values):
                if isinstance(k, ast.Constant):
                    dispatch.append((k.value, ast.unparse(v), node.lineno))

# 被 handler 分派到，等价于「这个阶段被判断过」
for ph, _fn, ln in dispatch:
    note("self.phase", ph, ln, False)

# 阶段还有一条间接入口：act() 里 self.phase = auto，auto 来自 auto_phase() 的 return 常量
for cls in tree.body:
    if isinstance(cls, ast.ClassDef) and cls.name == "Agent":
        for fn in cls.body:
            if isinstance(fn, ast.FunctionDef) and fn.name == "auto_phase":
                for r in ast.walk(fn):
                    if isinstance(r, ast.Return) and isinstance(r.value, ast.Constant) \
                            and isinstance(r.value.value, str):
                        note("self.phase", r.value.value, r.lineno, True)

# ---------------------------------------------------------------- 常量表
consts = []


def near_comment(ln):
    """取该常量行（或紧邻上方几行）的行尾注释，作为它的源码注释。"""
    row = lines[ln - 1] if 0 < ln <= len(lines) else ""
    if "#" in row:
        return row.split("#", 1)[1].strip()
    for back in (2, 3, 4):
        i = ln - back
        if i >= 0 and lines[i].lstrip().startswith("#"):
            return lines[i].lstrip().lstrip("#").strip()
    return ""
for node in tree.body:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 \
            and isinstance(node.targets[0], ast.Name) and node.targets[0].id.isupper():
        try:
            val = ast.literal_eval(node.value)
        except Exception:
            continue
        if isinstance(val, (int, float, str, tuple, set, frozenset, dict)):
            consts.append((node.targets[0].id, repr(val), node.lineno,
                           near_comment(node.lineno)))
for node in tree.body:
    if isinstance(node, ast.ClassDef) and node.name == "Agent":
        for sub in node.body:
            if isinstance(sub, ast.Assign) and len(sub.targets) == 1 \
                    and isinstance(sub.targets[0], ast.Name):
                name = sub.targets[0].id
                if not (name.isupper() or name.startswith("TUN_")):
                    continue
                try:
                    val = ast.literal_eval(sub.value)
                except Exception:
                    continue
                consts.append((name, repr(val)[:160], sub.lineno, ""))

# ---------------------------------------------------------------- HTML
total_lines = len(lines)
fn_total = len(fn_rows)
stats = dict(counter)

MAIN_TREE = """
<ul class="main">
<li class="n if"><details open><summary><span class="tag">每步入口</span><code class="h">Agent.act()  · 全agent唯一的每步函数</code><a class="ln" href="#L657">L657</a></summary><ul>
  <li class="n stmt"><span class="tag">1</span><code class="h">记账：step+1、石镐累计峰值 picks_peak、位置历史 pos_hist(8)、首次 spawn</code></li>
  <li class="n if"><details open><summary><span class="tag">if</span><code class="h">self.done</code><a class="ln" href="#L674">L674</a><span class="cnt">1</span></summary><ul>
     <li class="n return"><span class="tag">return</span><code class="h">NOOP（什么都不做）</code></li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">看门狗</span><code class="h">攻击中 或 phase==IRON → 不算空转；否则「动作与位置都没变」计数 ≥ STALL_MAX(40)</code><a class="ln" href="#L688">L688</a><span class="cnt">2</span></summary><ul>
     <li class="n elif"><code class="h">attacking 或 self.phase == "IRON"</code> → <code>stall = 0</code></li>
     <li class="n elif"><code class="h">上一动作与位置都没变</code> → <code>stall += 1</code></li>
     <li class="n else"><span class="tag">else</span> → <code>stall = 0</code></li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">if</span><code class="h">stall ≥ STALL_MAX（40 步静默空转）</code><a class="ln" href="#L697">L697</a><span class="cnt">1</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">打印现场 → 强制回 S0 → 右转 30°</code></li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">迷你规划层</span><code class="h">仅当 phase ∉ {DIG, PAIR, TABLE, IRON, TUNNEL, SMELT} 时调用 auto_phase()</code><a class="ln" href="#L709">L709</a><span class="cnt">2</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">返回新阶段名 → 切阶段；切到 DIG/PAIR 时重置 dig_steps / dig_probe 且 placed_table=False</code></li>
     <li class="n stmt"><span class="tag">注</span><code class="h">挖矿类阶段「自己管自己的退出」，规划层不插手</code></li></ul></details></li>
  <li class="n stmt"><span class="tag">2</span><code class="h">记 ever_hit（准心命中过木/叶）、table_pos（准心命中过工作台就记住坐标）</code></li>
  <li class="n if"><details open><summary><span class="tag">专注</span><code class="h">phase ∈ {S3, CLEAR, STAIR} 且 focus &gt; 0</code><a class="ln" href="#L732">L732</a><span class="cnt">3</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">屏蔽一切其他触发，只跑该阶段，直到动作完成</code></li>
     <li class="n elif"><code class="h">其它阶段</code> → <code>focus = 0</code></li>
     <li class="n else"><code class="h">phase ≠ LOOK</code> → <code>closeup = False</code>（贴脸补扫只在 LOOK 内保留一次）</li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">锁树</span><code class="h">active 阶段（S0/S1/NAV/LOOK/SWEEP）且 is_wood 且 step ≥ wood_cool_until</code><a class="ln" href="#L748">L748</a><span class="cnt">2</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">lock() → 记录树干坐标 → phase = S2</code></li>
     <li class="n elif"><code class="h">S0/S1 且准心是树叶 且 距离≤10 且 信标冷却=0</code> → <code>NAV</code>（把树叶当信标走过去）</li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">树叶挡脸</span><code class="h">phase ∈ {NAV, LOOK} 且 准心是树叶 且 距离 ≤ LEAF_NEAR(3.0)</code><a class="ln" href="#L760">L760</a><span class="cnt">1</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">转 CLEAR，focus = FOCUS_LOCK，先打掉树叶再看</code></li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">别跑丢</span><code class="h">走路类阶段 且 离出生点 &gt; LEASH(30m)</code><a class="ln" href="#L768">L768</a><span class="cnt">1</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">phase = RET（走回出生点）</code></li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">受阻</span><code class="h">phase ∈ WALK_PHASES 且 blocked() 且 不是「够得着的木头」</code><a class="ln" href="#L777">L777</a><span class="cnt">1</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">start_escape()：俯仰归零 → 贴脸实体？→ 挖台阶/交给模型；无实体 → 硬走 8 步</code></li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">瞎走</span><code class="h">phase == S1 且 连续 90 步准心无命中</code><a class="ln" href="#L784">L784</a><span class="cnt">1</span></summary><ul>
     <li class="n stmt"><span class="tag">动作</span><code class="h">转 SWEEP（三档扫描 仰30°/平/俯20°）</code></li></ul></details></li>
  <li class="n if"><details open><summary><span class="tag">分派</span><code class="h">handler[phase](observation) —— 22 个阶段，见「阶段分派表」</code><a class="ln" href="#L790">L790</a><span class="cnt">2</span></summary><ul>
     <li class="n return"><span class="tag">return</span><code class="h">该阶段的 8 整数动作</code></li>
     <li class="n try"><span class="tag">except</span><code class="h">任何异常 → 打印 → 回 S0 → 返回 NOOP（绝不让异常打死整局）</code></li></ul></details></li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">S0</span><code class="h">发现：s0() 问模型「有没有树 / 水平位置 x / 上平下 / 远近」</code><a class="ln" href="#L811">L811</a></summary><ul>
  <li class="n if"><code class="h">calls ≥ max_calls 或 asks ≥ max_asks</code> → 预算用尽 → <code>SWEEP</code> 本地三档扫描</li>
  <li class="n if"><code class="h">模型说「没树」</code> → 换下一个俯仰波段 + 右转 30°</li>
  <li class="n else"><code class="h">有树</code> → 由「画面偏移 x」算绝对方位 last_beam → 转过去往前走</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">S1</span><code class="h">靠近：s1() 边走边按绝对方位修方向</code><a class="ln" href="#L1050">L1050</a></summary><ul>
  <li class="n if"><code class="h">准心命中木头</code> → lock → <code>S2</code></li>
  <li class="n if"><code class="h">累计 ≥ 200 步</code> → <code>S0</code></li>
  <li class="n if"><details><summary><code class="h">复核窗口到（间隔自适应 30→20→15 步）且 calls 未用尽 且 复核&lt;REASK_MAX</code><a class="ln" href="#L1063">L1063</a></summary><ul>
     <li class="n if"><code class="h">模型说还有树</code> → 重置软上限、算方位；与上次方位差≤12° → 复核间隔缩短 10 步，否则回 8 步</li>
     <li class="n else"><code class="h">说没树</code> → 连续 2 次 → 右转 30° 换方向；只 1 次 → 换俯仰波段</li>
  </ul></details></li>
  <li class="n if"><code class="h">已走 ≥ 120 步</code> → <code>S0</code></li>
  <li class="n if"><code class="h">方位差 ≥ 2 格(30°)</code> → 先转身；否则边走边修</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">NAV / LOOK</span><code class="h">树叶信标导航 → 走到跟前 → 环视找树干</code><a class="ln" href="#L1110">L1110</a></summary><ul>
  <li class="n if"><code class="h">NAV：距信标 ≤ 2.5m</code> → <code>LOOK</code>；否则转向/前进</li>
  <li class="n if"><code class="h">LOOK：俯仰未到本波段</code> → 先调俯仰</li>
  <li class="n if"><code class="h">LOOK：本波段转满 24 步</code> → 下一波段；两波段都完 →
     <ul class="inline">
       <li>零命中且未补扫 → 贴脸仰视 60°/45° 再看</li>
       <li>贴太近丢失（命中过+走到过） → 后退 6 步重捕（≤2 次）</li>
       <li>零命中（全程没打到任何方块，说明距离估短） → 沿方位再推 10m（≤2 次）</li>
       <li>都不是 → <code>S0</code> + 信标冷却 60 步</li>
     </ul></li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">S2 / S3 / CLEAR / STAIR / JUMP / PICK</span><code class="h">对准 → 砍 → 清叶 → 削台阶 → 跳 → 捡</code><a class="ln" href="#L1169">L1169</a></summary><ul>
  <li class="n if"><code class="h">S2：命中木头且距离≤3.5</code> → <code>S3</code>（进入专注）；<code class="h">走 60 步仍够不到</code> → <code>S0</code>+冷却 40 步</li>
  <li class="n if"><code class="h">S3：原木 ≥ 5</code> → <code>CRAFT</code>；准心是近距树叶 → <code>CLEAR</code>；命中木头 → 连按攻击；滑开 → 20 步内重瞄；攻击≥90 步 → <code>PICK</code></li>
  <li class="n if"><code class="h">CLEAR：不是树叶 或 连击&gt;14</code> → 计一轮；清满 6 轮 → <code>S0</code>；否则 → <code>LOOK</code></li>
  <li class="n if"><code class="h">STAIR：贴脸实体且攻击&lt;40</code> → 连击；削完 → <code>JUMP</code>；<code class="h">JUMP：8 步后 y 净增≥1</code> → 回原阶段，否则右转 30°</li>
  <li class="n if"><code class="h">PICK：原木变多</code> → <code>S0</code>；40 步没捡到 → <code>S0</code>；距目标≤1.2m → 原地等</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">受阻 → ESCAPE</span><code class="h">卡住重分类 + 把决定权交给模型</code><a class="ln" href="#L1278">L1278</a></summary><ul>
  <li class="n if"><code class="h">blocked()：6 步位移 &lt; 0.15m 且连续 2 次</code></li>
  <li class="n if"><details><summary><code class="h">start_escape()：俯仰&gt;10° 先归零</code></summary><ul>
     <li class="n if"><code class="h">准心贴脸实体（≤0.8m）但 树在高处 且 挖台阶次数&lt;4</code> → <code>STAIR</code></li>
     <li class="n if"><code class="h">无实体障碍 且 硬走&lt;8 步</code> → 先硬走（可能是判定没抓到障碍）</li>
     <li class="n else">→ <code>ESCAPE</code> 问模型（固定 12 个动作 id 表）</li>
  </ul></details></li>
  <li class="n if"><code class="h">ESCAPE：calls 用尽 或 问过≥120 次</code> → 退化为本地右转 30°；否则解析模型 id（坏输出 → 2 左移兜底），id=9 连做 26 步、其余 8 步，做完记「有没有用」喂回下次</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">CRAFT</span><code class="h">合成/放置：craft() + next_craft() 按背包推依赖顺序</code><a class="ln" href="#L3412">L3412</a></summary><ul>
  <li class="n stmt"><span class="tag">顺序</span><code class="h">原木→木板→(工作台→放置)→木棍→木镐→木棍×12→石镐×2→熔炉→铁镐（自己推配方，不信 craftable 字段）</code></li>
  <li class="n if"><code class="h">冷却中</code> → NOOP（一次性动作绝不连发）</li>
  <li class="n if"><code class="h">计划为 None</code> → 有木镐缺圆石 → <code>PAIR</code>；石镐+缺矿 → <code>PAIR</code>；否则回 <code>S0</code> 砍树</li>
  <li class="n if"><code class="h">3x3 物品 且 环境没认这张台</code> → 先按坐标 aim 对准工作台；台子在熔炉正下方 → 再压低 15°（≤3 档）</li>
  <li class="n if"><code class="h">同一目标连败 6 次</code> → 放弃（木镐失败 → placed_table=False 重做台子）</li>
  <li class="n if"><code class="h">放置</code> → 低头 50°；准心是木/叶 → 右转 90° 换面；不可放 → 平移换格（≤3 次）</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">PAIR</span><code class="h">两格交界下挖（主挖矿路径）：dig_pair()</code><a class="ln" href="#L4311">L4311</a></summary><ul>
  <li class="n if"><code class="h">y ≤ 52</code> → 交接三步 HANDOFF_C/P/Y → <code>TUNNEL</code></li>
  <li class="n if"><code class="h">圆石够了 且 整轮刚跑完</code> → <code>CRAFT</code>（半挖状态不许退出）</li>
  <li class="n if"><code class="h">步数 &gt; 1400</code> → 停手记失败；无镐 → <code>CRAFT</code></li>
  <li class="n stmt"><span class="tag">子状态</span><code class="h">SITE → ALIGN → LOOK → MINE → CHECK → AIM_SIDE → MINE_SIDE → RESET → DROP（→ 回 LOOK，免对齐）</code></li>
  <li class="n if"><code class="h">SITE</code>：CENTER→PITCH→YAW→FACE（顺时针 4 方向）→HEAD→FEET→CLEAR→MOVE；某方向只被树叶挡着 → 记下，4 方向扫完回头清</li>
  <li class="n if"><code class="h">ALIGN 对齐失败</code> → 重来一轮（≤3 轮）→ 仍不行停手（绝不硬挖）</li>
  <li class="n if"><code class="h">CHECK 下方是 lava/water/空</code> → 停手；<code class="h">AIM_SIDE 挡路块 &gt; 4</code> → 停手</li>
  <li class="n if"><code class="h">DROP 两格都空却没下落</code> → 重新对齐（≤3 次）→ 停手</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">TUNNEL</span><code class="h">水平矿道 v2：tunnel_v2() 每格 7 个读数找铁</code><a class="ln" href="#L1728">L1728</a></summary><ul>
  <li class="n stmt"><span class="tag">子状态</span><code class="h">LEVEL → SCAN（9 项扫描序列 / 7 个有效读数）→ ORE_AIM → ORE_MINE 或 AIM_U → MINE_U → AIM_L → MINE_L → FLOOR → CENTER → ADVANCE；异常出口 BRANCH → RETREAT</code></li>
  <li class="n if"><code class="h">步数 &gt; 6000</code> → 停手</li>
  <li class="n if"><code class="h">矿脉进行中</code> → 交给 <code>vein_step</code></li>
  <li class="n if"><code class="h">火把支线未完成</code> → <code>torch_task</code></li>
  <li class="n if"><code class="h">背包实得铁 ≥3 且 最后那块矿在身边(≤5格)</code> → 收尾放熔炉 → 转 <code>SMELT</code></li>
  <li class="n if"><code class="h">扫描读到铁</code> → 非「脚下」优先；脚下矿次优先；本轮其它矿存为 pending</li>
  <li class="n if"><code class="h">地板核验失败</code> → <code>BRANCH</code>（+90°/−180°/−90° 依次试）→ <code>RETREAT</code>（沿来路退 3 格，≤4 轮）</li>
  <li class="n if"><code class="h">前进卡住 ≥3 步</code> → 清头格（沙土先换泥土）→ 清脚格 → 换回镐 → 再核地板（同一处 ≤12 次）</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">VEIN</span><code class="h">矿脉跟随：vein_step() 用户口述算法</code><a class="ln" href="#L2278">L2278</a></summary><ul>
  <li class="n if"><code class="h">背包实得 ≥3</code> → 收尾（CAP）</li>
  <li class="n if"><code class="h">MINE</code>：对准并破坏目标矿；脚下矿 → 不做两格空、直接进 b</li>
  <li class="n if"><code class="h">PARTNER</code>：破坏同列另一半 → 两格高，与原矿道相接</li>
  <li class="n if"><code class="h">FALL</code>：两格柱下方必须实心，否则停手</li>
  <li class="n if"><code class="h">COLLECT</code>：按世界轴走进空腔捡掉落（走不进去 → 直接核邻格）</li>
  <li class="n if"><code class="h">SCAN</code>：逐格核对邻格 —— 地板矿 → 先退一格再挖 → 核下方 → 进；普通矿 → 前移 → 破坏</li>
  <li class="n if"><code class="h">候选耗尽</code> → 改试本轮 pending 的其它矿 → 都没有才回矿道</li>
  <li class="n if"><code class="h">CAP</code>：最后矿在地板层 → CAP_LOW（不塞矿格）；否则走进矿格捡 → 退到规范站位 → CAP_PLACE（逐面校验法线落点）→ 核对 → 立刻转 <code>SMELT</code></li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">SMELT</span><code class="h">熔炼 → 3 锭 → 铁镐：smelt_task()</code><a class="ln" href="#L4824">L4824</a></summary><ul>
  <li class="n if"><code class="h">段内 &gt; 300 步</code> → 放弃</li>
  <li class="n if"><code class="h">每次熔炼后核对铁锭是否真的多出来</code>；连续 4 次无效 → 放弃</li>
  <li class="n stmt"><span class="tag">子状态</span><code class="h">AIM → (TABLE_PRE → FINDTABLE) → ORDER → BURN → STICK → TOCHK → (CHARCOAL → TORCH → TORCH_PLACE) → PICK → DONE</code></li>
  <li class="n if"><code class="h">AIM 对不准熔炉（&lt;12 步）</code> → 继续瞄</li>
  <li class="n if"><code class="h">背包有工作台</code> → 先放好（否则会被当燃料烧掉）；被上方熔炉擦挡 → 逐档压低 15°</li>
  <li class="n if"><code class="h">BURN：锭够 或 矿用完 或 燃料不够 200 tick</code> → STICK；否则发一次 craft[239]</li>
  <li class="n if"><code class="h">PICK：有铁镐</code> → DONE（主线完成）；锭&lt;3 或 棍&lt;2 → 放弃；台子在熔炉正下方 → 按绝对角压低后 aim（只信准心命中台子）</li>
  <li class="n if"><code class="h">TOCHK：有火把</code> → PICK；有煤 → TORCH；有原木 → CHARCOAL（烧木炭，物品名仍是 coal）；都没有 → 跳过火把</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">TABLE</span><code class="h">工作台事务：放下 → 合成 → 拆掉回收 → 复位（table_task）</code><a class="ln" href="#L5333">L5333</a></summary><ul>
  <li class="n if"><code class="h">ALIGN：残差 3 次不变</code> → 放弃事务；连续 3 次失败 → 本局不再放台子</li>
  <li class="n if"><code class="h">AIM：b 格同层有实体</code> → 先挖空；对不准 &gt;12 步 → 换另一侧</li>
  <li class="n if"><code class="h">VERIFY：背包工作台没减少</code> → 失败计数（≥3 放弃）</li>
  <li class="n if"><code class="h">BREAK：打 &gt;240 步仍不破</code> → 放弃拆卸但清掉「有台子」标记；否则拆完 → RESTORE</li>
  <li class="n if"><code class="h">RESTORE：20 步复位不了</code> → 不死磕，交给 PAIR 重新对齐</li>
</ul></details></li>

<li class="n if"><details><summary><span class="tag">其它</span><code class="h">IRON / WIDEN / DIG / SWEEP / RET / BACK</code><a class="ln" href="#L3197">L3197</a></summary><ul>
  <li class="n stmt"><span class="tag">IRON</span><code class="h">到目标深度的占位阶段：只打日志、发 NOOP（不静默空转）</code></li>
  <li class="n stmt"><span class="tag">DIG</span><code class="h">垂直下挖（存档）：EQUIP→CHECK→READ（lava/水/无实体→停手）→MINE→SETTLE</code></li>
  <li class="n stmt"><span class="tag">WIDEN</span><code class="h">1 格竖井挖宽成 2 格（存档）：aim→mine</code></li>
  <li class="n stmt"><span class="tag">SWEEP</span><code class="h">三档扫描：每档转 360°，三档无果 → S1 + 信标冷却</code></li>
  <li class="n stmt"><span class="tag">RET / BACK</span><code class="h">回出生点 / 后退重捕</code></li>
</ul></details></li>
</ul>
"""


def html_doc():
    parts = []
    parts.append("""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>无界探索 B 赛道 · agent.py 全分支结构树</title>
<style>
:root{--bg:#0f1115;--fg:#e6e6e6;--mut:#9aa4b2;--line:#2a2f3a;--if:#6ea8fe;--elif:#4dd4ac;
--else:#c0c0c0;--loop:#c792ea;--try:#ffb86c;--ret:#7bd88f;--stmt:#8b95a5;--acc:#ffd166}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 -apple-system,"Segoe UI",
"Microsoft YaHei",sans-serif}
header{position:sticky;top:0;z-index:9;background:#12151b;border-bottom:1px solid var(--line);
padding:12px 18px}
h1{font-size:17px;margin:0 0 6px}
.meta{color:var(--mut);font-size:12px}
.meta b{color:var(--acc)}
.bar{display:flex;gap:10px;flex-wrap:wrap;margin-top:8px;align-items:center}
button{background:#1b2130;color:#dfe6f3;border:1px solid #2f3748;border-radius:6px;
padding:5px 10px;cursor:pointer;font-size:12px}
button:hover{background:#243046}
input{background:#0b0e13;border:1px solid #2f3748;color:#dfe6f3;border-radius:6px;
padding:5px 9px;font-size:12px;width:220px}
main{padding:18px 22px 80px;max-width:1500px}
h2{font-size:15px;margin:26px 0 10px;padding-left:8px;border-left:3px solid var(--acc)}
h3{font-size:13px;color:var(--mut);margin:16px 0 6px;font-weight:600}
.note{background:#151a22;border:1px solid var(--line);border-radius:8px;padding:10px 12px;
color:#c6cede;font-size:12.5px}
ul{list-style:none;margin:0;padding-left:16px;border-left:1px dashed #262c38}
ul.main{margin-left:2px}
li{margin:2px 0}
li.n>details>summary{list-style:none;cursor:pointer;display:flex;gap:6px;align-items:baseline}
li.n>details>summary::-webkit-details-marker{display:none}
li.n>details>summary::before{content:"▸";color:#5b667a;font-size:10px}
li.n>details[open]>summary::before{content:"▾"}
.tag{font-size:10.5px;padding:0 5px;border-radius:4px;border:1px solid #2f3748;color:#aab4c4;
background:#161b24;flex:0 0 auto;letter-spacing:.3px}
.if>.details>summary .tag,.n.if>details>summary .tag{color:var(--if);border-color:#2b3f63}
.n.elif>details>summary .tag{color:var(--elif);border-color:#245044}
.n.else>details>summary .tag{color:var(--else)}
.n.for>details>summary .tag,.n.while>details>summary .tag{color:var(--loop);border-color:#453056}
.n.try>details>summary .tag,.n.except>details>summary .tag{color:var(--try);border-color:#5a4227}
.n.return .tag{color:var(--ret);border-color:#2b5238}
.n.stmt .tag{color:var(--stmt);border-color:#2a2f3a}
code.h{font-family:ui-monospace,Consolas,"Courier New",monospace;font-size:12.2px;
color:#e2e8f2;white-space:pre-wrap;word-break:break-word}
.n.return code.h{color:#a8e6bb}
.n.stmt code.h{color:#9aa4b2}
.cnt{font-size:10.5px;color:#6b7484;margin-left:8px}
a.ln{color:#5b667a;font-size:10.5px;text-decoration:none;flex:0 0 auto}
a.ln:hover{color:var(--acc)}
ul.inline{display:inline;border:0;padding-left:4px}
ul.inline>li{border:0;display:block;color:#c3ccdb;font-size:12.5px;margin:2px 0}
table{border-collapse:collapse;width:100%;font-size:12.5px;margin:6px 0 16px}
th,td{border-bottom:1px solid #202632;padding:5px 8px;text-align:left;vertical-align:top}
th{color:var(--mut);font-weight:600;background:#141922}
td code{font-family:ui-monospace,Consolas,monospace;color:#cfe0ff;font-size:12px}
.fnlist{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 14px}
.fnlist a{color:#9fc3ff;text-decoration:none;font-size:12px;border:1px solid #2a3purple;
border:1px solid #2a3345;border-radius:5px;padding:2px 7px;background:#141a24}
.fnlist a:hover{background:#1c2433}
.hide-stmt .n.stmt{display:none}
mark{background:#3a2d12;color:#ffd98a}
</style></head><body>
<header>
<h1>无界探索 B 赛道 · <code>agent/exp-craft/agent.py</code> 全分支结构树</h1>
<div class="meta">源码 <b>@LINES@</b> 行 · <b>@FNS@</b> 个函数 · 分支节点
<b>@BNODES@</b> 个（if @IF@ / elif @ELIF@ / else @ELSE@ / for @FOR@ / while @WHILE@ / try @TRY@
/ return @RET@ / 普通语句 @STMT@）
· 本页全部由 AST 从源码机械导出，未手写分支</div>
<div class="bar">
<button onclick="document.querySelectorAll('details').forEach(d=>d.open=true)">展开全部</button>
<button onclick="document.querySelectorAll('details').forEach(d=>d.open=false)">折叠全部</button>
<button onclick="document.body.classList.toggle('hide-stmt')">显示/隐藏普通语句</button>
<input id="q" placeholder="过滤函数名 / 条件关键字…" oninput="filt(this.value)">
<span class="meta" id="hit"></span>
</div>
</header><main>
<div class="note"><b>怎么读这张图</b>：每个方块 = 一个分支节点，标了标签（if/elif/else/for/while/try/except/return）
和源码行号 <code>L###</code>（点开可在编辑器里跳到那一行，VS Code 里 <code>agent.py:657</code> 这种写法也能直接跳）。
<code>▸</code> 可展开。<b>第一部分</b>是「运行时主干树」（人工映射，每个节点都标了它来自哪个函数、哪一行，可逐条回源码核对）；
<b>第二部分</b>是阶段分派表与子状态集合（自动提取，防止漏项）；<b>第三部分</b>是逐个函数的完整分支树（自动提取，零改写）。</div>
""")
    head = parts[0]
    for k, v in (("@LINES@", total_lines), ("@FNS@", fn_total),
                 ("@BNODES@", stats["if"] + stats["elif"] + stats["else"] + stats["for"]
                  + stats["while"] + stats["try"]),
                 ("@IF@", stats["if"]), ("@ELIF@", stats["elif"]), ("@ELSE@", stats["else"]),
                 ("@FOR@", stats["for"]), ("@WHILE@", stats["while"]), ("@TRY@", stats["try"]),
                 ("@RET@", stats["return"]), ("@STMT@", stats["stmt"])):
        head = head.replace(k, str(v))
    parts[0] = head

    parts.append('<h2>一 · 运行时主干树（从 act() 往下，人工映射 + 行号可核）</h2>')
    parts.append(MAIN_TREE)

    parts.append('<h2>二 · 阶段分派表（自动从 handler 字典提取）</h2>')
    parts.append('<table><tr><th>阶段</th><th>处理函数</th><th>定义行</th></tr>')
    for ph, fn, ln in dispatch:
        anchor = ""
        for r in fn_rows:
            if r["name"] == fn.replace("self.", "").strip():
                anchor = f'<a class="ln" href="#L{r["line"]}">L{r["line"]}</a>'
                break
        parts.append(f'<tr><td><code>{esc(ph)}</code></td><td><code>{esc(fn)}</code></td>'
                     f'<td>{anchor}</td></tr>')
    parts.append('</table>')

    parts.append('<h2>三 · 子状态集合（自动提取：赋值处 / 判断处）</h2>')
    parts.append('<div class="note">一个状态机里有几个状态、哪些是"只被赋值却没有任何分支读它"、'
                 '哪些是"有分支判断却永远不会被赋值"，这张表一眼就能看出来。行号为源码行。'
                 '<br><b>判据</b>：<code>= "X"</code>（含条件赋值两支）记入赋值处；'
                 '<code>== / != / in / not in</code> 以及 <code>handler[phase]</code> 分派记入判断处。'
                 '<br><b>两道警告</b>：<code>无赋值</code>= 这个状态的代码块永远进不去（死状态）；'
                 '<code>只写</code>= 状态会被设置，但没有任何分支读它（设置了却没影响流程）。</div>')
    for var in sorted(states):
        rows = sorted(states[var].items(), key=lambda kv: (not kv[1]["write"], kv[0]))
        parts.append(f'<h3>{esc(var)} —— {len(rows)} 个状态</h3>')
        parts.append('<table><tr><th>状态</th><th>赋值处（说明它真的会被进入）</th>'
                     '<th>判断处</th></tr>')
        for val, info in rows:
            if info["write"]:
                w = ", ".join(f"L{x}" for x in sorted(info["write"]))
            else:
                w = '<b style="color:#ff8b8b">无赋值 → 永不进入（死状态）</b>'
            if info["test"]:
                t = ", ".join(f"L{x}" for x in sorted(info["test"]))
            else:
                t = '<b style="color:#ffd166">无判断（只写）</b>'
            parts.append(f'<tr><td><code>{esc(val)}</code></td><td>{w}</td><td>{t}</td></tr>')
        parts.append('</table>')

    parts.append('<h2>四 · 逐个函数的完整分支树（AST 自动导出）</h2>')
    parts.append('<div class="note">按源码顺序。函数默认折叠，点开看它内部的全部 if/elif/else/'
                 '循环/异常处理；<code>return</code> 一律显示（它是控制流），普通赋值语句可一键隐藏。</div>')
    parts.append('<div class="fnlist">')
    for i, r in enumerate(fn_rows):
        cls = f'{esc(r["cls"])}.' if r["cls"] else ""
        parts.append(f'<a href="#fn{i}">{cls}{esc(r["name"])}</a>')
    parts.append('</div>')

    for i, r in enumerate(fn_rows):
        cls = f'{esc(r["cls"])}.' if r["cls"] else ""
        parts.append(
            f'<h3 id="fn{i}">{cls}{esc(r["name"])}({esc(r["args"])}) '
            f'<span style="color:#5b667a;font-weight:400">L{r["line"]}–{r["end"]} · '
            f'{r["nodes"]} 节点</span></h3>')
        parts.append('<ul class="main">')
        for node in r["body"]:
            parts.append(render(node))
        parts.append('</ul>')

    parts.append('<h2>五 · 关键常量（自动提取，分支判据都靠它们）</h2>')
    parts.append('<table><tr><th>常量</th><th>值</th><th>行</th><th>源码注释</th></tr>')
    for name, val, ln, doc in consts:
        parts.append(f'<tr><td><code>{esc(name)}</code></td>'
                     f'<td><code>{esc(flat(val, 120))}</code></td><td>L{ln}</td>'
                     f'<td style="color:#8b95a5">{esc(flat(doc, 90))}</td></tr>')
    parts.append('</table>')

    parts.append("""</main><script>
function filt(q){
  q=q.trim();
  var fns=document.querySelectorAll('h3[id^=fn]');
  var hit=0;
  fns.forEach(function(h){
    var show=!q||h.textContent.indexOf(q)>=0;
    h.style.display=show?'':'none';
    var ul=h.nextElementSibling;
    var cur=ul;
    if(ul&&ul.tagName==='UL'){
      ul.style.display=show?'':'none';
      ul.querySelectorAll('details').forEach(function(d){
        if(!q){d.open=d.dataset.d0==='1';return;}
        var s=d.querySelector('summary');
        var m=s&&s.textContent.indexOf(q)>=0;
        d.open=!!m;
        if(m) d.querySelectorAll('details').forEach(function(x){x.open=true;});
      });
    }
    if(show&&q) hit++;
  });
  document.getElementById('hit').textContent=q?(hit+' 个函数匹配'):'';
}
document.querySelectorAll('details').forEach(function(d){d.dataset.d0=d.open?'1':'0';});
</script></body></html>""")
    return "".join(parts)


OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(html_doc(), encoding="utf-8")
print("OK", OUT, OUT.stat().st_size, "bytes")
print("functions", fn_total, "stats", json.dumps(stats, ensure_ascii=False))
print("dispatch", len(dispatch), "statevars", len(states),
      "consts", len(consts))
