"""阿里云百炼 Qwen-Audio Realtime WebSocket 客户端。

协议契约：
- 上行：16kHz / mono / int16 little-endian PCM，JSON Base64 事件。
- 下行：24kHz / mono / int16 little-endian PCM，解码后直接交给现有播放器。
- smart_turn/server_vad 模式下由服务端自动判定轮次并取消被打断的回复。

长期 API Key 只保存在 FastAPI 后端，移动端/Web 端仍只连接本项目网关。
"""
from __future__ import annotations

import base64
import json
import logging
import uuid
from typing import Awaitable, Callable

import websockets
from websockets.client import WebSocketClientProtocol
from websockets.exceptions import ConnectionClosed

from ..config import AlibabaRealtimeConfig

logger = logging.getLogger(__name__)

AudioCallback = Callable[[bytes], Awaitable[None]]
TextCallback = Callable[[str, str], Awaitable[None]]
EventCallback = Callable[[str, dict], Awaitable[None]]

EVENT_SPEECH_STARTED = "input_audio_buffer.speech_started"
EVENT_ERROR = "error"

_SYSTEM_VOICES = {
    "longanqian",
    "longanlingxin",
    "longanlingxi",
    "longanxiaoxin",
    "longanlufeng",
}


class AlibabaRealtimeClient:
    """Qwen-Audio Realtime 的最小异步协议封装。"""

    def __init__(self, cfg: AlibabaRealtimeConfig) -> None:
        self._cfg = cfg
        self._ws: WebSocketClientProtocol | None = None
        self._session_id = ""
        self._is_responding = False
        self._audio_suppressed = False
        self.on_audio: AudioCallback | None = None
        self.on_text: TextCallback | None = None
        self.on_event: EventCallback | None = None

    @property
    def session_id(self) -> str:
        return self._session_id

    async def connect(self) -> None:
        headers = {"Authorization": f"Bearer {self._cfg.api_key}"}
        if self._cfg.workspace_id:
            headers["X-DashScope-WorkSpace"] = self._cfg.workspace_id
        self._ws = await websockets.connect(
            self._cfg.websocket_url,
            extra_headers=headers,
            max_size=None,
            ping_interval=20,
            ping_timeout=20,
        )
        event = await self._recv_json()
        if event.get("type") != "session.created":
            raise RuntimeError(f"阿里百炼建连失败：收到 {event!r}")
        self._session_id = str(event.get("session", {}).get("id", ""))
        logger.info(
            "阿里 Qwen-Audio 连接已建立 session_id=%s model=%s",
            self._session_id,
            self._cfg.model,
        )

    async def start_session(
        self,
        system_prompt: str = "",
        dialog_context: list | None = None,
        speaker: str | None = None,
    ) -> None:
        voice = _resolve_voice(speaker, self._cfg.voice)
        session = {
            "modalities": ["audio", "text"],
            "voice": voice,
            "instructions": _instructions(system_prompt),
            "input_audio_format": "pcm",
            "output_audio_format": "pcm",
            "max_history_turns": max(1, min(self._cfg.max_history_turns, 50)),
            "turn_detection": self._turn_detection_config(),
        }
        await self._send_event("session.update", session=session)
        event = await self._recv_until({"session.updated", "error"})
        if event.get("type") == "error":
            raise RuntimeError(f"阿里百炼会话配置失败：{_error_message(event)}")

        for item in _history_items(dialog_context or []):
            await self._send_event("conversation.item.create", item=item)
        logger.info("阿里 Qwen-Audio 会话已配置 voice=%s", voice)

    async def send_audio(self, pcm: bytes) -> None:
        if self._ws is None:
            raise RuntimeError("阿里百炼 WebSocket 未连接")
        if not pcm:
            return
        await self._send_event(
            "input_audio_buffer.append",
            audio=base64.b64encode(pcm).decode("ascii"),
        )

    async def finish_session(self) -> None:
        # Qwen-Audio 没有 session.finish 事件；官方生命周期要求主动关闭 WS。
        await self.close()

    async def close(self) -> None:
        if self._ws is None:
            return
        ws, self._ws = self._ws, None
        await ws.close()

    async def receive_loop(self) -> None:
        if self._ws is None:
            raise RuntimeError("阿里百炼 WebSocket 未连接")
        ws = self._ws
        try:
            async for raw in ws:
                event = _parse_event(raw)
                event_type = str(event.get("type", ""))

                if event_type == "response.created":
                    self._is_responding = True
                    self._audio_suppressed = False
                elif event_type == EVENT_SPEECH_STARTED:
                    # 先抑制在途旧音频，再通知端侧立即清空播放队列。
                    if self._is_responding:
                        self._audio_suppressed = True
                    if self.on_event:
                        await self.on_event(EVENT_SPEECH_STARTED, event)
                elif event_type == "response.audio.delta":
                    if not self._audio_suppressed and self.on_audio:
                        chunk = _decode_audio(event.get("delta"))
                        if chunk:
                            await self.on_audio(chunk)
                elif event_type == "conversation.item.input_audio_transcription.completed":
                    if self.on_text:
                        await self.on_text("user", str(event.get("transcript", "")))
                elif event_type == "response.audio_transcript.done":
                    if self.on_text:
                        await self.on_text("assistant", str(event.get("transcript", "")))
                elif event_type == "response.done":
                    self._is_responding = False
                    response = event.get("response", {})
                    if isinstance(response, dict) and response.get("status") == "failed":
                        await self._emit_error(event)
                elif event_type == EVENT_ERROR:
                    await self._emit_error(event)
                    error = event.get("error", {})
                    if isinstance(error, dict) and error.get("type") == "server_error":
                        break
        except ConnectionClosed:
            logger.info("阿里 Qwen-Audio 连接已关闭 session_id=%s", self._session_id)

    async def _emit_error(self, event: dict) -> None:
        logger.error("阿里 Qwen-Audio 错误：%s", _error_message(event))
        if self.on_event:
            await self.on_event(EVENT_ERROR, {"error": _error_message(event), "raw": event})

    def _turn_detection_config(self) -> dict:
        if self._cfg.turn_detection == "smart_turn":
            return {"type": "smart_turn"}
        if self._cfg.turn_detection == "server_vad":
            return {
                "type": "server_vad",
                "threshold": self._cfg.vad_threshold,
                "silence_duration_ms": self._cfg.silence_duration_ms,
            }
        raise ValueError(
            "ALIBABA_TURN_DETECTION 仅支持 smart_turn 或 server_vad；"
            "当前 VoiceEngine 不使用 push-to-talk"
        )

    async def _send_event(self, event_type: str, **payload) -> None:
        if self._ws is None:
            raise RuntimeError("阿里百炼 WebSocket 未连接")
        event = {
            "event_id": f"event_{uuid.uuid4().hex}",
            "type": event_type,
            **payload,
        }
        await self._ws.send(json.dumps(event, ensure_ascii=False))

    async def _recv_json(self) -> dict:
        if self._ws is None:
            raise RuntimeError("阿里百炼 WebSocket 未连接")
        return _parse_event(await self._ws.recv())

    async def _recv_until(self, event_types: set[str]) -> dict:
        while True:
            event = await self._recv_json()
            if event.get("type") in event_types:
                return event
            logger.debug("会话初始化期间收到阿里事件 type=%s", event.get("type"))


