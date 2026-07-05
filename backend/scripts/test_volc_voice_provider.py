"""火山声音 provider 离线测试：不触发外部 API。

运行：.venv/bin/python -m backend.scripts.test_volc_voice_provider
"""
from __future__ import annotations

import json
import os

from ..config import VolcConfig
from ..voice.providers.volc import (
    VolcVoiceCloneProvider,
    _decode_tts_message,
    _encode_full_client_request,
    _normalize_status,
)


def _check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{('  ' + detail) if (not cond and detail) else ''}")
    if not cond:
        raise AssertionError(f"{name} {detail}".strip())


def _audio_frame(payload: bytes, flags: int = 0) -> bytes:
    return bytes([0x11, (0xB << 4) | flags, 0x00, 0x00]) + len(payload).to_bytes(4, "big") + payload


def _finished_frame() -> bytes:
    payload = json.dumps({"EventType": "SessionFinished"}).encode("utf-8")
    return (
        bytes([0x11, (0x9 << 4) | 0x4, 0x10, 0x00])
        + (152).to_bytes(4, "big")
        + len(payload).to_bytes(4, "big")
        + payload
    )


def test_protocol_helpers() -> None:
    body = b'{"req_params":{"text":"hello"}}'
    encoded = _encode_full_client_request(body)
    _check("client request header", encoded[:4] == bytes([0x11, 0x10, 0x10, 0x00]))
    _check("client request payload size", int.from_bytes(encoded[4:8], "big") == len(body))
    _check("client request payload", encoded[8:] == body)

    audio = _decode_tts_message(_audio_frame(b"abc"))
    _check("audio frame parsed", audio.is_audio and audio.payload == b"abc")

    finished = _decode_tts_message(_finished_frame())
    _check("finished frame parsed", finished.is_finished and finished.event_id == 152)


def test_status_mapping() -> None:
    _check("status success", _normalize_status(2) == "ready")
    _check("status active", _normalize_status(4) == "ready")
    _check("status failed", _normalize_status(3) == "failed")
    _check("status unknown defaults training", _normalize_status(99) == "training")


def test_header_construction() -> None:
    os.environ["VOLC_APP_ID"] = "test-app-id"
    os.environ["VOLC_ACCESS_TOKEN"] = "test-access-token"
    provider = VolcVoiceCloneProvider(VolcConfig())
    legacy = provider._legacy_headers("request-id")
    tts = provider._tts_headers("request-id")
    _check("legacy auth header", legacy["Authorization"] == "Bearer;test-access-token")
    _check("legacy resource id", legacy["Resource-Id"] == "seed-icl-2.0")
    _check("tts app id", tts["X-Api-App-Id"] == "test-app-id")
    _check("tts access token", tts["X-Api-Access-Key"] == "test-access-token")
    _check("tts resource id", tts["X-Api-Resource-Id"] == "seed-icl-2.0")


def main() -> None:
    test_protocol_helpers()
    test_status_mapping()
    test_header_construction()
    print("\n火山声音 provider 离线测试全部通过")


if __name__ == "__main__":
    main()
