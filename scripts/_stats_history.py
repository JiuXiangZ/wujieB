# -*- coding: utf-8 -*-
"""全历史实验统计：分阶段看“结果指标”（达成率），全链路按代码版本看演进。

只读：扫 run/ 下全部世界目录的 result.json。
产出 submit/实验统计.html + run/_stats.json；补跑新局后重跑即可更新。
"""
import glob
import json
import math
import os
import statistics as st
from datetime import datetime

BASE = r"E:\Competition\AI edgeless cup\B"
RUN = os.path.join(BASE, "run")
OUT_HTML = os.path.join(BASE, "submit", "实验统计.html")
OUT_JSON = os.path.join(RUN, "_stats.json")

# (组名, 说明, 场景, 指标口径 goal=完成场景目标 / ran=正常跑完, 指标名)
GROUPS = [
    ("冒烟与短跑", "40 步冒烟、短程矿道空跑", ["tree-40-42", "iron-short-44"], "ran", "正常跑完"),
    ("树阶段·旧版批量", "重写前的批量基线（seed 42、6000 步）", ["tree-6000-42"], "goal", "完成木制五件"),
    ("树阶段·旧版回归", "旧流程木制全套回归对照", ["regress-craft-42"], "goal", "完成木制五件"),
    ("树阶段·新版", "重写后的树阶段（seed 46 专项）", ["tree-46"], "goal", "完成木制五件"),
    ("石器档", "空背包 → 木镐 → 圆石 → 石镐＋熔炉", ["stonefull-42", "stonefull-43", "stonefull-44"], "goal", "完成场景目标"),
    ("下挖与工作台", "预设木镐：两格交界下挖 → 放台 → 石镐＋熔炉", ["half-44"], "goal", "完成场景目标"),
    ("矿道与矿脉", "预设石镐＋熔炉：到 y=52 → 掘进 / 矿脉循环", ["iron-52-44", "iron-long-44", "vein-test-44"], "goal", "完成场景目标"),
    ("熔炼与支线", "预设到熔炉：熔 3 锭 → 铁镐 → 木炭 / 火把", ["smelt-a-44", "smelt-full-44", "smelt-iron-44"], "goal", "完成场景目标"),
    ("全链路", "空背包 → 铁镐", ["full-iron-44", "full-iron-46"], "goal", "拿到铁镐"),
]
SCEN2GROUP = {s: g for g in GROUPS for s in g[2]}

# ---- 1. 收集 ----
dirs = {}
for p in glob.glob(os.path.join(RUN, "**", "world-*"), recursive=True):
    if not os.path.isdir(p):
        continue
    name = os.path.basename(p)
    has = os.path.exists(os.path.join(p, "result.json"))
    if name not in dirs or (has and not dirs[name][1]):
        dirs[name] = (p, has)

rows, no_result = [], 0
for name, (path, _h) in sorted(dirs.items()):
    rp = os.path.join(path, "result.json")
    if not os.path.exists(rp):
        no_result += 1
        continue
    try:
        ep = json.load(open(rp, encoding="utf-8"))["episodes"][0]
    except Exception:
        no_result += 1
        continue
    sc, mt, api = ep.get("scenario") or {}, ep.get("metrics") or {}, ep.get("api") or {}
    done = [o.get("id") for o in (ep.get("objectives") or []) if o.get("completed")]
    mtime = os.path.getmtime(rp)
    rows.append({
        "world": name, "scen": sc.get("id") or "?", "seed": sc.get("world_seed"),
        "max_steps": sc.get("max_steps"), "done": done, "n_done": len(done),
        "status": ep.get("status"), "term": ep.get("termination"),
        "steps": mt.get("action_count") or 0, "deaths": mt.get("deaths") or 0,
        "sec": mt.get("execution_seconds") or 0,
        "tokens": api.get("tokens") or 0, "calls": api.get("calls") or 0,
        "fault": api.get("fault"), "mt": mtime,
        "success": bool(mt.get("task_success")) or ep.get("termination") == "tutorial_goals",
        "date": datetime.fromtimestamp(mtime).strftime("%m-%d"),
    })
rows.sort(key=lambda r: r["mt"])


def is_void(r):
    return bool(r["fault"]) or r["status"] not in ("completed", None)


def bucket(r):
    d = set(r["done"])
    if is_void(r):
        return "作废 / 运行故障"
    if "iron_pickaxe" in d:
        return "拿到铁镐"
    if "iron_ingot" in d:
        return "到铁锭（未成镐）"
    if "iron_ore" in d:
        return "到铁矿石"
    if "furnace" in d or "stone_pickaxe" in d:
        return "到石镐 / 熔炉"
    if "wooden_pickaxe" in d or "crafting_table" in d:
        return "只到木制"
    if r["n_done"] == 0:
        return "零里程碑"
    return "其它"


