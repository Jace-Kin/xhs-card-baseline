# -*- coding: utf-8 -*-
"""基线渲染 + 机器验收引擎 v1.0

一条命令完成：注入 base.css → 渲染 1242×1656 → 机检 → 压印署名 → 出预览 JPG。

用法
  python -I render.py                         渲染 templates/ 全部
  python -I render.py T01 T03                 只渲染指定前缀
  python -I render.py --src templates --out 模板渲染
  python -I render.py --no-logo                不压署名
  python -I render.py --strict-palette         调色板越界也算不合格

路径约定（安全设计）
  --src / --out / --logo-out / --preview 只接受【基线文件夹下的子目录名】，
  不接受绝对路径、不接受 ..、不接受分隔符。所有读写都被钉死在基线文件夹内。

退出码
  0 = 全部通过；1 = 有不合格页面（详见终端报告）

机检项（不合格即退出码 1）
  1 溢出/截断      元素的 scrollWidth/Height 超过 client
  2 超出画布       元素矩形越出 1242×1656
  3 字号分级红线   正文 ≥24px；注释/子标注/英文眉标 ≥20px；图内标注 ≥16px；角标类 ≥14px
  4 版面饱满       内页：正文最低点到页脚线 ≤ 画布高 8%
  5 封面重心       封面：最大字号元素底边 ≤ 画布高 80%（主视觉不压底）
  6 字号节奏       封面最大字 ≥100px；内页最大字 ≥60px
告警项（不影响退出码，除非 --strict-palette）
  6 字号去重数     单页不同字号 ≤14 种（超过=没有层级纪律）
  7 调色板越界     出现 base.css 令牌之外的色值
"""
import os
import re
import sys
import json
import time
import glob
import argparse

from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

try:
    import numpy as np
except ImportError:          # 没有 numpy 时跳过空白带检测，其余功能不受影响
    np = None

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
BASE_CSS = os.path.join(BASE, 'assets', 'base.css')
LOGO_PNG = os.path.join(BASE, 'assets', 'logo-署名.png')

sys.path.insert(0, HERE)
import bconfig  # noqa: E402  可移植配置：发布目录名 / 子目录约定 / 浏览器 / 字体
from accent_audit import AUDIT_JS  # noqa: E402  S26 强调点聚类计数（与审计工具同一套口径）

CFG = bconfig.load()

W, H = 1242, 1656

# 导出尺寸：成品 PNG 的实际像素。改 --export 即可换规格，模板一处都不用动。
# 默认 1242×1656（原生渲染，最清晰）；1080×1440 为平台常规尺寸，等比 0.8696 降采样。
EXPORT = {'1242': (1242, 1656), '1080': (1080, 1440)}

CHROME_CANDIDATES = list(CFG.get('浏览器') or []) + [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
    r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
]

# 署名压印规格：x 固定 566，垂直中心与眉标对齐；alpha 0.82/0.85
# 署名压印规格：x 固定 566，垂直中心与页眉（.top）中心对齐
# v2.3：页眉从 74/118 上移到 34/62，署名随之移动（封面 50 = V6 实测值）
LOGO_SPEC = {
    'cover':   {'size': (110, 43), 'pos': (566, 50),  'alpha': 0.85},
    'default': {'size': (96, 38),  'pos': (566, 27),  'alpha': 0.82},
}

# 只允许这些色值（base.css 令牌全集 + 必要的中性过渡色）
PALETTE = {
    '#FBF7F1', '#1E3A5F', '#E5673C', '#22364F', '#3D4E63', '#5B6B7E',
    '#6B7B8D', '#8593A3', '#9AA6B4', '#B0A999', '#C9BFAE', '#D9CEBC',
    '#DED5C6', '#E8E0D2', '#E4DACA', '#F0E8DA', '#F3ECE1', '#FDF1EA',
    '#F2C2AE', '#F1C7B3', '#FFFFFF', '#FFF', '#FDF6EC', '#EDE5D8',
    '#E9E0D2', '#F4EBDF', '#C7BCA9',
    # v2.3 活版编辑设计（第17篇 V6）新增
    '#FAF8F4', '#1C2A38', '#2E3742', '#4A5360', '#8A94A0', '#A8A2AA',
    '#B5AFA2', '#C9C2B6', '#D9D2C5', '#E0DAD2', '#EDF1F4', '#F5F1E9',
    '#F8F4EC', '#F5B199', '#EAE4DA', '#6B7684',
}

# 名字校验交给 bconfig.safe_name：只禁路径穿越，不禁中文标点与空格
# （团队各人命名习惯不同，白名单正则会把「15-期中定位（终版）」这类正常名字拒掉）

