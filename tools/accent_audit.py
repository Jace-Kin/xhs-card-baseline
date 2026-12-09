# -*- coding: utf-8 -*-
"""强调色审计：数一页里"看得见的橙色强调点"，而不是源码里出现了几次 #E5673C。

用法：
    python -I tools/accent_audit.py <文章目录名>          # 默认读 html/
    python -I tools/accent_audit.py <a.html> [<b.html> ...]

聚类口径（01 图卡风格基线 §3.1，v1.1）：
    同一个图形内部（一个 SVG / 一组同形声波条 / 一个标题里的 em / 一个数字+单位）
    算 1 个强调点，不按 DOM 元素数重复计。
判定：
    合计 ≤6；正文橙加粗 = 0；标签用橙 = 0；删除线用橙 = 0
本工具把每个点列清楚，语义/结构由人判断。
"""
import argparse
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bconfig  # noqa: E402

BASE = Path(HERE).parent
BASE_CSS = BASE / 'assets' / 'base.css'


def inject_base(html):
    """与 render.py 一致的 base.css 注入；模板类 HTML 靠它才有完整样式。"""
    html = html.replace('__BASE_CSS__', 'file:///' + str(BASE_CSS).replace('\\', '/'))
    font = bconfig.load().get('字体')
    if font:
        override = ('<style>@font-face{font-family:"NotoSC";src:url("%s");'
                    'font-weight:100 900;font-display:block}</style>' % font)
        html = html.replace('</head>', override + '</head>', 1)
    return html

AUDIT_JS = r"""
() => {
  const T = [229, 103, 60];
  const near = c => !!c && Math.abs(c[0]-T[0])<=10 && Math.abs(c[1]-T[1])<=10 && Math.abs(c[2]-T[2])<=10;
  const parse = s => {
    const m = String(s||'').match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i);
    return m ? [+m[1], +m[2], +m[3]] : null;
  };
  const strHas = s => /229,\s*103,\s*60|#e5673c/i.test(String(s||''));
  const css = (el, pe) => getComputedStyle(el, pe || null);
  const cls = el => (typeof el.className === 'string' ? el.className : '').trim().split(/\s+/).filter(Boolean).join('.');
  const directText = el => {
    let t = '';
    for (const n of el.childNodes) if (n.nodeType === 3) t += n.textContent;
    return t.replace(/\s+/g, ' ').trim();
  };
  const skipSel = '.tex,.grid,style,script';

  const reasonsOf = (el, s) => {
    const a = [];
    if (directText(el) && near(parse(s.color))) a.push('color');
    if (near(parse(s.backgroundColor))) a.push('bg');
    if (strHas(s.backgroundImage)) a.push('gradient');
    for (const side of ['Top','Right','Bottom','Left']) {
      if (parseFloat(s['border'+side+'Width']) > 0 && s['border'+side+'Style'] !== 'none' &&
          near(parse(s['border'+side+'Color']))) { a.push('border'); break; }
    }
    if (el instanceof SVGElement) {
      if (near(parse(s.fill))) a.push('fill');
      if (near(parse(s.stroke))) a.push('stroke');
    }
    return a;
  };

  const pseudoAccent = (el, pe) => {
    const s = css(el, pe);
    if (s.content === 'none' || s.display === 'none') return false;
    return near(parse(s.backgroundColor)) || near(parse(s.borderTopColor)) || strHas(s.backgroundImage);
  };

  const svgHasAccent = svg => {
    if (reasonsOf(svg, css(svg)).length) return true;
    return Array.from(svg.querySelectorAll('*')).some(ch => reasonsOf(ch, css(ch)).length);
  };

  const visible = el => {
    const s = css(el);
    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) <= 0.05) return false;
    if (el instanceof SVGElement) {
      try { const b = el.getBBox(); return b.width > 0 || b.height > 0; } catch (e) { return false; }
    }
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };

  const roots = [], flags = [];
  const all = Array.from(document.querySelectorAll('body *')).filter(el => !el.closest(skipSel));
  for (const el of all) {
    if (!visible(el)) continue;
    const s = css(el);
    const reasons = reasonsOf(el, s);
    const txt = directText(el);

    // 零容忍：每条元素都查，不受聚类影响
    if (reasons.includes('color') && /^(B|STRONG)$/i.test(el.tagName)) {
      flags.push('正文橙加粗：' + (txt.slice(0, 18) || el.tagName.toLowerCase()));
    }
    if ((el.classList.contains('tg') || el.classList.contains('tag') || el.classList.contains('badge')) &&
        reasons.length) {
      flags.push('橙色标签：' + label(el));
    }
    const deco = s.textDecorationLine || '';
    if (deco.includes('line-through') &&
        (near(parse(s.textDecorationColor)) || near(parse(s.color)))) {
      flags.push('橙色删除线：' + (txt.slice(0, 18) || label(el)));
    }

    // 聚类：已被某个强调点包含的不再重复计
    if (roots.some(r => r.el !== el && r.el.contains(el))) continue;

    let hit = reasons.length > 0;
    if (!hit && el.tagName.toLowerCase() === 'svg' && svgHasAccent(el)) { hit = true; reasons.push('svg'); }
    if (!hit && (pseudoAccent(el, '::before') || pseudoAccent(el, '::after'))) { hit = true; reasons.push('pseudo'); }
    if (!hit) continue;

    // 同形同类的兄弟（声波条一类）只算 1 个
    if (roots.some(r => r.el.parentElement === el.parentElement &&
                        r.el.tagName === el.tagName && r.el.className === el.className)) continue;

    const r = el.getBoundingClientRect();
    roots.push({ el, reasons, txt, w: Math.round(r.width), h: Math.round(r.height) });
  }

  function label(el) {
    const c = cls(el);
    return el.tagName.toLowerCase() + (c ? '.' + c : '');
  }

  return {
    count: roots.length,
    cover: document.body.classList.contains('cover'),
    items: roots.map(r => ({
      label: label(r.el), reasons: r.reasons, text: r.txt.slice(0, 24), w: r.w, h: r.h
    })),
    flags
  };
}
"""


