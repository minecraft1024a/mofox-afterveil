"""背后灵 Minecraft 协议与 Neo-MoFox 消息模型之间的双向适配器。"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import math
import uuid
from typing import Any, cast

import orjson
from mofox_wire import CoreSink, MessageBuilder, MessageEnvelope
from mofox_wire.types import UserRole
from websockets.asyncio.server import Server, ServerConnection, serve

from src.app.plugin_system.api.log_api import get_logger
from src.app.plugin_system.base import BaseAdapter, PlatformSendResult

from .config import AfterveilConfig

logger = get_logger("mofox_afterveil")

PLATFORM = "minecraft"
COMMAND_SEGMENT = "adapter_command"
RESPONSE_SEGMENT = "adapter_response"
VOICE_SEGMENT_TYPES = {"voice", "record", "audio"}
TEXT_SEGMENT_TYPES = {"text", "plain"}
MEDIA_KEYS = ("file", "path", "url", "audio", "voice", "data", "base64")


class AfterveilAdapter(BaseAdapter):
    """将玩家触发的玩法事件送入核心，并将核心回复送回当前 Minecraft 客户端。"""

    name = "afterveil"
    adapter_version = "0.1.0"
    description = "背后灵 Minecraft 客户端事件适配器"
    platform = PLATFORM
    run_in_subprocess = False

    def __init__(
        self,
        core_sink: CoreSink,
        plugin: Any | None = None,
        **kwargs: Any,
    ) -> None:
        """初始化 WebSocket 单客户端服务与命令回执表。

        Args:
            core_sink: MoFox 核心消息入口，由适配器管理器注入。
            plugin: 本适配器所属的插件实例；可为空以便独立构造。
            **kwargs: 透传给 ``BaseAdapter`` 的可选参数。

        Returns:
            None: 构造函数只初始化实例状态。
        """
        super().__init__(core_sink, plugin=plugin, **kwargs)
        self._server: Server | None = None
        self._connection: ServerConnection | None = None
        self._send_lock = asyncio.Lock()
        self._pending_commands: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._seen_event_ids: set[str] = set()
        self._seen_event_order: list[str] = []

    def _config(self) -> AfterveilConfig:
        """读取插件配置；未注入配置时使用配置模型默认值。

        Returns:
            AfterveilConfig: 当前插件配置或配置模型的默认实例。
        """
        if self.plugin and self.plugin.config:
            return cast(AfterveilConfig, self.plugin.config)
        return AfterveilConfig()

    async def on_adapter_loaded(self) -> None:
        """启动 WebSocket 监听器，等待客户端模组连接。

        Raises:
            ValueError: 监听路径不是以 ``/`` 开头的绝对路径。
            OSError: 监听地址或端口无法绑定。

        Returns:
            None: 监听器就绪后由事件循环接受客户端连接。
        """
        config = self._config().listener
        if not config.path.startswith("/"):
            raise ValueError("listener.path 必须以 / 开头")
        self._server = await serve(
            self._handle_connection,
            config.bind_host,
            config.port,
            max_size=config.max_message_bytes,
            ping_interval=20,
            ping_timeout=20,
            close_timeout=5,
        )
        logger.info(f"背后灵 WebSocket 已监听 ws://{config.bind_host}:{config.port}{config.path}")

    async def on_adapter_unloaded(self) -> None:
        """关闭监听器并唤醒所有等待中的适配器命令。

        Returns:
            None: 所有连接、监听器和命令等待项均被清理。
        """
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self._connection is not None:
            await self._connection.close(code=1001, reason="adapter unloaded")
            self._connection = None
        for future in self._pending_commands.values():
            if not future.done():
                future.cancel()
        self._pending_commands.clear()

    def is_connected(self) -> bool:
        """返回监听器是否存在；客户端离线时不触发适配器重启。

        Returns:
            bool: ``True`` 表示 WebSocket 服务仍在监听。
        """
        return self._server is not None

    async def health_check(self) -> bool:
        """只检查监听器是否仍在运行，不要求游戏客户端一直在线。

        Returns:
            bool: ``True`` 表示 WebSocket 服务仍可接受客户端连接。
        """
        return self._server is not None

    async def _handle_connection(self, connection: ServerConnection) -> None:
        """校验路径和令牌后顺序处理一个客户端连接。

        Args:
            connection: 已完成 WebSocket 握手的客户端连接。

        Returns:
            None: 连接断开或验证失败后结束协程。
        """
        config = self._config().listener
        request = connection.request
        if request.path != config.path:
            await connection.close(code=4404, reason="path not found")
            return
        expected_token = config.token.strip()
        if expected_token:
            received = request.headers.get("Authorization", "")
            expected = f"Bearer {expected_token}"
            if not hmac.compare_digest(received, expected):
                await connection.close(code=4401, reason="unauthorized")
                return
        if self._connection is not None and self._connection.state.name == "OPEN":
            await connection.close(code=4409, reason="a client is already connected")
            return

        self._connection = connection
        logger.info("Minecraft 客户端已连接")
        await self._send_json({"type": "welcome", "protocol": 1})
        try:
            async for frame in connection:
                await self._receive_frame(frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Minecraft WebSocket 连接结束：{exc}")
        finally:
            if self._connection is connection:
                self._connection = None
            for future in self._pending_commands.values():
                if not future.done():
                    future.set_exception(ConnectionError("Minecraft 客户端已断开"))
            logger.info("Minecraft 客户端已断开")

    async def _receive_frame(self, frame: str | bytes) -> None:
        """读取客户端事件或适配器命令回执。

        Args:
            frame: WebSocket 收到的 UTF-8 JSON 文本帧或字节帧。

        Returns:
            None: 有效的事件交给核心，命令回执唤醒对应等待任务。
        """
        try:
            raw = orjson.loads(frame)
        except (orjson.JSONDecodeError, TypeError):
            logger.warning("收到无法解析的 Minecraft 协议帧")
            return
        if not isinstance(raw, dict):
            return
        frame_type = raw.get("type")
        if frame_type == "command_result":
            request_id = str(raw.get("request_id", ""))
            future = self._pending_commands.get(request_id)
            if future is not None and not future.done():
                response = raw.get("response")
                future.set_result(response if isinstance(response, dict) else {})
            return
        if frame_type == "game_event":
            envelope = await self.from_platform_message(raw)
            if envelope is not None:
                await self.core_sink.send(envelope)
            return
        if frame_type == "player_chat":
            sender_uuid = str(raw.get("sender_uuid") or raw.get("username") or "").strip()
            local_player_uuid = str(raw.get("player_uuid") or "").strip()
            is_own_message = (
                str(raw.get("message_origin") or "").strip().lower() == "self"
                or bool(sender_uuid and local_player_uuid and sender_uuid == local_player_uuid)
            )
            features = self._config().features
            if not is_own_message and not features.forward_player_chat:
                return
            envelope = await self._build_chat_envelope(raw)
            await self.core_sink.send(envelope)
            return
        if frame_type == "client_status":
            await self._publish_adapter_event("client_status", raw)
            return
        logger.debug(f"忽略未知背后灵协议帧类型：{frame_type}")

    async def from_platform_message(self, raw: Any) -> MessageEnvelope | None:  # type: ignore[override]
        """将 Minecraft 玩法事件转换为实际玩家身份的入站消息。

        Args:
            raw: 客户端发送的 JSON 对象，必须包含 ``type=game_event``。

        Returns:
            MessageEnvelope | None: 归一后的入站信封；被禁用、重复或不支持的帧返回 ``None``。
        """
        if not isinstance(raw, dict) or raw.get("type") != "game_event":
            return None
        config = self._config()
        if not config.features.forward_game_events:
            return None
        event_id = str(raw.get("event_id", ""))
        if event_id and event_id in self._seen_event_ids:
            return None
        if event_id:
            self._remember_event_id(event_id)

        details = raw.get("details")
        detail_player = details.get("player") if isinstance(details, dict) else None
        player_name = str(raw.get("player_name") or detail_player or "Minecraft玩家").strip()
        player_name = player_name or "Minecraft玩家"

        message = str(raw.get("message", "")).strip()
        if not message:
            title = str(raw.get("title", raw.get("event", "Minecraft 事件")))
            message = title if details in (None, {}, "") else f"{title}：{self._compact_details(details)}"
        event_name = str(raw.get("event", ""))
        actor = f"玩家「{player_name}」"
        if event_name == "client_joined_world":
            message = f"{actor}进入了 Minecraft 世界。"
        elif event_name == "client_left_world":
            message = f"{actor}离开了 Minecraft 世界。"
        else:
            message = message.replace("你", actor)

        builder = MessageBuilder()
        builder.direction("incoming").platform(PLATFORM).message_id(
            event_id or f"afterveil_{uuid.uuid4().hex}"
        )
        timestamp = raw.get("timestamp_ms")
        if isinstance(timestamp, (int, float)):
            builder.timestamp_ms(int(timestamp))
        player_cardname = str(raw.get("player_cardname") or "").strip() or None
        player_id = str(raw.get("player_uuid") or raw.get("player_id") or player_name).strip()
        builder.from_user(
            user_id=player_id,
            platform=PLATFORM,
            nickname=player_name,
            cardname=player_cardname,
            role=UserRole.MEMBER,
        )
        self._add_group(builder, raw)
        builder.seg("text", message)
        builder.format_info(content_format=["text"], accept_format=["text"])
        envelope = builder.build()
        envelope["raw_message"] = raw
        return envelope

    async def _build_chat_envelope(self, raw: dict[str, Any]) -> MessageEnvelope:
        """把可选转发的其他玩家聊天映射成真实游戏玩家。

        Args:
            raw: 含玩家名称、玩家 UUID、聊天内容和世界会话 ID 的协议字典。

        Returns:
            MessageEnvelope: 发送者为真实 Minecraft 玩家身份的入站信封。
        """
        username = str(raw.get("username", "未知玩家")).strip() or "未知玩家"
        text = str(raw.get("message", ""))
        sender_id = str(raw.get("sender_uuid") or username).strip() or username
        local_player_id = str(raw.get("player_uuid") or "").strip()
        player_cardname = (
            str(raw.get("player_cardname") or "").strip() or None
            if sender_id == local_player_id
            else None
        )
        builder = MessageBuilder()
        builder.direction("incoming").platform(PLATFORM).message_id(
            str(raw.get("event_id") or f"afterveil_chat_{uuid.uuid4().hex}")
        )
        timestamp = raw.get("timestamp_ms")
        if isinstance(timestamp, (int, float)):
            builder.timestamp_ms(int(timestamp))
        builder.from_user(
            user_id=sender_id,
            platform=PLATFORM,
            nickname=username,
            cardname=player_cardname,
            role=UserRole.MEMBER,
        )
        self._add_group(builder, raw)
        builder.seg("text", text)
        builder.format_info(content_format=["text"], accept_format=["text"])
        envelope = builder.build()
        envelope["raw_message"] = raw
        return envelope

    @staticmethod
    def _add_group(builder: MessageBuilder, raw: dict[str, Any]) -> None:
        """按当前世界会话设置 group_info，使多条事件进入同一聊天流。

        Args:
            builder: 正在构造的 mofox-wire 消息构建器。
            raw: 提供 ``session_id`` 和可选 ``world_name`` 的协议字典。

        Returns:
            None: 若没有会话 ID，则不设置群聊元信息。
        """
        session_id = str(raw.get("session_id", "")).strip()
        if session_id:
            safe_id = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:20]
            builder.from_group(
                group_id=f"mc_afterveil_{safe_id}",
                platform=PLATFORM,
                name=str(raw.get("world_name") or "Minecraft 世界"),
            )

    @staticmethod
    def _compact_details(details: Any) -> str:
        """把结构化事件细节压成聊天上下文可读的短文本。

        Args:
            details: 字符串、字典或其他 JSON 可序列化的事件细节。

        Returns:
            str: 适合附加在事件标题后的摘要文本；非字典值和 JSON 回退摘要最多 600 个字符。
        """
        if isinstance(details, str):
            return details
        if isinstance(details, dict):
            preferred = ("text", "name", "item", "block", "entity", "dimension", "cause", "value")
            parts = [f"{key}={details[key]}" for key in preferred if key in details]
            return "，".join(parts) if parts else orjson.dumps(details).decode("utf-8")[:600]
        return str(details)[:600]

    def _remember_event_id(self, event_id: str) -> None:
        """只保留最近 2048 个事件 ID，防止重连重放造成重复消息。

        Args:
            event_id: 客户端事件的唯一标识。

        Returns:
            None: 事件 ID 被加入最近记录集合。
        """
        self._seen_event_ids.add(event_id)
        self._seen_event_order.append(event_id)
        if len(self._seen_event_order) > 2048:
            expired = self._seen_event_order.pop(0)
            self._seen_event_ids.discard(expired)

    async def _publish_adapter_event(self, name: str, raw: dict[str, Any]) -> None:
        """发布供 MoFox 其他组件订阅的客户端状态事件。

        Args:
            name: 发布事件名称的后缀，例如 ``client_status``。
            raw: 客户端发送的原始 JSON 帧。

        Returns:
            None: 事件发布失败时记录调试日志，不影响适配器消息流程。
        """
        try:
            from src.kernel.event import get_event_bus

            await get_event_bus().publish(
                f"afterveil.{name}",
                {
                    "type": name,
                    "raw": raw,
                    "adapter": self.get_signature() or self.name,
                    "platform": self.platform,
                },
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"发布背后灵适配器事件失败：{exc}")

    async def _send_platform_message(self, envelope: MessageEnvelope) -> PlatformSendResult:
        """把核心回复、语音段或 adapter_command 编码为客户端帧。

        Args:
            envelope: MoFox 核心生成的 outgoing 消息信封。

        Returns:
            PlatformSendResult: 返回帧是否成功写入 WebSocket 连接。

        Raises:
            ConnectionError: Minecraft 客户端未连接。
        """
        segment = envelope.get("message_segment")
        segments = segment if isinstance(segment, list) else [segment]
        for item in segments:
            if isinstance(item, dict) and item.get("type") == COMMAND_SEGMENT:
                data = item.get("data")
                await self._handle_adapter_command(data if isinstance(data, dict) else {})
                return PlatformSendResult(success=True)

        output_segments: list[dict[str, Any]] = []
        for item in segments:
            if not isinstance(item, dict):
                continue
            segment_type = str(item.get("type", ""))
            data = item.get("data")
            if segment_type in TEXT_SEGMENT_TYPES:
                if isinstance(data, dict):
                    text = str(data.get("text") or "")
                else:
                    text = data if isinstance(data, str) else str(data or "")
                if text:
                    output_segments.append({"type": "text", "text": text})
            elif segment_type in VOICE_SEGMENT_TYPES and self._config().features.play_audio:
                source = self._extract_media_source(data)
                if source:
                    output_segments.append({"type": "audio", "source": source})
            elif segment_type == "image":
                output_segments.append({"type": "text", "text": "[MoFox 发来一张图片，当前模组不显示图片]"})

        if not output_segments:
            return PlatformSendResult(success=True)
        try:
            await self._send_json({"type": "output", "segments": output_segments})
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"背后灵出站消息发送失败：{exc}")
            return PlatformSendResult(success=False, error=str(exc))
        return PlatformSendResult(success=True)

    async def _handle_adapter_command(self, data: dict[str, Any]) -> None:
        """转发 MoFox 的 adapter_command 并通过 adapter_response 回传结果。

        Args:
            data: ``adapter_command`` 段的数据字典，包含 request_id、action 和 params。

        Returns:
            None: 执行结果会通过标准 ``adapter_response`` 信封返回核心。
        """
        request_id = str(data.get("request_id", ""))
        action = str(data.get("action", "")).strip()
        params = data.get("params")
        params = params if isinstance(params, dict) else {}
        timeout_value = data.get("timeout")
        timeout = (
            min(float(timeout_value), 120.0)
            if isinstance(timeout_value, (int, float))
            and math.isfinite(timeout_value)
            and timeout_value > 0
            else self._config().features.command_timeout
        )
        if not request_id:
            logger.warning("adapter_command 缺少 request_id")
            return
        if action not in {"display_chat", "play_audio", "show_toast", "get_status", "stop_audio"}:
            await self._send_adapter_response(
                request_id,
                {"status": "failed", "message": f"不支持的客户端命令：{action}", "data": None},
            )
            return
        try:
            response = await self._request_command(action, params, timeout=timeout)
            result = {
                "status": "ok" if response.get("ok", True) else "failed",
                "data": response.get("data"),
                "message": str(response.get("message", "")),
            }
        except asyncio.TimeoutError:
            result = {"status": "error", "message": f"客户端命令超时：{action}", "data": None}
        except Exception as exc:  # noqa: BLE001
            result = {"status": "error", "message": f"客户端命令失败：{exc}", "data": None}
        await self._send_adapter_response(request_id, result)

    async def _request_command(
        self,
        action: str,
        params: dict[str, Any],
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """等待指定客户端命令的 request_id 回执。

        Args:
            action: 允许的客户端动作名称。
            params: 动作专属参数字典。
            timeout: 等待客户端回执的秒数；未提供时使用插件配置。

        Returns:
            dict[str, Any]: 客户端 `command_result` 帧中的 response 字典。

        Raises:
            ConnectionError: 当前没有已连接的 Minecraft 客户端。
            asyncio.TimeoutError: 客户端未在配置时间内返回回执。
        """
        connection = self._connection
        if connection is None or connection.state.name != "OPEN":
            raise ConnectionError("Minecraft 客户端尚未连接")
        request_id = uuid.uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_commands[request_id] = future
        timeout = timeout or self._config().features.command_timeout
        try:
            await self._send_json(
                {
                    "type": "command",
                    "request_id": request_id,
                    "action": action,
                    "params": params,
                }
            )
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending_commands.pop(request_id, None)

    async def _send_adapter_response(self, request_id: str, response: dict[str, Any]) -> None:
        """向核心消息接收器回送标准 adapter_response 信封。

        Args:
            request_id: 与原始命令请求对应的唯一 ID。
            response: 含 status、data 和 message 字段的执行结果。

        Returns:
            None: 发送失败时记录错误日志。
        """
        try:
            await self.core_sink.send(
                {
                    "direction": "incoming",
                    "message_info": {
                        "platform": self.platform,
                        "message_id": request_id,
                        "time": 0,
                    },
                    "message_segment": {
                        "type": RESPONSE_SEGMENT,
                        "data": {"request_id": request_id, "response": response},
                    },
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(f"回送 adapter_response 失败：{exc}")

    async def _send_json(self, payload: dict[str, Any]) -> None:
        """在连接锁内顺序发送一帧 JSON。

        Args:
            payload: 待发送的协议对象。

        Returns:
            None: JSON 帧已写入 WebSocket 连接。

        Raises:
            ConnectionError: Minecraft 客户端未连接。
            Exception: WebSocket 发送失败。
        """
        connection = self._connection
        if connection is None or connection.state.name != "OPEN":
            raise ConnectionError("Minecraft 客户端未连接")
        encoded = orjson.dumps(payload).decode("utf-8")
        async with self._send_lock:
            await connection.send(encoded)

    @staticmethod
    def _extract_media_source(data: Any) -> str:
        """读取 MoFox voice/record/audio 段的 URL 或 base64 内容。

        Args:
            data: 媒体段的字符串值或包含 file/url/audio/voice/data 的字典。

        Returns:
            str: 首个非空媒体来源；未找到时为空字符串。
        """
        if isinstance(data, str):
            return data.strip()
        if isinstance(data, dict):
            for key in MEDIA_KEYS:
                value = data.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return ""

    async def get_bot_info(self) -> dict[str, Any]:
        """返回核心发送 Minecraft 消息时使用的 bot 身份。

        Returns:
            dict[str, Any]: 包含非空 bot_id、bot_name 和 platform 的身份字典。
        """
        config = self._config()
        bot_id = config.bot.bot_id.strip() or "afterveil_mofox"
        bot_name = config.bot.bot_name.strip() or "MoFox"
        return {
            "bot_id": bot_id,
            "bot_name": bot_name,
            "platform": self.platform,
        }
