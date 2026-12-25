# -*- coding: utf-8 -*-
"""设计先行门禁 · v2.5

为什么需要它
  基线里写得再清楚，只要生成会话可以直接打开 HTML，就会退回「组件库拼排」：
  统一顶栏 + 标题 + 组件块 + 深色 key 条 + 底栏，机检还全过。
  门禁把「先设计后排版」从建议变成一条可执行命令：
    1. 文章目录必须存在 设计说明.md，且每页写全
       信息形态 / 主视觉 / 主视觉来源 / 与近 3 篇是否重复 / 遮住文字还成立吗
    2. 封面主视觉母题与最近 3 篇不得重复（跨篇查重）
    3. 内页结构签名若全部相同 → 告警（同构拼排）

用法
  python -I tools/design_gate.py --article "<文章目录名>"
  python -I tools/design_gate.py --article "<文章目录名>" --recent 3

退出码 0 = 可进入渲染/审稿；1 = 设计先行没做，先补设计说明或换骨架。
"""
import argparse
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import bconfig  # noqa: E402

REQUIRED = ['信息形态', '主视觉', '主视觉来源', '与近 3 篇是否重复', '遮住文字还成立吗']

# 封面主视觉母题：按「看得见的组件」识别，命中多个就都报出来
MOTIFS = [
    (r'big-overlap', '巨号叠压'),
    (r'class="[^"]*\bcal\b', '日历'),
    (r'class="[^"]*\bstair\b', '台阶'),
    (r'class="[^"]*\bwaffle\b', '点阵'),
    (r'class="[^"]*\bratio-band\b', '比例带'),
    (r'class="[^"]*\bblk\b', '色块构成'),
    (r'class="[^"]*\bbands\b', '色带'),
    (r'class="[^"]*\bart\b', '插画'),
    (r'class="[^"]*\bchart-[a-z]+', '编辑图表'),
    (r'class="[^"]*\btimeline\b', '时间轴'),
]

# 内页结构签名：用于发现「五页同构拼排」
STRUCT_MARKS = ['blk', 'cal', 'stair', 'waffle', 'ratio-band', 'bands', 'chart-',
                'viz-', 'rows', 'cols', 'elist', 'card', 'dtable', 'ptable',
                'gate', 'grid2', 'feature', 'infoline', 'flowwrap', 'timeline']


def read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def html_files(html_dir):
    return sorted(glob.glob(os.path.join(html_dir, '*.html')))


def cover_html(htmls):
    for f in htmls:
        if os.path.basename(f).startswith('01'):
            return f
    return htmls[0] if htmls else None


def detect_motifs(text):
    out = []
    for pat, name in MOTIFS:
        if re.search(pat, text) and name not in out:
            out.append(name)
    return out


def structure_signature(text):
    marks = []
    for m in STRUCT_MARKS:
        if m.endswith('-'):
            if re.search(r'class="[^"]*\b' + re.escape(m), text):
                marks.append(m + '*')
        elif re.search(r'class="[^"]*\b' + re.escape(m) + r'\b', text):
            marks.append(m)
    return ','.join(sorted(marks))


def recent_articles(root, current, n):
    items = []
    if not os.path.isdir(root):
        return items
    for name in os.listdir(root):
        if name == current:
            continue
        html_dir = os.path.join(root, name, 'html')
        if not os.path.isdir(html_dir):
            continue
        htmls = html_files(html_dir)
        if not htmls:
            continue
        mtime = max(os.path.getmtime(f) for f in htmls)
        items.append((mtime, name, htmls))
    items.sort(key=lambda x: -x[0])
    return items[:n]


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument('--article', required=True, help='发布目录下的文章目录名')
    ap.add_argument('--sub', default=None, help='HTML 子目录（默认读 assets/配置.json）')
    ap.add_argument('--recent', type=int, default=3, help='与最近几篇做封面母题查重')
    args = ap.parse_args()

    html_dir = bconfig.resolve_article(args.article, args.sub or bconfig.load()['html子目录'])
    article_dir = os.path.dirname(html_dir)
    htmls = html_files(html_dir)
    if not htmls:
        print('✗ 没找到 HTML：%s' % html_dir)
        sys.exit(1)

    errors, warns = [], []

    # ---- 1 设计说明.md ----
    design_file = os.path.join(article_dir, '设计说明.md')
    if not os.path.isfile(design_file):
        errors.append('缺 设计说明.md —— 先复制 assets/设计说明-模板.md 到文章目录，每页写全三问再打开 HTML')
    else:
        text = read_text(design_file)
        sections = re.split(r'(?m)^##\s+', text)[1:]
        page_secs = [s for s in sections if re.match(r'P\d+', s)]
        if len(page_secs) < len(htmls):
            errors.append('设计说明只写了 %d 页，实际有 %d 页 HTML（每页一节 P1..Pn）'
                          % (len(page_secs), len(htmls)))
        for i, sec in enumerate(page_secs, 1):
            head = sec.splitlines()[0].strip()
            for field in REQUIRED:
                m = re.search(re.escape(field) + r'\s*[:：]\s*(.*)', sec)
                if not m or not m.group(1).strip() or m.group(1).strip().startswith('['):
                    errors.append('设计说明 P%d（%s）缺字段或仍是占位：%s' % (i, head, field))

    # ---- 2 封面主视觉母题 vs 最近 N 篇 ----
    root = bconfig.publish_root()
    target_cover = cover_html(htmls)
    target_motifs = detect_motifs(read_text(target_cover)) if target_cover else []
    print('本篇封面母题：%s' % ('、'.join(target_motifs) or '未识别（可能仍是普通图文排版）'))
    if not target_motifs:
        warns.append('封面未识别到独立主视觉母题（巨号/日历/色块/台阶/点阵/时间轴/插画…）—— '
                     '先确认是不是「标题 + 卡片」的普通图文排版')
    recent = recent_articles(root, args.article, max(0, args.recent))
    for mtime, name, rh in recent:
        rmotifs = detect_motifs(read_text(cover_html(rh)))
        print('近篇 %s 封面母题：%s' % (name, '、'.join(rmotifs) or '未识别'))
        dup = [x for x in target_motifs if x in rmotifs]
        if dup:
            errors.append('封面母题与近篇重复：%s 也用了「%s」（每篇要有自己的设计手法，换主视觉或换骨架）'
                          % (name, '、'.join(dup)))

    # ---- 3 内页同构拼排告警 ----
    inner = [f for f in htmls if not os.path.basename(f).startswith('01')]
    if len(inner) >= 2:
        sigs = [structure_signature(read_text(f)) for f in inner]
        if len(set(sigs)) == 1:
            warns.append('内页结构签名全部相同（%s）—— 同构拼排，读者第 3 页就知道后面长什么样；'
                         '换布局骨架而不是改颜色/加插画' % (sigs[0] or '空'))

    print('=' * 60)
    for w in warns:
        print('! ' + w)
    for e in errors:
        print('✗ ' + e)
    print('设计先行门禁：%s（%d 项不合格，%d 项告警）'
          % ('通过' if not errors else '不合格', len(errors), len(warns)))
    sys.exit(0 if not errors else 1)


if __name__ == '__main__':
    main()
