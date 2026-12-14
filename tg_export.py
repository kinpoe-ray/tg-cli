import json
import re
from datetime import datetime, timezone
from operator import itemgetter


_PEERS = {
    "personal_chat": "user", "bot_chat": "user", "saved_messages": "user",
    "replies": "user", "verification_codes": "user", "private_group": "chat",
    "private_supergroup": "channel", "public_supergroup": "channel",
    "private_channel": "channel", "public_channel": "channel",
}
_MEDIA = ("photo", "file", "poll", "contact_information", "location_information",
          "venue", "game", "invoice", "dice", "giveaway", "paid_media")


def _marked_id(peer, number):
    if peer == "user":
        return number
    return -number if peer == "chat" else -(10**12 + number)


def _sender_id(value):
    if value is None or value == "":
        return None
    match = isinstance(value, str) and re.fullmatch(r"(user|chat|channel)([1-9][0-9]{0,18})", value)
    if not match:
        raise ValueError("请检查 from_id 或 actor_id 的类型和编号")
    return _marked_id(match[1], int(match[2]))


def _unix_date(value, field):
    try:
        if type(value) is int or (isinstance(value, str) and re.fullmatch(r"[0-9]+", value)):
            return datetime.fromtimestamp(int(value), timezone.utc)
    except (ValueError, OSError, OverflowError):
        pass
    raise ValueError(f"请检查 {field} 的时间戳，应为秒数")


def _date(msg):
    if "date_unixtime" in msg:
        return _unix_date(msg["date_unixtime"], "date_unixtime")
    value = msg.get("date")
    if isinstance(value, str) and len(value) > 10 and value[10] in "Tt ":
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(value).astimezone(timezone.utc)
        except (ValueError, OSError, OverflowError):
            pass
    raise ValueError("请检查 ISO 日期时间 date 或提供 date_unixtime")


def _entity_text(entity):
    if (not isinstance(entity, dict) or not isinstance(entity.get("type"), str)
            or not isinstance(entity.get("text"), str)
            or ("href" in entity and not isinstance(entity["href"], str))):
        raise ValueError("请检查 text 或 text_entities 中的文本片段")
    return entity["text"]


def _record(msg, chat_id):
    if not isinstance(msg, dict) or type(msg.get("id")) is not int:
        raise ValueError("消息必须含有整数 id")
    if msg.get("type") not in ("message", "service") or "rich_message" in msg:
        raise ValueError("仅支持 message 和 service 消息，请检查导出格式")
    for key in ("from", "actor", "author", "action", "media_type", "forwarded_from"):
        if msg.get(key) is not None and not isinstance(msg[key], str):
            raise ValueError(f"请检查 {key} 字段，应为文本")

    service = msg["type"] == "service"
    if service:
        sender_id = _sender_id(msg.get("actor_id", msg.get("from_id")))
        sender = msg.get("actor") or msg.get("from")
        kind = msg.get("action") or "service"
    else:
        sender_id = _sender_id(msg.get("from_id"))
        sender = msg.get("from")
        kind = msg.get("media_type") or next((key for key in _MEDIA if key in msg), "text")
    sender = sender or msg.get("author") or (str(sender_id) if sender_id else "")

    text = msg.get("text", "" if kind != "text" else None)
    entities = msg.get("text_entities", [])
    if not isinstance(entities, list):
        raise ValueError("text_entities 应为数组")
    for entity in entities:
        _entity_text(entity)
    if isinstance(text, list):
        if not entities:
            entities = [part for part in text if isinstance(part, dict)]
        text = "".join(part if isinstance(part, str) else _entity_text(part) for part in text)
    if not isinstance(text, str):
        raise ValueError("text 应为字符串或文本片段数组")

    row = {"chat_id": chat_id, "id": msg["id"], "date": _date(msg),
           "sender_id": sender_id, "sender": sender,
           "type": kind, "text": text}
    if entities:
        row["text_entities"] = entities
    if msg.get("reply_to_message_id") is not None and type(msg["reply_to_message_id"]) is not int:
        raise ValueError("请检查 reply_to_message_id，应为整数")
    if msg.get("edited_unixtime") is not None:
        _unix_date(msg["edited_unixtime"], "edited_unixtime")
    for key in ("reply_to_message_id", "edited_unixtime", "forwarded_from"):
        if msg.get(key) is not None:
            row[key] = msg[key]
    try:
        for value in row.values():
            if isinstance(value, str):
                value.encode("utf-8")
        if entities:
            json.dumps(entities, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise ValueError("文本或链接包含无效字符或格式") from None
    return row


def _reject_constant(value):
    raise ValueError("JSON 中存在无效数字")


def read_export(path, since, until, limit):
    try:
        with path.open(encoding="utf-8-sig") as stream:
            chat = json.load(stream, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise ValueError("无法解析文件，请从 Telegram Desktop 重新导出 UTF-8 JSON") from None
    if not isinstance(chat, dict) or "chats" in chat or not isinstance(chat.get("messages"), list):
        raise ValueError("请选择 Telegram Desktop 单个聊天的 JSON 文件，暂不支持全账号导出")
    if type(chat.get("id")) is not int or chat["id"] <= 0:
        raise ValueError("请检查聊天 id，应为正整数")
    peer = chat.get("type")
    if not isinstance(peer, str) or peer not in _PEERS:
        raise ValueError("不支持该聊天类型，请检查单个聊天导出文件的 type")
    chat_id = _marked_id(_PEERS[peer], chat["id"])

    rows = []
    first = last = None
    for index, msg in enumerate(chat["messages"], 1):
        try:
            row = _record(msg, chat_id)
        except ValueError as exc:
            raise ValueError(f"第 {index} 条消息无法读取，{exc}") from None
        date = row["date"]
        if first is None or date < first:
            first = date
        if last is None or date > last:
            last = date
        if (since is None or date >= since) and (until is None or date < until):
            rows.append(row)

    if first is None:
        return [], "导出文件中没有消息记录，无法确认导出是否完整。"
    if rows:
        rows.sort(key=itemgetter("date", "id"))
        status = f"匹配 {len(rows)} 条"
        if limit is not None and len(rows) > limit:
            rows = rows[-limit:]
            status += f"，仅返回最新 {limit} 条"
    elif (since and since > last) or (until and until <= first):
        status = "查询时段在文件的消息时间范围之外"
    else:
        status = "文件的消息时间范围内未找到匹配记录"
    span = f"{first.astimezone():%Y-%m-%d %H:%M:%S} 至 {last.astimezone():%Y-%m-%d %H:%M:%S}"
    return rows, f"{status}。文件内消息时间为 {span}，无法确认导出是否完整。"
