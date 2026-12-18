# -*- coding: utf-8 -*-
"""基线自检：只读，不改任何文件。

查四件事
  1 版本一致性   代码里的 VERSION 与 01/02 文档头部「基线版本：vX」是否相同
  2 文档完整性   四份文档 + README 是否存在，内部引用的文件路径是否都在
  3 模板完整性   templates/ 下的原型数量与 01 文档第 7 节的表格行数是否对得上
  4 配置可读     assets/配置.json 能被解析，必需键齐全

为什么需要它
  这套基线最容易失效的方式不是写错代码，而是「改了代码忘了改文档」——
  阈值在 render.py 里改了一处，02 文档还写着旧值，下次照文档做就会踩空。
  selfcheck 把这种漂移变成一条命令。

用法
  python -I selfcheck.py
退出码 0 = 全过；1 = 有不一致
"""
import os
import re
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import bconfig  # noqa: E402

DOCS = ['01-图卡风格基线-v1.0.md', '02-验收标准-v1.0.md',
        '03-设计文案进阶-v1.0.md', '08-平面设计与文案红线-v2.5.md',
        '04-外部Skill吸收清单-v1.0.md', 'README.md']
DOC_FOR_VERSION = ['01-图卡风格基线-v1.0.md', '02-验收标准-v1.0.md']
CFG_KEYS = ['发布目录', 'html子目录', '原图子目录', '成品子目录', '浏览器', '字体']


def check_version():
    ver = bconfig.version()
    bad = []
    for f in DOC_FOR_VERSION:
        p = os.path.join(BASE, f)
        if not os.path.isfile(p):
            bad.append('%s 缺失' % f)
            continue
        head = open(p, encoding='utf-8').read()[:2000]
        if ('基线版本：v' + ver) not in head:
            found = [ln.strip() for ln in head.splitlines() if '基线版本' in ln]
            bad.append('%s 写的是 %s，代码是 v%s'
                       % (f, found[0] if found else '（没有这一行）', ver))
    return bad


def check_docs():
    bad = []
    for f in DOCS:
        if not os.path.isfile(os.path.join(BASE, f)):
            bad.append('缺少文档：%s' % f)
    # 文档里用反引号包住的 .md 路径是否存在
    for f in DOCS:
        p = os.path.join(BASE, f)
        if not os.path.isfile(p):
            continue
        txt = open(p, encoding='utf-8').read()
        for ref in set(re.findall(r'`([0-9A-Za-z\u4e00-\u9fa5\-]+\.md)`', txt)):
            if not os.path.isfile(os.path.join(BASE, ref)):
                bad.append('%s 引用了不存在的文件：%s' % (f, ref))
    return bad


def check_templates():
    bad = []
    tpl_dir = os.path.join(BASE, 'templates')
    if not os.path.isdir(tpl_dir):
        return ['templates/ 缺失']
    files = [f for f in os.listdir(tpl_dir) if f.endswith('.html')]
    if not files:
        return ['templates/ 里没有 HTML']
    doc = os.path.join(BASE, '01-图卡风格基线-v1.0.md')
    if os.path.isfile(doc):
        txt = open(doc, encoding='utf-8').read()
        rows = re.findall(r'^\|\s*T(\d{2})\s*\|', txt, flags=re.M)
        if len(rows) != len(files):
            bad.append('文档第 7 节列了 %d 个原型，templates/ 里有 %d 个'
                       % (len(rows), len(files)))
        for t in rows:
            if not any(f.startswith('T' + t) for f in files):
                bad.append('文档有 T%s，templates/ 里找不到对应文件' % t)
    return bad


def check_config():
    bad = []
    p = os.path.join(BASE, 'assets', '配置.json')
    if not os.path.isfile(p):
        return ['assets/配置.json 缺失']
    try:
        data = json.load(open(p, encoding='utf-8'))
    except ValueError as e:
        return ['assets/配置.json 解析失败：%s' % e]
    for k in CFG_KEYS:
        if k not in data:
            bad.append('配置缺键：%s' % k)
    return bad


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    print('基线自检 · v%s' % bconfig.version())
    print('=' * 60)
    groups = [('版本一致性', check_version()),
              ('文档完整性', check_docs()),
              ('模板完整性', check_templates()),
              ('配置可读', check_config())]
    total = 0
    for name, bad in groups:
        if bad:
            total += len(bad)
            print('%s：%d 项问题' % (name, len(bad)))
            for x in bad:
                print('  ✗ ' + x)
        else:
            print('%s：通过' % name)
    print('=' * 60)
    print('合计问题：%d' % total)
    sys.exit(0 if total == 0 else 1)


if __name__ == '__main__':
    main()