CHECK_JS = r"""
() => {
  const W = 1242, H = 1656;
  const skip = el => el.closest('.tex,.grid,style,script');
  const res = {overflow: [], outside: [], small: [], ratio: [], sizes: {}, maxFont: 0,
               chars: 0, blank: 0, footTop: 0, maxBottom: 0, isCover: false,
               bigBottom: 0, viz: [], vizArea: 0, bodyArea: 0, hasViz: false,
               titleMax: 0, orphans: [], splitTerms: [], hasOverlapDecl: false};
  res.isCover = document.body.classList.contains('cover');
  // 收尾页（有行动区）：职责是「把人送出门」，底部留白是收束，不按内容页判饱满度
  res.isClosing = !!document.querySelector('.cta') || document.body.classList.contains('closing');
  // 设计性叠压/出血声明：S29 封面标题主导检查对这类封面豁免（同 S5）
  res.hasOverlapDecl = !!document.querySelector('.big-overlap,.overlap,.bleed');

  const nameOf = el => el.tagName.toLowerCase() +
    (el.className && typeof el.className === 'string'
      ? '.' + el.className.trim().replace(/\s+/g, '.') : '');

  // ---- 1/2 溢出与出界 ----
  for (const el of document.querySelectorAll('body, body *')) {
    if (skip(el) || el.closest('svg')) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    // body 自身不计宽度溢出：巨号出血会撑大 body.scrollWidth，但 overflow:hidden 已裁切，
    // 真正的视觉越界由 S2（出画布）判定
    // .bleed 元素同理：它被显式声明为"允许超出盒子"，字形溢出不判
    if (el !== document.body && !el.closest('.bleed') &&
        el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1)
      res.overflow.push(`${nameOf(el)} 宽 ${el.scrollWidth}>${el.clientWidth}`);
    if (!el.closest('.bleed') &&
        el.clientHeight > 0 && el.scrollHeight > el.clientHeight + 1)
      res.overflow.push(`${nameOf(el)} 高 ${el.scrollHeight}>${el.clientHeight}`);
    const r = el.getBoundingClientRect();
    if (r.width > 0 && el !== document.body && !el.classList.contains('bleed') &&
        !el.closest('.bleed') &&
        !el.classList.contains('tex') && !el.classList.contains('grid') &&
        (r.left < -1 || r.top < -1 || r.right > W + 1 || r.bottom > H + 1))
      res.outside.push(`${nameOf(el)} [${Math.round(r.left)},${Math.round(r.top)},` +
                       `${Math.round(r.right)},${Math.round(r.bottom)}]`);
  }

  // ---- 3 字号分级 + 4 底部空白 ----
  // 三档：正文 24 / 注释 20 / 角标 14
  const NOTE = '.fine,.note,.src,.sub,.eyebrow,.deck';
  const MICRO = '.tag,.sec,.lab,.foot,.ed-kicker,.top,.logo,.r,.l,.biglb';
  const foot = document.querySelector('.foot');
  const footTop = foot ? foot.getBoundingClientRect().top : H;
  let maxBottom = 0;
  const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = tw.nextNode())) {
    const t = n.textContent.replace(/\s+/g, '');
    if (!t) continue;
    const p = n.parentElement;
    if (!p || skip(p)) continue;
    const cs = getComputedStyle(p);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) continue;
    const rg = document.createRange(); rg.selectNodeContents(n);
    const rects = [...rg.getClientRects()].filter(r => r.width > 0 && r.height > 0);
    if (!rects.length) continue;

    let fs = parseFloat(cs.fontSize);
    if (p.closest('svg')) {
      const m = p.getScreenCTM ? p.getScreenCTM() : null;
      if (m) fs = fs * Math.sqrt(m.a * m.a + m.b * m.b);
    }
    fs = Math.round(fs * 10) / 10;
    if (!p.closest('.foot') && !p.closest('.tex')) {
      res.sizes[fs] = (res.sizes[fs] || 0) + 1;
      if (fs > res.maxFont) res.maxFont = fs;
      // S29：封面标题最大字号（h1 / .h1 / .h1-ed 内）
      if (p.closest('h1,.h1,.h1-ed') && fs > res.titleMax) res.titleMax = fs;
    }
    res.chars += t.length;

    const isNote = !!p.closest(NOTE);
    const isMicro = !!p.closest(MICRO);
    const isDiagram = !!p.closest('svg');          // 图内标注单独一档
    const lim = isDiagram ? 16 : (isMicro ? 14 : (isNote ? 20 : 24));
    if (fs < lim) res.small.push(`${fs}px「${t.slice(0, 16)}」`);

    if (!p.closest('.foot')) for (const r of rects) {
      maxBottom = Math.max(maxBottom, Math.min(r.bottom, H));
      // 记录"最大字号元素"的底边，用于判断封面重心
      if (!p.closest('svg') && fs === res.maxFont)
        res.bigBottom = Math.max(res.bigBottom, Math.min(r.bottom, H));
    }
  }

  // 非文字的图形也计入正文最低点
  for (const el of document.querySelectorAll('.body *, .art, .banner, .entry, .req, svg')) {
    if (skip(el) || el.closest('.foot')) continue;
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && r.height < H * 0.9)
      maxBottom = Math.max(maxBottom, Math.min(r.bottom, H));
  }
  res.footTop = Math.round(footTop);
  res.maxBottom = Math.round(maxBottom);
  res.blank = (footTop - maxBottom) / H;

  // ---- S11 间距纪律（告警）：页头/正文用到的不同间距值不宜超过 7 种 ----
  const sp = {};
  for (const el of document.querySelectorAll('.head *, .body *')) {
    if (skip(el) || el.closest('svg')) continue;
    const cs = getComputedStyle(el);
    ['marginTop', 'marginBottom', 'rowGap'].forEach(k => {
      const v = Math.round(parseFloat(cs[k]));
      // 只看 0-80px 的节奏区间；更大的值来自 margin:auto 的实际解析，不算间距设计
      if (v > 0 && v <= 80) sp[v] = (sp[v] || 0) + 1;
    });
  }
  res.spacings = Object.keys(sp).map(Number).sort((a, b) => a - b);

  // ---- S10 比例条闭合：flex 合计 = data-sum，且标注百分比 = 实算百分比 ----
  const spec = document.querySelector('.spec[data-sum]');
  if (spec) {
    const sum = parseFloat(spec.dataset.sum);
    let acc = 0;
    const kids = [...spec.children];
    kids.forEach(el => {
      const f = parseFloat((el.style.flex || '').split(' ')[0]);
      if (!isNaN(f)) acc += f;
    });
    if (Math.abs(acc - sum) > 0.01)
      res.ratio.push(`色块 flex 合计 ${acc} ≠ data-sum ${sum}`);
    kids.forEach(el => {
      const pctEl = el.querySelector('.pct');
      if (!pctEl) return;
      const f = parseFloat((el.style.flex || '').split(' ')[0]);
      const shown = parseFloat(pctEl.textContent);
      if (isNaN(f) || isNaN(shown)) return;
      const real = f / sum * 100;
      if (Math.abs(real - shown) > 1)
        res.ratio.push(`标注 ${shown}% ≠ 实算 ${real.toFixed(1)}%（flex ${f}/${sum}）`);
    });
  }
  // ---- S13 跨页一致性：把「应该全系列相同」的量带出去，交给 Python 比对 ----
  // 正文字号取 20-40px 区间里文字量最大的那个值。
  // 注意：不能取"最大字号"——那是标题（如 116px），不是正文，会让这条检查形同虚设。
  let mainFont = null, mainLen = -1;
  for (const k in res.sizes) {
    const v = parseFloat(k);
    if (v < 20 || v > 40) continue;
    const w = res.sizes[k];
    if (w > mainLen) { mainLen = w; mainFont = v; }
  }
  const bodyCS = getComputedStyle(document.body);
  const footEl = document.querySelector('.foot');
  const footFS = footEl
    ? parseFloat(getComputedStyle(footEl.querySelector('.fs') || footEl).fontSize) : null;
  const cardEl = document.querySelector('.card');
  const cardCS = cardEl ? getComputedStyle(cardEl) : null;
  res.series = {
    padLeft: Math.round(parseFloat(bodyCS.paddingLeft) * 10) / 10,
    padRight: Math.round(parseFloat(bodyCS.paddingRight) * 10) / 10,
    footTop: res.footTop,
    footFont: footFS,
    mainFont: mainFont,
    hasFoot: !!footEl,
    cardRadius: cardCS ? Math.round(parseFloat(cardCS.borderTopLeftRadius)) : null,
    cardBorder: cardCS ? cardCS.borderTopColor : null,
    hotBlocks: document.querySelectorAll('.card.hot, .keybox, .row.hot').length
  };

  // ---- S14 封面范式：标题含数量词时，并列结构的条目数必须等于该数量 ----
  res.coverNum = null;
  if (res.isCover) {
    const CN = {'一':1,'两':2,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10};
    const txt = (document.body.innerText || '').replace(/\s+/g, '');
    const m = txt.match(/([0-9]+|[一两二三四五六七八九十])(个|样|条|件|步|招|种|点|问|大|块)/);
    if (m) {
      const n = /[0-9]/.test(m[1]) ? parseInt(m[1], 10) : CN[m[1]];
      const toc = document.querySelectorAll('.toc .it').length;
      const req = document.querySelectorAll('.req .rq').length;
      const cols = document.querySelectorAll('.cols > .card').length;
      const idx = document.querySelectorAll('.idx .row').length;
      const parallel = toc >= 2 ? toc
        : (req >= 2 ? req : (cols >= 2 ? cols : (idx >= 2 ? idx : null)));
      const timeline = document.querySelectorAll('.dates div, .axis, .cd').length > 0;
      res.coverNum = {n: n, word: m[0], parallel: parallel, timeline: timeline};
    }
  }
  // ---- S16 结构指纹：交给 Python 统计整套用了几种页面结构 ----
  // 兼容三套版式：基线模板类、设计档 viz 类、活版编辑设计（V6）类
  const MARKS = ['.spec','.axis','.dotted','.cols','.elist','.rows','.quote','.toc',
                 '.dates','.entry','.req','.tri','.mis','.gantt','.ttab','.hl',
                 '.keybox','.card','.sect','.tbl','.flow',
                 '.ed-lead','.ed-pull','.ed-body','.ic-grid','.ic-item',
                 '.viz-bar','.viz-axis','.viz-gauge','.viz-flow','.viz-tree',
                 '.viz-wave','.viz-table','.figure','.barwrap','.tblwrap','.flowwrap',
                 '.gauge',
                 '.top','.logo','.big','.bigq','.sub','.biglb','.scale','.chips',
                 '.tree','.step','.vbox','.ghost','.grid2','.facts','.pull',
                 '.blk','.cal','.infoline','.stair','.waffle','.qual'];
  res.struct = MARKS.filter(sel => document.querySelector(sel)).map(s => s.slice(1));

  // ---- S25 图标规范采集（v2.1）：内联 SVG 图标必须统一 24 网格 / 2px 描边 ----
  // 只检查"图标"：带 .ic 祖先的 SVG，或 viewBox 为 0 0 24 24 且尺寸 ≤56px 的 SVG。
  // 信息型图表 SVG（viewBox 1074×…）与纸感纹理不算图标。
  res.icons = [];
  for (const el of document.querySelectorAll('svg')) {
    if (skip(el)) continue;
    const r = el.getBoundingClientRect();
    const isIcon = !!el.closest('.ic') ||
      (el.getAttribute('viewBox') === '0 0 24 24' && r.width <= 56 && r.height <= 56);
    if (!isIcon) continue;
    const vb = el.getAttribute('viewBox') || '';
    const sw = el.getAttribute('stroke-width') || getComputedStyle(el).strokeWidth || '';
    const cap = el.getAttribute('stroke-linecap') || '';
    const join = el.getAttribute('stroke-linejoin') || '';
    res.icons.push({vb, sw, cap, join, w: Math.round(r.width), h: Math.round(r.height)});
  }

  // ---- S23/S24 信息型主视觉采集（v2.0 设计档）----
  // 只认"承担真实信息"的视觉：viz-* 组件 / .figure 插画位 / 含 text 的 SVG / 信息表。
  // 装饰性 SVG（纸感纹理 .tex、纯线条母题）不算——它们在 skip 里或没有 text。
  const VIZ_SEL = '.ratio-band,.viz-bar,.viz-axis,.viz-gauge,.viz-flow,.viz-tree,.viz-wave,.viz-table,.figure,.barwrap,.tblwrap,.flowwrap,.gauge,.axis,.tri,.mis,.gantt,.spec,.blk,.cal,.stair,.waffle,.qual';
  const vizEls = [...document.querySelectorAll(VIZ_SEL)].filter(el => {
    if (skip(el) || el.closest('.foot')) return false;
    const r = el.getBoundingClientRect();
    return r.width > 120 && r.height > 60;   // 太小的不算主视觉
  });
  // 信息型内联 SVG：viewBox 存在且内含 text 元素（有标注=承载信息）
  const infoSvgs = [...document.querySelectorAll('svg')].filter(el => {
    if (skip(el) || el.closest('.foot')) return false;
    const hasText = el.querySelector('text');
    const r = el.getBoundingClientRect();
    return hasText && r.width > 200 && r.height > 80;
  });
  const rawViz = [...vizEls, ...infoSvgs];
  // 去重两步：① 同一元素可能同时被 VIZ_SEL 和 infoSvgs 命中，先按元素去重；
  // ② 容器与其内部 SVG 同时命中时只算内层（否则 .waffle > svg 会被计两次，S24 虚高）
  const uniqViz = rawViz.filter((el, i) => rawViz.indexOf(el) === i);
  const allViz = uniqViz.filter(el =>
    !uniqViz.some(o => o !== el && el.contains(o)));
  res.hasViz = allViz.length > 0;
  for (const el of allViz) {
    // 分类：用于整套统计"≥3 种不同可视化类型"
    let kind = 'other';
    if (el.matches('.ratio-band,.viz-bar,.barwrap,.spec')) kind = 'bar';
    else if (el.matches('.blk,.qual,.stair')) kind = 'blocks';
    else if (el.matches('.cal')) kind = 'calendar';
    else if (el.matches('.waffle')) kind = 'unit';
    else if (el.matches('.viz-axis,.axis,.gauge,.viz-gauge')) kind = 'axis-gauge';
    else if (el.matches('.viz-flow,.flowwrap')) kind = 'flow';
    else if (el.matches('.viz-tree,.tri,.mis')) kind = 'tree';
    else if (el.matches('.viz-wave,.viz-table,.tblwrap,.gantt')) kind = 'wave-table';
    else if (el.matches('.figure')) kind = 'illustration';
    else if (el.tagName.toLowerCase() === 'svg') kind = 'svg-diagram';
    if (!res.viz.includes(kind)) res.viz.push(kind);
    const r = el.getBoundingClientRect();
    res.vizArea += r.width * r.height;
  }
  // 正文区面积（用于 S24 占比）
  // 兼容两套版式：有 .body 容器的取它；绝对定位无容器的取"页脚线以上全画布宽"
  // ——否则整页主视觉占比会算成 0%（绝对定位版式没有 .body，这是实测过的盲区）
  const bodyEl = document.querySelector('.body');
  if (bodyEl) {
    const br = bodyEl.getBoundingClientRect();
    res.bodyArea = br.width * Math.max(1, footTop - br.top);
  } else {
    res.bodyArea = footTop * W;
  }
  res.vizRatio = res.bodyArea > 0 ? res.vizArea / res.bodyArea : 0;

  // ---- S18 意外折行：不该断开的整体（日期/数值/网址）被折成两行 ----
  res.wraps = [];
  const NOWRAP = /(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|\d+\.\d+|\d+\s*[:：]\s*\d+|[A-Za-z0-9.\-]+\.(?:cn|com|net|org)|\d+\s*(?:分|天|年|人|所|条|个|步|空)\s*[×xX]\s*\d+)/;
  {
    const tw2 = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let m2;
    while ((m2 = tw2.nextNode())) {
      const raw = (m2.textContent || '').trim();
      if (!raw || raw.length > 40) continue;
      const p2 = m2.parentElement;
      if (!p2 || skip(p2) || p2.closest('.foot')) continue;
      const mm = raw.match(NOWRAP);
      if (!mm) continue;
      const rg2 = document.createRange(); rg2.selectNodeContents(m2);
      const lines = [...rg2.getClientRects()].filter(r => r.width > 0 && r.height > 0).length;
      if (lines > 1) res.wraps.push(`${mm[0]}（${raw.slice(0, 14)}）`);
    }
  }
  // ---- S28 孤字成行 / 固定词组拆行（v2.5 告警） ----
  // 第18篇实测：05「申请方式」末行只剩「请。」；06 校名末字掉行；04 标题「名次」被拆两行。
  // S18 只管日期/数值/网址，管不到中文词组与孤字，这里补上。
  res.orphans = [];
  res.splitTerms = [];
  {
    const PROTECT = ['招生简章','高水平运动队','综合评价','外国语中学','国家集训队',
      '多元卓越','强基计划','自主招生','高考成绩','本科批次线','港澳高校','保送生',
      '报名截止','视频面试'];
    const tw4 = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let n4;
    while ((n4 = tw4.nextNode())) {
      const raw = n4.textContent || '';
      const txt = raw.trim();
      if (txt.length < 2 || txt.length > 200) continue;
      const p4 = n4.parentElement;
      if (!p4 || skip(p4)) continue;
      if (p4.closest('svg,.foot,.src,.note,.fine')) continue;
      const cs4 = getComputedStyle(p4);
      if (cs4.display === 'none' || cs4.visibility === 'hidden') continue;
      if (parseFloat(cs4.fontSize) < 20) continue;
      // 逐字取行 top，按行分组
      const lines = [];
      let cur = '', lineTop = null;
      for (let i = 0; i < raw.length; i++) {
        const ch = raw[i];
        if (/\s/.test(ch)) { if (cur) cur += ch; continue; }
        const rg4 = document.createRange();
        rg4.setStart(n4, i); rg4.setEnd(n4, i + 1);
        const rr = rg4.getClientRects();
        if (!rr.length) continue;
        const top = Math.round(rr[0].top);
        if (lineTop === null) lineTop = top;
        else if (Math.abs(top - lineTop) > 4) {
          lines.push({text: cur, top: lineTop});
          cur = ''; lineTop = top;
        }
        cur += ch;
      }
      if (cur) lines.push({text: cur, top: lineTop});
      if (lines.length < 2) continue;
      const last = lines[lines.length - 1].text.replace(/\s+/g, '');
      if (last.length <= 1)
        res.orphans.push(`「${txt.slice(0, 18)}」末行只剩「${last}」`);
      for (const term of PROTECT) {
        let idx = raw.indexOf(term);
        while (idx >= 0) {
          const rgT = document.createRange();
          rgT.setStart(n4, idx); rgT.setEnd(n4, idx + term.length);
          const rects = [...rgT.getClientRects()].filter(r => r.width > 0 && r.height > 0);
          const tops = new Set(rects.map(r => Math.round(r.top / 8)));
          if (tops.size > 1)
            res.splitTerms.push(`「${term}」被拆成 ${tops.size} 行`);
          idx = raw.indexOf(term, idx + term.length);
        }
      }
    }
  }
  // ---- S27 收束块间距：pull 与前一内容块的空隙 ----
  // 实测：空隙 >120px 时，读者会把引言读成"甩在下面的一行小字"，
  // 即使 S15（中部空洞 ≥200px）判定合格。这条守的是观感，不是数值合规。
  res.pullGap = null;
  {
    const pull = document.querySelector('.pull');
    if (pull) {
      const pt = pull.getBoundingClientRect().top;
      let last = 0;
      document.querySelectorAll('body *').forEach(el => {
        if (el === pull || el.contains(pull) || pull.contains(el)) return;
        if (skip(el) || el.closest('.top,.foot')) return;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return;
        const r = el.getBoundingClientRect();
        if (r.height > 6 && r.bottom <= pt + 2 && r.bottom > last) last = r.bottom;
      });
      if (last > 0) res.pullGap = Math.round(pt - last);
    }
  }

  // ---- S21 胶囊被拉宽：.chip/.badge/.tag 应该只包住文字 ----
  res.stretched = [];
  document.querySelectorAll('.chip,.badge,.tag').forEach(el => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const pad = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight);
    const rg = document.createRange(); rg.selectNodeContents(el);
    const tw = rg.getBoundingClientRect().width;
    if (tw > 0 && r.width - pad - tw > 12)
      res.stretched.push(`${nameOf(el)} 宽 ${Math.round(r.width)}px，文字只有 ${Math.round(tw)}px`);
  });
  // ---- S22 块重叠：两个互不包含的文字块压在一起 ----
  // 绝对定位块之间互不知情，溢出检查看不出来，只能靠矩形相交。
  res.overlaps = [];
  const leaves = [];
  {
    const seen = new Set();
    const tw3 = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let n3;
    while ((n3 = tw3.nextNode())) {
      const t = (n3.textContent || '').trim();
      if (!t) continue;
      const p2 = n3.parentElement;
      if (!p2 || skip(p2) || p2.closest('svg')) continue;
      const cs = getComputedStyle(p2);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      // inline 元素跨行时 getBoundingClientRect 返回联合矩形，会与上下行假重叠
      if (cs.display === 'inline') continue;
      // 设计性叠压（活版编辑的巨号压标题）不判重叠——用 .overlap 显式声明；
      // 负 margin 做光学对齐的元素（巨号字的垂直对齐）同样不算重叠
      if (p2.classList.contains('overlap') || p2.closest('.overlap')) continue;
      if (parseFloat(cs.marginTop) < 0 || parseFloat(cs.marginBottom) < 0) continue;
      if (seen.has(p2)) continue;
      seen.add(p2);
      leaves.push(p2);
    }
  }
  for (let i = 0; i < leaves.length; i++) {
    for (let j = i + 1; j < leaves.length; j++) {
      const a = leaves[i], b = leaves[j];
      if (a.contains(b) || b.contains(a)) continue;
      const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
      if (ra.width <= 0 || rb.width <= 0) continue;
      const ox = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
      const oy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
      if (ox <= 2 || oy <= 2) continue;
      const minArea = Math.min(ra.width * ra.height, rb.width * rb.height);
      if (ox * oy > minArea * 0.08)
        res.overlaps.push(`${nameOf(a)} ∩ ${nameOf(b)}（${Math.round(ox)}×${Math.round(oy)}px）`);
    }
  }
  return res;
}
"""


