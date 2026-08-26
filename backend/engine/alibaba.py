"""把阿里 Qwen-Audio Realtime 客户端适配为项目统一 VoiceEngine。"""
from __future__ import annotations

from typing import Optional

from ..alibaba.client import AlibabaRealtimeClient, EVENT_ERROR, EVENT_SPEECH_STARTED
from ..config import AlibabaRealtimeConfig
from .base import EVENT_SESSION_ERROR, EVENT_USER_SPEECH_START, VoiceEngine


class AlibabaRealtimeEngine(VoiceEngine):
    def __init__(self, cfg: AlibabaRealtimeConfig) -> None:
        super().__init__()
        self._client = AlibabaRealtimeClient(cfg)

    async def connect(self) -> None:
        self._client.on_audio = self._forward_audio
        self._client.on_text = self._forward_text
        self._client.on_event = self._forward_event
        await self._client.connect()

    async def start_session(
        self,
        system_prompt: str = "",
        dialog_context: Optional[list] = None,
        speaker: Optional[str] = None,
    ) -> None:
        await self._client.start_session(system_prompt, dialog_context, speaker)

    async def send_audio(self, pcm: bytes) -> None:
        await self._client.send_audio(pcm)

    async def finish_session(self) -> None:
        await self._client.finish_session()

    async def close(self) -> None:
        await self._client.close()

    async def receive_loop(self) -> None:
        await self._client.receive_loop()

    async def _forward_audio(self, chunk: bytes) -> None:
        if self.on_audio:
            await self.on_audio(chunk)

    async def _forward_text(self, role: str, text: str) -> None:
        if self.on_text:
            await self.on_text(role, text)

    async def _forward_event(self, event_id: str, data: dict) -> None:
        if not self.on_event:
            return
        if event_id == EVENT_SPEECH_STARTED:
            await self.on_event(EVENT_USER_SPEECH_START, data)
        elif event_id == EVENT_ERROR:
            await self.on_event(EVENT_SESSION_ERROR, data)
