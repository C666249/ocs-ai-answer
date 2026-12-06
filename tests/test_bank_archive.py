import tempfile
import unittest
import json
import subprocess
import sys
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from bank_archive import AssignmentArchive
import server


class LauncherTest(unittest.TestCase):
    def test_server_starts_with_an_isolated_python_path(self):
        result = subprocess.run([sys.executable, '-I', server.__file__, '--help'],
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertIn(b'--no-browser', result.stdout)


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = AssignmentArchive(Path(folder.name) / 'archive.db')
        self.item = {'title': '题目', 'type': '单选题', 'options': [['A', '甲'], ['B', '乙']], 'answer': 'B'}

    def test_assignments_keep_their_own_platform_answers(self):
        first = self.store.save({'course': '课程', 'title': '作业一', 'pageId': 'platform:one'}, [self.item])
        second = self.store.save({'course': '课程', 'title': '作业二', 'pageId': 'platform:two'}, [dict(self.item, answer='A')])
        self.assertNotEqual(first, second)
        self.assertEqual(self.store.get(first)['items'][0]['correctOptionTexts'], ['乙'])
        self.assertEqual(self.store.get(second)['items'][0]['correctOptionTexts'], ['甲'])
        self.assertEqual(len(self.store.list()), 2)

    def test_recapture_preserves_order_and_replaces_the_same_assignment(self):
        meta = {'course': '课程', 'title': '作业一', 'pageId': 'platform:one'}
        key = self.store.save(meta, [self.item])
        self.assertEqual(self.store.save(dict(meta, title='第 1 次作业'), [self.item, self.item]), key)
        export = self.store.get(key)
        self.assertEqual(export['format'], 'ocs.assignment')
        self.assertEqual(export['assignment']['title'], '第 1 次作业')
        self.assertEqual(len(export['items']), 2)

    def test_ambiguous_answer_is_preserved_for_review(self):
        key = self.store.save({'course': '课程', 'title': '作业一'}, [dict(self.item, answer='C')])
        question = self.store.get(key)['items'][0]
        self.assertEqual(question['answer'], 'C')
        self.assertEqual(question['correctOptionTexts'], [])
        self.assertTrue(question['needsReview'])

    def test_invalid_capture_keeps_existing_snapshot(self):
        meta = {'course': '课程', 'title': '作业一'}
        key = self.store.save(meta, [self.item])
        with self.assertRaises(ValueError):
            self.store.save(meta, [dict(self.item, answer='')])
        self.assertEqual(len(self.store.get(key)['items']), 1)

    def test_start_page_and_private_assignment_export(self):
        with patch.object(server, 'DATA_DIR', str(Path(self.store.path).parent)), server.AnswerServer(('127.0.0.1', 0), server.Handler) as http:
            worker = Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                base = 'http://127.0.0.1:%d' % http.server_port
                endpoint = base + '/library/assignments'
                with urlopen(base + '/', timeout=3) as response:
                    page = response.read().decode()
                    self.assertIn('id="local-library" role="tabpanel"', page)
                    self.assertIn('id="setup" role="tabpanel"', page)
                with urlopen(base + '/library.js', timeout=3) as response:
                    self.assertIn('assignments', response.read().decode())
                with urlopen(base + '/elastic-tabs.js', timeout=3) as response:
                    self.assertIn('function elasticTabs', response.read().decode())
                body = json.dumps({'assignment': {'course': '课', 'title': '作业'}, 'items': [self.item]}).encode()
                headers = {'Content-Type': 'application/json', 'X-OCS-Archive': '1'}
                with urlopen(Request(endpoint, body, headers), timeout=3) as response:
                    key = json.load(response)['id']
                    self.assertIsNone(response.headers.get('Access-Control-Allow-Origin'))
                with urlopen(endpoint + '/' + key + '/export', timeout=3) as response:
                    self.assertIn('attachment', response.headers['Content-Disposition'])
                    self.assertEqual(json.load(response)['items'][0]['correctOptionTexts'], ['乙'])
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(endpoint, headers={'Origin': 'https://example.org'}), timeout=3)
                self.assertEqual(error.exception.code, 403)
                error.exception.close()
            finally:
                http.shutdown()
                worker.join(timeout=3)
