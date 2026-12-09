# -*- coding: utf-8 -*-
"""存量卡片体检 · 把同一套验收标准套到已经发布过的图卡上

用途
  1) 校准：确认基线标准的门槛与既有成品对齐，不是凭空定的
  2) 复盘：新做的图卡可以和历史最好水平逐项对比

用法
  python -I calibrate.py                体检三篇基准文章（12 / 13 / 14）
  python -I calibrate.py --article 12-期中之后给孩子定位-11月17日-爆款 --sub html_v9

路径约定（安全设计）
  只接受 04-发布 下的【文章目录名】与【版本子目录名】，两段都要过名字白名单，
  不接受绝对路径、不接受 ..；输出只写进基线文件夹内的 校准/ 目录。
"""
import os
import sys
import glob
import time
import json
import argparse
import re
from pathlib import Path
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bconfig  # noqa: E402
import render as R  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from collections import Counter  # noqa: E402

BASE = Path(R.BASE)
PUBLISH = Path(bconfig.publish_root())

# 默认体检这三篇（基线就是它们反推出来的）。目录不存在时自动跳过，
# 所以同事拿走基线、没有这三篇也能正常跑，用自己的文章即可。
DEFAULT_SETS = [
    ('12-期中之后给孩子定位-11月17日-爆款', 'html_v9'),
    ('13-艺考生家长统考准备清单-11月24日-流量型', 'html_v2'),
    ('14-北京英语听说满分50分备考-11月26日-流量型', 'html_v3.1'),
]


def discover_sets():
    """自动发现：发布目录下所有含 html 子目录的文章。"""
    cfg = bconfig.load()
    out = []
    try:
        for name in sorted(os.listdir(PUBLISH)):
            d = PUBLISH / name / cfg['html子目录']
            if d.is_dir() and any(x.endswith('.html') for x in os.listdir(d)):
                out.append((name, cfg['html子目录']))
    except OSError:
        pass
    return out


def safe_dir_name(name, what):
    return bconfig.safe_name(name, what)


def resolve_set(article, sub):
    """在发布目录下拼出目录，并确认它确实是发布目录的直接/二级子目录。"""
    path = bconfig.resolve_article(article, sub, must_exist=True)
    return Path(path)


COVER_JS = R.CHECK_JS.replace(
    "res.isCover = document.body.classList.contains('cover');",
    "res.isCover = true;")



