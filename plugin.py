"""注册背后灵 Minecraft 适配器插件。"""

from __future__ import annotations

from typing import cast

from src.app.plugin_system.base import BasePlugin, register_plugin

from .adapter import AfterveilAdapter
from .config import AfterveilConfig


@register_plugin
class AfterveilPlugin(BasePlugin):
    """提供 Minecraft 客户端 WebSocket 适配器。"""

    plugin_name = "mofox_afterveil"
    configs: list[type] = [AfterveilConfig]
    dependencies: list[str] = []

    def get_components(self) -> list[type]:
        """根据插件配置决定是否注册 Minecraft 适配器。

        Returns:
            list[type]: 插件启用时返回适配器组件；禁用时返回空列表。
        """
        config = cast(AfterveilConfig, self.config) if self.config else None
        if config and not config.plugin.enabled:
            return []
        return [AfterveilAdapter]
