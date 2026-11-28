"""背后灵适配器的连接与行为配置。"""

from __future__ import annotations

from typing import ClassVar

from src.app.plugin_system.base import BaseConfig, Field, SectionBase, config_section


class AfterveilConfig(BaseConfig):
    """背后灵适配器配置。"""

    name: ClassVar[str] = "config"
    description: ClassVar[str] = "背后灵 Minecraft 客户端适配器配置"

    @config_section("plugin", title="插件设置", tag="plugin")
    class PluginSection(SectionBase):
        """插件启用配置。"""

        enabled: bool = Field(default=True, description="是否启用背后灵适配器")

    @config_section("bot", title="机器人身份", tag="general")
    class BotSection(SectionBase):
        """向 MoFox 核心声明的 Minecraft 平台机器人身份。"""

        bot_id: str = Field(
            default="afterveil_mofox",
            description="Minecraft 平台 bot 的稳定 ID，用于核心识别 bot 发出的消息",
            label="Bot ID",
        )
        bot_name: str = Field(
            default="MoFox",
            description="Minecraft 平台 bot 的显示名称",
            label="Bot 名称",
        )

    @config_section("listener", title="WebSocket 监听", tag="network")
    class ListenerSection(SectionBase):
        """客户端模组连接到 MoFox 的监听设置。"""

        bind_host: str = Field(
            default="127.0.0.1",
            description="WebSocket 监听地址；本机模组连接时保持 127.0.0.1",
            label="监听地址",
            placeholder="127.0.0.1",
        )
        port: int = Field(
            default=8765,
            description="WebSocket 监听端口，须与客户端模组配置一致",
            label="监听端口",
            ge=1,
            le=65535,
        )
        path: str = Field(
            default="/ws/afterveil",
            description="WebSocket 路径，须以 / 开头并与客户端模组一致",
            label="连接路径",
            placeholder="/ws/afterveil",
        )
        token: str = Field(
            default="",
            description="连接令牌；设置后必须在客户端模组填写相同令牌",
            label="连接令牌",
            input_type="password",
        )
        max_message_bytes: int = Field(
            default=33554432,
            description="客户端发往插件的单条 WebSocket 消息最大字节数；Base64 语音会占用较多空间",
            label="消息大小上限",
            ge=65536,
            le=33554432,
        )

    @config_section("features", title="功能开关", tag="general")
    class FeaturesSection(SectionBase):
        """入站事件与出站语音选项。"""

        forward_player_chat: bool = Field(
            default=False,
            description="是否把 Minecraft 客户端收到的其他玩家聊天转发给 MoFox",
            label="转发其他玩家聊天",
        )
        forward_game_events: bool = Field(
            default=True,
            description="是否将 Minecraft 玩法事件注入 MoFox 对话流",
            label="转发玩法事件",
        )
        play_audio: bool = Field(
            default=True,
            description="是否将 MoFox 返回的语音片段交给模组直接播放",
            label="播放语音",
        )
        command_timeout: float = Field(
            default=15.0,
            description="适配器命令等待模组回执的最长时间（秒）",
            label="命令超时",
            ge=1.0,
            le=120.0,
            step=1.0,
        )

    plugin: PluginSection = Field(default_factory=PluginSection)
    bot: BotSection = Field(default_factory=BotSection)
    listener: ListenerSection = Field(default_factory=ListenerSection)
    features: FeaturesSection = Field(default_factory=FeaturesSection)
