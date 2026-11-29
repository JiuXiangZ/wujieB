"""零成本工具 · T10 路线图（2026-11-25 树阶段重写第 1 批）

从一局日志里抽出路线点，生成 SVG 路径图，并算两个指标：
  重复率 = 走过 ≥2 次的格数 / 走过格数        （目标 <20%）
  覆盖率 = 12 个扇区里走过几个 / 12            （目标 >70%）

日志格式（Agent 自己打的，见 agent.py 的 RouteLog）：
  [ROUTE] step=123 x=-6.50 y=66.00 z=242.50 点=37 格=280
  [ROUTE-SUM] step=400 路线点=50 走过格=390 重复率=12.3% 覆盖率=58.3%（扇区 7/12）…

用法：
  python probes/plot_route.py <日志文件> [输出.svg]
  不给输出就打到 <日志名>.route.svg

注：老那批日志（11-18 以前）只在个别行里打过坐标，**没有逐格位置**，所以画不出完整路线；
真正可用的路线图要等下一局真机（RouteLog 已接进 Agent，0 额外步数）。
"""
import math
import os
import re
import sys

ROUTE_RE = re.compile(r"\[ROUTE\]\s+step=(\d+)\s+x=(-?\d+\.?\d*)\s+y=(-?\d+\.?\d*)\s+z=(-?\d+\.?\d*)")
SUM_RE = re.compile(r"\[ROUTE-SUM\].*?重复率=([\d.]+)%.*?覆盖率=([\d.]+)%")
POS_RE = re.compile(r"pos=\((-?\d+\.?\d*),\s*(-?\d+\.?\d*),\s*(-?\d+\.?\d*)\)")


def parse_log(path):
    """返回 (路线点 [(step,x,y,z)], 汇总(重复率,覆盖率) 或 None)。"""
    points, summary = [], None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = ROUTE_RE.search(line)
            if m:
                points.append((int(m.group(1)), float(m.group(2)),
                               float(m.group(3)), float(m.group(4))))
                continue
            m = SUM_RE.search(line)
            if m:
                summary = (float(m.group(1)), float(m.group(2)))
    return points, summary