ORDER = ["拿到铁镐", "到铁锭（未成镐）", "到铁矿石", "到石镐 / 熔炉",
         "只到木制", "零里程碑", "作废 / 运行故障", "其它", "无结果（result.json 缺失）"]
COLORS = ["#c2410c", "#1f4e79", "#2c6396", "#3a78ab", "#4a8dc0",
          "#8ab0cf", "#94a3b8", "#cbd5e1", "#eef1f5"]
for r in rows:
    r["bucket"] = bucket(r)
counts = {k: 0 for k in ORDER}
for r in rows:
    counts[r["bucket"]] += 1
counts["无结果（result.json 缺失）"] = no_result
TOTAL = len(rows) + no_result


def fmt(n):
    return "{:,}".format(int(round(n)))


def med(v):
    v = [x for x in v if x]
    return fmt(st.median(v)) if v else "—"


def pct(a, b):
    return ("%.1f%%" % (100.0 * a / b)) if b else "—"


tot = {"dirs": len(dirs), "with_result": len(rows), "no_result": no_result,
       "steps": sum(r["steps"] for r in rows), "calls": sum(r["calls"] for r in rows),
       "tokens": sum(r["tokens"] for r in rows), "deaths": sum(r["deaths"] for r in rows)}

# ---- 2. 分组达成率 ----
gstat = {}
for gname, gdesc, scens, mode, metric in GROUPS:
    g = [r for r in rows if r["scen"] in scens]
    valid = [r for r in g if not is_void(r)]
    hit = [r for r in valid if (r["success"] if mode == "goal" else r["status"] == "completed")]
    gstat[gname] = {"n": len(g), "valid": len(valid), "hit": len(hit),
                    "rate": (100.0 * len(hit) / len(valid)) if valid else 0.0,
                    "metric": metric, "desc": gdesc,
                    "steps": [r["steps"] for r in g], "deaths": sum(r["deaths"] for r in g)}

# ---- 3. 全链路分版本 ----
full = [r for r in rows if r["scen"].startswith("full-iron")]
versions = [
    ("v1 · 14000 步", [r for r in full if (r["max_steps"] or 0) <= 14000]),
    ("v2 · 24000 步  seed 44", [r for r in full if (r["max_steps"] or 0) > 14000 and r["scen"].endswith("44")]),
    ("v3 · 换种子  seed 46", [r for r in full if r["scen"].endswith("46")]),
]
vpts = []
for name, g in versions:
    valid = [r for r in g if not is_void(r)]
    hit = [r for r in valid if r["success"]]
    vpts.append((name, len(g), len(valid), len(hit),
                 (100.0 * len(hit) / len(valid)) if valid else 0.0))
f_last = vpts[-1]
all_valid = sum(v[2] for v in vpts)
all_hit = sum(v[3] for v in vpts)

tree_old = [r for r in rows if r["scen"] in ("tree-6000-42", "regress-craft-42") and not is_void(r)]
tree_new = [r for r in rows if r["scen"] == "tree-46" and not is_void(r)]
t_old_log = 100.0 * sum(1 for r in tree_old if "log" in r["done"]) / max(len(tree_old), 1)
t_new_log = 100.0 * sum(1 for r in tree_new if "log" in r["done"]) / max(len(tree_new), 1)
t_old_wood = 100.0 * sum(1 for r in tree_old if "wooden_pickaxe" in r["done"]) / max(len(tree_old), 1)
t_new_wood = 100.0 * sum(1 for r in tree_new if "wooden_pickaxe" in r["done"]) / max(len(tree_new), 1)

