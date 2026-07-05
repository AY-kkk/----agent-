"""Volcengine voice clone provider using legacy AppID + Access Token auth."""
from __future__ import annotations

import base64
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import websockets

from ...config import VolcConfig
from .base import VoiceCloneProvider, VoiceCloneResult, VoicePreviewResult

logger = logging.getLogger(__name__)

_UPLOAD_PATH = "/api/v1/mega_tts/audio/upload"
_STATUS_PATH = "/api/v1/mega_tts/status"
_MAX_CLONE_AUDIO_BYTES = 10 * 1024 * 1024
_SUPPORTED_CLONE_FORMATS = {"wav", "mp3", "ogg", "m4a", "aac", "pcm"}

_STATUS_MAP = {
    0: "none",
    1: "training",
    2: "ready",
    3: "failed",
    4: "ready",
}

_MSG_FULL_CLIENT = 0x1
_MSG_FULL_SERVER = 0x9
_MSG_AUDIO_ONLY_SERVER = 0xB
_MSG_ERROR = 0xF
_SER_JSON = 0x1


@dataclass(frozen=True)
class _TtsMessage:
    message_type: int
    payload: bytes
    event_id: int | None = None
    payload_json: dict[str, Any] | None = None
    error_code: int | None = None

    @property
    def is_audio(self) -> bool:
        return self.message_type == _MSG_AUDIO_ONLY_SERVER and bool(self.payload)

    @property
    def is_finished(self) -> bool:
        event_type = ""
        if self.payload_json:
            event_type = str(
                self.payload_json.get("EventType")
                or self.payload_json.get("event_type")
                or self.payload_json.get("event")
                or ""
            )
        return self.event_id == 152 or event_type in {"SessionFinished", "SessionFinish"}