def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument('--article')
    ap.add_argument('--sub')
    ap.add_argument('--details', action='store_true', help='打印溢出/小字的逐项明细')
    ap.add_argument('--save', metavar='TAG', help='把本轮每页判定存成判定基线，供改阈值后回归对比')
    ap.add_argument('--diff', metavar='TAG', help='与已存的判定基线对比，列出翻转的页')
    args = ap.parse_args()

    if args.article:
        sets = [(args.article, args.sub or 'html')]
    else:
        sets = DEFAULT_SETS

    summary = []
    with sync_playwright() as pw:
        br = pw.chromium.launch(executable_path=R.find_chrome(), args=['--hide-scrollbars'])
        pg = br.new_page(viewport={'width': R.W, 'height': R.H}, device_scale_factor=1)
        for article, sub in sets:
            d = resolve_set(article, sub)
            files = sorted(glob.glob(str(d / '*.html')))
            print('#' * 70)
            print('%s / %s  %d 页' % (article, sub, len(files)))
            for f in files:
                stem = Path(f).stem
                is_cover = stem.startswith('01')
                pg.goto(Path(f).as_uri() + '?v=' + str(int(time.time() * 1000)))
                pg.wait_for_load_state('networkidle')
                pg.evaluate('document.fonts.ready')
                pg.wait_for_timeout(380)
                r = pg.evaluate(COVER_JS if is_cover else R.CHECK_JS)
                sizes = sorted(float(k) for k in r['sizes'])
                bad = []
                if r['overflow']:
                    bad.append('溢出%d' % len(r['overflow']))
                if r['outside']:
                    bad.append('出界%d' % len(r['outside']))
                if r['small']:
                    bad.append('小字%d' % len(r['small']))
                if (not r['isCover']) and r['blank'] > 0.08:
                    bad.append('空白%.0f%%' % (r['blank'] * 100))
                if r['isCover'] and r['bigBottom'] > R.H * 0.80:
                    bad.append('重心%.0f%%' % (r['bigBottom'] / R.H * 100))
                if r['maxFont'] < (100 if r['isCover'] else 60):
                    bad.append('节奏不足')
                print('  %-26s %s 字%3d 字号%2d 最大%3.0f 空白%4.1f%%  %s'
                      % (stem, 'OK' if not bad else 'NG', r['chars'], len(sizes),
                         r['maxFont'], r['blank'] * 100, ','.join(bad)))
                if args.details:
                    for x in r['overflow'][:6]:
                        print('      · 溢出 ' + x)
                    for x in r['outside'][:3]:
                        print('      · 出界 ' + x)
                    for x in r['small'][:8]:
                        print('      · 小字 ' + x)
                summary.append({'article': article, 'file': stem, 'pass': not bad,
                                'chars': r['chars'], 'sizes': len(sizes),
                                'maxFont': r['maxFont'],
                                'blank': round(r['blank'], 4),
                                'problems': bad, 'small': r['small'][:5]})
        br.close()

    ng = [s for s in summary if not s['pass']]
    print('\n' + '=' * 70)
    print('体检：%d 页，合格 %d，不合格 %d'
          % (len(summary), len(summary) - len(ng), len(ng)))
    c = Counter()
    for s in ng:
        for b in s['problems']:
            c[''.join(ch for ch in b if not ch.isdigit() and ch != '%')] += 1
    print('不合格类型：', dict(c) or '无')

    out = BASE / '校准'
    os.makedirs(out, exist_ok=True)
    (out / '校准.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')

    lines = ['# 存量图卡体检报告', '',
             '标准：`02-验收标准-v1.0.md` 机检项（S 级），共 %d 页。' % len(summary), '',
             '| 文章 | 页码 | 结论 | 正文字数 | 字号种数 | 最大字号 | 底部空白 | 问题 |',
             '|---|---|---|---|---|---|---|---|']
    for s in summary:
        lines.append('| %s | %s | %s | %d | %d | %.0fpx | %.1f%% | %s |'
                     % (s['article'][:2], s['file'], '通过' if s['pass'] else '不合格',
                        s['chars'], s['sizes'], s['maxFont'], s['blank'] * 100,
                        '、'.join(s['problems']) or '—'))
    lines += ['', '## 结论', '',
              '合格 %d / %d。' % (len(summary) - len(ng), len(summary))]
    if ng:
        lines.append('不合格类型分布：%s。'
                     % '、'.join('%s %d 页' % (k, v) for k, v in c.most_common()))
        lines += ['',
                  '读法：',
                  '- **溢出** 绝大多数是行高小于字形高度（如 `h1 66>63`），不是真的画坏了，'
                  '但结构是脆的——v1.0 要求标题行高 ≥1.42、巨号 ≥1.46。',
                  '- **小字** 是早期密排页用 17-22px 正文，手机上偏小——v1.0 红线 24px，'
                  '修改方向是删字或拆页，不是继续缩字。',
                  '- **节奏不足** 指该页最大字号 <60px，与正文比值不到 2.5 倍，整页会发灰。']
    else:
        lines.append('全部通过，可作为新的对照基线。')
    (out / '校准报告.md').write_text('\n'.join(lines), encoding='utf-8')
    print('报告：' + str(out / '校准报告.md'))

    # ---- 判定基线：给「改阈值」这类迭代留一条回归线 ----
    # --save TAG 存下本轮每页的通过/不通过；改完阈值跑 --diff TAG 看哪些页翻转。
    # 阈值是判定行为的唯一来源，改它等于改变历史结论，必须能看到翻转清单。
    if args.save:
        bconfig.safe_name(args.save, '基线名')
        dst = out / ('判定基线-%s.json' % args.save)
        payload = {'baseline': 'v' + bconfig.version(),
                   'saved_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                   'rows': summary}
        dst.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
        print('已存判定基线：%s' % dst)

    if args.diff:
        bconfig.safe_name(args.diff, '基线名')
        src = out / ('判定基线-%s.json' % args.diff)
        if not src.is_file():
            raise SystemExit('没有这份判定基线：%s（先用 --save %s 存一份）'
                             % (src.name, args.diff))
        old = json.loads(src.read_text(encoding='utf-8'))
        key = lambda r: (r.get('article', ''), r.get('file', ''))
        before = {key(r): r['pass'] for r in old.get('rows', [])}
        flips = []
        for r in summary:
            k = key(r)
            if k in before and before[k] != r['pass']:
                flips.append((k, before[k], r['pass']))
        print('\n' + '=' * 60)
        print('与判定基线 %s（%s · %s）对比：%d 页翻转'
              % (args.diff, old.get('baseline', '?'), old.get('saved_at', '?'), len(flips)))
        for (art, f), b, n in flips:
            print('  %s %s：%s → %s'
                  % (art[:12], f, '通过' if b else '不合格', '通过' if n else '不合格'))
        if not flips:
            print('  判定行为未变——本次改动没有影响任何历史结论。')

    sys.exit(0 if not ng else 0)  # 体检本身不阻断


if __name__ == '__main__':
    main()
