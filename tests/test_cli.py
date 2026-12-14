import io
import json
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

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


class WriteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile
        from pathlib import Path
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        (path / "account.session").touch()
        self.client = HistoryClient()
        self.client.connect = AsyncMock()
        self.client.disconnect = AsyncMock()
        self.client.get_me = AsyncMock(return_value=SimpleNamespace(id=1))
        msg = SimpleNamespace(id=42, chat_id=-123)
        self.client.send_message = AsyncMock(return_value=msg)
        self.client.edit_message = AsyncMock(return_value=msg)
        for mock in (patch.object(tg, "state_dir", return_value=path),
                     patch.object(tg, "credentials", return_value=(1, "a" * 32, False)),
                     patch.object(tg, "TelegramClient", return_value=self.client)):
            mock.start()
            self.addCleanup(mock.stop)

    async def invoke(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            await tg.run(tg.arguments(argv))
        return out.getvalue()

    async def test_send_then_edit_using_receipt(self):
        receipt = await self.invoke("send", "-123", "**中文**\n🙂")
        self.assertEqual(receipt, "42\n")
        self.client.send_message.assert_awaited_once_with(-123, "**中文**\n🙂", parse_mode=None)
        edited = await self.invoke("edit", "-123", receipt.strip(), "新正文", "--jsonl")
        self.client.edit_message.assert_awaited_once_with(-123, 42, "新正文", parse_mode=None)
        self.assertEqual(json.loads(edited), {"chat_id": -123, "id": 42})

    async def test_saved_messages_uses_logged_in_user_id(self):
        me = types.User(id=1234, is_self=True, access_hash=1)
        self.client.get_me.return_value = me
        for argv in [("send", "1234", "草稿"), ("edit", "1234", "42", "定稿")]:
            receipt = await self.invoke(*argv, "--jsonl")
            self.assertEqual(json.loads(receipt), {"chat_id": 1234, "id": 42})
        self.client.send_message.assert_awaited_once_with(types.InputPeerSelf(), "草稿", parse_mode=None)
        self.client.edit_message.assert_awaited_once_with(types.InputPeerSelf(), 42, "定稿", parse_mode=None)

    async def test_repeated_edit_returns_same_receipt(self):
        self.client.edit_message.side_effect = tg.errors.MessageNotModifiedError(None)
        self.assertEqual(await self.invoke("edit", "-123", "42", "原文"), "42\n")

    async def test_ambiguous_name_prevents_send(self):
        with self.assertRaises(tg.UsageError):
            await self.invoke("send", "同名群", "hello")
        self.client.send_message.assert_not_awaited()

    async def test_denied_edit_does_not_fall_back_to_send(self):
        self.client.edit_message.side_effect = tg.errors.MessageAuthorRequiredError(None)
        with self.assertRaises(tg.errors.MessageAuthorRequiredError):
            await self.invoke("edit", "-123", "42", "hello")
        self.client.send_message.assert_not_awaited()


class ArgumentTests(unittest.TestCase):
    def test_invalid_write_arguments(self):
        for argv in (["send", "群", "  "], ["edit", "群", "0", "正文"], ["edit", "群", "42", ""]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                tg.arguments(argv)
            self.assertEqual(e.exception.code, 2)

    def test_invalid_ranges_fail_before_login(self):
        for flags in (["--since", "invalid"], ["--since", "today", "--until", "yesterday"],
                      ["--yesterday", "--until", "today"], ["-n", "0"]):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                tg.arguments(["read", "群", *flags])
            self.assertEqual(e.exception.code, 2)