def metrics_from_points(points):
    """没有汇总行时，用路线点近似算重复率与覆盖率（粗，仅作参考）。"""
    cells = {}
    for _s, x, _y, z in points:
        key = (int(math.floor(x)), int(math.floor(z)))
        cells[key] = cells.get(key, 0) + 1
    if not cells:
        return 0.0, 0.0
    rep = sum(1 for v in cells.values() if v > 1) / float(len(cells))
    ox, oz = points[0][1], points[0][3]
    secs = set()
    for _s, x, _y, z in points:
        b = math.degrees(math.atan2(-(x - ox), z - oz)) % 360.0
        secs.add(int(b // 30) % 12)
    return rep, len(secs) / 12.0


def to_svg(points, summary=None, title="路线图", size=900, pad=70):
    if len(points) < 2:
        raise SystemExit("路线点不足 2 个，画不出图")
    xs = [p[1] for p in points]
    zs = [p[3] for p in points]
    x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
    span = max(x1 - x0, z1 - z0, 1.0)
    scale = (size - 2 * pad) / span

    def sx(x):
        return pad + (x - x0) * scale

    def sy(z):
        return pad + (z1 - z) * scale       # z 向上 = 北

    # summary 里的数字已经是百分数（日志原文如此），不要再乘 100
    if summary:
        rep_pct, cov_pct = summary
    else:
        r, c = metrics_from_points(points)
        rep_pct, cov_pct = r * 100.0, c * 100.0
    step0, step1 = points[0][0], points[-1][0]

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 {size} {size}" font-family="sans-serif">',
        f'<rect width="{size}" height="{size}" fill="#ffffff"/>',
        f'<text x="{pad}" y="{pad - 34}" font-size="22" fill="#111">{title}</text>',
        f'<text x="{pad}" y="{pad - 10}" font-size="14" fill="#555">'
        f'路线点 {len(points)} · step {step0}→{step1} · 范围 x[{x0:.0f},{x1:.0f}] z[{z0:.0f},{z1:.0f}]'
        f' · 比例 1 格 = {scale:.2f}px</text>',
        f'<rect x="{pad}" y="{pad}" width="{size - 2 * pad}" height="{size - 2 * pad}" '
        f'fill="none" stroke="#e5e7eb"/>',
    ]

    # 10 格网格
    gx = math.floor(x0 / 10.0) * 10
    while gx <= x1:
        parts.append(f'<line x1="{sx(gx):.1f}" y1="{pad}" x2="{sx(gx):.1f}" '
                     f'y2="{size - pad}" stroke="#f3f4f6"/>')
        gx += 10
    gz = math.floor(z0 / 10.0) * 10
    while gz <= z1:
        parts.append(f'<line x1="{pad}" y1="{sy(gz):.1f}" x2="{size - pad}" '
                     f'y2="{sy(gz):.1f}" stroke="#f3f4f6"/>')
        gz += 10

    d = " ".join(f"{sx(p[1]):.1f},{sy(p[3]):.1f}" for p in points)
    parts.append(f'<polyline points="{d}" fill="none" stroke="#2563eb" stroke-width="2.2" '
                 f'stroke-linejoin="round" opacity="0.85"/>')
    parts.append(f'<circle cx="{sx(points[0][1]):.1f}" cy="{sy(points[0][3]):.1f}" r="7" '
                 f'fill="#16a34a"/>')
    parts.append(f'<circle cx="{sx(points[-1][1]):.1f}" cy="{sy(points[-1][3]):.1f}" r="7" '
                 f'fill="#dc2626"/>')

    # 每 20 个点标一次步号，方便看“什么时候在原地转圈”
    for i, p in enumerate(points):
        if i % 20 == 0:
            parts.append(f'<text x="{sx(p[1]) + 6:.1f}" y="{sy(p[3]) - 6:.1f}" '
                         f'font-size="10" fill="#6b7280">{p[0]}</text>')

    good = rep_pct < 20.0 and cov_pct > 70.0
    color = "#16a34a" if good else "#dc2626"
    parts.append(f'<text x="{pad}" y="{size - pad + 28}" font-size="15" fill="{color}">'
                 f'重复率 {rep_pct:.1f}%（目标 &lt;20%）　'
                 f'扇区覆盖率 {cov_pct:.1f}%（目标 &gt;70%）　'
                 f'{"达标" if good else "未达标"}</text>')
    parts.append(f'<text x="{pad}" y="{size - pad + 48}" font-size="12" fill="#9ca3af">'
                 f'绿点=起点　红点=终点　数字=步号</text>')
    parts.append("</svg>")
    return "\n".join(parts), rep_pct, cov_pct


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    log = argv[1]
    out = argv[2] if len(argv) > 2 else os.path.splitext(log)[0] + ".route.svg"
    points, summary = parse_log(log)
    if not points:
        # 退一步：老日志里只有零星 pos=(x,z)（缺 y），也能画个大概
        pts = []
        with open(log, "r", encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                m = POS_RE.search(line)
                if m:
                    pts.append((i, float(m.group(1)), 0.0, float(m.group(3))))
        if len(pts) < 2:
            print(f"[路线图] {log} 里找不到路线点（没有 [ROUTE] 行，"
                  f"pos= 坐标也只有 {len(pts)} 个）—— 老日志没有逐格位置，画不出来")
            return 1
        points = pts
        print(f"[路线图] 没有 [ROUTE] 行，改用 {len(points)} 个 pos= 坐标（很稀疏，只能看个大概）")
    svg, rep_pct, cov_pct = to_svg(points, summary, title=f"路线图 · {os.path.basename(log)}")
    with open(out, "w", encoding="utf-8") as f:
        f.write(svg)
    print(f"[路线图] 路线点 {len(points)} 个 → {out}")
    print(f"[路线图] 重复率 {rep_pct:.1f}%（目标 <20%）、覆盖率 {cov_pct:.1f}%（目标 >70%）"
          f" → {'达标' if rep_pct < 20 and cov_pct > 70 else '未达标'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