json.dump({"total": tot, "buckets": counts,
           "groups": {k: {kk: v[kk] for kk in ("n", "valid", "hit", "rate")} for k, v in gstat.items()},
           "full_versions": vpts,
           "tree_before_after": {"old_n": len(tree_old), "new_n": len(tree_new),
                                 "old_wood": t_old_wood, "new_wood": t_new_wood,
                                 "old_log": t_old_log, "new_log": t_new_log}},
          open(OUT_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---- 4. 分阶段条形（变量＝达标率） ----
ROW_H, GAP, LBL_W, BAR_X, BAR_W = 34, 18, 250, 262, 450
bar_svg, y = [], 32
for gname, _d, _s, _m, _metric in GROUPS:
    if gname == "全链路":          # 全链路单独在第三节按版本分期，不混进阶段图
        continue
    s = gstat[gname]
    w = BAR_W * s["rate"] / 100.0
    if gname.startswith("树阶段·旧版") or gname == "冒烟与短跑":
        col = "#8ab0cf"
    else:
        col = "#c2410c" if gname in ("树阶段·新版", "全链路") else "#1f4e79"
    bar_svg.append('<text x="%d" y="%d" font-size="15" fill="#16202c" text-anchor="end">%s</text>'
                   % (LBL_W - 14, y, gname))
    bar_svg.append('<rect x="%d" y="%d" width="%d" height="%d" fill="#eef1f5"/>'
                   % (BAR_X, y - 22, BAR_W, ROW_H - 8))
    if w > 0:
        bar_svg.append('<rect x="%d" y="%d" width="%.1f" height="%d" fill="%s"/>'
                       % (BAR_X, y - 22, w, ROW_H - 8, col))
    bar_svg.append('<text x="%d" y="%d" font-size="13.5" fill="#16202c" font-weight="700">%.0f%%</text>'
                   % (BAR_X + max(w, 0) + 10, y, s["rate"]))
    bar_svg.append('<text x="%d" y="%d" font-size="12.5" fill="#64748b">%s｜%d / %d 有效局</text>'
                   % (BAR_X + max(w, 0) + 56, y, s["metric"], s["hit"], s["valid"]))
    y += ROW_H + GAP
bar_h = y + 12

# ---- 5. 饼图 ----
CX, CY, R, r = 190, 190, 150, 84
ang, pie = -90.0, []
for k, col in zip(ORDER, COLORS):
    v = counts.get(k, 0)
    if v <= 0:
        continue
    a2 = ang + 360.0 * v / TOTAL
    large = 1 if (a2 - ang) > 180 else 0
    x1, y1 = CX + R * math.cos(math.radians(ang)), CY + R * math.sin(math.radians(ang))
    x2, y2 = CX + R * math.cos(math.radians(a2)), CY + R * math.sin(math.radians(a2))
    x3, y3 = CX + r * math.cos(math.radians(a2)), CY + r * math.sin(math.radians(a2))
    x4, y4 = CX + r * math.cos(math.radians(ang)), CY + r * math.sin(math.radians(ang))
    pie.append('<path d="M%.1f,%.1f A%d,%d 0 %d 1 %.1f,%.1f L%.1f,%.1f A%d,%d 0 %d 0 %.1f,%.1f Z" '
               'fill="%s" stroke="#fff" stroke-width="2"/>'
               % (x1, y1, R, R, large, x2, y2, x3, y3, r, r, large, x4, y4, col))
    ang = a2
pie.append('<text x="%d" y="%d" font-size="30" font-weight="700" fill="#1f4e79" text-anchor="middle">%d</text>'
           % (CX, CY + 2, TOTAL))
pie.append('<text x="%d" y="%d" font-size="13" fill="#64748b" text-anchor="middle">局（含无结果）</text>'
           % (CX, CY + 26))

legend = "".join(
    "<tr><td style='width:16px'><span style='display:inline-block;width:12px;height:12px;"
    "background:%s;border:1px solid #e5e7eb'></span></td><td>%s</td>"
    "<td class='c'>%d</td><td class='c'>%s</td></tr>"
    % (col, k, counts.get(k, 0), pct(counts.get(k, 0), TOTAL))
    for k, col in zip(ORDER, COLORS))

# ---- 6. 全链路版本演进折线 ----
PW, PH, PL, PT = 880, 300, 70, 24


def px(i):
    return PL + (PW - PL - 110) * i / max(len(vpts) - 1, 1)


def py(v):
    return PT + (PH - PT - 56) * (1 - v / 100.0)


line = []
for gv in (0, 25, 50, 75, 100):
    line.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#eef1f5"/>'
                % (PL, py(gv), PW - 50, py(gv)))
    line.append('<text x="%d" y="%.1f" font-size="12" fill="#94a3b8" text-anchor="end">%d%%</text>'
                % (PL - 8, py(gv) + 4, gv))
pts = " ".join("%.1f,%.1f" % (px(i), py(v[4])) for i, v in enumerate(vpts))
line.append('<polyline points="%s" fill="none" stroke="#1f4e79" stroke-width="3"/>' % pts)
for i, v in enumerate(vpts):
    col = "#c2410c" if v[3] else "#1f4e79"
    line.append('<circle cx="%.1f" cy="%.1f" r="6" fill="%s"/>' % (px(i), py(v[4]), col))
    line.append('<text x="%.1f" y="%.1f" font-size="17" font-weight="700" fill="%s" '
                'text-anchor="middle">%.0f%%</text>' % (px(i), py(v[4]) - 15, col, v[4]))
    line.append('<text x="%.1f" y="%d" font-size="13" fill="#16202c" text-anchor="middle">%s</text>'
                % (px(i), PH + 8, v[0]))
    line.append('<text x="%.1f" y="%d" font-size="12" fill="#64748b" text-anchor="middle">%d 成功 / %d 有效（共 %d 局）</text>'
                % (px(i), PH + 28, v[3], v[2], v[1]))

# ---- 7. 树阶段前后 ----
BW, BH, BL, BT = 640, 250, 90, 26


def bx(i):
    return BL + 210 + i * 240


def by(v):
    return BT + (BH - BT - 46) * (1 - v / 100.0)


tree_svg = []
for gv in (0, 25, 50, 75, 100):
    tree_svg.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#eef1f5"/>'
                    % (BL, by(gv), BW - 30, by(gv)))
    tree_svg.append('<text x="%d" y="%.1f" font-size="12" fill="#94a3b8" text-anchor="end">%d%%</text>'
                    % (BL - 8, by(gv) + 4, gv))
