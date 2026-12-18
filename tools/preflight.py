# -*- coding: utf-8 -*-
"""文案机检 · 图卡与稿件共用的文字纪律

检查项（F 开头计入退出码，W 开头仅提示）
  F1 破折号         "—" 笔画数 ≤3，连用（——）≤1
  F2 英文直引号     " ' 出现即不合格（中文文本必须用 “ ” ‘ ’）
  F3 中文引号配对   “ ” 数量必须相等
  F4 禁用词         命中 assets/禁用词.txt 任意一条即不合格
  F5 句式配比       "不是…是…" ≤1 次；"官方" ≤2 次
  F6 半角标点混用   CJK 之间出现 , ; ! ? 即不合格
  F7 来源标注       每张信息卡必须带 .src / .fine / .note 之一
  F8 数字空格       数字与中文单位之间空格不一致（仅提示）
  F9 图面元标注     "按日期等比"等制图说明出现即不合格（v2.5）
  W1 单卡字数       封面 ≤240 字；信息卡 150-450 字（仅提示）

用法
  python -I preflight.py                      检查 CARD_DIRS 里登记的全部目录
  python -I preflight.py --card templates     只检查其中一处
  python -I preflight.py --stdin-draft < 稿件.md

安全检查目录的写法：只接受下面 CARD_DIRS 里写死的名字（argparse choices 校验），
程序不接受任何拼接进来的路径，因此不存在路径穿越面。
"""
import os
import re
import sys
import json
import argparse
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = Path(HERE).parent

sys.path.insert(0, HERE)
import bconfig  # noqa: E402  可移植配置：发布目录名 / 子目录约定

# 自动发现：基线文件夹下所有「直接子目录里含 .html」的目录都要检查。
# 不用登记、不用改代码——新建 制作中/15-xxx/ 就会自动纳入。
# 以 _ 开头的目录（_存档 / _预览）和输出目录（模板渲染*）跳过。
SKIP_PREFIX = ('_', '模板渲染')


def discover_card_dirs():
    out = []
    for name in sorted(os.listdir(BASE)):
        p = BASE / name
        if not p.is_dir() or name.startswith(SKIP_PREFIX):
            continue
        try:
            if any(f.endswith('.html') for f in os.listdir(p)):
                out.append(name)
        except OSError:
            continue
    return out


CARD_DIRS = discover_card_dirs()

BANNED_FILE = BASE / 'assets' / '禁用词.txt'

CJK = r'\u4e00-\u9fa5'
PUNCT_HALF = r',;!?'

# 名字校验统一走 bconfig.safe_name：只禁路径穿越，不禁中文标点与空格


def load_banned():
    """返回 [(词, 级别, 匹配方式, 值)]。

    文件格式 `级别|词`，级别取 禁 / 慎 / 提；不带 `|` 的按「禁」处理。
    `re:` 前缀表示正则，其余按字面包含。
    """
    items = []
    if not BANNED_FILE.exists():
        return items
    for line in BANNED_FILE.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if '|' in line:
            level, word = line.split('|', 1)
            level, word = level.strip(), word.strip()
        else:
            level, word = '禁', line
        if not word:
            continue
        if word.startswith('re:'):
            items.append((word[3:], level, 're', re.compile(word[3:])))
        else:
            items.append((word, level, 'in', word))
    return items


def find_banned(text, banned):
    """按级别返回三组命中词：(绝对禁止, 慎用, 提示)。"""
    ban, cau, inf = [], [], []
    for label, level, mode, val in banned:
        hit = bool(val.search(text)) if mode == 're' else (val in text)
        if not hit:
            continue
        {'禁': ban, '慎': cau}.get(level, inf).append(label)
    return ban, cau, inf


def strip_html(html):
    """取纯文本：去标签、去 style/script/注释，保留文字换行。

    装饰性引号（.quote 里单独一个 “ ）先摘掉，否则会被引号配对规则误判。
    """
    s = re.sub(r'<div class="q">\s*[“”"]\s*</div>', ' ', html)
    s = re.sub(r'<style[\s\S]*?</style>', ' ', s, flags=re.I)
    s = re.sub(r'<script[\s\S]*?</script>', ' ', s, flags=re.I)
    s = re.sub(r'<!--[\s\S]*?-->', ' ', s)
    s = re.sub(r'<[^>]+>', '\n', s)
    s = (s.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
          .replace('&nbsp;', ' '))
    return s