def child_dir(name):
    """把参数解析成基线文件夹下的直接子目录，只禁路径穿越。"""
    bconfig.safe_name(name, '目录名')
    path = os.path.join(BASE, name)
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(BASE):
        raise SystemExit('目录必须直接位于基线文件夹下：%r' % name)
    return path


def child_file(dir_path, name):
    """在已校验的目录内拼一个文件名，同样只禁路径穿越。"""
    bconfig.safe_name(name, '文件名')
    return os.path.join(dir_path, name)


def find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    raise SystemExit('找不到 Chrome / Edge：请在 assets/配置.json 的「浏览器」里写上可执行文件路径')


def inject_base_css(html):
    """注入 base.css，并按配置覆盖字体来源（换系统时只改配置）。"""
    css_uri = 'file:///' + BASE_CSS.replace('\\', '/')
    html = html.replace('__BASE_CSS__', css_uri)
    font = CFG.get('字体')
    if font:
        # 同 family 同字重的 @font-face 后者胜出，所以放在 head 末尾即可覆盖 base.css
        override = ('<style>@font-face{font-family:"NotoSC";src:url("%s");'
                    'font-weight:100 900;font-display:block}</style>' % font)
        html = html.replace('</head>', override + '</head>', 1)
    return html


def stamp_logo(src, spec):
    lg = src.resize(spec['size'], Image.LANCZOS)
    r, g, b, a = lg.split()
    a = a.point(lambda x: int(x * spec['alpha']))
    return Image.merge('RGBA', (r, g, b, a)), spec['pos']


