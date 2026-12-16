# tg

用 `tg read --from-export` 离线查询 Telegram Desktop 导出的聊天记录。要读取最新消息、发送或编辑消息，请登录个人账号。

在项目目录执行 `uv tool install .` 或 `pipx install .` 安装 `tg`。

## 安装随 CLI 分发的 `/tg-cli` 技能

`tg` 可以独立使用。从 0.4.0 起，安装包内含技能说明、桌面导出指引和增量跟踪脚本。`tg skill install` 全程离线，无需登录 Telegram。默认预览目标路径，加 `--apply` 才写入。

### 安装到团队 monorepo

在仓库根目录执行以下命令，或将 `.` 换成已有仓库的路径。

```sh
tg skill install --monorepo .
tg skill install --monorepo . --apply
```

默认写入 `./skills/tg-cli/`。有自己的目录结构时，`--subdir` 指定仓库内的相对父目录，命令会在末尾加上 `tg-cli`。以下示例按需选一个。

```sh
tg skill install --monorepo "D:/Projects/team repo" --subdir skills/core --apply
tg skill install --monorepo . --subdir .agents/skills --apply
tg skill install --monorepo . --subdir .claude/skills --apply
```

输出是可以随仓库提交的普通文件。命令只写入选定位置，不操作 Git、不改团队清单、不额外安装到个人目录。自定义目录是否被发现取决于团队的部署流程。每台实际运行技能的电脑仍需安装 `tg`。

### 安装到个人目录

```sh
tg skill install --target claude --apply    # ~/.claude/skills/tg-cli
tg skill install --target codex --apply     # ~/.agents/skills/tg-cli
tg skill install --target both --apply      # 同时安装到两处
```

技能可引导 AI 查询已有的 `result.json`。要代操作已登录的 Telegram Desktop 获取新数据，还需另行配置 `agent-desktop`。这条命令不会安装桌面工具或启动后台跟踪。

### 更新与冲突

升级 `tg` 后，重新运行同一条安装命令即可预览或更新。请保留技能目录中的 `.tg-cli.json`，它记录 CLI 版本和文件校验值，不含本机路径或账号信息。内容一致时跳过写入。遇到其他工具管理的目录、符号链接、目录联接、本地修改或额外文件时会停止。若团队需要保留定制，可先安装到另一个目录再比较改动。

## 离线查询一个聊天

1. 在已登录的 Telegram Desktop 中打开目标群聊或私聊。点右上角的 **⋮ → 导出聊天记录**（Export chat history）。
2. 选择 **机器可读的 JSON**，确认日期范围和发言人范围。只查文字可以取消媒体下载。将文件保存到仓库外的私有目录。
3. 将下面的 `result.json` 换成导出文件的路径。不要同时指定会话名称。

```sh
tg read --from-export result.json
tg read --from-export result.json --yesterday --jsonl
tg read --from-export result.json --since 2025-01-01 --until 2025-01-08 -n 20
```

CLI 只读本地文件，不需要 `tg login`、API 凭据或网络，不建立缓存。要查看导出之后的消息，需要重新导出。只支持单个聊天的 JSON，不读取全账号导出目录、HTML 或媒体附件。程序一次将 JSON 加载到内存，大群建议按日期分段导出。

标准输出只包含匹配记录。提示写到标准错误，不会混入 JSONL。没有结果时，`tg` 会区分文件没有消息、查询日期在文件首末消息之外、首末消息之间没有匹配记录。**文件内的时间跨度不能证明记录完整。** 导出可能只含本人发言，零条结果不代表群里当天无人发言。

时间优先采用 `date_unixtime`。缺少该字段时使用 `date`，无时区的日期时间按运行电脑的本地时区解释。按时间和消息 ID 升序排列。普通文本和格式片段拼接为 `text`，媒体或服务消息用 `type` 标识。JSONL 可额外包含 `text_entities`（含隐藏链接）、`reply_to_message_id`、`forwarded_from` 和 `edited_unixtime`。聊天和发送人 ID 按会话类型转换为带符号的 ID。

程序先检查整份文件。遇到损坏记录、不支持的 `rich_message` 或缺少时间的消息时，命令报错并退出，不输出部分结果。

在项目目录用合成样本试读，无需个人数据：

```sh
tg read --from-export tests/fixtures/desktop-chat.json -n 2
```

## 在线登录和查询