def check_text(text, banned, is_card, name, has_viz=False):
    fails, warns = [], []

    dash_pairs = len(re.findall('—{2,}', text))
    dashes = text.count('—')
    if dashes > 3:
        fails.append('F1 破折号 %d 处 > 3' % dashes)
    if dash_pairs > 1:
        fails.append('F1 双破折号 %d 组 > 1' % dash_pairs)

    if '"' in text:
        fails.append('F2 英文直引号 %d 处' % text.count('"'))
    if "'" in text and not re.search(r"[A-Za-z]'[A-Za-z]", text):
        fails.append('F2 英文单引号 %d 处' % text.count("'"))

    if text.count('“') != text.count('”'):
        fails.append('F3 引号不配对：“%d / ”%d' % (text.count('“'), text.count('”')))

    ban, cau, inf = find_banned(text, banned)
    if ban:
        fails.append('F4 绝对禁止：' + '、'.join(ban))
    if cau:
        warns.append('F4 慎用（人工裁决）：' + '、'.join(cau))
    if inf:
        warns.append('F4 提示（记录在案）：' + '、'.join(inf))

    nb = len(re.findall('不是[^。；\n]{1,20}?[，,]?\\s*是', text))
    if nb > 1:
        fails.append('F5 “不是…是…” %d 次 > 1' % nb)
    if text.count('官方') > 2:
        fails.append('F5 “官方” %d 次 > 2' % text.count('官方'))

    bad_half = re.findall('[%s][%s]+' % (CJK, PUNCT_HALF), text)
    if bad_half:
        fails.append('F6 中文间半角标点 %d 处：%s'
                     % (len(bad_half), '、'.join(bad_half[:4])))

    with_space = len(re.findall(r'\d+\s+[%s]' % CJK, text))
    no_space = len(re.findall(r'\d[%s]' % CJK, text))
    if with_space and no_space and min(with_space, no_space) * 3 < max(with_space, no_space):
        warns.append('F8 数字与单位空格不统一（带空格 %d / 不带 %d）' % (with_space, no_space))

    # F9 图面元标注（v2.5）：制图方法不上图（"按日期等比"等）
    meta_hit = re.findall(r'按日期等比|按真实日期比例|按实际日期比例|按比例绘制|本图为示意|此图为示意', text)
    if meta_hit:
        fails.append('F9 图面元标注 %d 处：%s（制图方法不上图，只留读者要的信息）'
                     % (len(meta_hit), '、'.join(sorted(set(meta_hit))[:4])))

    n = len(re.sub(r'\s+', '', text))
    if is_card:
        if '封面' in name:
            # 大字问答式封面 50-80 字；巨号式 120-180；日历主视觉（格内备注）≤240
            if n > 240:
                warns.append('W1 封面 %d 字 > 240，封面只放钩子、时间锚与状态概览' % n)
        elif n < 150 or n > 450:
            # v2.0：含信息型主视觉的页下限降到 80——放图不该被字数惩罚
            if has_viz and n >= 80 and n < 150:
                pass
            else:
                floor = 80 if has_viz else 150
                warns.append('W1 本页 %d 字，超出 %d-450 的建议区间' % (n, floor))
    return fails, warns, n


def has_source_mark(html):
    return bool(re.search(r'class="[^"]*\b(src|fine|note)\b', html))


def resolve_article(article, sub):
    """<发布目录>/<文章目录>/<子目录>，交给 bconfig 解析（发布目录名可配置）。"""
    path = bconfig.resolve_article(article, sub, must_exist=True)
    return Path(path)


def check_dir(dir_path, label, banned, results):
    """dir_path 已由白名单校验过；label 只用于输出。"""
    files = sorted(Path(dir_path).glob('*.html'))
    if not files:
        print('  （跳过，目录内无 html：%s）' % label)
        return 0
    print('=' * 72)
    print('图卡机检：%s  共 %d 页' % (label, len(files)))
    bad_total = 0
    for f in files:
        html = f.read_text(encoding='utf-8')
        text = strip_html(html)
        is_cover = 'cover' in html[:3000] or f.name.startswith(('T01', 'T02', '01'))
        # v2.0：含信息型主视觉的页，W1 字数下限放宽到 80
        has_viz = bool(re.search(r'class="[^"]*\b(viz-bar|viz-axis|viz-gauge|viz-flow|viz-tree|viz-wave|viz-table|figure|barwrap|tblwrap|flowwrap|gauge|axis|tri|mis|gantt|spec|blk|cal|stair|waffle|qual)\b', html))
        fails, warns, n = check_text(text, banned, True, f.name, has_viz=has_viz)
        if not is_cover and not has_source_mark(html):
            fails.append('F7 本页缺来源标注（.src/.fine/.note 至少一个）')
        bad_total += len(fails)
        print('  %-30s %s  %3d 字' % (f.name, '通过' if not fails else '不合格', n))
        for x in fails:
            print('      x ' + x)
        for x in warns:
            print('      ! ' + x)
        results.append({'file': label + '/' + f.name, 'chars': n,
                        'fails': fails, 'warns': warns})
    return bad_total


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument('--card', choices=CARD_DIRS + ['all'], default='all',
                    help='要检查的目录（限自动发现的白名单）')
    ap.add_argument('--article', help='04-发布 下的文章目录名；给了它只查这一篇')
    ap.add_argument('--sub', default='html', help='文章目录下放 HTML 的子目录名（默认 html）')
    ap.add_argument('--stdin-draft', action='store_true',
                    help='同时把标准输入当作一篇稿件来检查')
    args = ap.parse_args()

    banned = load_banned()
    results = []
    total_fail = 0

    if args.article:
        d = resolve_article(args.article, args.sub)
        total_fail += check_dir(d, '%s/%s' % (args.article, args.sub), banned, results)
    else:
        targets = CARD_DIRS if args.card == 'all' else [args.card]
        for name in targets:
            total_fail += check_dir(BASE / name, name, banned, results)

    if args.stdin_draft:
        text = sys.stdin.read()
        body = text.split('\n---')[0]          # 去掉 --- 之后的元信息区
        plain = re.sub(r'[#*>`\[\]()]', '', body)
        fails, warns, n = check_text(plain, banned, False, 'draft')
        total_fail += len(fails)
        print('=' * 72)
        print('稿件机检（标准输入）  %d 字' % n)
        print('  %s' % ('通过' if not fails else '不合格'))
        for x in fails:
            print('      x ' + x)
        for x in warns:
            print('      ! ' + x)
        results.append({'file': 'stdin-draft', 'chars': n, 'fails': fails, 'warns': warns})

    print('=' * 72)
    print('合计不合格项：%d' % total_fail)
    (BASE / '_文案机检.json').write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding='utf-8')
    sys.exit(0 if total_fail == 0 else 1)


if __name__ == '__main__':
    main()