def save_atomic(im, dst):
    tmp = dst + '.tmp.png'
    im.save(tmp)
    for _ in range(15):
        try:
            os.replace(tmp, dst)
            return
        except OSError:
            time.sleep(1)
    raise OSError('目标文件被占用，请关闭预览后重跑：' + dst)


def audit_palette(html_text):
    """静态扫描：返回令牌外的色值集合。"""
    bad = set()
    for hx in re.findall(r'#([0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})\b', html_text):
        norm = '#' + hx.upper()
        if len(hx) == 3:
            norm = '#' + ''.join(c * 2 for c in hx).upper()
        if norm not in PALETTE:
            bad.add(norm)
    return sorted(bad)


def audit_stale(src_dir, out_dir):
    """时间戳审计：图比源旧 / 缺图 / 孤儿图。

    改了 HTML 忘重渲染，画面看着正常、内容却是旧的——这是最隐蔽的"假通过"。
    """
    rows = []
    if not os.path.isdir(out_dir):
        return rows
    stems = {os.path.splitext(os.path.basename(p))[0]
             for p in glob.glob(os.path.join(src_dir, '*.html'))}
    for stem in sorted(stems):
        html = os.path.join(src_dir, stem + '.html')
        png = os.path.join(out_dir, stem + '.png')
        if not os.path.exists(png):
            rows.append((stem, '缺图（源有、图无）'))
        elif os.path.getmtime(png) < os.path.getmtime(html):
            rows.append((stem, '图比源旧（改了 HTML 没重渲染）'))
    for png in glob.glob(os.path.join(out_dir, '*.png')):
        stem = os.path.splitext(os.path.basename(png))[0]
        if stem not in stems:
            rows.append((stem, '孤儿图（源已删、图还在）'))
    return rows


