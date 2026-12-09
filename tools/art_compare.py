# -*- coding: utf-8 -*-
"""配图查重：pHash 256 位汉明距离，判断新篇插画是否在复用旧篇。

用法：
    python -I tools/art_compare.py <新图目录> --ref <旧图目录> [--ref <旧图目录> ...]
    python -I tools/art_compare.py <目录>            # 不给 --ref 时比目录内两两

判定（05 设计先行规范 §7.5）：
    <40/256  疑似复用，直接否（exit 1）
    40-60    需目视确认（warn）
    >60      差异明显，可发布
"""
import argparse
import itertools
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

EXTS = {'.png', '.jpg', '.jpeg', '.webp'}
IMG_RE = re.compile(r'[\w\-.]+\.(?:png|jpe?g|webp)', re.I)
SIZE = 32          # 先缩到 32×32，再做 DCT，取左上 16×16 低频
HASH = 16


def _dct_matrix(n):
    k = np.arange(n).reshape(-1, 1)
    i = np.arange(n).reshape(1, -1)
    m = np.cos(np.pi * (2 * i + 1) * k / (2 * n)) * np.sqrt(2.0 / n)
    m[0, :] *= np.sqrt(0.5)
    return m


_DCT = _dct_matrix(SIZE)


def phash(path):
    with Image.open(path) as im:
        g = im.convert('L').resize((SIZE, SIZE), Image.LANCZOS)
    a = np.asarray(g, dtype=np.float64)
    low = (_DCT @ a @ _DCT.T)[:HASH, :HASH]
    med = np.median(low[1:, 1:])          # 去掉直流项再取中位数
    return (low > med).flatten()


def distance(a, b):
    return int(np.count_nonzero(a != b))


def used_names(art_dir):
    """art 同级所有 html* 目录里引用到的图片文件名；一个都没找到返回 None。

    旧篇常有多版 html（html / html_v2 / html_v3.1），取并集：
    只要历史上用过这张图，就应该参与查重。
    """
    parent = Path(art_dir).parent
    html_dirs = sorted(p for p in parent.glob('html*') if p.is_dir())
    names = set()
    for d in html_dirs:
        for p in d.glob('*.html'):
            names.update(m.group(0) for m in IMG_RE.finditer(p.read_text(encoding='utf-8')))
    return names or None


def collect(folder, only_used=True):
    root = Path(folder)
    if not root.is_dir():
        sys.exit('不是目录：%s' % root)
    used = used_names(root) if only_used else None
    files = sorted(p for p in root.iterdir() if p.suffix.lower() in EXTS)
    if used is not None:
        skipped = [p.name for p in files if p.name not in used]
        files = [p for p in files if p.name in used]
        if skipped:
            print('  跳过未被 HTML 引用：%s（--all 可关掉过滤）' % '、'.join(skipped))
    if not files:
        sys.exit('目录里没有可比较的图片：%s' % root)
    hashes = []
    for p in files:
        with Image.open(p) as im:
            w, h = im.size
        if min(w, h) < SIZE:
            print('  ! 跳过过小图片 %s（%dx%d）' % (p.name, w, h))
            continue
        hashes.append((p.name, phash(p)))
    return hashes


def pairs(new_items, ref_items, same_folder):
    if same_folder:
        return list(itertools.combinations(new_items, 2))
    return [(a, b) for a in new_items for b in ref_items]


def main():
    ap = argparse.ArgumentParser(description='配图 pHash 查重（256 位汉明距离）')
    ap.add_argument('new', help='新篇插画目录')
    ap.add_argument('--ref', action='append', default=[], help='旧篇插画目录，可多次给')
    ap.add_argument('--min-distance', type=int, default=40, help='低于此值判疑似复用（默认 40）')
    ap.add_argument('--warn-distance', type=int, default=60, help='低于此值需目视确认（默认 60）')
    ap.add_argument('--all', action='store_true', help='不过滤，比较目录内全部图片')
    args = ap.parse_args()

    only_used = not args.all
    new_items = collect(args.new, only_used)
    if args.ref:
        ref_items = []
        for d in args.ref:
            ref_items.extend(collect(d, only_used))
    else:
        ref_items = new_items
    same = not args.ref

    rows = []
    for a, b in pairs(new_items, ref_items, same):
        if same and a[0] >= b[0]:
            continue
        rows.append((distance(a[1], b[1]), a[0], b[0]))
    rows.sort()

    print('=' * 64)
    print('pHash 查重：%d 对（阈值 <%.0f 判复用，<%.0f 需目视）'
          % (len(rows), args.min_distance, args.warn_distance))
    bad = 0
    for d, x, y in rows:
        if d < args.min_distance:
            mark, bad = '[X] 疑似复用', bad + 1
        elif d < args.warn_distance:
            mark = '[~] 需目视'
        else:
            mark = '[ok]'
        print('  %s %3d/256  %s  vs  %s' % (mark, d, x, y))
    print('=' * 64)
    print('结论：%s（%d 对需处理）' % ('不通过' if bad else '通过', bad))
    sys.exit(0 if bad == 0 else 1)


if __name__ == '__main__':
    main()
