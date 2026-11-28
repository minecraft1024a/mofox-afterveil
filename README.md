# 背后灵 MoFox 插件

> 这是 AI 编程生成的代码，不建议参考。

Neo-MoFox 侧的 Minecraft 客户端适配器。插件监听 WebSocket，将玩法事件作为实际 Minecraft 玩家（`UserRole.MEMBER`，用户 ID 使用玩家 UUID）送入核心，由 bot 对玩家触发的事件作出回复；玩家昵称使用游戏账号名称，可从客户端模组附带群名片。核心回复的文字会显示在 Minecraft 客户端聊天栏，语音段会交给客户端 mod 播放。

## 安装

1. 将 `mofox_afterveil` 文件夹放进 Neo-MoFox 的 `plugins/` 目录。
2. 启动 Neo-MoFox，让插件读取配置。
3. 设置监听地址、端口、路径与令牌。
4. 在 Minecraft 客户端 mod 配置中填写同一组连接参数。
5. 重载插件并进入 Minecraft 世界。

默认只监听 `127.0.0.1:8765`，适用于 MoFox 与 Minecraft 在同一台电脑的情况。若分开放置，需要把监听地址改成可达网卡地址，并设置连接令牌。

插件配置中的“机器人身份”用于向核心提供 Minecraft 平台的 `bot_id` 和 `bot_name`；发送文字或语音时核心会用该身份标记 bot 消息。默认 ID 为 `afterveil_mofox`，显示名为 `MoFox`。

## 事件范围

- 玩家加入/离开、死亡、重生、维度切换、原版进度解锁，以及玩家执行的所有服务端 Minecraft 指令（包含完整命令、成功状态和返回值）；配方解锁单独开关并默认关闭。
- 原版各事件均有独立开关；原版服务端、原版客户端、FTB Quests 分别有一个提供者总开关。
- FTB Quests 的新 Quest/Task 完成事件。
- 对整合包内主要内容模组提供独立事件提供者：Goety、Goety Awaken、Iron's Spells、Ars Nouveau、Alex's Mobs、Alex's Caves、灾变、车万女仆、Mowzie's Mobs、EEEAB's Mobs、传奇怪物、Meet Your Fight、Saints & Dragons、Aquamirae、Astral Dimension、Realms of Redemption、Enhanced Celestials；并将 Terralith、Incendium、Tectonic、Towns and Towers 和 Alex 洞穴维度加入探索事件适配。
- 内容模组适配会转发该模组进度、Boss 出现/击败、普通生物击败、物品拾取/丢弃/合成/烧炼/使用、方块破坏/放置、实体交互、模组维度进入和新群系发现；Enhanced Celestials 还会报告月亮事件变化。Iron's Spells、Ars Nouveau 和 Goety 额外提供独立的 `spellCast` 法术施放事件，按玩家与模组共享一秒冷却且默认关闭。每个模组有独立总开关，每种事件也有独立开关；高频的普通生物、物品、方块和交互事件默认关闭。
- 可选转发玩家本人聊天和客户端收到的其他玩家聊天；本人聊天默认转发，其他玩家聊天默认关闭。两项分别由客户端模组与适配器配置控制。

事件配置位于客户端生成的 `config/afterveil-common.toml`。总开关 `[events].enabled` 可关闭全部事件；每个提供者区段中的 `providerEnabled` 可单独关闭整个提供者；区段内每个事件也都有独立布尔开关。关键事件、FTB Quest/Task 完成，以及主要内容模组的进度和 Boss 事件默认开启；聊天、交互、采集、普通生物击败、战斗细节、经验、世界状态采样和任务逐步进度默认关闭。

玩法事件由实际玩家 UUID 和昵称送入核心；事件正文会明确写出玩家名字，让 bot 以旁观者身份评论玩家行为。客户端配置 `[identity].playerCardName` 会作为 MoFox 用户的 `cardname`（群名片），留空时不覆盖群名片。相同 Minecraft 世界会话进入同一个群聊流。客户端连接会发布 `afterveil.client_status` 事件供其他组件订阅。客户端加入/离开事件默认关闭，避免与服务端加入/离开事件重复。

## WebSocket 协议

客户端连接插件设置的 `path`，并用 `Authorization: Bearer <token>` 鉴权。消息采用 UTF-8 JSON 文本帧。客户端事件大致如下：

```json
{
  "type": "game_event",
  "event_id": "唯一事件 ID",
  "session_id": "本次世界会话 ID",
  "source": "vanilla",
  "event": "advancement_unlocked",
  "message": "你解锁了进度：石器时代",
  "details": {"advancement": "minecraft:story/mine_stone"},
  "timestamp_ms": 0
}
```

插件将 `message` 作为 Minecraft 玩家触发的入站文本，并把完整帧保留在 `raw_message`。出站核心消息转换为 `output` 帧，包含有序的文字和语音片段。

## 适配器命令

核心可以使用 Neo-MoFox 标准 `adapter_command`，命令名放在 `action`，参数放在 `params`。允许发送 `display_chat`、`play_audio`、`show_toast`、`get_status`、`stop_audio`；结果以 `adapter_response` 信封回传核心。当前客户端的 `show_toast` 用聊天栏前缀 `[背后灵]` 显示，不会调用 Minecraft 原生 Toast 界面。

## 配置和边界

- `listener.bind_host`、`port`、`path`、`token` 控制 WebSocket 服务。
- `features.forward_game_events` 控制玩法事件；`forward_player_chat` 控制其他玩家聊天转发；玩家本人聊天由 Minecraft 客户端模组的 `playerOwnChat` 开关控制；`play_audio` 控制音频输出；`command_timeout` 控制命令等待时间。
- 插件默认限制客户端发往插件的单条 WebSocket 消息为 32 MiB，以容纳 Base64 语音帧；此配置不限制插件发往客户端的帧。
- 想要稳定接收成就、战斗、交互、采集等服务端权威事件，整合包服务端也要安装同版本模组。仅客户端安装无法获取服务端独占状态。
- 客户端的 Java Sound 播放器默认支持 WAV PCM；客户端无法解码的编码会在游戏聊天栏提示。

## 文件

- `plugin.py`：按 Neo-MoFox 插件规范注册组件。
- `config.py`：中文配置项与说明。
- `adapter.py`：WebSocket 服务、消息信封、文字/语音出站和命令回执。
- `manifest.json`：插件清单、依赖和组件声明。
