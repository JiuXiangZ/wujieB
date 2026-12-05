# -*- coding: utf-8 -*-
"""把 11 张配图的渲染结果复制到 submit/figs/ 并裁掉四周空白。"""
import os
from PIL import Image

A = r"E:\Competition\AI edgeless cup\B\.dsh-vision-router\artifacts"
OUT = r"E:\Competition\AI edgeless cup\B\submit\figs"
os.makedirs(OUT, exist_ok=True)

MAP = [
    ("submit-fig-411---.html-2cc76daa-shot-1660x720-fullpage.png", "fig-4.1.1-五层划分.png"),
    ("submit-fig-412-----.html-2e243a8b-shot-1660x720-fullpage.png", "fig-4.1.2-共享地图.png"),
    ("submit-fig-422-W2--.html-e4a1d5b8-shot-1660x720-fullpage.png", "fig-4.2.2-树阶段三模块.png"),
    ("submit-fig-432-----.html-6d088620-shot-1320x720-fullpage.png", "fig-4.3.2-两格交界流程.png"),
    ("submit-fig-441-----.html-ca4131dc-shot-1320x720-fullpage.png", "fig-4.4.1-石镐数量.png"),
    ("submit-fig-442-----.html-1b3e25c0-shot-940x720-fullpage.png", "fig-4.4.2-低头60度.png"),
    ("submit-fig-443-----.html-54071170-shot-940x720-fullpage.png", "fig-4.4.3-直道对比.png"),
    ("submit-fig-451-----.html-ffbf4328-shot-1320x720-fullpage.png", "fig-4.5.1-射线穿格.png"),
    ("submit-fig-462-----.html-c307db5b-shot-1020x720-fullpage.png", "fig-4.6.2-放置落点.png"),
    ("submit-fig-463-----.html-68f7e5c2-shot-1020x720-fullpage.png", "fig-4.6.3-燃料顺序.png"),
    ("submit-fig-472----.html-4f325bc6-shot-1000x720-fullpage.png", "fig-4.7.2-硬预算.png"),
]

def trim(path, dst, pad=24):
    im = Image.open(path).convert("RGB")
    w, h = im.size
    px = im.load()
    def dark(x, y):
        r, g, b = px[x, y]
        return r < 248 or g < 248 or b < 248
    top, bottom, left, right = h, -1, w, -1
    for y in range(h):
        for x in range(w):
            if dark(x, y):
                if y < top: top = y
                if y > bottom: bottom = y
                if x < left: left = x
                if x > right: right = x
    if bottom < 0:
        im.save(dst); return (w, h)
    box = (max(left - pad, 0), max(top - pad, 0),
           min(right + pad + 1, w), min(bottom + pad + 1, h))
    out = im.crop(box)
    out.save(dst)
    return out.size

for src, name in MAP:
    p = os.path.join(A, src)
    dst = os.path.join(OUT, name)
    if not os.path.exists(p):
        print("MISSING", src)
        continue
    size = trim(p, dst)
    print("%-34s -> %s  %dx%d" % (name, "ok", size[0], size[1]))