在线命令通过 Telethon 访问 Telegram 的 MTProto API。在交互终端执行 `tg login`。从 [Telegram 的 API development tools](https://my.telegram.org/apps) 获取应用的 API ID 和 API hash，按提示输入手机号、验证码及已启用的两步验证密码。首次交互运行 `tg chats` 或 `tg read 会话名` 也会引导登录。

```sh
tg chats                         # 列出会话 ID、类型和名称
tg chats "产品"                  # 按名称包含的文字查找
tg read "产品讨论群"             # 最近 50 条，按从早到晚显示
tg read "产品讨论群" --yesterday # 昨天的全部消息
tg read -1001234567890 -n 10     # 用 tg chats 显示的 ID 消除重名歧义
tg read @channelname --since 2026-07-01 --until 2026-07-08 --jsonl > week.jsonl
```

## 发送和编辑

```sh
tg send "产品讨论群" "周会定在周五上午十点。"
# 假设上一条命令输出 345
tg edit "产品讨论群" 345 "周会改到周五上午十一点。"
```

两条命令都接受会话名称、ID 或 `@username`，正文按纯文本处理。`edit` 需要同一会话的消息 ID，可从 `send` 的输出或 `read --jsonl` 的 `id` 字段取得。成功时默认输出消息 ID，添加 `--jsonl` 则输出 `chat_id` 和 `id`。编辑时传入完整的新正文，发言和编辑权限由 Telegram 按当前账号判断。

## 历史消息范围和输出

`--since` 包含起始日期，`--until` 排除结束日期，均按系统本地时区的午夜计算。日期也可以写 `today` 或 `yesterday`。指定日期时默认返回范围内全部消息，加 `-n N` 取其中最新 N 条。只写 `--until` 会从最早可见的历史开始。空结果正常退出，输出零行。

`tg chats --jsonl` 输出 `id`、`name`、`type`。`tg read --jsonl` 输出 `chat_id`、`id`、`date`、`sender_id`、`sender`、`type`、`text`。时间为带 UTC 偏移的 ISO 8601，消息键为 `(chat_id, id)`。正文和媒体说明保留换行；纯媒体或服务消息的 `text` 为空，`type` 给出 Telegram 类型。消息没有可见的发言人 ID 时，`sender_id` 为 `null`。导出包含消息文字和类型，不下载媒体文件。

每条记录占一行 UTF-8 JSON。登录提示和错误写入 stderr。成功退出码为 `0`，运行失败为 `1`，命令参数错误为 `2`，用户中断为 `130`。长导出中断时，已输出的行可用，判断导出完整性请检查退出码。

## 本地状态

Windows 默认使用 `%LOCALAPPDATA%\tg-history-cli`，其他系统使用 `$XDG_STATE_HOME/tg-history-cli` 或 `~/.local/state/tg-history-cli`。设置 `TG_HOME` 可以使用独立目录。应用凭据保存在 `api.json`，如改用环境变量，请同时设置 `TG_API_ID` 和 `TG_API_HASH`，从环境读取的值不会写入配置。`account.session` 保存账号登录会话，应仅由本人访问。可在 Telegram 客户端的「设置 → 设备」终止该会话。

## 验证

在装有项目依赖的 Python 环境中运行 `python -m unittest discover -s tests -v`。测试使用模拟聊天历史和临时安装目录，无需 Telegram 凭据。

每次推送和提交拉取请求时，[GitHub Actions](.github/workflows/ci.yml) 会在 Linux（Python 3.10–3.15）、Windows（3.12）和 macOS（3.14）上构建源码包和 wheel 安装包。测试从安装包加载代码，避免源码目录掩盖漏打包的文件。工作流不发布版本。构建只使用仓库声明的依赖和公开的 PyPI 包，不访问 Telegram。

要复现安装检查，请在独立 Python 环境中安装本次构建的 wheel，然后运行 `python -I scripts/check_install.py`。脚本把内置 Skill 安装到临时仓库，核对三个文件，再用合成样本验证首次跟踪和重复去重，不需要 Telegram 账号或外部技能仓库。

### 维护内置技能

`tg_skill/bundle.json` 是发布快照。维护者在原始技能目录修改内容，确认适合分发后再同步。把下列路径换成含 `SKILL.md` 的源目录。脚本只读取 `SKILL.md`、`references/desktop.md` 和 `scripts/track.py`。构建和使用 `tg` 均无需访问源目录。

```sh
python -I scripts/sync_skill.py /path/to/tg-cli --apply
python -I scripts/sync_skill.py /path/to/tg-cli --check
uv build
```
