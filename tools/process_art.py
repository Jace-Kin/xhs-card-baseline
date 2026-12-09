# -*- coding: utf-8 -*-
"""把 5 张 AI 插画统一调色到系列三色并裁切/缩放，供 html_v3 引用。

- 调色：把 AI 图的奶油底对齐到系列米白 #FBF7F1，橙/深蓝收敛到 #E5673C / #1E3A5F，
  保留明度层次（杂志调色/duotone 思路）。
- 输出到 art/v3/，按各页实际版面尺寸预缩放，控制文件体积。
"""
import os
from PIL import Image

import json
BASE = os.getcwd()
SRC = os.path.join(BASE, "art")
DST = os.path.join(BASE, "art", "processed")
os.makedirs(DST, exist_ok=True)

# 系列色阶（目标调色板）
SERIES = [
    (251, 247, 241),  # paper 米白
    (242, 234, 217),  # sand light
    (227, 215, 192),  # sand mid
    (196, 181, 156),  # sand deep
    (22, 40, 63),     # navy deep
    (30, 58, 95),     # navy 主色
    (46, 84, 128),    # navy mid
    (199, 78, 42),    # orange deep
    (229, 103, 60),   # orange 主色
    (240, 161, 131),  # orange light
    (255, 255, 255),  # white
    (196, 156, 134),  # skin
    (232, 190, 158),  # skin light
]


def dist(c1, c2):
    return (c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2


def remap(im, strength=1.0):
    """把每个像素映射到最近的系列色；浅色像素保持原亮度以免死板。"""
    q = im.convert("RGB").quantize(colors=28, method=Image.MEDIANCUT).convert("RGB")
    pal = q.getcolors(q.size[0] * q.size[1])
    mapping = {}
    for cnt, col in pal:
        best = min(SERIES, key=lambda s: dist(col, s))
        mapping[col] = best
    out = Image.new("RGB", im.size)
    src = im.convert("RGB")
    sdata = src.load()
    qd = q.load()
    odata = out.load()
    for y in range(im.size[1]):
        for x in range(im.size[0]):
            c = qd[x, y]
            t = mapping.get(c, (0, 0, 0))
            o = sdata[x, y]
            # 保留 22% 原始明暗，模拟印刷网点
            odata[x, y] = (
                int(o[0] * (1 - strength) + t[0] * strength),
                int(o[1] * (1 - strength) + t[1] * strength),
                int(o[2] * (1 - strength) + t[2] * strength),
            )
    return out


def snap_background(im, target=(251, 247, 241), tol=26):
    """把接近背景色的像素精确对齐到目标米白，使插画与纸面无缝。"""
    px = im.load()
    for y in range(im.size[1]):
        for x in range(im.size[0]):
            c = px[x, y]
            if abs(c[0] - target[0]) + abs(c[1] - target[1]) + abs(c[2] - target[2]) <= tol:
                px[x, y] = target
    return im


def flatten_light(im, target=(251, 247, 241)):
    """把 AI 生成的浅色底纹/纸纹压成纯米白：越接近纸色越彻底替换，
    边缘做软过渡，避免主体轮廓被啃。"""
    px = im.load()
    for y in range(im.size[1]):
        for x in range(im.size[0]):
            c = px[x, y]
            d = abs(c[0] - target[0]) + abs(c[1] - target[1]) + abs(c[2] - target[2])
            if d <= 46:
                px[x, y] = target
            elif d <= 78:
                k = (d - 46) / 32.0
                px[x, y] = (
                    int(target[0] + (c[0] - target[0]) * k),
                    int(target[1] + (c[1] - target[1]) * k),
                    int(target[2] + (c[2] - target[2]) * k),
                )
    return im


def content_bbox(im, bg=(251, 247, 241), tol=30):
    """找出非背景内容的外接框（用于裁掉多余奶油边）。"""
    px = im.load()
    w, h = im.size
    x0, y0, x1, y1 = w, h, 0, 0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            c = px[x, y]
            if abs(c[0] - bg[0]) + abs(c[1] - bg[1]) + abs(c[2] - bg[2]) > tol:
                if x < x0: x0 = x
                if x > x1: x1 = x
                if y < y0: y0 = y
                if y > y1: y1 = y
    if x1 <= x0 or y1 <= y0:
        return None
    pad = 6
    return (max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad))



def load_jobs():
    """从 art/jobs.json 读取任务表；没有配置则处理 art/ 下所有 png（统一缩到 980 宽）。"""
    cfg = os.path.join(SRC, "jobs.json")
    if os.path.exists(cfg):
        with open(cfg, encoding="utf-8") as f:
            data = json.load(f)
        return [(j["src"], j.get("out", j["src"]),
                 tuple(j["size"]) if j.get("size") else None,
                 j.get("autotrim", False),
                 tuple(j["frac"]) if j.get("frac") else None,
                 tuple(j["final_crop"]) if j.get("final_crop") else None)
                for j in data]
    jobs = []
    for name in sorted(os.listdir(SRC)):
        if name.lower().endswith(".png"):
            jobs.append((name, name, None, False, None, None))
    return jobs


def main():
    if not os.path.isdir(SRC):
        print("没有 art/ 目录，跳过插画处理")
        return
    for src_name, out_name, size, autotrim, frac, final_crop in load_jobs():
        path = os.path.join(SRC, src_name)
        if not os.path.exists(path):
            print("缺失：%s" % src_name)
            continue
        im = Image.open(path).convert("RGB")
        im = remap(im, strength=0.82)
        im = snap_background(im)
        im = flatten_light(im)
        if autotrim:
            bb = content_bbox(im)
            if bb:
                im = im.crop(bb)
        if frac:
            w, h = im.size
            im = im.crop((int(w * frac[0]), int(h * frac[1]),
                          int(w * frac[2]), int(h * frac[3])))
        if size:
            im = im.resize(size, Image.LANCZOS)
        elif im.width > 980:
            im = im.resize((980, round(im.height * 980 / im.width)), Image.LANCZOS)
        if final_crop:
            im = im.crop(final_crop)
        dst = os.path.join(DST, out_name)
        im.save(dst, optimize=True)
        print("%-26s %s -> %s  %d KB" % (src_name, im.size, out_name,
                                          os.path.getsize(dst) // 1024))


if __name__ == "__main__":
    main()