def blank_bands(img, min_len=80, thr=10, ratio=0.02):
    """逐行找空白带，返回 [(y0, y1, 长度)]。

    做法：先横向降采样到 100 列（把 26px 点阵平均掉，否则每行都有点、永远判不出空白），
    再按「非背景像素占比 < 2%」定空白行，连续 ≥80px 记一条带。

    这是把「留白」从总量百分比升级成分区判定：标题下的呼吸、块间的间距、中部的大洞、
    底部的空，性质完全不同，只有位置能区分。
    """
    if np is None:
        return []
    g = img.convert('L')
    small = g.resize((100, g.size[1]), Image.BOX)
    arr = np.asarray(small, dtype=np.float32)
    bg = float(np.median(arr))
    blank = (np.abs(arr - bg) > thr).mean(axis=1) < ratio
    bands, y, n = [], 0, blank.shape[0]
    while y < n:
        if not blank[y]:
            y += 1
            continue
        y0 = y
        while y < n and blank[y]:
            y += 1
        if y - y0 >= min_len:
            bands.append((y0, y, y - y0))
    return bands


def classify_bands(bands, h=None, is_cover=False):
    """按位置判性质，标准取自外部 Skill 的实战结论：

    | 位置            | 性质        | 处理 |
    | 标题下方 80-150 | 呼吸        | 保留 |
    | 块之间 50-100   | 卡片间距    | 保留 |
    | 中部 200+       | 缺陷(不均)  | 返工 |
    | 底部 150+       | 缺陷(不够)  | 告警 |
    """
    h = h or H
    out = []
    for y0, y1, ln in bands:
        r0 = y0 / h
        if ln >= 200 and r0 < 0.72 and is_cover:
            verdict, bad = '封面留白（构图）', False
        elif ln >= 200 and r0 < 0.72:
            verdict, bad = '中部大洞', True
        elif r0 >= 0.72:
            if ln >= 150:
                verdict, bad = '底部空（内容不够）', False
            else:
                verdict, bad = '底部收尾', False
        elif y1 / h <= 0.45:
            verdict, bad = '呼吸（保留）', False
        else:
            verdict, bad = '卡片间距（保留）', False
        # 封面的留白是构图，不做缺陷判定
        out.append((y0, y1, ln, verdict, bad and not is_cover))
    return out



ANCHORS = [
    ('纸底', (243, 239, 233)),
    ('白', (255, 255, 255)),
    ('浅橙', (253, 241, 234)),
    ('墨蓝', (30, 58, 95)),
    ('正文灰', (140, 150, 165)),
    ('朱砂', (229, 103, 60)),
]


def color_area(img):
    """按最近锚点色分类，统计四档面积占比（%）。朱砂只该占 3-10%。"""
    if np is None:
        return None
    arr = np.asarray(img.convert('RGB').resize((320, 427), Image.BOX), dtype=np.int16)
    flat = arr.reshape(-1, 3).astype(np.int32)
    d = np.stack([np.abs(flat - np.array(c, dtype=np.int32)).sum(axis=1)
                  for _, c in ANCHORS], axis=1)
    idx = d.argmin(axis=1)
    tot = float(flat.shape[0])
    return {name: float((idx == i).sum()) / tot * 100.0
            for i, (name, _) in enumerate(ANCHORS)}


def css_integrity(paths):
    """花括号配平检查。少一个 `}` 会让后续规则被静默丢弃，整套图同时坏。"""
    bad = []
    for p in paths:
        try:
            txt = open(p, encoding='utf-8').read()
        except OSError:
            continue
        o, c = txt.count('{'), txt.count('}')
        if o != c:
            bad.append('%s 花括号 %d 开 / %d 闭' % (os.path.basename(p), o, c))
    return bad


def archive_sources(src_dir):
    """改前留档：把当前 HTML 复制到 _存档/<源目录>/<时间戳>/。"""
    import shutil
    from datetime import datetime
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    dst = os.path.join(BASE, '_存档', os.path.basename(src_dir), stamp)
    os.makedirs(dst, exist_ok=True)
    n = 0
    for p in glob.glob(os.path.join(src_dir, '*.html')):
        shutil.copy2(p, os.path.join(dst, os.path.basename(p)))
        n += 1
    return dst, n