def _instructions(system_prompt: str) -> str:
    baseline = (
        "你是小暖，一位温和、亲切、有耐心的老年陪伴助手。"
        "使用自然口语和较慢语速；先完整回答当前问题，再自然追问一个问题。"
        "不要使用 Markdown、emoji 或不适合朗读的格式。"
        "遇到医疗、财务或人身安全问题时明确说明边界，并建议联系家人或专业人员。"
    )
    return f"{baseline}\n\n{system_prompt.strip()}" if system_prompt.strip() else baseline


def _resolve_voice(speaker: str | None, default: str) -> str:
    if not speaker:
        return default
    if speaker in _SYSTEM_VOICES or speaker.startswith("qwen-audio-3.0-realtime-"):
        return speaker
    logger.warning("忽略非阿里 Qwen-Audio 音色 ID %s，改用 %s", speaker, default)
    return default


def _history_items(dialog_context: list) -> list[dict]:
    items: list[dict] = []
    for entry in dialog_context:
        if not isinstance(entry, dict):
            continue
        role = str(entry.get("role", "")).lower()
        if role not in {"system", "user", "assistant"}:
            continue
        text = entry.get("text")
        if not isinstance(text, str):
            content = entry.get("content")
            text = content if isinstance(content, str) else ""
        if not text.strip():
            continue
        content_type = "output_text" if role == "assistant" else "input_text"
        items.append(
            {
                "type": "message",
                "role": role,
                "content": [{"type": content_type, "text": text.strip()}],
            }
        )
    return items


def _parse_event(raw: str | bytes) -> dict:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    event = json.loads(raw)
    if not isinstance(event, dict):
        raise ValueError("阿里百炼返回的 WebSocket 事件不是 JSON object")
    return event


def _decode_audio(value: object) -> bytes:
    if not isinstance(value, str) or not value:
        return b""
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, base64.binascii.Error):
        logger.warning("忽略无法解码的阿里音频增量")
        return b""


def _error_message(event: dict) -> str:
    error = event.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or error)
    response = event.get("response")
    if isinstance(response, dict):
        details = response.get("status_details")
        if isinstance(details, dict):
            return str(details.get("reason") or details)
    return str(error or event)
