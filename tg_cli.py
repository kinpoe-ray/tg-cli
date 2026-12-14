"""Read, send and edit Telegram messages from the terminal."""

import argparse
import asyncio
from contextlib import redirect_stdout
from datetime import date, datetime, time, timedelta, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile

from telethon import TelegramClient, errors, types, utils

from tg_export import read_export
import tg_skill


VERSION = "0.4.0"


class UsageError(Exception):
    pass


def arguments(argv):
    p = argparse.ArgumentParser(prog="tg", description="离线查询 Telegram Desktop 导出文件，或登录后查找会话、读取、发送和编辑消息。")
    p.add_argument("--version", action="version", version=f"tg {VERSION}")
    commands = p.add_subparsers(dest="command", required=True)
    tg_skill.add_command(commands)
    commands.add_parser("login", help="登录个人账号或检查现有会话")
    chats = commands.add_parser("chats", help="列出会话，可按名称查找")
    chats.add_argument("query", nargs="?", default="", help="名称包含的文字")
    read = commands.add_parser("read", help="读取会话或离线查询单个聊天导出文件",
                               description="指定在线会话，或用 --from-export 离线读取单个聊天。两者选一。")
    source = read.add_mutually_exclusive_group(required=True)
    chat_help = "完整会话名称、带符号的会话 ID 或 @username"
    source.add_argument("chat", nargs="?", help=chat_help)
    source.add_argument("--from-export", type=Path, metavar="FILE", help="Telegram Desktop 单个聊天的 JSON 文件，无需登录")
    send = commands.add_parser("send", help="发送一条纯文本消息")
    edit = commands.add_parser("edit", help="修改指定消息的文本")
    for sub in (send, edit):
        sub.add_argument("chat", help=chat_help)
    edit.add_argument("message_id", type=int, help="该会话中的消息 ID")
    for sub in (send, edit):
        sub.add_argument("text", help="消息全文（含空格时请加引号）")
    read.add_argument("--yesterday", action="store_true", help="读取本地时区昨天的全部消息")
    read.add_argument("--since", metavar="DATE", help="从本地日期开始（含）")
    read.add_argument("--until", metavar="DATE", help="到本地日期为止（不含）")
    read.add_argument("-n", "--limit", type=int, help="取范围中最新的 N 条")
    for sub in (chats, read, send, edit):
        sub.add_argument("--jsonl", action="store_true", help="每行输出一条 UTF-8 JSON")
    args = p.parse_args(argv)
    if args.command in ("send", "edit") and not args.text.strip():
        p.error("消息正文不能为空")
    if args.command == "edit" and not 1 <= args.message_id <= 2147483647:
        p.error("消息 ID 必须是有效的正整数")
    if args.command == "read":
        if args.limit is not None and args.limit < 1:
            p.error("--limit 必须为正整数")
        if args.yesterday and (args.since or args.until):
            p.error("--yesterday 与 --since / --until 不能同时使用")
        today = date.today()

        def midnight(value):
            if value == "today":
                day = today
            elif value == "yesterday":
                day = today - timedelta(days=1)
            else:
                day = date.fromisoformat(value)
            return datetime.combine(day, time.min).astimezone(timezone.utc)

        try:
            if args.yesterday:
                args.since, args.until = "yesterday", "today"
            args.since = midnight(args.since) if args.since else None
            args.until = midnight(args.until) if args.until else None
        except (ValueError, OverflowError, OSError):
            p.error("日期请使用 YYYY-MM-DD、yesterday 或 today")
        if args.since and args.until and args.since >= args.until:
            p.error("--until 必须晚于 --since")
        if not (args.since or args.until or args.limit):
            args.limit = 50
    return args


def state_dir():
    if os.environ.get("TG_HOME"):
        return Path(os.environ["TG_HOME"]).expanduser()
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "tg-history-cli"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "tg-history-cli"


def credentials(path, interactive):
    api_id = os.getenv("TG_API_ID")
    api_hash = os.getenv("TG_API_HASH")
    save = False
    if not (api_id or api_hash):
        if path.exists():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                api_id, api_hash = saved["api_id"], saved["api_hash"]
            except (KeyError, TypeError, ValueError) as e:
                raise UsageError(f"配置无效，请检查 {path}") from e
        elif interactive:
            print("从 https://my.telegram.org/apps 获取 API ID 和 API hash。", file=sys.stderr)
            api_id = input("API ID: ").strip()
            api_hash = getpass("API hash: ").strip()
            save = True
        else:
            raise UsageError("请先在交互终端运行 tg login")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", str(api_id)) or int(api_id) > 2147483647:
        raise UsageError("需要有效的 API ID（环境变量 TG_API_ID 与 TG_API_HASH 需成对设置）")
    if not re.fullmatch(r"[a-fA-F0-9]{32}", str(api_hash)):
        raise UsageError("需要 32 位十六进制 API hash")
    return int(api_id), api_hash, save


def save_credentials(path, api_id, api_hash):
    temp = NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8")
    try:
        with temp:
            json.dump({"api_id": api_id, "api_hash": api_hash}, temp)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def printable(value, multiline=False):
    return "".join(c if c.isprintable() or (multiline and c == "\n") else " " for c in str(value))


def emit(record, jsonl, text):
    print(json.dumps(record, ensure_ascii=False) if jsonl else text, flush=True)


def dialog_row(d):
    return {"id": d.id, "name": d.name or "", "type": "group" if d.is_group else "channel" if d.is_channel else "user"}


