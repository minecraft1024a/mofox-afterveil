<p align="center">
  <img src="./assets/readme/banner.svg" width="100%" alt="背后灵 · MoFox 适配器：在 Minecraft 与 Neo-MoFox 之间建立双向 WebSocket 连接。">
</p>

# 背后灵 · MoFox 适配器

[![Minecraft 1.20.1](https://img.shields.io/badge/Minecraft-1.20.1-62A75B?logo=minecraft&logoColor=white)](https://www.minecraft.net/)
[![MoFox 平台](https://img.shields.io/badge/Neo--MoFox-plugin-5B6DCD)](https://github.com/MoFox-Studio/Neo-MoFox)
[![市场版本](https://img.shields.io/badge/市场版本-0.1.0-5A9367)](https://market.mofox.chat)

> 在 Minecraft 和 Neo-MoFox 之间建立双向 WebSocket 连接：把玩家事件作为真实玩家消息送入核心，再把文字、语音和客户端动作送回游戏。

[Minecraft Forge 模组](https://github.com/minecraft1024a/afterveil-minecraft) · [Minecraft Actor 环境上下文插件](https://github.com/minecraft1024a/minecraft-actor-context) · [Neo-MoFox 核心](https://github.com/MoFox-Studio/Neo-MoFox) · [插件市场](https://market.mofox.chat)

## 消息如何往返

~~~mermaid
sequenceDiagram
    participant MC as Minecraft 模组
    participant WS as 本插件 WebSocket
    participant Core as MoFox 核心
    participant Actor as Actor / NDFC
    MC->>WS: game_event / player_chat
    WS->>Core: minecraft 平台的真实玩家消息
    opt 安装 minecraft_actor_context
        Core->>Actor: 跳过 NDFC 价值判断，注入流私有 reminder
    end
    Actor-->>Core: 文字或语音回复
    Core->>WS: text / voice / adapter_command
    WS->>MC: output / command
    MC-->>WS: command_result
    WS->>Core: adapter_response
~~~

## 安装

### 从插件市场安装

在 [MoFox 插件市场](https://market.mofox.chat) 搜索 `mofox_afterveil`，安装 `0.1.0`。

也可以直接下载 [0.1.0 插件包](https://github.com/minecraft1024a/mofox-afterveil/releases/download/v0.1.0/mofox_afterveil-0.1.0.mfp)，或克隆源码：

~~~bash
git clone https://github.com/minecraft1024a/mofox-afterveil.git Neo-MoFox/plugins/mofox_afterveil
~~~

适配器最低要求 Neo-MoFox `1.2.0-rc.2`。插件依赖 `orjson>=3.8.0` 和 `websockets>=15.0.1`；市场安装时由 Neo-MoFox 的插件安装流程处理依赖。

安装 [Minecraft Forge 模组](https://github.com/minecraft1024a/afterveil-minecraft) 后，重载或重启 Neo-MoFox 插件，再启动 Minecraft 客户端。

## 连接设置

插件默认监听 `127.0.0.1:8765`，路径是 `/ws/afterveil`。同一台电脑上运行 MoFox 和 Minecraft 时，可保持默认主机；跨机器部署时，把监听地址改成游戏客户端可访问的地址，并设置令牌。

| 插件配置 | 默认值 | 对应模组配置 |
| --- | --- | --- |
| `listener.bind_host` | `127.0.0.1` | 适配器监听地址 |
| `listener.port` | `8765` | `[connection].port` |
| `listener.path` | `/ws/afterveil` | `[connection].path` |
| `listener.token` | 空 | `[connection].token` |
| `listener.max_message_bytes` | `33554432`（32 MiB） | 客户端上传单帧上限 |

模组端 `[connection].host` 要填运行此插件的主机。令牌为空时不做令牌鉴权；设置后，插件通过 `Authorization: Bearer ...` 校验连接。请勿把令牌贴进公开 issue 或日志。

## 核心功能

### 游戏事件变成玩家消息

- 游戏事件在 MoFox 中使用 `minecraft` 平台，发送者角色是 `UserRole.MEMBER`，用户 ID 使用 Minecraft 玩家 UUID。
- 昵称使用 Minecraft 账号名；模组配置的 `playerCardName` 会映射到 `cardname`，为空时不覆盖群名片。
- 相同世界会话中的事件进入同一个 Minecraft 聊天流；更换会话会产生新的流 ID。
- 事件正文会写成“玩家「名称」……”，提醒 bot 评论玩家的经历，而非声称自己做了这些事。
- 通过 `event_id` 去重最近 2048 条事件，降低重连时重复处理的可能。
- `client_status` 会发布为核心事件 `afterveil.client_status`，供其他插件订阅。

插件提供 `get_bot_info()`，返回配置中的 `bot_id`、`bot_name` 和 `platform`，供核心按有效 Minecraft bot 身份发送。默认值是 `afterveil_mofox`、`MoFox` 和 `minecraft`。

### 玩家聊天

模组可上报玩家本人聊天和客户端收到的聊天。玩家本人聊天由模组 `playerOwnChat` 控制，默认开启；其他玩家聊天由插件 `features.forward_player_chat` 控制，默认关闭。普通聊天与玩法事件分别受各自开关控制。

### MoFox 回复

- `text` / `plain` 文本段会显示在 Minecraft 聊天栏。
- `voice`、`record` 和 `audio` 语音段会转成客户端音频来源；需要开启 `features.play_audio`。
- 图片目前不能在客户端展示，会以提示文字替代。
- 玩法事件保留原始帧供后续处理；事件 ID 在适配器进程中做有限去重。

## 客户端动作

核心通过 `adapter_command` 发送 `request_id`、`action`、`params` 和可选超时。插件等待客户端对应的 `command_result` 后，以标准 `adapter_response` 回执发送回核心。

| `action` | `params` | 客户端行为 | 回执数据 |
| --- | --- | --- | --- |
| `display_chat` | `{ "text": "..." }` | 显示聊天栏文字 | 执行状态 |
| `show_toast` | `{ "text": "..." }` | 以 `[背后灵]` 前缀显示聊天栏文字；当前不是原生 Toast | 执行状态 |
| `play_audio` | `{ "source": "..." }` | 播放音频 | 执行状态 |
| `get_status` | `{}` | 查询连接和当前世界 | `connected`、`session_id`、可用时的 `player` |
| `stop_audio` | `{}` | 停止正在播放的音频 | 执行状态 |

回执的 `status` 为 `ok`、`failed` 或 `error`，并包含 `message` 和 `data`。等待时间默认 15 秒，可通过 `features.command_timeout` 调整；单个命令可指定不超过 120 秒的超时。未知动作、客户端断线和等待超时都会返回失败信息。

客户端内置播放器支持 WAV PCM；音频可来自 Base64、`data:` URI、本地文件或 HTTP(S) URL，文件上限为 16 MiB。其他编码会在 Minecraft 聊天栏提示无法播放。

## 配置项

| 配置 | 默认值 | 作用 |
| --- | --- | --- |
| `plugin.enabled` | `true` | 启用适配器插件 |
| `bot.bot_id` | `afterveil_mofox` | Minecraft 平台 bot 的稳定 ID |
| `bot.bot_name` | `MoFox` | 核心中使用的 bot 显示名 |
| `features.forward_game_events` | `true` | 转发玩法事件 |
| `features.forward_player_chat` | `false` | 转发其他玩家聊天 |
| `features.play_audio` | `true` | 播放 MoFox 返回的语音段 |
| `features.command_timeout` | `15` 秒 | 等待客户端动作回执的默认时长 |
| `listener.bind_host` | `127.0.0.1` | WebSocket 监听地址 |
| `listener.port` | `8765` | WebSocket 监听端口 |
| `listener.path` | `/ws/afterveil` | 模组连接路径，必须以斜线开头 |
| `listener.token` | 空 | 可选 Bearer 令牌 |
| `listener.max_message_bytes` | `33554432` | 客户端上传帧的大小上限 |

## 相关项目

| 项目 | 配合方式 |
| --- | --- |
| [afterveil-minecraft](https://github.com/minecraft1024a/afterveil-minecraft) | Forge 1.20.1 客户端/服务端事件采集、聊天输出和语音播放 |
| [minecraft-actor-context](https://github.com/minecraft1024a/minecraft-actor-context) | 可选；让 Minecraft 平台消息绕过 NDFC 消息价值判断并得到合适的环境提醒 |
| [Neo-MoFox](https://github.com/MoFox-Studio/Neo-MoFox) | 提供插件系统、核心消息入口和 actor |
| [市场发布页](https://market.mofox.chat) | 市场 ID：`mofox_afterveil` · 版本：`0.1.0` |

> 这是 AI 编程生成的代码，不建议参考。