def chrome():
    for p in [
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
    ]:
        if os.path.exists(p):
            return p
    return None


def run(files, limit=6):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        br = pw.chromium.launch(executable_path=chrome())
        pg = br.new_page(viewport={'width': 1242, 'height': 1656}, device_scale_factor=1)
        bad = 0
        for f in files:
            p = Path(f)
            tmp = p.with_name('_accent_tmp_' + p.name)
            tmp.write_text(inject_base(p.read_text(encoding='utf-8')), encoding='utf-8')
            try:
                pg.goto('file:///' + str(tmp.resolve()).replace('\\', '/'))
                pg.wait_for_load_state('networkidle')
                pg.evaluate('document.fonts.ready')
                pg.wait_for_timeout(250)
                r = pg.evaluate(AUDIT_JS)
            finally:
                if tmp.exists():
                    tmp.unlink()
            over = max(0, r['count'] - limit)
            ok = (r['count'] <= limit and not r['flags'])
            bad += (0 if ok else 1)
            print('=' * 72)
            print('%s  强调点 %d 个%s  %s'
                  % (Path(f).stem, r['count'], '（封面）' if r['cover'] else '',
                     '通过' if ok else ('超出 %d 个' % over if over else '有零容忍项')))
            for e in sorted(r['items'], key=lambda x: -(x['w'] * x['h'])):
                extra = ('「%s」' % e['text']) if e['text'] else ''
                print('  %-30s %-10s %4dx%-4d %s'
                      % (e['label'], ','.join(e['reasons']), e['w'], e['h'], extra))
            for m in r['flags']:
                print('  ! ' + m)
        br.close()
    print('=' * 72)
    print('结论：%s（%d 页需处理，阈值 合计≤%d）' % ('不通过' if bad else '通过', bad, limit))
    return 0 if bad == 0 else 1


def main():
    ap = argparse.ArgumentParser(description='强调色审计：数可见橙色强调点')
    ap.add_argument('targets', nargs='+', help='HTML 文件，或 04-发布 下的文章目录名')
    ap.add_argument('--sub', default='html', help='文章目录下的 HTML 子目录（默认 html）')
    ap.add_argument('--limit', type=int, default=6, help='每页强调点上限（默认 6）')
    args = ap.parse_args()

    files = []
    for t in args.targets:
        p = Path(t)
        if p.is_file():
            files.append(p)
        else:
            d = bconfig.resolve_article(t, args.sub)
            files.extend(sorted(Path(d).glob('*.html')))
    if not files:
        sys.exit('没找到 HTML')
    sys.exit(run(files, args.limit))


if __name__ == '__main__':
    main()