tree_svg.append('<text x="%d" y="%d" font-size="13.5" fill="#64748b" text-anchor="middle">重写前（%d 局）</text>'
                % (bx(0), BH + 10, len(tree_old)))
tree_svg.append('<text x="%d" y="%d" font-size="13.5" fill="#c2410c" text-anchor="middle">重写后（%d 局）</text>'
                % (bx(1), BH + 10, len(tree_new)))
for vals, col, name in (([t_old_log, t_new_log], "#1f4e79", "砍到原木"),
                        ([t_old_wood, t_new_wood], "#c2410c", "做到木镐")):
    tree_svg.append('<polyline points="%.1f,%.1f %.1f,%.1f" fill="none" stroke="%s" stroke-width="3"/>'
                    % (bx(0), by(vals[0]), bx(1), by(vals[1]), col))
    for i, v in enumerate(vals):
        tree_svg.append('<circle cx="%.1f" cy="%.1f" r="6" fill="#fff" stroke="%s" stroke-width="3"/>'
                        % (bx(i), by(v), col))
        tree_svg.append('<text x="%.1f" y="%.1f" font-size="15" font-weight="700" fill="%s" '
                        'text-anchor="middle">%.0f%%</text>'
                        % (bx(i), by(v) - 14, col, v))
    tree_svg.append('<text x="%d" y="%d" font-size="13" fill="%s">● %s</text>'
                    % (BW - 190, BT + 14 + (16 if name == "做到木镐" else 0), col, name))

tr_scen = "".join(
    "<tr><td class='mono'>%s</td><td>%s</td><td class='c'>%d</td><td class='c'>%d</td>"
    "<td class='c'>%s</td><td class='c'>%d</td></tr>"
    % (scen, SCEN2GROUP[scen][0] if scen in SCEN2GROUP else "未归类",
       sum(1 for r in rows if r["scen"] == scen),
       sum(1 for r in rows if r["scen"] == scen and "iron_pickaxe" in r["done"]),
       med([r["steps"] for r in rows if r["scen"] == scen]),
       sum(r["deaths"] for r in rows if r["scen"] == scen))
    for scen in sorted({r["scen"] for r in rows},
                       key=lambda s: -sum(1 for r in rows if r["scen"] == s)))

