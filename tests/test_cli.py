import io
import json
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from telethon.tl import types
import tg_cli as tg


START = datetime(2025, 3, 2, tzinfo=timezone.utc)
END = START + timedelta(days=1)


class HistoryClient:
    def __init__(self):
        dates = [START - timedelta(seconds=1)] + [START] * 2 + [START + timedelta(hours=1)] * 123 + [END]
        self.rows = [types.Message(i, types.PeerChat(123), date=d, message="你好\n🙂")
                     for i, d in enumerate(dates, 1)]

    async def iter_messages(self, peer, *, reverse=False, min_id=0, offset_date=None, limit=None):
        rows = [m for m in self.rows if m.id > min_id and (offset_date is None or m.date < offset_date)]
        if not reverse:
            rows.reverse()
        for message in rows[:limit]:
            yield message

    async def iter_dialogs(self, **kwargs):
        for dialog_id in (-123, -456):
            yield SimpleNamespace(id=dialog_id, name="同名群", input_entity=dialog_id,
                                  is_group=True, is_channel=False)


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def ids(self, start, end, limit):
        return [m.id async for m in tg.history(HistoryClient(), -123, start, end, limit)]

    async def test_default_returns_newest_50_in_chronological_order(self):
        limit = tg.arguments(["read", "群"]).limit
        self.assertEqual(await self.ids(None, None, limit), list(range(78, 128)))

    async def test_whole_day_includes_midnight_ties_and_excludes_next_day(self):
        self.assertIsNone(tg.arguments(["read", "群", "--yesterday"]).limit)
        self.assertEqual(await self.ids(START, END, None), list(range(2, 127)))

    async def test_range_limit_selects_latest_and_respects_lower_bound(self):
        self.assertEqual(await self.ids(START, END, 3), [124, 125, 126])
        self.assertEqual(await self.ids(START, END, 200), list(range(2, 127)))

    async def test_empty_range(self):
        self.assertEqual(await self.ids(END + timedelta(days=1), None, None), [])

    async def test_duplicate_names_and_negative_id(self):
        with self.assertRaisesRegex(tg.UsageError, r"(?s)-123.*-456"):
            await tg.resolve(HistoryClient(), "同名群")
        self.assertEqual(await tg.resolve(HistoryClient(), "-456"), -456)

    async def test_normal_read_entry_point(self):
        class ConnectedClient(HistoryClient):
            async def connect(self): pass
            async def disconnect(self): pass
            async def get_me(self): return SimpleNamespace(id=1)

        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "account.session").touch()
            out = io.StringIO()
            with patch.object(tg, "state_dir", return_value=Path(folder)), \
                 patch.object(tg, "credentials", return_value=(1, "a" * 32, False)), \
                 patch.object(tg, "TelegramClient", return_value=ConnectedClient()), redirect_stdout(out):
                await tg.run(tg.arguments(["read", "-123", "-n", "2", "--jsonl"]))
            rows = [json.loads(line) for line in out.getvalue().splitlines()]
            self.assertEqual([r["id"] for r in rows], [126, 127])
            self.assertEqual(rows[0]["text"], "你好\n🙂")
            self.assertEqual(rows[0]["chat_id"], -123)


class ArgumentTests(unittest.TestCase):
    def test_invalid_ranges_fail_before_login(self):
        for flags in (["--since", "invalid"], ["--since", "today", "--until", "yesterday"],
                      ["--yesterday", "--until", "today"], ["-n", "0"]):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                tg.arguments(["read", "群", *flags])
            self.assertEqual(e.exception.code, 2)
