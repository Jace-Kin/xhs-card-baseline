#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_server.py — 图卡几何审计服务器（2026-12-16 新增）

为什么需要它：render.py 的 26 项机检查的是「元素相对自身盒子」的溢出与跨页一致性，
查不出三类真实缺陷——
  1) SVG 内部裁切：<text> 超出 viewBox 宽度会被 SVG 自身裁掉，元素盒子却仍在画布内；
  2) 版面级错位：两栏底边不齐、动作词与相邻说明错位 4px 之类；
  3) 元素重叠：引言压页脚 10px 这类（机检的 S22 只查「互不包含」的文字块）。
这四类在 02-选科篇全国版 v6 上真实发生过，肉眼与普通视觉模型都没看出来。

用法：
  1) 启动：python -I tools/audit_server.py --article "02-选科篇-全国版"
     （默认端口 8961，--port 可改；只服务该文章 html/ 下以 01/02/03/04 开头的文件）
  2) 用浏览器打开 http://127.0.0.1:8961/01 … /04（Playwright MCP 可控浏览器）
  3) 在页面控制台执行：window.AUDIT()
     返回 {svgClip, svgOverlap, htmlOverlap, outOfContent, gaps, leftEdges}
     - svgClip：SVG 内被裁掉的文字（必改）
     - svgOverlap：SVG 内文字框互相压（真重叠或贴框都列，逐条看）
     - htmlOverlap：块间重叠（注意剔除父子关系，父子必然重叠）
     - outOfContent：出内容区 84..1158
     - gaps.toFoot：最低内容到页脚线的距离
     - leftEdges：左缘对齐分布（同一 x 的块越多＝轴越统一）

