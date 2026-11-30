# tg

用个人 Telegram 账号在终端读取会话和消息。通过 Telethon 访问 Telegram 的 MTProto API。

## 安装和登录

在项目目录执行 `uv tool install .`（也可以用 `pipx install .`），然后在自己的交互终端执行 `tg login`。从 [Telegram 的 API development tools](https://my.telegram.org/apps) 获取个人应用的 API ID 和 API hash，按提示输入手机号、验证码及已启用的两步验证密码。首次交互运行 `tg chats` 或 `tg read` 也会引导登录。

## 用法

```sh
tg chats                         # 列出会话 ID、类型和名称
tg chats "产品"                  # 按名称包含的文字查找
tg read "产品讨论群"             # 最近 50 条，按从早到晚显示
tg read "产品讨论群" --yesterday # 昨天的全部消息
tg read -1001234567890 -n 10     # 用 tg chats 显示的 ID 消除重名歧义
tg read @channelname --since 2026-07-01 --until 2026-07-08 --jsonl > week.jsonl
```

`--since` 包含起始日期，`--until` 排除结束日期，均按系统本地时区的午夜计算。日期也可以写 `today` 或 `yesterday`。指定日期时默认返回范围内全部消息，加 `-n N` 取其中最新 N 条。只写 `--until` 会从最早可见的历史开始。空结果正常退出，输出零行。

`tg chats --jsonl` 输出 `id`、`name`、`type`。`tg read --jsonl` 输出 `chat_id`、`id`、`date`、`sender_id`、`sender`、`type`、`text`。时间为带 UTC 偏移的 ISO 8601，消息键为 `(chat_id, id)`。正文和媒体说明保留换行；纯媒体或服务消息的 `text` 为空，`type` 给出 Telegram 类型。消息没有可见的发言人 ID 时，`sender_id` 为 `null`。导出包含消息文字和类型，不下载媒体文件。

每条记录占一行 UTF-8 JSON。登录提示和错误写入 stderr。成功退出码为 `0`，运行失败为 `1`，命令参数错误为 `2`，用户中断为 `130`。长导出中断时，已输出的行可用，判断导出完整性请检查退出码。

## 本地状态

Windows 默认使用 `%LOCALAPPDATA%\tg-history-cli`，其他系统使用 `$XDG_STATE_HOME/tg-history-cli` 或 `~/.local/state/tg-history-cli`。设置 `TG_HOME` 可以使用独立目录。应用凭据保存在 `api.json`，如改用环境变量，请同时设置 `TG_API_ID` 和 `TG_API_HASH`，从环境读取的值不会写入配置。`account.session` 保存账号登录会话，应仅由本人访问。可在 Telegram 客户端的「设置 → 设备」终止该会话。

## 验证

在装有项目依赖的 Python 环境中运行 `python -m unittest discover -s tests -v`。测试使用模拟聊天历史，无需 Telegram 凭据。