async def resolve(client, selector):
    if selector.startswith("@"):
        try:
            # Resolve the current owner of a public username before targeting it.
            return await client.get_entity(selector)
        except ValueError as e:
            raise UsageError(f"找不到 {printable(selector)}") from e
    by_id = re.fullmatch(r"-?\d+", selector)
    matches = []
    async for d in client.iter_dialogs(ignore_migrated=True):
        if by_id:
            if str(d.id) == selector:
                return d.input_entity
            continue
        if (d.name or "").casefold() == selector.casefold():
            matches.append(d)
    if len(matches) == 1:
        return matches[0].input_entity
    if matches:
        candidates = "\n".join(f"  {d.id}  {printable(d.name)}" for d in matches)
        raise UsageError(f"会话重名，请用会话 ID 重试\n{candidates}")
    raise UsageError("未找到会话，请用 tg chats 查找名称和 ID")


async def history(client, peer, since, until, limit):
    if limit is not None:
        recent = []
        async for msg in client.iter_messages(peer, offset_date=until, limit=limit):
            if since and msg.date < since:
                break
            recent.append(msg)
        for msg in reversed(recent):
            yield msg
        return

    # Anchor by ID to include every message sharing the first second of the day.
    before_id = 0
    if since:
        async for msg in client.iter_messages(peer, offset_date=since, limit=1):
            before_id = msg.id
    async for msg in client.iter_messages(peer, reverse=True, min_id=before_id):
        if until and msg.date >= until:
            break
        if since is None or msg.date >= since:
            yield msg


def online_record(msg):
    sender = utils.get_display_name(msg.sender) if msg.sender else ""
    sender = sender or msg.post_author or (str(msg.sender_id) if msg.sender_id else "")
    kind = type(msg.action).__name__ if msg.action else type(msg.media).__name__ if msg.media else "text"
    return {"chat_id": msg.chat_id, "id": msg.id, "date": msg.date,
            "sender_id": msg.sender_id, "sender": sender, "type": kind, "text": msg.raw_text or ""}


def write_record(record, jsonl):
    timestamp = record["date"].astimezone()
    sender = printable(record["sender"]) or "—"
    body = printable(record["text"], multiline=True) or f"[{printable(record['type'])}]"
    emit({**record, "date": timestamp.isoformat()}, jsonl, f"{timestamp:%Y-%m-%d %H:%M:%S}  {sender}  {body}")


async def run(args):
    folder = state_dir()
    config = folder / "api.json"
    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    with redirect_stdout(sys.stderr):
        api_id, api_hash, save = credentials(config, interactive)
    if not interactive and not (folder / "account.session").is_file():
        raise UsageError("请先在交互终端运行 tg login")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    writing = args.command in ("send", "edit")
    client = TelegramClient(str(folder / "account"), api_id, api_hash, receive_updates=writing)
    try:
        await client.connect()
        me = await client.get_me()
        if me is None:
            if not interactive:
                raise UsageError("请先在交互终端运行 tg login")
            def phone():
                number = input("手机号（含国际区号）: ").strip()
                if not re.fullmatch(r"\+[0-9]{5,15}", number):
                    raise UsageError("手机号需含 + 和国际区号")
                return number
            with redirect_stdout(sys.stderr):
                await client.start(phone=phone, code_callback=lambda: getpass("Telegram 验证码: "),
                                   password=lambda: getpass("两步验证密码: "))
            me = await client.get_me()
        if save:
            save_credentials(config, api_id, api_hash)
        if args.command == "login":
            print(f"已登录 {printable(utils.get_display_name(me))} ({me.id})", file=sys.stderr)
        elif args.command == "chats":
            async for d in client.iter_dialogs(ignore_migrated=True):
                row = dialog_row(d)
                if args.query.casefold() in row["name"].casefold():
                    emit(row, args.jsonl, f"{d.id}\t{row['type']}\t{printable(row['name'])}")
        else:
            # Saved Messages may not appear in dialogs until the first send.
            peer = types.InputPeerSelf() if args.chat == str(me.id) else await resolve(client, args.chat)
            if args.command == "read":
                async for msg in history(client, peer, args.since, args.until, args.limit):
                    write_record(online_record(msg), args.jsonl)
                return
            try:
                if args.command == "send":
                    msg = await client.send_message(peer, args.text, parse_mode=None)
                else:
                    msg = await client.edit_message(peer, args.message_id, args.text, parse_mode=None)
                if msg is None:
                    raise UsageError("未收到消息回执，请先用 tg read 核对结果")
                message_id = msg.id
            except errors.MessageNotModifiedError:
                message_id = args.message_id
            chat_id = me.id if isinstance(peer, types.InputPeerSelf) else utils.get_peer_id(peer)
            emit({"chat_id": chat_id, "id": message_id}, args.jsonl, str(message_id))
    finally:
        await client.disconnect()


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = arguments(argv)
    if os.name == "posix" and args.command != "skill":
        os.umask(0o077)
    try:
        if args.command == "skill":
            tg_skill.install(args, VERSION)
        elif args.command == "read" and args.from_export is not None:
            rows, notice = read_export(args.from_export, args.since, args.until, args.limit)
            for row in rows:
                write_record(row, args.jsonl)
            print(f"tg: {notice}", file=sys.stderr)
        else:
            asyncio.run(run(args))
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        return 0
    except (KeyboardInterrupt, EOFError):
        return 130
    except errors.FloodWaitError as e:
        print(f"tg: Telegram 请求限流，请在 {e.seconds} 秒后重试", file=sys.stderr)
        return 1
    except (UsageError, errors.RPCError, OSError, sqlite3.Error, RuntimeError, ValueError) as e:
        print(f"tg: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
