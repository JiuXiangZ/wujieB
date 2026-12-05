import os

from PIL import Image, ImageOps

ROOT = r'E:\Competition\AI edgeless cup\B'
FIG = os.path.join(ROOT, 'figures')
OUT = os.path.join(FIG, 'panels')
os.makedirs(OUT, exist_ok=True)

L = (0.00, 0.505)
R = (0.495, 1.0)
T = (0.075, 0.545)
B = (0.545, 1.0)
TRIM = 12      # 从内侧边缘裁掉多少像素，去掉隔壁面板的残影
PAD = 14       # 四周补白边


def cut(im, xr, yr, name):
    w, h = im.size
    x0, x1 = int(w * xr[0]), int(w * xr[1])
    y0, y1 = int(h * yr[0]), int(h * yr[1])
    if xr[0] > 0.4:          # 右面板：从左边裁
        x0 += TRIM
    if xr[1] < 0.6:          # 左面板：从右边裁
        x1 -= TRIM
    if yr[0] > 0.4:          # 下排：从上面裁
        y0 += TRIM
    if yr[1] < 0.6:          # 上排：从下面裁
        y1 -= TRIM
    im2 = im.crop((x0, y0, x1, y1))
    im2 = ImageOps.expand(im2, border=PAD, fill='white')
    im2.save(os.path.join(OUT, name + '.png'))


jobs = [
    ('three-claims.png', 'claims-vein', L, T),
    ('three-claims.png', 'claims-straight', R, T),
    ('three-claims.png', 'claims-logs', L, B),
    ('three-claims.png', 'claims-complexity', R, B),

    ('three-answers.png', 'answers-7reads', L, T),
    ('three-answers.png', 'answers-buyprob', R, T),
    ('three-answers.png', 'answers-y52', L, B),
    ('three-answers.png', 'answers-ironlayer', R, B),

    ('iron-pickaxe-derivation.png', 'iron-density', L, T),
    ('iron-pickaxe-derivation.png', 'iron-measured', R, T),
    ('iron-pickaxe-derivation.png', 'iron-hitcurve', L, B),
    ('iron-pickaxe-derivation.png', 'iron-eff', R, B),

    ('picks-tradeoff.png', 'tradeoff-net', (0.0, 0.575), (0.10, 1.0)),
    ('picks-tradeoff.png', 'tradeoff-split', (0.565, 1.0), (0.10, 1.0)),

    ('picks-optimal.png', 'emp-scatter', (0.0, 0.345), (0.08, 1.0)),
    ('picks-optimal.png', 'emp-cover', (0.335, 0.675), (0.08, 1.0)),
    ('picks-optimal.png', 'emp-net', (0.665, 1.0), (0.08, 1.0)),
]

for src, name, xr, yr in jobs:
    im = Image.open(os.path.join(FIG, src)).convert('RGB')
    cut(im, xr, yr, name)
print('done', len(jobs), 'panels')