html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>全历史实验统计 · 无界探索 B 赛道</title>
<style>
 body{margin:0;background:#fff;color:#16202c;font-family:"Microsoft YaHei","PingFang SC","Segoe UI",sans-serif;line-height:1.8;font-size:15.5px}
 .wrap{max-width:1080px;margin:0 auto;padding:64px 40px 90px}
 h1{font-size:34px;margin:0 0 8px;letter-spacing:.5px}
 .sub{color:#64748b;font-size:14px;margin-bottom:22px}
 .hero{border:1px solid #e5e7eb;border-left:4px solid #c2410c;border-radius:3px;padding:20px 24px;margin:22px 0 8px;background:#fbfcfd}
 .hero .t{font-size:13px;color:#c2410c;letter-spacing:1px;font-weight:700}
 .hero .big{font-size:30px;font-weight:700;color:#1f4e79;line-height:1.3;margin-top:4px}
 .hero .d{font-size:13.5px;color:#64748b}
 .nums{display:grid;grid-template-columns:repeat(4,1fr);border-top:2px solid #16202c;border-bottom:1px solid #e5e7eb;padding:22px 0;margin:20px 0 26px}
 .num{padding:0 24px;border-left:1px solid #e5e7eb}.num:first-child{border-left:none;padding-left:0}
 .num .n{font-size:25px;font-weight:700;color:#1f4e79;line-height:1.25}
 .num .l{font-size:13px;color:#64748b;margin-top:4px}
 h2{font-size:19px;margin:36px 0 10px;padding-left:11px;border-left:3px solid #c2410c}
 table{width:100%%;border-collapse:collapse;font-size:14px;margin:10px 0}
 th{text-align:left;background:#eef4fa;color:#1f4e79;padding:10px 12px;border-bottom:1px solid #d7e3ee;font-weight:700;white-space:nowrap}
 td{padding:10px 12px;border-bottom:1px solid #e5e7eb;vertical-align:top}
 td.c,th.c{text-align:center}.mono{font-family:Consolas,monospace;font-size:13px}
 .note{font-size:13px;color:#64748b;margin-top:10px}
 .legend td{border-bottom:1px solid #eef1f5;padding:7px 10px}
 .two{display:flex;gap:28px;align-items:flex-start;flex-wrap:wrap}
</style></head><body><div class="wrap">
<h1>全历史实验统计</h1>
<div class="sub">口径：扫 run/ 下全部世界目录的 result.json；分阶段看“阶段目标达成率”，全链路按代码版本分期。作废局（平台限流 / 代理故障）不计入分母。</div>

<div class="hero">
  <div class="t">最终代码成绩（全链路 · 换种子 seed 46 · 末轮）</div>
  <div class="big">%d / %d 局拿到铁镐　＝　有效局 %s</div>
  <div class="d">该轮共 %d 局，其中 %d 局作废不计入分母；全链路三期合计 %d 成功 / %d 有效局。</div>
</div>

<div class="nums">
  <div class="num"><div class="n">%s</div><div class="l">世界目录（去重）</div></div>
  <div class="num"><div class="n">%s</div><div class="l">有 result.json 的局</div></div>
  <div class="num"><div class="n">%s</div><div class="l">累计环境步数</div></div>
  <div class="num"><div class="n">%s</div><div class="l">累计模型调用</div></div>
</div>

<h2>一、分阶段达标率（变量＝结果指标）</h2>
<svg width="1010" height="%d" viewBox="0 0 1010 %d">%s</svg>
<p class="note">每条是一个阶段的“目标达成率”，分母只算有效局；树阶段旧版 → 新版由浅蓝变橙红。全链路单独放在第三节按代码版本分期。</p>

<h2>二、全局结局（%d 局，含全部历史版本）</h2>
<div class="two">
<svg width="380" height="380" viewBox="0 0 380 380">%s</svg>
<table class="legend">
<tr><th></th><th>结局</th><th class="c">局数</th><th class="c">占比</th></tr>
%s
</table>
</div>
<p class="note">此图只说明“全项目投入产出”；「零里程碑」%d 局里绝大部分是树阶段重写前的旧版基线，不代表现行代码。</p>

<h2>三、全链路成功率：按代码版本分期</h2>
<svg width="960" height="350" viewBox="0 0 960 350">%s</svg>
<p class="note">不同版本不混算：v1 是早期 14000 步、树阶段还有脱困死循环；v2 修完六类缺陷后首批量产；v3 换种子验证泛化。作废局剔除在分母之外。</p>

<h2>四、树阶段重写前后</h2>
<svg width="700" height="300" viewBox="0 0 700 300">%s</svg>
<p class="note">重写前 %d 局（seed 42、6000 步旧批量＋回归），重写后 %d 局（seed 46 专项）；纵轴为该组内达成对应里程碑的局数占比。</p>

<h2>五、场景明细</h2>
<table>
<tr><th>场景 id</th><th>所属阶段</th><th class="c">局数</th><th class="c">铁镐</th><th class="c">中位步数</th><th class="c">死亡</th></tr>
%s
</table>
</div></body></html>
""" % (
    f_last[3], f_last[2], pct(f_last[3], f_last[2]), f_last[1], f_last[1] - f_last[2],
    all_hit, all_valid,
    fmt(tot["dirs"]), fmt(tot["with_result"]), fmt(tot["steps"]), fmt(tot["calls"]),
    bar_h, bar_h, "".join(bar_svg),
    TOTAL, "".join(pie), legend, counts["零里程碑"],
    "".join(line), "".join(tree_svg), len(tree_old), len(tree_new), tr_scen,
)
open(OUT_HTML, "w", encoding="utf-8").write(html)
print("versions:", [(v[0], v[1], v[2], v[3], round(v[4], 1)) for v in vpts])
for k, v in gstat.items():
    print("  %-14s %.0f%% (%d/%d)" % (k, v["rate"], v["hit"], v["valid"]))