class VolcVoiceCloneProvider(VoiceCloneProvider):
    """Real Volcengine provider.

    Legacy voice clone requires a console-created speaker_id. The app stores
    only that provider id; raw audio is deleted after successful training.
    """

    name = "volc_legacy"

    def __init__(self, cfg: VolcConfig) -> None:
        self._cfg = cfg

    @property
    def available(self) -> bool:
        try:
            return bool(self._cfg.app_id and self._cfg.access_token)
        except RuntimeError:
            return False

    async def clone(
        self,
        *,
        elder_id: str,
        character_id: int,
        sample_id: int,
        audio_bytes: bytes,
        audio_format: str,
        text: str = "",
        speaker_id: str = "",
    ) -> VoiceCloneResult:
        speaker_id = speaker_id.strip()
        audio_format = audio_format.lower().strip()
        if not speaker_id:
            return _failed(speaker_id, "旧版声音复刻需要先填写控制台音色代号 speaker_id")
        if not self.available:
            return _failed(speaker_id, "缺少 VOLC_APP_ID 或 VOLC_ACCESS_TOKEN")
        if audio_format not in _SUPPORTED_CLONE_FORMATS:
            return _failed(speaker_id, f"不支持的声音复刻音频格式：{audio_format}")
        if not audio_bytes:
            return _failed(speaker_id, "音频为空")
        if len(audio_bytes) > _MAX_CLONE_AUDIO_BYTES:
            return _failed(speaker_id, "声音复刻音频超过 10MB 上限")

        audio = {
            "audio_bytes": base64.b64encode(audio_bytes).decode("ascii"),
            "audio_format": audio_format,
        }
        if text.strip():
            audio["text"] = text.strip()
        payload = {
            "appid": self._cfg.app_id,
            "speaker_id": speaker_id,
            "audios": [audio],
            "source": 2,
            "language": 0,
            "model_type": 4,
            "extra_params": json.dumps({"enable_audio_denoise": False}, ensure_ascii=False),
        }
        request_id = str(uuid.uuid4())
        try:
            async with httpx.AsyncClient(base_url=self._cfg.voice_clone_host, timeout=60.0) as client:
                response = await client.post(
                    _UPLOAD_PATH,
                    json=payload,
                    headers=self._legacy_headers(request_id),
                )
            data = _json_response(response)
        except Exception as exc:
            logger.warning("火山声音复刻提交失败 request_id=%s error=%s", request_id, exc)
            return _failed(speaker_id, f"火山声音复刻提交失败：{str(exc)[:180]}")

        code = _response_code(data)
        if response.status_code >= 400 or code not in (0, 1000):
            detail = _response_message(data) or response.text[:180]
            logger.warning(
                "火山声音复刻提交被拒 request_id=%s status=%s code=%s detail=%s",
                request_id,
                response.status_code,
                code,
                detail,
            )
            return _failed(speaker_id, detail)
        return VoiceCloneResult("training", self.name, speaker_id)

    async def status(self, provider_voice_id: str) -> VoiceCloneResult:
        speaker_id = provider_voice_id.strip()
        if not speaker_id:
            return VoiceCloneResult("none", self.name, "")
        if not self.available:
            return _failed(speaker_id, "缺少 VOLC_APP_ID 或 VOLC_ACCESS_TOKEN")

        request_id = str(uuid.uuid4())
        payload = {"appid": self._cfg.app_id, "speaker_id": speaker_id}
        try:
            async with httpx.AsyncClient(base_url=self._cfg.voice_clone_host, timeout=30.0) as client:
                response = await client.post(
                    _STATUS_PATH,
                    json=payload,
                    headers=self._legacy_headers(request_id),
                )
            data = _json_response(response)
        except Exception as exc:
            logger.warning("火山声音复刻状态查询失败 request_id=%s error=%s", request_id, exc)
            return _failed(speaker_id, f"火山声音复刻状态查询失败：{str(exc)[:180]}")

        code = _response_code(data)
        if response.status_code >= 400 or code not in (0, 1000):
            detail = _response_message(data) or response.text[:180]
            return _failed(speaker_id, detail)
        return VoiceCloneResult(_normalize_status(data.get("status")), self.name, speaker_id, _response_message(data))

    async def preview(self, provider_voice_id: str, text: str) -> VoicePreviewResult:
        speaker_id = provider_voice_id.strip()
        text = (text or "").strip()
        if not speaker_id:
            raise ValueError("缺少可试听的 speaker_id")
        if not text:
            raise ValueError("试听文本不能为空")
        if not self.available:
            raise ValueError("缺少 VOLC_APP_ID 或 VOLC_ACCESS_TOKEN")

        audio = await self._synthesize(speaker_id, text)
        if not audio:
            raise ValueError("火山 TTS 未返回音频")
        return VoicePreviewResult(
            audio,
            content_type=_content_type(self._cfg.tts_audio_format),
            filename=f"{speaker_id}.{self._cfg.tts_audio_format}",
        )

    def _legacy_headers(self, request_id: str, *, resource_id: str | None = None) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer;{self._cfg.access_token}",
            "Resource-Id": resource_id or self._cfg.voice_clone_resource_id,
            "X-Api-Request-Id": request_id,
        }

    def _tts_headers(self, request_id: str) -> dict[str, str]:
        return {
            "X-Api-App-Id": self._cfg.app_id,
            "X-Api-Access-Key": self._cfg.access_token,
            "X-Api-Resource-Id": self._cfg.tts_resource_id,
            "X-Api-Request-Id": request_id,
            "X-Control-Require-Usage-Tokens-Return": "*",
        }

    async def _synthesize(self, speaker_id: str, text: str) -> bytes:
        request_id = str(uuid.uuid4())
        body = {
            "req_params": {
                "speaker": speaker_id,
                "text": text,
                "model": self._cfg.tts_model,
                "audio_params": {
                    "format": self._cfg.tts_audio_format,
                    "sample_rate": self._cfg.tts_sample_rate,
                },
            }
        }
        audio = bytearray()
        try:
            websocket = await websockets.connect(
                self._cfg.tts_endpoint,
                extra_headers=self._tts_headers(request_id),
                max_size=10 * 1024 * 1024,
                ping_interval=20,
                ping_timeout=20,
            )
            try:
                await websocket.send(_encode_full_client_request(json.dumps(body, ensure_ascii=False).encode("utf-8")))
                async for raw in websocket:
                    message = _decode_tts_message(raw)
                    if message.message_type == _MSG_ERROR:
                        raise RuntimeError(_tts_error_detail(message))
                    if message.is_audio:
                        audio.extend(message.payload)
                    if message.is_finished:
                        break
            finally:
                await websocket.close()
        except Exception as exc:
            logger.warning("火山 TTS 试听失败 request_id=%s error=%s", request_id, exc)
            raise ValueError(f"火山 TTS 试听失败：{str(exc)[:180]}") from exc
        return bytes(audio)


