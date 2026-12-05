import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager

for name in ('Microsoft YaHei', 'SimHei', 'DengXian'):
    try:
        font_manager.findfont(name, fallback_to_default=False)
        plt.rcParams['font.sans-serif'] = [name]
        break
    except Exception:
        continue
plt.rcParams['axes.unicode_minus'] = False

FIG = r'E:\Competition\AI edgeless cup\B\figures'


def style(ax):
    ax.grid(axis='y', alpha=0.25)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)


# ① 直道 vs 分支
fig, ax = plt.subplots(figsize=(8.6, 5.2))
labels = ['一条直道挖到死', '鱼骨支线\n(每 40 格开 20 格)', '十字网\n(每 80 格四向)']
vals = [12462, 13340, 14200]
cols = ['#2e7d32', '#e67e22', '#c0392b']
b = ax.bar(labels, vals, color=cols, width=0.55)
for r, v in zip(b, vals):
    ax.text(r.get_x() + r.get_width() / 2, v + 150, f'{v:,}', ha='center', fontsize=12)
ax.set_ylim(0, 16500)
ax.set_ylabel('覆盖 1000 个新格要走的步数（推算）')
ax.set_title('同样覆盖 1000 个新格：分支只多走路，不多看格', fontsize=13)
ax.text(0.02, 0.97, '每格新看到 7 格是"视野常数"\n支线看到的新格和主线一样多\n多出来的是回头路 + 转向 + 卡住风险',
        transform=ax.transAxes, va='top', fontsize=9.5,
        bbox=dict(boxstyle='round,pad=0.4', fc='white', ec='#bbb'))
style(ax)
fig.tight_layout()
fig.savefig(os.path.join(FIG, 'panels', 'single-straight.png'), dpi=130)
plt.close(fig)

# ② 复杂度代价
fig, ax = plt.subplots(figsize=(8.6, 5.2))
cases = ['局17\n对不准 4578 行\n进矿脉 765 次', '局 pumz57ix\n补镐死循环 1220 次', '局5\ncraft 连发 2500 次']
waste = [4578, 5100, 2500]
b = ax.bar(cases, waste, color='#c0392b', width=0.5)
for r, v in zip(b, waste):
    ax.text(r.get_x() + r.get_width() / 2, v + 90, f'{v:,}', ha='center', fontsize=12)
ax.set_ylim(0, 6200)
ax.set_ylabel('单局被吃掉的步数 / 行数')
ax.set_title('复杂度真实代价：状态机出错白烧的步数（历史台账）', fontsize=13)
style(ax)
fig.tight_layout()
fig.savefig(os.path.join(FIG, 'panels', 'single-complexity.png'), dpi=130)
plt.close(fig)

# ③ 两棵树材料账
fig, ax = plt.subplots(figsize=(8.6, 5.2))
rows = [('木板（6 原木 = 24）', 15, 9), ('木棍（6 板 = 24）', 20, 4)]
for i, (label, used, left) in enumerate(rows):
    ax.barh(i, used, color='#c9a227', height=0.45, label='已用' if i == 0 else None)
    ax.barh(i, left, left=used, color='#2e7d32', height=0.45, label='剩余' if i == 0 else None)
    ax.text(used + left + 0.6, i, f'已用 {used} / 剩 {left}', va='center', fontsize=11)
ax.set_yticks([0, 1])
ax.set_yticklabels([r[0] for r in rows], fontsize=11)
ax.set_xlim(0, 34)
ax.set_xlabel('数量')
ax.set_title('两棵树（≈6 根原木）刚好够 7 把石镐', fontsize=13)
ax.legend(fontsize=9, loc='lower right')
ax.text(0.03, 0.60, '5 根原木 = 20 板：木棍需求正好 20，零余量\n6 根 = 24 板：剩 9 板 / 4 棍 → 有容错',
        transform=ax.transAxes, va='center', fontsize=9.5,
        bbox=dict(boxstyle='round,pad=0.4', fc='white', ec='#bbb'))
ax.grid(axis='x', alpha=0.25)
for s in ('top', 'right'):
    ax.spines[s].set_visible(False)
fig.tight_layout()
fig.savefig(os.path.join(FIG, 'panels', 'single-logs.png'), dpi=130)
plt.close(fig)

print('saved 3 single panels')
