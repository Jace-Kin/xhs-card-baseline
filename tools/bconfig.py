# -*- coding: utf-8 -*-
"""基线的可移植配置与名字校验。

设计目标：换路径、换机器、分享给同事，只改 assets/配置.json，不动代码。

名字校验的原则是「只禁路径穿越，不禁命名习惯」——
早期版本用白名单正则（只允许中文/字母/数字/_/-/.），结果
「15-期中定位（终版）」「第15篇 初稿」这类常见命名会被直接拒绝。
团队各人命名习惯不同，白名单只会逼着大家改名，所以改成黑名单：
只禁路径分隔符、冒号通配符、上跳和点开头。
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
CFG_FILE = os.path.join(BASE, 'assets', '配置.json')

# 基线版本：唯一来源。
# 改阈值、改组件、加原型都必须动这里，并同步 01/02 文档头部的「基线版本」行。
# snapshot.py --check 会核对代码与文档是否一致，防止改了代码忘了改文档。
VERSION = '2.4.0'


def version():
    return VERSION

DEFAULTS = {
    '发布目录': '04-发布',
    'html子目录': 'html',
    '原图子目录': 'images',
    '成品子目录': 'images_带logo',
    '浏览器': [],
    '字体': 'file:///C:/Windows/Fonts/NotoSansSC-VF.ttf',
}

# Windows 下不能出现在文件名里的字符 + 路径分隔符
BAD_CHARS = set('/\\:*?"<>|')


def load():
    """读配置；缺文件、坏 JSON 都退回默认值，绝不因此中断渲染。"""
    cfg = dict(DEFAULTS)
    try:
        with open(CFG_FILE, encoding='utf-8') as f:
            data = json.load(f)
        for k in DEFAULTS:
            if k in data and data[k] not in (None, ''):
                cfg[k] = data[k]
    except (OSError, ValueError):
        pass
    return cfg


def safe_name(name, what='名字'):
    """只禁路径穿越，不禁中文标点、空格、加号这些命名习惯。"""
    if not name or not str(name).strip():
        raise SystemExit('%s 不能为空' % what)
    name = str(name)
    if name in ('.', '..') or name.startswith('.'):
        raise SystemExit('%s 不能以点开头：%r' % (what, name))
    if name != name.strip():
        raise SystemExit('%s 首尾不能有空格：%r' % (what, name))
    bad = [c for c in name if c in BAD_CHARS]
    if bad:
        raise SystemExit('%s 不能含路径分隔符或 %s：%r'
                         % (what, ''.join(sorted(BAD_CHARS)), name))
    return name


def publish_root():
    """发布根目录。

    配置里「发布目录」可以写两种：
      - 相对名（如 "04-发布"）：解析为基线文件夹的兄弟目录
      - 绝对路径（如 "D:/work/posts"）：直接用，不再要求与基线同级
    正斜杠反斜杠都行，Windows 下建议写正斜杠省得转义。
    """
    val = str(load()['发布目录']).strip()
    if os.path.isabs(val) or (len(val) > 1 and val[1] == ':'):
        return os.path.normpath(val)
    return os.path.join(os.path.dirname(BASE), val)


def resolve_article(article, sub=None, must_exist=False):
    """发布根/<文章目录>/<子目录>，两段都过 safe_name，结果必须落在发布根内。"""
    cfg = load()
    article = safe_name(article, '文章目录')
    sub = safe_name(sub if sub is not None else cfg['html子目录'], '子目录')
    root = os.path.realpath(publish_root())
    path = os.path.realpath(os.path.join(root, article, sub))
    try:
        inside = os.path.commonpath([path, root]) == root
    except ValueError:
        inside = False
    if not inside:
        raise SystemExit('目录越界：%s / %s' % (article, sub))
    if must_exist and not os.path.isdir(path):
        raise SystemExit('目录不存在：%s' % path)
    return path