def _failed(speaker_id: str, detail: str) -> VoiceCloneResult:
    return VoiceCloneResult("failed", VolcVoiceCloneProvider.name, speaker_id, detail[:200])


def _json_response(response: httpx.Response) -> dict[str, Any]:
    try:
        return response.json()
    except ValueError:
        return {"code": response.status_code, "message": response.text[:200]}


def _response_code(data: dict[str, Any]) -> int:
    for key in ("code", "BaseResp_StatusCode", "status_code"):
        value = data.get(key)
        if isinstance(value, int):
            return value
    return 0


def _response_message(data: dict[str, Any]) -> str:
    for key in ("message", "Message", "msg", "BaseResp_StatusMessage"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value[:200]
    return ""


def _normalize_status(raw_status: Any) -> str:
    if isinstance(raw_status, int):
        return _STATUS_MAP.get(raw_status, "training")
    if isinstance(raw_status, str):
        lowered = raw_status.lower()
        if lowered in {"success", "ready", "active"}:
            return "ready"
        if lowered in {"failed", "fail"}:
            return "failed"
        if lowered in {"notfound", "not_found", "none"}:
            return "none"
    return "training"


def _content_type(audio_format: str) -> str:
    return {
        "mp3": "audio/mpeg",
        "wav": "audio/wav",
        "pcm": "audio/L16",
        "ogg_opus": "audio/ogg",
    }.get(audio_format, "application/octet-stream")


def _encode_full_client_request(payload: bytes) -> bytes:
    header = bytes([0x11, (_MSG_FULL_CLIENT << 4), (_SER_JSON << 4), 0x00])
    return header + len(payload).to_bytes(4, "big") + payload


def _decode_tts_message(data: bytes) -> _TtsMessage:
    if len(data) < 8:
        raise ValueError(f"TTS 帧长度不足：{len(data)}")
    header_size = (data[0] & 0x0F) * 4
    message_type = data[1] >> 4
    flags = data[1] & 0x0F
    serialization = data[2] >> 4
    cursor = header_size
    event_id = None
    error_code = None

    if message_type == _MSG_ERROR:
        error_code = int.from_bytes(data[cursor : cursor + 4], "big")
        cursor += 4
    elif flags & 0x4:
        event_id = int.from_bytes(data[cursor : cursor + 4], "big")
        cursor += 4
    elif message_type == _MSG_AUDIO_ONLY_SERVER and flags in (1, 2, 3):
        cursor += 4

    if len(data) < cursor + 4:
        raise ValueError("TTS 帧缺少 payload size")
    payload_size = int.from_bytes(data[cursor : cursor + 4], "big")
    cursor += 4
    payload = data[cursor : cursor + payload_size]
    payload_json = None
    if serialization == _SER_JSON and payload:
        try:
            payload_json = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload_json = None
    return _TtsMessage(message_type, payload, event_id=event_id, payload_json=payload_json, error_code=error_code)


def _tts_error_detail(message: _TtsMessage) -> str:
    if message.payload_json:
        return json.dumps(message.payload_json, ensure_ascii=False)[:200]
    if message.payload:
        return message.payload.decode("utf-8", "ignore")[:200]
    return f"TTS error code={message.error_code}"
