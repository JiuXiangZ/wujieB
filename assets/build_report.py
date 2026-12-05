import base64
import os

ROOT = r'E:\Competition\AI edgeless cup\B'
FIG = os.path.join(ROOT, 'figures')


def b64(rel):
    with open(os.path.join(FIG, rel), 'rb') as f:
        return base64.b64encode(f.read()).decode()


def fig(rel, cap):
    return ('<figure><img src="data:image/png;base64,%s" alt="%s"><figcaption>%s</figcaption></figure>'
            % (b64(rel), cap, cap))


S = []
S.append(fig('panels/claims-vein.png', '图 1-1 · 一窝铁矿脉的块数分布（20 万次生成器复刻）：P(≥3 块)=99.7%'))

S.append(fig('panels/tradeoff-net.png', '图 2-1 · 期望得分 vs 把数：6~7 把见顶，8 把开始净降'))
S.append(fig('panels/tradeoff-split.png', '图 2-2 · 到手概率一直在涨，效率分一直在掉，8 把后掉得更快'))
S.append(fig('panels/iron-measured.png', '图 2-3 · 实测 52 局拿到 ≥3 块铁各自磨掉多少耐久（中位 176 点）'))

S.append(fig('panels/single-straight.png', '图 3-1 · 同样覆盖 1000 新格：直道 12,462 步 vs 鱼骨 13,340 / 十字 14,200'))
S.append(fig('panels/single-complexity.png', '图 3-2 · 复杂度真实代价：状态机出错白烧的步数（历史台账）'))

S.append(fig('panels/single-logs.png', '图 4-1 · 6 原木 = 24 板：木板剩 9、木棍剩 4；5 根则零余量'))

S.append(fig('panels/answers-buyprob.png', '图 5-1 · 概率的三种买法：石镐 22 步/百分点、天花板 26、多挖矿道 2,700'))

S.append(fig('panels/answers-7reads.png', '图 6-1 · 7 读数 / 六面去头顶 / 含头顶 三种口径的凑够率'))

S.append(fig('panels/answers-y52.png', '图 7-1 · 目标层越深，竖井步数线性上涨，密度却不涨'))
S.append(fig('panels/answers-ironlayer.png', '图 7-2 · 铁矿随深度的分布（seed44 实测分层，52 层那个 0 是单点波动）'))

S.append(fig('panels/iron-density.png', '图 8-1 · 实测密度：铁 0.65% 比煤 1.11% 还稀'))

S.append(fig('demo-overview.png', '图 9-1 · 全部 463 局实验总览：每局步数与结束原因分布'))

IMGS = '\n'.join(S)

html = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>B 赛道 · 数据证明合集</title>
<style>
 body{background:#0f1114;color:#e8e8e8;font-family:"Microsoft YaHei",sans-serif;margin:0 auto;padding:30px 40px;max-width:1240px;line-height:1.7}
 h1{font-size:26px;margin:0 0 4px;color:#fff}
 h2{font-size:19px;margin:36px 0 10px;color:#7fb3ff;border-bottom:1px solid #2a3038;padding-bottom:6px}
 h3{font-size:15px;color:#9aa;margin:22px 0 8px;font-weight:normal}
 .sub{color:#8b98a5;font-size:13px;margin-bottom:18px}
 table{border-collapse:collapse;margin:12px 0;font-size:14px;width:100%}
 td,th{border:1px solid #2f363f;padding:7px 12px;text-align:left;vertical-align:top}
 th{background:#1a1f26;color:#cfe3ff}
 .ok{color:#5ddc7a;font-weight:bold}
 .bad{color:#ff8a80}
 .warn{color:#ffb454}
 .box{background:#161a20;border-left:3px solid #3fb950;padding:12px 16px;border-radius:6px;margin:14px 0}
 .box.q{border-left-color:#7fb3ff}
 .box.w{border-left-color:#ffb454}
 code{background:#1b2129;padding:1px 6px;border-radius:4px;font-size:13px;color:#ffd479}
 figure{margin:16px 0 22px}
 img{width:100%;border-radius:8px;background:#fff;padding:8px;display:block}
 figcaption{font-size:12.5px;color:#8b98a5;margin-top:6px;text-align:center}
 .small{font-size:13px;color:#8b98a5}
</style></head><body>

<h1>B 赛道 · 数据证明合集</h1>
<div class="sub">2026-12-04 · 每个问题下面直接挂对应图；所有数字都能回放到文件（见文末索引）</div>

<h2>0 · 结论速览</h2>
<table>
<tr><th style="width:24%">问题</th><th style="width:32%">结论</th><th>关键数字</th></tr>
<tr><td>一处矿脉够不够</td><td class="ok">够，99.7%</td><td>一窝中位 6 块、平均 6.79、最大 13；只有 0.27% 的窝只有 2 块</td></tr>
<tr><td>备几把石镐</td><td class="ok">7 把</td><td>2.0 点/格 → 65.5 格/把 → 7 把 458 格；撞见 95.3%，到手 86.5%</td></tr>
<tr><td>一条直道 vs 分支</td><td class="ok">直道</td><td>每步视野恒定 7 格；覆盖 1000 新格 12,462 步 vs 13,340 / 14,200</td></tr>
<tr><td>两棵树够不够料</td><td class="ok">够</td><td>6 原木 = 24 板：板用 15 剩 9，棍用 20 剩 4；5 根零余量</td></tr>
<tr><td>不查头顶对不对</td><td class="ok">对（严格占优）</td><td>查到也不挖 → 收益 0；省约 458 步；沙砾死亡风险归零</td></tr>
<tr><td>7 向 vs 8 向</td><td>8 向多 1.6pp</td><td>每步 7 格 → 8 格；但"查了不挖"下拿不到</td></tr>
<tr><td>为什么 y=52</td><td class="ok">最浅的富集层</td><td>45 步/层 × 14 层 = 627 步；密度与深度无关；y&lt;11 被岩浆灌满</td></tr>
</table>

<h2>1 · 一处矿脉够不够</h2>
<div class="box q"><b>依据</b>：<code>run/probe-scan/vein_sim.py</code>（复刻 MC 1.11.2 <code>WorldGenMinable</code>，20 万次抽样）</div>
<p>一窝块数：2 块 0.27%、3 块 0.86%、4 块 11.7%、<b>6 块 26.3%</b>、<b>8 块 29.2%</b>、10 块 7.2%、13 块 0.14%。中位 6、平均 6.79。
<b>P(一窝 ≥3 块) = 99.7%</b>；6 面相邻能走遍整窝的占 88.1%。</p>
<p><span class="ok">结论</span>：撞见一窝之后凑够 3 块基本没悬念，瓶颈在"撞不撞见"。</p>
__S0__

<h2>2 · 该备几把石镐（7 把）</h2>
<div class="box q"><b>依据</b>：<code>world-ymh37kx3</code> 实测 132 格用 2 把（1.98 点/格）；石镐耐久 131；<code>steps.jsonl</code> 101 局统计</div>
<table>
<tr><th>把数</th><th>格数</th><th>扫过格数（7 格/步）</th><th>撞见</th><th>到手</th><th>效率分</th><th>期望得分</th></tr>
<tr><td>5</td><td>327</td><td>2,293</td><td>88.7%</td><td>80.5%</td><td>10.81</td><td>20.78</td></tr>
<tr><td class="ok">6</td><td>393</td><td>2,751</td><td>92.7%</td><td>84.1%</td><td>10.01</td><td class="ok">21.05（峰）</td></tr>
<tr><td class="ok">7</td><td class="ok">458</td><td class="ok">3,209</td><td class="ok">95.3%</td><td class="ok">86.5%</td><td>9.33</td><td>21.04</td></tr>
<tr><td>8</td><td>524</td><td>3,668</td><td>96.9%</td><td>88.0%</td><td>8.73</td><td class="bad">20.88 ↓</td></tr>
<tr><td>10</td><td>655</td><td>4,585</td><td>98.4%</td><td>89.6%</td><td>7.73</td><td>20.38</td></tr>
</table>
<p>90% 门槛只要 <b>346 格 = 5.3 把</b>；6~7 把见顶，<b>8 把开始净降</b>（效率掉得比概率快），所以 7 把取"平台顶 + 留余量"。</p>
__S1__

<h2>3 · 一条直道挖到死，比分支设计更优</h2>
<div class="box q"><b>依据</b>：每步视野恒定 7 格；矿道 81 步/格；历史故障台账</div>
<p>覆盖同样 1000 个新格：直道 <b>12,462 步</b>；鱼骨支线 13,340（+7%）；十字网 14,200（+14%）。支线新看到的格子和主线一样多，多出来的全是回头路和转向。</p>
<p>复杂度真实代价：局 17「对不准」4578 行 / 进矿脉 765 次；<code>pumz57ix</code> 补镐死循环 1220 次 ≈ 5100 步；局 5 craft 连发 2500 次。</p>
__S2__

<h2>4 · 两棵树（≈6 根原木）够不够料</h2>
<div class="box q"><b>依据</b>：一棵树≈3 根原木（<code>game-reference.md</code> §11）；材料账按 <code>NEED_LOGS=6 / STONE_PICKS_WANTED=7</code></div>
<table>
<tr><th>材料</th><th>总量</th><th>已用</th><th>剩余</th></tr>
<tr><td>木板（6 原木 = 24）</td><td>24</td><td>15</td><td class="ok">9</td></tr>
<tr><td>木棍（6 板 = 24）</td><td>24</td><td>20</td><td class="ok">4</td></tr>
</table>
<p>5 根原木=20 板时木棍需求正好 20，<b>零余量</b>，一次合成失败就断料 → 6 根是"刚好有容错"的最小值。</p>
__S3__

<h2>5 · 不查头顶（不查天花板）对不对</h2>
<div class="box q"><b>依据</b>：沙砾生成 <code>gravelSize=33 / gravelCount=8</code> → 一格是沙砾 1.37%，扣覆盖后 1.16%；<code>DailyProgress</code> 决策②</div>
<table>
<tr><th>项</th><th>查头顶</th><th>不查</th></tr>
<tr><td>产出</td><td><b>0</b>：查到也不挖（你的规则）</td><td>0</td></tr>
<tr><td>成本</td><td>每次 +1~2 步（抬头 + 回正），458 格约 458 步</td><td>0</td></tr>
<tr><td>风险</td><td>会把"头顶有矿"送进候选；<code>world-z7qkk_wj</code> 就出现过挖天花板（3 块 119 步）</td><td>0</td></tr>
</table>
<p><span class="ok">结论</span>：收益 0、成本正、风险正 → 不查是<b>严格占优</b>，不是权衡。</p>
__S4__

<h2>6 · 7 向和 8 向的最终概率差多少</h2>
<p>8 向 = 7 向 + 头顶一格。每步多看到 1 格：458 格 × 7 = 3,209（95.3%）vs × 8 = 3,668（96.9%），差 <b>+1.6 个百分点</b>。</p>
<p>但"头顶矿一律不挖"→ 看到也不去挖 → 这 1.6pp 拿不到，只剩一条没有下游动作的信息。所以 8 向在现规则下是纯成本（+458 步）。</p>
__S5__

<h2>7 · 为什么选 y=52</h2>
<div class="box q"><b>依据</b>：铁矿 y 0–64 均匀、y≥64 完全没有；y&lt;11 洞穴被岩浆灌满；竖井实测 45 步/层（627 步降到 52）</div>
<table>
<tr><th>目标层</th><th>竖井步数</th><th>铁矿密度</th><th>岩浆风险</th></tr>
<tr><td>y&gt;64</td><td>≈90 步</td><td class="bad">0</td><td>无</td></tr>
<tr><td class="ok">y=52</td><td class="ok">627 步（14 层）</td><td class="ok">与深度无关</td><td class="ok">离岩浆带 41 格</td></tr>
<tr><td>y=11</td><td>2,475 步（55 层）</td><td>与深度无关</td><td class="bad">洞穴被岩浆填充</td></tr>
</table>
__S6__

<h2>8 · 容易混的几个百分比</h2>
<table>
<tr><th>数字</th><th>含义</th><th>出处</th></tr>
<tr><td><b>99.7%</b></td><td>一窝里有 ≥3 块（进窝后能不能凑够）</td><td><code>vein_sim.py</code></td></tr>
<tr><td><b>95.3%</b></td><td>7 把挖 458 格时至少撞见一窝</td><td>本轮推导</td></tr>
<tr><td><b>86.5%</b></td><td>一路走到"背包里 3 块铁"的整链</td><td>95.3% × 90.8%</td></tr>
<tr><td>26 格</td><td>当年模拟里的"全查一窝"理论选项（99.7%），<b>你 11-12 已否决</b></td><td><code>DailyProgress</code> 决策③</td></tr>
</table>
__S7__

<h2>9 · 附：全部实验总览</h2>
<p>下面是 463 局本机实验的每局步数与结束原因分布，用来交代上面这些参数的样本背景。</p>
__S8__

<h2>10 · 数据与脚本索引</h2>
<table>
<tr><th>文件</th><th>内容</th></tr>
<tr><td><code>run/probe-scan/vein_sim.py</code></td><td>矿脉生成器复刻 + 块数/连通性（20 万次）</td></tr>
<tr><td><code>run/probe-scan/seven_read_sim.py</code></td><td>7 读数跟随模拟（凑够 3 块）</td></tr>
<tr><td><code>run/probe-scan/scan7_vs_8.py</code></td><td>7 向 vs 8 向 覆盖对比</td></tr>
<tr><td><code>archive/analyze_pickaxe.py</code> → <code>figures/pickaxe_stats.json</code></td><td>476 局 steps.jsonl 的石镐/铁矿统计</td></tr>
<tr><td><code>archive/plot_*.py</code> / <code>figures/make_panels.py</code></td><td>合成图与切图脚本</td></tr>
<tr><td><code>docs/game-reference.md</code> §14/§15</td><td>耐久 131、窝密度 0.95/千格、y 分布、沙砾概率</td></tr>
<tr><td><code>docs/DailyProgress.md</code> 决策①②③</td><td>扫描角度 60°、不挖天花板、矿脉找法</td></tr>
</table>

<p class="small" style="margin-top:26px">所有图内嵌 base64，离线可看。数字如与 <code>docs/</code> 旧口径冲突，以本页（2.0 点/格 / 7 格每步 / 458 格）为准。</p>

</body></html>"""

GROUPS = {0: [0], 1: [1, 2, 3], 2: [4, 5], 3: [6], 4: [7], 5: [8], 6: [9, 10], 7: [11], 8: [12]}
for sec, idxs in GROUPS.items():
    html = html.replace('__S%d__' % sec, '\n'.join(S[i] for i in idxs))

out = os.path.join(FIG, 'B赛道-数据证明合集.html')
with open(out, 'w', encoding='utf-8') as f:
    f.write(html)
print('saved', out, '%.0f KB' % (os.path.getsize(out) / 1024), 'figs', len(S))
