"""Store reviewed assignments independently of the answer lookup index."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone


class AssignmentArchive:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(str(self.path))) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS assignments (
                id TEXT PRIMARY KEY, course TEXT NOT NULL, title TEXT NOT NULL,
                ordinal TEXT NOT NULL, updated TEXT NOT NULL, count INTEGER NOT NULL,
                payload TEXT NOT NULL)''')
            yield db

    def save(self, metadata, questions, diagnostics=None):
        if not isinstance(metadata, dict) or not isinstance(questions, list) or not 1 <= len(questions) <= 3000:
            raise ValueError('需要作业信息和 1–3000 道题')
        course = str(metadata.get('course', '')).strip()[:200]
        title = str(metadata.get('title', '')).strip()[:200]
        ordinal = str(metadata.get('ordinal', '')).strip()[:40]
        page_id = str(metadata.get('pageId', '')).strip()[:500]
        if not title or not course:
            raise ValueError('请填写科目和作业标题')
        identity = ['page', page_id] if page_id else ['title', course, title, ordinal]
        key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]
        updated = datetime.now(timezone.utc).isoformat(timespec='seconds')
        items = [self.question(item, number) for number, item in enumerate(questions, 1)]
        assignment = {'id': key, 'course': course, 'title': title, 'ordinal': ordinal, 'capturedAt': updated}
        diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
        summary = {name: diagnostics[name] for name in ('anchors', 'dropped', 'dup')
                   if type(diagnostics.get(name)) is int and diagnostics[name] >= 0}
        payload = json.dumps({'format': 'ocs.assignment', 'version': 1, 'assignment': assignment,
                              'captureDiagnostics': summary, 'items': items}, ensure_ascii=False)
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO assignments VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (key, course, title, ordinal, updated, len(items), payload))
        return key

    @staticmethod
    def question(item, number):
        if not isinstance(item, dict):
            raise ValueError('第 %d 题格式无效' % number)
        title = item.get('title')
        answer = item.get('answer')
        if not isinstance(title, str) or not title.strip() or not isinstance(answer, str) or not answer.strip():
            raise ValueError('第 %d 题缺少题干或平台答案' % number)
        options = item.get('options') or []
        if not isinstance(options, list) or any(
            not isinstance(option, list) or len(option) != 2 or not all(isinstance(part, str) for part in option)
            for option in options
        ):
            raise ValueError('第 %d 题选项格式无效' % number)
        kind = str(item.get('type') or '')
        letters = re.sub(r'[\s#、,，;；]', '', answer.upper())
        choices = dict(options)
        correct_texts = []
        choice_question = bool(options) or bool(re.search(r'单选|多选|single|multiple', kind, re.I))
        if choice_question and re.fullmatch(r'[A-H]+', letters) and all(letter in choices for letter in letters):
            correct_texts = [choices[letter] for letter in dict.fromkeys(letters)]
        elif choice_question:
            targets = [part.strip() for part in answer.split('#')]
            if all(sum(text.strip() == target for _, text in options) == 1 for target in targets):
                correct_texts = targets
        return {'number': number, 'title': title, 'type': kind, 'options': options, 'answer': answer,
                'answerSource': 'platform', 'correctOptionTexts': correct_texts,
                'needsReview': choice_question and not correct_texts}

    def list(self):
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT id, course, title, ordinal, updated AS capturedAt, count '
                              'FROM assignments ORDER BY updated DESC, id').fetchall()
            return [dict(row) for row in rows]

    def get(self, key):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM assignments WHERE id=?', (key,)).fetchone()
            return json.loads(row[0]) if row else None
