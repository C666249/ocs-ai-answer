# -*- coding: utf-8 -*-
"""把 OCS 题库 JSON 转成 study-hub 能直接导入的 docx（真题卷格式）。

纯标准库实现，不需要 python-docx。规则严格对齐 study-hub：
    tools/convert.py   +   tools/plugins/exam.py   +   tools/plugins/base.py

用法：
    runtime\\python.exe tools\\json_to_studyhub_docx.py OCS题库_2026-12-06.json
    runtime\\python.exe tools\\json_to_studyhub_docx.py in.json -o out.docx --title "第一章 xxx"

字段兼容：title/type/options/answer 是 OCS 导出格式；
type 支持 single / multiple / judgement（也兼容 单选题 / 多选题 / 判断题）。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import zipfile
from xml.sax.saxutils import escape

# ── 与 study-hub 解析器一一对应的硬约束 ─────────────────────────────
# exam.detect：前 30 段里必须有「加粗段含 简略解析」和「加粗段含 详细解释」
# exam.extract：新题必须匹配 ^题目\d+[.．、]
# base.parse_options_from_text：([A-E])[.．、]\s*(.+?)(?=\s*[A-E][.．、]|$)
# base.explain_to_answer：{letter}[.．、]\s*正确
MAX_OPTIONS = 5                       # 解析器只认 A–E
FULLWIDTH_DOT = '\uff0e'              # ．
OPT_LETTERS = 'ABCDE'
SECTION_SINGLE = '一、单项选择题'
SECTION_MULTIPLE = '二、多项选择题'
SECTION_JUDGE = '三、判断题'
JUDGE_WORDS = {'正确', '错误', '对', '错'}
# 选项文本如果正好是这些词，会被解析器当"答案泄露"过滤掉
BAD_OPTEXTS = {'正确', '错误', '对', '错', ''}


def _norm_ws(s: str) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def _sanitize_body(s: str) -> str:
    """题干/选项里不能出现 简略解析 / 详细解释 / 形如 A. 的片段。"""
    s = _norm_ws(s)
    s = s.replace('简略解析', '简 略 解 析').replace('简单解析', '简 单 解 析')
    s = s.replace('详细解释', '详 细 解 释').replace('详细解析', '详 细 解 析').replace('详解', '详 解')
    # A. / A．/ A、 会被当成选项分隔符 → 换成中点，语义不变但不触发正则
    s = re.sub(r'([A-Ea-e])\s*[.\uff0e、]\s*', lambda m: m.group(1) + '·', s)
    return s.strip()


def _sanitize_option(s: str) -> str:
    s = _sanitize_body(s)
    if s in BAD_OPTEXTS:
        s = s + '。'
    return s


def _answer_letters(answer: str) -> str:
    a = re.sub(r'[^A-Ea-e]', '', str(answer or ''))
    a = ''.join(sorted(set(a.upper())))
    return a


def _guess_type(item: dict) -> str:
    t = str(item.get('type') or '').strip()
    if t in ('single', 'multiple', 'judge', 'judgement'):
        return 'judge' if t in ('judge', 'judgement') else t
    if '多' in t:
        return 'multiple'
    if '判' in t:
        return 'judge'
    if '单' in t or '选择' in t:
        # 没有明确标签时按答案长度判断
        return 'multiple' if len(_answer_letters(item.get('answer', ''))) > 1 else 'single'
    opts = item.get('options') or []
    if not opts:
        return 'judge'
    return 'multiple' if len(_answer_letters(item.get('answer', ''))) > 1 else 'single'


def _judgement_value(answer: str, item: dict) -> str:
    a = _norm_ws(answer)
    if a in ('正确', '对', '是', '√', 'T', 'true'):
        return '正确'
    if a in ('错误', '错', '否', '×', 'F', 'false'):
        return '错误'
    letters = _answer_letters(a)
    if letters == 'A':
        return '正确'
    if letters in ('B', 'AB'):
        return '错误'
    # 有些平台把判断题也存成 A/B，且选项文本就是 正确/错误
    for letter, text in (item.get('options') or []):
        if letter in letters and _norm_ws(text) in JUDGE_WORDS:
            return '正确' if _norm_ws(text) == '正确' else '错误'
    return '正确' if '正确' in a else '错误'


def normalize(items: list) -> tuple[list, list]:
    """把任意来源的题目规整成 study-hub 需要的最小结构，并收集警告。"""
    out, warns = [], []
    for idx, it in enumerate(items or [], 1):
        if not isinstance(it, dict):
            continue
        title = _sanitize_body(it.get('title') or it.get('question') or '')
        if len(title) < 4:
            warns.append('第 %d 条题干太短，已跳过' % idx)
            continue
        qtype = _guess_type(it)
        raw_opts = it.get('options') or []
        opts = []
        if qtype != 'judge':
            over = 0
            for o in raw_opts:
                if not isinstance(o, (list, tuple)) or len(o) < 2:
                    continue
                letter, text = str(o[0]).strip().upper(), _sanitize_option(o[1])
                if letter not in OPT_LETTERS:
                    if text:
                        over += 1
                    continue
                if not text:
                    continue
                opts.append([letter, text])
            if over:
                warns.append('第 %d 条有 %d 个超出 A–E 的选项，study-hub 存不下，已丢弃' % (idx, over))
            # 只保留从 A 开始连续的一段，多的截掉（解析器只认 A–E）
            seq = []
            for letter in OPT_LETTERS:
                hit = [o for o in opts if o[0] == letter]
                if hit:
                    seq.append(hit[0])
                else:
                    break
            if len(opts) > len(seq):
                warns.append('第 %d 条有超出 A–E 或断号的选项，已按 A–%s 截断' % (idx, seq[-1][0] if seq else '?'))
            opts = seq
            if len(opts) < 2:
                warns.append('第 %d 条选项不足 2 个，改按判断题处理：%s' % (idx, title[:24]))
                qtype, opts = 'judge', []
        if qtype == 'judge':
            answer = _judgement_value(it.get('answer', ''), it)
        else:
            letters = _answer_letters(it.get('answer', ''))
            avail = ''.join(o[0] for o in opts)
            letters = ''.join(ch for ch in letters if ch in avail)
            if not letters:
                warns.append('第 %d 条答案与选项对不上，已跳过：%s' % (idx, title[:24]))
                continue
            answer = letters
            if qtype == 'single' and len(answer) > 1:
                qtype = 'multiple'
        out.append({'type': qtype, 'title': title, 'options': opts, 'answer': answer})
    return out, warns


def _explain_block(q: dict) -> str:
    """逐项分析：正确项写「X. 正确。」，错误项写「X. 错误。」——解析器据此反推答案。"""
    if q['type'] == 'judge':
        right = q['answer'] == '正确'
        return ('A. 正确。与标准答案一致。 B. 错误。与标准答案不符。' if right
                else 'A. 错误。与标准答案不符。 B. 正确。与标准答案一致。')
    ans = set(q['answer'])
    parts = []
    for letter, _text in q['options']:
        if letter in ans:
            parts.append('%s. 正确。此项与标准答案一致。' % letter)
        else:
            parts.append('%s. 错误。此项与标准答案不符。' % letter)
    return ' '.join(parts)


def _detail_block(q: dict) -> str:
    if q['type'] == 'judge':
        return '本题答案为「%s」。判断题只需判断命题是否成立。' % q['answer']
    right = [t for l, t in q['options'] if l in set(q['answer'])]
    return '本题答案为 %s。正确项：%s。' % (q['answer'], '；'.join(right))


def _paragraphs(questions: list, title: str = '') -> list:
    """生成 (text, bold) 段落序列。所有段落都加粗，保证解析器认得出。"""
    paras = []
    if title:
        clean = re.sub(r'^[一二三四五六七八九十]+[、.]\s*', '', title).strip()
        clean = clean.replace('判断题', '判断').replace('多项选择', '多选')
        if clean:
            paras.append((clean, True))
    groups = [('single', SECTION_SINGLE), ('multiple', SECTION_MULTIPLE), ('judge', SECTION_JUDGE)]
    n = 0
    for qtype, heading in groups:
        bucket = [q for q in questions if q['type'] == qtype]
        if not bucket:
            continue
        paras.append((heading, True))
        for q in bucket:
            n += 1
            if qtype == 'judge':
                head = '题目%d. %s' % (n, q['title'])
            else:
                opts = ' '.join('%s%s%s' % (l, FULLWIDTH_DOT, t) for l, t in q['options'])
                head = '题目%d. %s %s' % (n, q['title'], opts)
            paras.append((head, True))
            paras.append(('简略解析 ' + _explain_block(q), True))
            paras.append(('详细解释 ' + _detail_block(q), True))
    return paras


# ── docx 打包（最小但合法：Content_Types + rels + styles + document） ──
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '</Types>'
)
ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '</Relationships>'
)
DOC_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    '</Relationships>'
)
STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    '<w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="\u5b8b\u4f53"/>'
    '<w:sz w:val="21"/><w:szCs w:val="21"/><w:lang w:val="en-US" w:eastAsia="zh-CN"/>'
    '</w:rPr></w:rPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    '</w:styles>'
)


def _document_xml(paras: list) -> str:
    body = []
    for text, bold in paras:
        rpr = '<w:rPr><w:b/><w:bCs/></w:rPr>' if bold else ''
        body.append(
            '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="300" w:lineRule="auto"/></w:pPr>'
            '<w:r>%s<w:t xml:space="preserve">%s</w:t></w:r></w:p>' % (rpr, escape(text))
        )
    body.append('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>' + ''.join(body) + '</w:body></w:document>')


def write_docx(paras: list, path: str) -> None:
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', CONTENT_TYPES)
        z.writestr('_rels/.rels', ROOT_RELS)
        z.writestr('word/_rels/document.xml.rels', DOC_RELS)
        z.writestr('word/styles.xml', STYLES)
        z.writestr('word/document.xml', _document_xml(paras))


def convert(items: list, out_path: str, title: str = '') -> dict:
    questions, warns = normalize(items)
    if not questions:
        raise SystemExit('没有可用题目：' + ('；'.join(warns[:3]) if warns else '输入为空'))
    write_docx(_paragraphs(questions, title), out_path)
    return {
        'total': len(questions),
        'single': sum(1 for q in questions if q['type'] == 'single'),
        'multiple': sum(1 for q in questions if q['type'] == 'multiple'),
        'judge': sum(1 for q in questions if q['type'] == 'judge'),
        'warnings': warns,
        'out': out_path,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description='OCS 题库 JSON → study-hub 可导入 docx')
    ap.add_argument('input', help='OCS 导出的 JSON，或含 JSON 的目录')
    ap.add_argument('-o', '--out', default='', help='输出 docx 路径')
    ap.add_argument('-t', '--title', default='', help='文档标题（可留空）')
    args = ap.parse_args()

    src = args.input.strip().strip('"')
    if not os.path.exists(src):
        print('路径不存在: ' + src)
        return 1
    out = args.out or (os.path.splitext(src)[0] + '.docx')
    with io.open(src, 'r', encoding='utf-8') as f:
        items = json.load(f)
    if isinstance(items, dict):
        items = items.get('items') or items.get('questions') or []
    rep = convert(items, out, args.title)
    print('已生成: %s' % rep['out'])
    print('题目: %d 道（单选 %d / 多选 %d / 判断 %d）' % (
        rep['total'], rep['single'], rep['multiple'], rep['judge']))
    if rep['warnings']:
        print('需要留意 %d 条:' % len(rep['warnings']))
        for w in rep['warnings'][:8]:
            print('  - ' + w)
    return 0


if __name__ == '__main__':
    sys.exit(main())
