import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import tg_cli as tg


SAMPLE = Path(__file__).parent / 'fixtures' / 'desktop-chat.json'


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / '导出 聊天.json'
        self.home = Path(temp.name) / 'unused'
        env = patch.dict(os.environ, {'TG_HOME': str(self.home), 'TG_API_ID': '', 'TG_API_HASH': ''})
        env.start()
        self.addCleanup(env.stop)

    def save(self, messages, kind='private_group'):
        chat = {'type': kind, 'id': 56, 'messages': messages}
        self.path.write_text(json.dumps(chat), encoding='utf-8-sig')
        return self.path

    def invoke(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), \
                patch('socket.socket.connect', side_effect=AssertionError('network access')), \
                patch('builtins.input', side_effect=AssertionError('login prompt')):
            try:
                status = tg.main(['read', *map(str, args)])
            except SystemExit as exc:
                status = exc.code
        self.assertEqual(status, code, err.getvalue())
        self.assertFalse(self.home.exists())
        return out.getvalue(), err.getvalue()

    def rows(self, path, *args):
        out, err = self.invoke('--from-export', path, '--jsonl', *args)
        self.assertIn('完整', err)
        return [json.loads(line) for line in out.splitlines()], err

    def test_single_chat_golden_records(self):
        rows, _ = self.rows(SAMPLE)
        self.assertEqual([(r['id'], r['sender'], r['sender_id'], r['type'], r['text']) for r in rows], [
            (1, '示例乙', 8, 'text', '原文'),
            (2, '示例甲', 7, 'text', '你好🙂\n说明 a = 1\n'),
            (3, '示例丙', -1000000000123, 'pin_message', ''),
            (4, '匿名署名', None, 'photo', ''),
        ])
        self.assertEqual({r['chat_id'] for r in rows}, {-1000000000123})
        stamps = [datetime.fromisoformat(r['date']) for r in rows]
        self.assertTrue(all(s.tzinfo for s in stamps))
        self.assertEqual([s.timestamp() for s in stamps], [1735689600, 1735689600, 1735689601, 1735689602])
        self.assertEqual(rows[1]['reply_to_message_id'], 1)
        self.assertEqual(rows[1]['forwarded_from'], '示例乙')
        self.assertEqual(rows[1]['edited_unixtime'], '1735689650')
        self.assertEqual(rows[1]['text_entities'][1]['href'], 'https://example.org/guide')

    def test_display_and_limit(self):
        out, err = self.invoke('--from-export', SAMPLE, '-n', 2)
        self.assertNotIn('示例甲', out)
        self.assertIn('示例丙  [pin_message]', out)
        self.assertIn('匿名署名  [photo]', out)
        self.assertIn('4 条', err)
        self.assertIn('2 条', err)

    def test_local_midnight_ties_and_yesterday(self):
        today = date.today()
        previous = today - timedelta(days=1)
        start = datetime.combine(previous, datetime.min.time())
        end = datetime.combine(today, datetime.min.time())
        self.save([dict(id=i, type='message', date=d.isoformat(), text=str(i)) for i, d in [
            (4, end - timedelta(seconds=1)), (3, start), (5, end),
            (1, start - timedelta(seconds=1)), (2, start),
        ]])
        rows, _ = self.rows(self.path, '--yesterday')
        self.assertEqual([r['id'] for r in rows], [2, 3, 4])
        rows, _ = self.rows(self.path, '--since', previous, '--until', today, '-n', 2)
        self.assertEqual([r['id'] for r in rows], [3, 4])
        self.assertEqual([r['chat_id'] for r in rows], [-56, -56])

    def test_epoch_beats_display_date_at_the_local_boundary(self):
        midnight = datetime(2025, 2, 3).astimezone()
        alternate_zone = timezone(timedelta(hours=-9 if midnight.utcoffset() >= timedelta() else 9))
        self.save([
            dict(id=1, type='message', date='2025-02-03T12:00:00',
                 date_unixtime=str(int(midnight.timestamp()) - 1), text='前一天'),
            dict(id=2, type='message', date=midnight.astimezone(alternate_zone).isoformat(), text='当天'),
        ])
        rows, _ = self.rows(self.path, '--since', '2025-02-03', '--until', '2025-02-04')
        self.assertEqual([r['id'] for r in rows], [2])

    def test_latest_fifty_and_open_ranges(self):
        self.save([dict(id=i, type='message', date='2025-02-03T12:00:00', text='') for i in range(52, 0, -1)])
        rows, _ = self.rows(self.path)
        self.assertEqual([r['id'] for r in rows], list(range(3, 53)))
        for flags in [('--since', '2025-02-03'), ('--until', '2025-02-04')]:
            rows, _ = self.rows(self.path, *flags)
            self.assertEqual([r['id'] for r in rows], list(range(1, 53)))

    def test_actor_and_media_link_without_separate_entities(self):
        self.save([
            dict(id=1, type='service', date_unixtime=1700000000, actor='操作人', actor_id='user7', from_id='user2'),
            dict(id=2, type='message', date_unixtime=1700000001, media_type='video_file',
                 text=['看', {'type': 'text_link', 'text': '这里', 'href': 'https://example.org/'}]),
        ], 'personal_chat')
        rows, _ = self.rows(self.path)
        self.assertEqual((rows[0]['chat_id'], rows[0]['sender_id']), (56, 7))
        self.assertEqual((rows[1]['type'], rows[1]['text']), ('video_file', '看这里'))
        self.assertEqual(rows[1]['text_entities'][-1]['href'], 'https://example.org/')

    def test_empty_unobserved_and_gap_are_distinct(self):
        rows, empty = self.rows(self.save([]))
        self.assertEqual(rows, [])
        self.assertIn('没有消息', empty)
        self.save([dict(id=i, type='message', text='x', date=f'2025-01-0{i}T00:00:00') for i in [1, 3]])
        for flags in [('--since', '2025-01-04'), ('--until', '2025-01-01')]:
            rows, outside = self.rows(self.path, *flags)
            self.assertEqual(rows, [])
            self.assertIn('范围之外', outside)
        rows, gap = self.rows(self.path, '--since', '2025-01-02', '--until', '2025-01-03')
        self.assertEqual(rows, [])
        self.assertIn('未找到', gap)
        self.assertNotIn('范围之外', gap)

    def test_malformed_record_never_emits_a_partial_export(self):
        valid = dict(id=1, type='message', text='synthetic-private-body', date_unixtime='1700000000')
        for change in [dict(text=[42]), dict(date_unixtime='invalid'), dict(type='unsupported'),
                       dict(rich_message={}), dict(from_id=3), dict(id=None), dict(text=None)]:
            with self.subTest(change=change):
                self.save([valid, {**valid, 'id': 2, **change}])
                out, err = self.invoke('--from-export', self.path, '--jsonl', code=1)
                self.assertEqual(out, '')
                self.assertIn('第 2 条', err)
                self.assertNotIn('synthetic-private-body', err)

    def test_unpaired_surrogate_fails_before_any_output(self):
        good = dict(id=1, type='message', text='🙂', date_unixtime=1700000000)
        for change in [{'text': '\ud800'}, {'from': '\udfff'},
                       {'text': [{'type': 'text_link', 'text': '链接', 'href': '\ud800'}]}]:
            with self.subTest(change=change):
                self.save([good, {**good, 'id': 2, **change}])
                out, err = self.invoke('--from-export', self.path, '--jsonl', code=1)
                self.assertEqual(out, '')
                self.assertIn('第 2 条', err)

    def test_bad_file_does_not_fall_back_to_login(self):
        for content in [None, b'\xff', b'{', b'[]', b'{"chats":{"list":[]}}', b'{"messages": {}}']:
            with self.subTest(content=content):
                if content is not None:
                    self.path.write_bytes(content)
                out, err = self.invoke('--from-export', self.path, code=1)
                self.assertEqual(out, '')
                self.assertIn('tg:', err)
                self.assertNotIn('login', err)

    def test_requires_exactly_one_source(self):
        for args in [(), ('chat', '--from-export', SAMPLE), ('--from-export', SAMPLE, 'chat'),
                     ('--from-export', SAMPLE, '--yesterday', '--until', 'today')]:
            with self.subTest(args=args):
                out, _ = self.invoke(*args, code=2)
                self.assertEqual(out, '')