关键：本服务器像 render.py 一样把 base.css 真正注入（内联 + 字体覆盖）。
直接用浏览器打开源 HTML 会因为 __BASE_CSS__ 未替换而不加载样式，量出来的几何全是假的。
"""
import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS_PATH = os.path.join(BASE, 'assets', 'base.css')
FONT_CSS = ('@font-face{font-family:"NotoSC";'
            'src:url("file:///C:/Windows/Fonts/NotoSansSC-VF.ttf");'
            'font-weight:100 900;font-display:block}')

AUDIT_JS = r"""
window.AUDIT = function () {
  var L = 84, R = 1158;
  var r = {svgClip: [], svgOverlap: [], htmlOverlap: [], outOfContent: [], leftEdges: {}, gaps: {}};
  var sels = '.mast,.note,.pull,.pull .q,.pull .t,.band,.cols,.left,.right,.title,.modes,.zj,.promise,.chip,.tags,.rule,.cta,.foot,.top,.field,.field .g';
  var els = [];
  Array.prototype.forEach.call(document.querySelectorAll(sels), function (el) {
    var q = el.getBoundingClientRect();
    els.push({c: el.className || el.tagName, t: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 14),
      x: Math.round(q.left), r: Math.round(q.right), y: Math.round(q.top), b: Math.round(q.bottom)});
  });
  Array.prototype.forEach.call(document.querySelectorAll('svg'), function (svg) {
    var vb = (svg.getAttribute('viewBox') || '0 0 0 0').split(/\s+/).map(Number);
    var ts = [];
    Array.prototype.forEach.call(svg.querySelectorAll('text'), function (t) {
      var b = t.getBBox(), q = t.getBoundingClientRect(), tx = (t.textContent || '').trim();
      if (vb[2] && b.x + b.width > vb[2] + 1)
        r.svgClip.push(tx.slice(0, 22) + ' 被裁 ' + Math.round(b.x + b.width - vb[2]) + 'px');
      if (q.right > R + 1 || q.left < L - 1)
        r.outOfContent.push('SVG ' + tx.slice(0, 18) + ' 出血 ' + Math.round(q.left) + '..' + Math.round(q.right));
      ts.push({tx: tx, b: b});
    });
    for (var i = 0; i < ts.length; i++) for (var j = i + 1; j < ts.length; j++) {
      var a = ts[i], c = ts[j];
      var ox = Math.min(a.b.x + a.b.width, c.b.x + c.b.width) - Math.max(a.b.x, c.b.x);
      var oy = Math.min(a.b.y + a.b.height, c.b.y + c.b.height) - Math.max(a.b.y, c.b.y);
      if (ox > 2 && oy > 2)
        r.svgOverlap.push(a.tx.slice(0, 12) + ' ∩ ' + c.tx.slice(0, 12) + ' [' + Math.round(ox) + '×' + Math.round(oy) + ']');
    }
  });
  for (var i = 0; i < els.length; i++) for (var j = i + 1; j < els.length; j++) {
    var p = els[i], q = els[j];
    if (p.c === q.c || p.c.split(' ')[0] === q.c.split(' ')[0]) continue;
    var ox = Math.min(p.r, q.r) - Math.max(p.x, q.x), oy = Math.min(p.b, q.b) - Math.max(p.y, q.y);
    if (ox > 2 && oy > 2) r.htmlOverlap.push(p.c + ' ∩ ' + q.c + ' [' + Math.round(ox) + '×' + Math.round(oy) + ']');
  }
  els.forEach(function (e) { if (e.x < L - 1 || e.r > R + 1) r.outOfContent.push(e.c + ' ' + e.t + ' x:' + e.x + '..' + e.r); });
  var foot = document.querySelector('.foot').getBoundingClientRect();
  var low = 0; els.forEach(function (e) { if (e.c !== 'foot' && e.b > low) low = e.b; });
  r.gaps.toFoot = Math.round(foot.top - low);
  els.forEach(function (e) { if (e.r - e.x > 30) r.leftEdges[e.x] = (r.leftEdges[e.x] || 0) + 1; });
  return r;
};
"""


def load_cfg():
    with open(os.path.join(BASE, 'assets', '配置.json'), 'r', encoding='utf-8') as f:
        return json.load(f)


class Handler(BaseHTTPRequestHandler):
    article = ''
    css = ''
    font = FONT_CSS

    def log_message(self, *a):
        pass

    def do_GET(self):
        name = self.path.split('?')[0].lstrip('/')
        if name == '':
            name = '01'
        # 只服务白名单前缀，杜绝路径穿越
        if not (name.startswith('01') or name.startswith('02')
                or name.startswith('03') or name.startswith('04')) or '/' in name or '\\' in name:
            self.send_error(403, 'not allowed')
            return
        # 前缀 → 实际文件（同一前缀可能有多版，取最新修改的一个）
        html_dir = os.path.join(self.article, 'html')
        cands = [f for f in os.listdir(html_dir)
                 if f.startswith(name) and f.endswith('.html')]
        if not cands:
            self.send_error(404, 'no such page')
            return
        cands.sort(key=lambda f: os.path.getmtime(os.path.join(html_dir, f)))
        path = os.path.join(html_dir, cands[-1])
        with open(path, 'r', encoding='utf-8') as f:
            html = f.read()
        html = html.replace('<link rel="stylesheet" href="__BASE_CSS__">',
                            '<style>' + self.css + '</style><style>' + self.font + '</style>')
        html = html.replace('</head>', '<script>' + AUDIT_JS + '</script></head>')
        data = html.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--article', required=True, help='04-发布 下的文章目录名')
    ap.add_argument('--port', type=int, default=8961)
    a = ap.parse_args()
    cfg = load_cfg()
    publish = os.path.join(os.path.dirname(BASE), cfg['发布目录'])
    article = os.path.join(publish, a.article)
    if not os.path.isdir(article):
        raise SystemExit('文章目录不存在：' + article)
    with open(CSS_PATH, 'r', encoding='utf-8') as f:
        Handler.css = f.read()
    Handler.article = article
    srv = HTTPServer(('127.0.0.1', a.port), Handler)
    print('audit server on http://127.0.0.1:%d  (文章：%s)' % (a.port, a.article))
    print('打开 /01 /02 /03 /04，执行 window.AUDIT()')
    srv.serve_forever()


if __name__ == '__main__':
    main()
