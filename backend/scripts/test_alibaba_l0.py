"""阿里 Qwen-Audio Realtime 真实凭证 L0 验证。

用法：
  1. 在根目录 .env 配置 DASHSCOPE_API_KEY。
  2. 可选准备 16kHz/mono/int16-LE PCM 录音。
  3. python -m backend.scripts.test_alibaba_l0 [input.pcm]

输出：backend/scripts/alibaba_l0_output.pcm（24kHz/mono/int16-LE）。
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from ..alibaba.client import AlibabaRealtimeClient
from ..config import load_config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("test_alibaba_l0")

_FRAME_BYTES = 640  # 20ms @ 16kHz mono s16le
_OUTPUT = Path(__file__).resolve().parent / "alibaba_l0_output.pcm"


def _load_pcm(path: str | None) -> bytes:
    if path and Path(path).exists():
        return Path(path).read_bytes()
    # 静音通常不会触发 VAD 回复；用于验证鉴权和持续流，不作为对话成功判据。
    return b"\x00" * (_FRAME_BYTES * 100)


async def main() -> None:
    cfg = load_config()
    pcm = _load_pcm(sys.argv[1] if len(sys.argv) > 1 else None)
    chunks: list[bytes] = []
    client = AlibabaRealtimeClient(cfg.alibaba)

    async def on_audio(chunk: bytes) -> None:
        chunks.append(chunk)

    async def on_text(role: str, text: str) -> None:
        if text:
            logger.info("[%s] %s", role, text)

    async def on_event(event_id: str, data: dict) -> None:
        logger.info("event=%s data=%s", event_id, data)

    client.on_audio = on_audio
    client.on_text = on_text
    client.on_event = on_event
    await client.connect()
    await client.start_session(system_prompt="你是小暖，温和耐心地陪老人聊天。")

    recv_task = asyncio.create_task(client.receive_loop())
    try:
        for i in range(0, len(pcm), _FRAME_BYTES):
            await client.send_audio(pcm[i : i + _FRAME_BYTES])
            await asyncio.sleep(0.02)
        await asyncio.sleep(8)
    finally:
        await client.finish_session()
        await asyncio.gather(recv_task, return_exceptions=True)

    if chunks:
        _OUTPUT.write_bytes(b"".join(chunks))
        logger.info("✅ 收到 %d 字节下行音频，已写入 %s", sum(map(len, chunks)), _OUTPUT)
    else:
        logger.warning("未收到音频；若输入为静音属正常，请用真实讲话 PCM 再测")


if __name__ == "__main__":
    asyncio.run(main())
