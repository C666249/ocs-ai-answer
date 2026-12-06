# -*- coding: utf-8 -*-
"""用 study-hub 的真实解析插件验证 docx（无需 python-docx）。

做法：造一个 `docx` 影子模块（只实现 Document / paragraphs / runs / text / bold），
然后把 study-hub 的 tools/plugins 原样导入，跑它的 detect + extract。
这样验证的是它线上那套正则本身，而不是我复刻的近似版。

准备目录：
    <root>/studyhub/tools/plugins/{__init__,base,exam,review,number...,xingce}.py
    <root>/docx.py            ← 影子模块（本目录即可）

用法：
    runtime\\python.exe tools\\validate_studyhub_docx.py 输出.docx
"""
from __future__ import annotations

import json
import os
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


class Run:
    __slots__ = ('text', 'bold')

    def __init__(self, text: str, bold: bool):
        self.text = text
        self.bold = bold


class Paragraph:
    __slots__ = ('runs',)

    def __init__(self, runs):
        self.runs = runs

    @property
    def text(self):
        return ''.join(r.text for r in self.runs)


class Document:  # 只覆盖插件用到的那点接口
    def __init__(self, path: str):
        self.path = path
        with zipfile.ZipFile(path) as z:
            xml = z.read('word/document.xml')
        root = ET.fromstring(xml)
        body = root.find(W + 'body')
        self.paragraphs = [self._para(p) for p in body.findall(W + 'p')] if body is not None else []

    @staticmethod
    def _para(p):
        runs = []
        for r in p.iter(W + 'r'):
            bold = False
            rpr = r.find(W + 'rPr')
            if rpr is not None:
                b = rpr.find(W + 'b')
                if b is not None:
                    val = b.get(W + 'val')
                    bold = val is None or val.lower() not in ('0', 'false', 'off')
            text = ''
            for node in r:
                if node.tag == W + 't':
                    text += node.text or ''
                elif node.tag == W + 'tab':
                    text += '\t'
                elif node.tag in (W + 'br', W + 'cr'):
                    text += '\n'
            runs.append(Run(text, bold))
        return Paragraph(runs)


def load_plugins(tools_dir: str):
    # 先把影子 docx 注册进去，插件里的 `from docx import Document` 才能过
    import types
    if 'docx' not in sys.modules:
        shim = types.ModuleType('docx')
        shim.Document = Document
        sys.modules['docx'] = shim
    sys.path.insert(0, tools_dir)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from plugins import base, exam, review, xingce, xuexitong, numbered
    return [
        ('行测模拟题', xingce.detect, xingce.extract),
        ('真题卷', exam.detect, exam.extract),
        ('复习题', review.detect, review.extract),
        ('学习通', xuexitong.detect, xuexitong.extract),
        ('编号格式', numbered.detect, numbered.extract),
    ]


def main() -> int:
    if len(sys.argv) < 2:
        print('用法: validate_studyhub_docx.py <file.docx> [studyhub/tools 目录]')
        return 2
    path = sys.argv[1]
    tools_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), '..', '_gh', 'studyhub', 'tools')
    tools_dir = os.path.abspath(tools_dir)
    if not os.path.exists(os.path.join(tools_dir, 'plugins', 'exam.py')):
        print('找不到 study-hub 的解析插件: %s' % tools_dir)
        print('这个验证器要跑 study-hub 自己的正则，所以需要它的源码：')
        print('  1) 把 https://github.com/C666249/study-hub 里的 tools/ 目录')
        print('     复制到 %s' % tools_dir)
        print('  2) 或者直接把 study-hub/tools 的路径作为第二个参数传入')
        return 2
    plugins = load_plugins(tools_dir)

    doc = Document(path)
    print('段落数: %d' % len(doc.paragraphs))
    name, extract = None, None
    for label, detect, ex in plugins:
        try:
            if detect(doc):
                name, extract = label, ex
                break
        except Exception as e:
            print('  detect(%s) 报错: %s' % (label, e))
    if not extract:
        print('!! 没有任何插件认这个 docx —— study-hub 会直接报「无法识别格式」')
        return 1
    print('命中插件: %s' % name)

    qs = extract(doc, os.path.basename(path))
    print('解析出: %d 道' % len(qs))
    by = {}
    for q in qs:
        by[q.type] = by.get(q.type, 0) + 1
    print('题型分布: %s' % by)
    ok = True
    for q in qs[:3]:
        print('  [%s] %s' % (q.type, q.question[:40]))
        print('      选项=%s' % (list(q.options.keys()) if q.options else None))
        print('      答案=%s' % q.answer)
    bad = [q for q in qs if not q.answer]
    if bad:
        ok = False
        print('!! 有 %d 道答案为空（会被表单显示为空）' % len(bad))
        for q in bad[:3]:
            print('   - ' + q.question[:40])
    leak = [q for q in qs if q.options and any(
        re.match(r'^(正确|错误)[。.]', v) for v in q.options.values())]
    if leak:
        print('!  %d 道选项疑似泄露答案（解析器会打警告）' % len(leak))
    if os.environ.get('DUMP_JSON'):
        out = os.path.splitext(path)[0] + '.validated.json'
        data = []
        for q in qs:
            data.append({
                'id': q.id, 'type': q.type, 'homework': q.homework,
                'question': q.question, 'options': q.options,
                'answer': q.answer, 'explanation': q.explanation,
                'detail': q.detail, 'category': q.category,
            })
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print('已导出校验结果: ' + out)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