def series_audit(rows):
    """跨页一致性 + 结构多样性 + 封面数量词对账。返回 (errors, warns)。"""
    issues, warns = [], []
    skip_on_cover = {'mainFont', 'cardRadius', 'cardBorder'}

    def collect(field):
        vals = {}
        for stem, ok, r, sizes, errs, w in rows:
            # 活版编辑设计的封面不设页脚，页脚相关字段自然为 None，不参与比对
            if field in skip_on_cover and r.get('isCover'):
                continue
            # 没有页脚的页（如封面无页脚的设计）不参与页脚字段比对
            if field in ('footTop', 'footFont') and not (r.get('series') or {}).get('hasFoot'):
                continue
            v = (r.get('series') or {}).get(field)
            if v is None:
                continue
            key = round(float(v), 1) if isinstance(v, (int, float)) else str(v)
            vals.setdefault(key, []).append(stem)
        return vals

    checks = [
        ('padLeft', '左页边距'), ('padRight', '右页边距'),
        ('footTop', '页脚线纵坐标'), ('footFont', '页脚字号'),
        ('mainFont', '正文字号'), ('cardRadius', '卡片圆角'),
        ('cardBorder', '卡片描边色'),
    ]
    for field, label in checks:
        vals = collect(field)
        if len(vals) > 1:
            detail = '；'.join(
                '%s（%d 页：%s）' % (k, len(v), '、'.join(s[:2] for s in v[:3]))
                for k, v in sorted(vals.items(), key=lambda kv: -len(kv[1])))
            issues.append('%s 不一致 —— %s' % (label, detail))

    # S16 结构多样性：内页至少 3 种不同结构（v2.0 修漏洞：空签名不计入）
    inner = [(stem, r) for stem, ok, r, *_ in rows if not r.get('isCover')]
    sigs = {}
    empty_sig_pages = []
    for stem, r in inner:
        marks = sorted(r.get('struct') or [])
        if not marks:
            empty_sig_pages.append(stem)
            continue
        sig = ','.join(marks)
        sigs.setdefault(sig, []).append(stem)
    if len(inner) >= 3 and len(sigs) < 3:
        issues.append('结构多样性不足：%d 张内页只有 %d 种有效结构（要求 ≥3，空结构不计）—— '
                      '同一模板复制到底，读者会失去节奏' % (len(inner), len(sigs)))
    if empty_sig_pages:
        issues.append('无结构标记的内页：%s —— 没有任何可识别的页面结构，'
                      '不能靠纯文字堆叠凑数' % '、'.join(empty_sig_pages[:5]))

    # S23 视觉转译（v2.0 硬门槛）：整套图必须有信息型主视觉，且类型 ≥3 种
    viz_pages = [(stem, r) for stem, r in inner if r.get('hasViz')]
    if inner and len(viz_pages) < max(1, (len(inner) + 1) // 2):
        issues.append('S23 视觉转译不足：%d 张内页只有 %d 张含信息型主视觉'
                      '（要求内页半数以上）—— 纯文字套装不合格，'
                      '按 05-设计先行规范 §5 把信息画成图' % (len(inner), len(viz_pages)))
    all_kinds = set()
    for stem, r in viz_pages:
        all_kinds.update(r.get('viz') or [])
    if viz_pages and len(all_kinds) < 3:
        issues.append('S23 可视化类型单一：整套只有 %d 种（%s），要求 ≥3 种 —— '
                      '同一类图复制到底，没有信息转译的层次'
                      % (len(all_kinds), '、'.join(sorted(all_kinds)) or '无'))

    # S17 封面数量词 vs 内页数（告警，数量词未必指页数）
    cover_nums = [r['coverNum'] for stem, ok, r, *_ in rows if r.get('coverNum')]
    if cover_nums and inner:
        n = cover_nums[0]['n']
        if n != len(inner) and n != len(rows):
            warns.append('封面数量词「%s」＝%d，但本套共 %d 张（内页 %d 张）—— '
                         '若该数字指的是卡片总数，读者会数出缺口'
                         % (cover_nums[0]['word'], n, len(rows), len(inner)))
    return issues, warns


def resolve_article(article, sub):
    """<发布目录>/<文章目录>/<子目录>，名字与根目录都交给 bconfig 解析。

    发布目录名、子目录约定都在 assets/配置.json 里，换路径或团队命名不同都不用改代码。
    """
    return bconfig.resolve_article(article, sub)


def allowed_roots():
    """允许写盘的两个根：基线文件夹本身，以及发布根目录。"""
    return [os.path.realpath(BASE), os.path.realpath(bconfig.publish_root())]


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument('only', nargs='*', help='只渲染这些文件名前缀')
    ap.add_argument('--src', default='templates', help='基线文件夹下的子目录名')
    ap.add_argument('--out', default='模板渲染', help='基线文件夹下的子目录名')
    ap.add_argument('--logo-out', default='模板渲染_带logo', help='基线文件夹下的子目录名')
    ap.add_argument('--preview', default='_预览', help='基线文件夹下的子目录名')
    ap.add_argument('--no-logo', action='store_true')
    ap.add_argument('--strict-palette', action='store_true')
    ap.add_argument('--archive', action='store_true',
                    help='渲染前把当前 HTML 复制到 _存档/，便于回滚到上一版')
    # 在别的会话/文章目录里直接渲染：--article 15-期中定位 [--sub html]
    ap.add_argument('--article', help='04-发布 下的文章目录名；给了它就不用 --src/--out')
    ap.add_argument('--sub', default='html', help='文章目录下放 HTML 的子目录名（默认 html）')
    ap.add_argument('--export', choices=sorted(EXPORT.keys()), default='1242',
                    help='成品像素尺寸；设计单位固定 1242×1656，导出可等比缩放')
    args = ap.parse_args()
    exp_w, exp_h = EXPORT[args.export]

    if args.article:
        # 直接吃 <发布目录>/<文章>/<html子目录>，输出到同文章的 原图/成品 子目录
        src_dir = resolve_article(args.article, args.sub)
        out_dir = resolve_article(args.article, CFG['原图子目录'])
        logo_dir = resolve_article(args.article, CFG['成品子目录'])
        prev_dir = child_dir(args.preview)
    else:
        src_dir = child_dir(args.src)
        out_dir = child_dir(args.out)
        logo_dir = child_dir(args.logo_out)
        prev_dir = child_dir(args.preview)
    if not os.path.isdir(src_dir):
        raise SystemExit('源目录不存在：' + (args.article or args.src))
    for d in (out_dir, logo_dir, prev_dir):
        os.makedirs(d, exist_ok=True)

    files = []
    for path in sorted(glob.glob(os.path.join(src_dir, '*.html'))):
        files.append(path)
    if args.only:
        files = [f for f in files if os.path.basename(f).split('-')[0] in args.only
                 or any(os.path.basename(f).startswith(p) for p in args.only)]
    if not files:
        raise SystemExit('没有找到 HTML：' + args.src)

    logo_src = Image.open(LOGO_PNG).convert('RGBA')
    fails = 0
    rows = []

    # 渲染前先查上一轮遗留：图比源旧 / 缺图 / 孤儿图（改了 HTML 忘重渲染是最常见的假通过）
    stale = audit_stale(src_dir, out_dir)
    if stale:
        print('!' * 72)
        print('时间戳审计：发现 %d 项遗留，先提示，本轮会重渲染覆盖' % len(stale))
        for stem, why in stale[:12]:
            print('  ! %s —— %s' % (stem, why))
        print()

    # S20 CSS 完整性：少一个 } 会让后续规则被静默丢弃，整套图同时坏
    css_bad = css_integrity([BASE_CSS] + files)
    if css_bad:
        print('!' * 72)
        for x in css_bad:
            print('  ✗ CSS 花括号不配平：' + x)
        fails += 1

    if args.archive:
        dst, n = archive_sources(src_dir)
        print('改前留档：%d 个 HTML → %s' % (n, dst))

    with sync_playwright() as pw:
        br = pw.chromium.launch(executable_path=find_chrome(), args=['--hide-scrollbars'])
        pg = br.new_page(viewport={'width': W, 'height': H}, device_scale_factor=1)

        for f in files:
            stem = os.path.splitext(os.path.basename(f))[0]
            bconfig.safe_name(stem, '页面文件名')
            raw = open(f, encoding='utf-8').read()
            palette_bad = audit_palette(raw)

            # 注入 base.css，落到预览目录下的临时文件再渲染
            tmp_html = os.path.abspath(child_file(prev_dir, '_tmp_' + stem + '.html'))
            if not any(tmp_html.startswith(r + os.sep) for r in allowed_roots()):
                raise SystemExit('拒绝写入允许范围外的路径：' + tmp_html)
            Path(tmp_html).write_text(inject_base_css(raw), encoding='utf-8')
            pg.goto('file:///' + tmp_html.replace('\\', '/') + '?v=' + str(int(time.time() * 1000)))
            pg.wait_for_load_state('networkidle')
            pg.evaluate('document.fonts.ready')
            pg.wait_for_timeout(420)

            r = pg.evaluate(CHECK_JS)
            acc = pg.evaluate(AUDIT_JS)
            png = child_file(out_dir, stem + '.png')
            pg.screenshot(path=png)
            im = Image.open(png).convert('RGBA')
            assert im.size == (W, H), im.size
            bands = classify_bands(blank_bands(im), is_cover=r['isCover'])

            if not args.no_logo:
                spec = LOGO_SPEC['cover' if r['isCover'] else 'default']
                logo, pos = stamp_logo(logo_src, spec)
                im.alpha_composite(logo, pos)
            rgb = im.convert('RGB')
            # 署名在设计单位里压好，再一次性等比缩到导出尺寸
            if (exp_w, exp_h) != (W, H):
                rgb = rgb.resize((exp_w, exp_h), Image.LANCZOS)
            save_atomic(rgb, child_file(logo_dir, stem + '.png'))
            rgb.resize((900, int(exp_h * 900 / exp_w)), Image.LANCZOS).save(
                child_file(prev_dir, 'p_' + stem + '.jpg'), quality=88)

            # ---- 判定 ----
            sizes = sorted(float(k) for k in r['sizes'].keys())
            errs = []
            warns = []
            if r['overflow']:
                errs.append('溢出/截断：' + '；'.join(r['overflow'][:4]))
            if r['outside']:
                errs.append('超出画布：' + '；'.join(r['outside'][:4]))
            if r['small']:
                errs.append('字号过小：' + '；'.join(r['small'][:6]))
            if r.get('ratio'):
                errs.append('比例不闭合：' + '；'.join(r['ratio'][:4]))
            if r['isCover']:
                # 封面：主视觉重心必须落在上 80%（大字号元素不压底），底部留白不计
                if r['bigBottom'] > H * 0.80:
                    errs.append('封面重心过低：最大字底边 %.0f%% > 80%%'
                                % (r['bigBottom'] / H * 100))
            elif not r.get('isClosing') and r['blank'] > (0.15 if r.get('hasViz') else 0.08):
                # S4 v2.0：含信息型主视觉的页放宽到 15%（放图不该被判不合格）
                # v2.3：收尾页（.cta / body.closing）豁免——收尾页职责是收束，不是铺满
                lim = 15 if r.get('hasViz') else 8
                errs.append('底部空白 %.1f%% > %d%%' % (r['blank'] * 100, lim))
            # S24 主视觉占比（v2.0）：含主视觉的页，面积占正文区 25-55%
            if r.get('hasViz') and not r['isCover']:
                ratio = r.get('vizRatio', 0)
                if ratio < 0.25 or ratio > 0.55:
                    warns.append('主视觉占比 %.0f%% 不在 25-55%% 区间 —— '
                                 '主视觉应占 35-50%%（V3.3），过小是装饰、过大挤正文'
                                 % (ratio * 100))
            # S15 留白分区：中部大洞是缺陷，与底部留白不是一回事
            if not r['isCover']:
                # 含插画位的页：插画内部留白是构图，不是版面缺陷（S15 豁免）
                holes = [] if r.get('hasViz') else [b for b in bands if b[4]]
                if holes:
                    errs.append('中部大洞：' + '；'.join(
                        'y %d-%d 空 %dpx' % (b[0], b[1], b[2]) for b in holes[:3]))
                voids = [] if r.get('hasViz') else [b for b in bands if b[3].startswith('底部空')]
                if voids and not r.get('isClosing'):
                    warns.append('底部墨迹只到 y%d，其上空白 %dpx —— 内容偏少，'
                                 '补一条内容或加大块内留白，不要靠撑容器'
                                 % (voids[0][0], voids[0][2]))
            # S14 封面范式
            cn = r.get('coverNum')
            if cn and cn.get('parallel') is not None and cn['parallel'] != cn['n']:
                errs.append('封面数量词「%s」＝%d，但并列结构有 %d 条——读者会数数以为漏了；'
                            '改成时间轴式，或让条目数等于 %d'
                            % (cn['word'], cn['n'], cn['parallel'], cn['n']))
            elif cn and cn.get('parallel') is None and not cn.get('timeline'):
                warns.append('封面有数量词「%s」但既无并列结构也无时间轴，范式不明确，需人工确认'
                             % cn['word'])
            rhythm_floor = 100 if r['isCover'] else 60
            if r['maxFont'] < rhythm_floor:
                errs.append('字号节奏不足：最大字 %.0fpx < %dpx' % (r['maxFont'], rhythm_floor))
            if len(sizes) > 14:
                warns.append('字号层级 %d 种 > 14 种' % len(sizes))
            spaces = r.get('spacings') or []
            if len(sizes) < 3:
                warns.append('字号层级只有 %d 种，缺层级' % len(sizes))
            if palette_bad:
                msg = '调色板越界：' + ' '.join(palette_bad)
                (errs if args.strict_palette else warns).append(msg)

            # S18 意外折行
            if r.get('wraps'):
                warns.append('整体被折行：' + '、'.join(r['wraps'][:3])
                             + '（日期/数值/网址不该断成两行，加 .nowrap）')

            # S28 孤字成行 / 固定词组拆行（v2.5 告警）
            if r.get('orphans'):
                warns.append('孤字成行：' + '、'.join(list(dict.fromkeys(r['orphans']))[:3])
                             + '（末行只剩 1 字——加宽标签列 / 调 gap / 改断行）')
            if r.get('splitTerms'):
                warns.append('固定词组被拆行：' + '、'.join(list(dict.fromkeys(r['splitTerms']))[:4])
                             + '（固定词组不可断开——加 .nowrap 或改断行/缩短标题）')

            # S29 封面标题主导（v2.5 告警）：标题必须是封面最大字，非叠压封面 ≥128px
            if r['isCover'] and not r.get('hasOverlapDecl') and r.get('titleMax', 0) > 0:
                tm = r['titleMax']
                if tm < r['maxFont'] - 1:
                    warns.append('封面最大字不是标题：标题 %.0fpx / 最大 %.0fpx —— '
                                 '封面空间优先给标题' % (tm, r['maxFont']))
                if tm < 128:
                    warns.append('封面标题 %.0fpx < 128px —— 压缩主视觉（日历/卡片）把空间还给标题'
                                 % tm)

            # S25 图标规范（v2.1）：统一 24 网格 / 2px 描边 / round cap+join
            icons = r.get('icons') or []
            bad_vb = [i for i in icons if i['vb'] != '0 0 24 24']
            bad_sw = [i for i in icons if str(i['sw']).strip() not in ('2', '2px')]
            bad_cap = [i for i in icons if i['cap'] not in ('round', '')]
            bad_join = [i for i in icons if i['join'] not in ('round', '')]
            if bad_vb:
                warns.append('图标 viewBox 非 24 网格：%d 个（要求 0 0 24 24，见 06 规范 §4）' % len(bad_vb))
            if bad_sw:
                errs.append('图标描边不规范：%d 个 stroke-width 非 2（实测 %s）—— 图标语言必须统一'
                            % (len(bad_sw), '/'.join(sorted(set(str(i['sw']) for i in bad_sw))[:3])))
            if bad_cap or bad_join:
                warns.append('图标线帽/连接非 round：%d 个（Lucide/M3 规范要求 round cap+join）'
                             % (len(bad_cap) + len(bad_join)))

            # S27 收束块间距（告警）：>120px 引言会被读成"甩在下面"
            pullgap = r.get('pullGap')
            if pullgap is not None and pullgap > 120:
                warns.append('收束块与上文间距 %dpx > 120px —— 引言会被读成孤立的一行，'
                             '把空隙还给内容（加高主视觉/块间距），或给 .pull 加 .attach' % pullgap)

            # S21 胶囊被拉宽
            if r.get('stretched'):
                errs.append('眉标/标签被拉宽：' + '；'.join(r['stretched'][:3])
                            + '（flex 列里要加 align-self:flex-start）')

            # S22 块重叠
            if r.get('overlaps'):
                errs.append('文字块重叠：' + '；'.join(r['overlaps'][:3]))

            # S19 色彩四档面积
            area = color_area(im)
            if area:
                accent = area.get('朱砂', 0)
                paperish = area.get('纸底', 0) + area.get('白', 0) + area.get('浅橙', 0)
                if accent > 10:
                    warns.append('朱砂面积 %.1f%% > 10%% —— 强调色过量，等于没有强调' % accent)
                if paperish < 55:
                    warns.append('纸底+白仅 %.0f%% < 55%% —— 版面过重' % paperish)

            # S26 强调点聚类计数（v2.2 硬门槛；templates/ 为历史模板，暂只告警）
            if acc['count'] > 6 or acc['flags']:
                hits = []
                if acc['count'] > 6:
                    hits.append('强调点 %d 个 > 6（语义≤3、结构≤2）' % acc['count'])
                hits.extend('零容忍：' + m for m in acc['flags'])
                target = warns if os.path.basename(os.path.dirname(f)) == 'templates' else errs
                target.extend(hits)

            ok = not errs
            fails += (0 if ok else 1)
            rows.append((stem, ok, r, sizes, errs, warns))

            print('=' * 72)
            print('%s  %s' % (stem, '通过' if ok else '不合格'))
            print('  正文 %d 字 · 字号 %d 种(%s) · 最大 %.0fpx'
                  % (r['chars'], len(sizes),
                     ','.join('%g' % s for s in sizes[:10]), r['maxFont']))
            print('  底部空白 %.1f%%（正文最低 %d / 页脚 %d）'
                  % (r['blank'] * 100, r['maxBottom'], r['footTop']))
            if spaces:
                print('  间距清单 %d 种：%s' % (len(spaces),
                      ','.join(str(x) for x in spaces)))
            if bands:
                print('  空白带：' + '；'.join(
                    'y%d-%d %dpx %s' % (b[0], b[1], b[2], b[3]) for b in bands[:5]))
            if r['isCover']:
                print('  主视觉底边 %.0f%%（上限 80%%）' % (r['bigBottom'] / H * 100))
            for e in errs:
                print('  ✗ ' + e)
            for w in warns:
                print('  ! ' + w)
        br.close()

    print('\n' + '=' * 72)
    # S13/S16/S17 系列级：单页都合格，摆在一起参差，是另一类问题
    ser_err, ser_warn = series_audit(rows) if len(rows) > 1 else ([], [])
    if len(rows) > 1:
        if ser_err:
            print('跨页/系列检查：不合格（%d 项）' % len(ser_err))
            for x in ser_err:
                print('  ✗ ' + x)
            fails += 1
        else:
            print('跨页/系列检查：通过（边距·页脚·正文字号·圆角·描边色 全系列一致；'
                  '结构 ≥3 种）')
        for x in ser_warn:
            print('  ! ' + x)
    print('合计 %d 页，通过 %d，不合格 %d' % (len(rows), len(rows) - fails, fails))
    print('设计单位 %d×%d → 导出 %d×%d' % (W, H, exp_w, exp_h))
    print('基线版本 v%s' % bconfig.version())
    if stale:
        print('留意：本轮开始前有 %d 项时间戳遗留，已由本次重渲染覆盖' % len(stale))
    manifest = []
    for stem, ok, r, sizes, errs, warns in rows:
        manifest.append({'file': stem, 'pass': ok, 'chars': r['chars'],
                         'sizes': sizes, 'maxFont': r['maxFont'],
                         'blank': round(r['blank'], 4),
                         'ratio': r.get('ratio', []),
                         'export': [exp_w, exp_h],
                         'errors': errs, 'warnings': warns})
    out = os.path.abspath(child_file(out_dir, '_manifest.json'))
    if not any(out.startswith(r + os.sep) for r in allowed_roots()):
        raise SystemExit('拒绝写入允许范围外的路径：' + out)
    payload = {'baseline': 'v' + bconfig.version(),
               'export': [exp_w, exp_h],
               'pages': manifest}
    Path(out).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    print('清单：' + out)
    sys.exit(0 if fails == 0 else 1)


if __name__ == '__main__':
    main()
