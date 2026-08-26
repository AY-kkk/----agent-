"""阿里 Qwen-Audio Realtime 协议离线测试，不访问网络、不需要真实凭证。"""
from __future__ import annotations

import asyncio
import base64
import json
import os

from ..alibaba import client as client_module
from ..alibaba.client import AlibabaRealtimeClient, EVENT_ERROR, EVENT_SPEECH_STARTED
from ..config import AlibabaRealtimeConfig, AppConfig
from ..engine.alibaba import AlibabaRealtimeEngine
from ..engine.factory import create_engine


def _check(name: str, cond: bool) -> None:
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")
    if not cond:
        raise AssertionError(name)


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.closed = False
        self._startup = [
            {"type": "session.created", "session": {"id": "sess_test"}},
            {"type": "session.updated", "session": {"id": "sess_test"}},
        ]
        self.stream: list[dict] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))

    async def recv(self) -> str:
        return json.dumps(self._startup.pop(0))

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if not self.stream:
            raise StopAsyncIteration
        return json.dumps(self.stream.pop(0))

    async def close(self) -> None:
        self.closed = True


async def _run() -> None:
    old_key = os.environ.get("DASHSCOPE_API_KEY")
    os.environ["DASHSCOPE_API_KEY"] = "test-key-not-secret"
    ws = _FakeWebSocket()
    connect_args: dict = {}
    original_connect = client_module.websockets.connect

    async def fake_connect(url: str, **kwargs):
        connect_args["url"] = url
        connect_args.update(kwargs)
        return ws

    client_module.websockets.connect = fake_connect
    try:
        cfg = AlibabaRealtimeConfig(
            endpoint="wss://example.test/realtime",
            workspace_id="ws-test",
            model="qwen-audio-3.0-realtime-flash",
            voice="longanqian",
            turn_detection="smart_turn",
        )
        client = AlibabaRealtimeClient(cfg)
        audio: list[bytes] = []
        texts: list[tuple[str, str]] = []
        events: list[tuple[str, dict]] = []

        async def on_audio(chunk: bytes) -> None:
            audio.append(chunk)

        async def on_text(role: str, text: str) -> None:
            texts.append((role, text))

        async def on_event(event_id: str, data: dict) -> None:
            events.append((event_id, data))

        client.on_audio = on_audio
        client.on_text = on_text
        client.on_event = on_event

        await client.connect()
        await client.start_session(
            system_prompt="记得老人喜欢听越剧。",
            dialog_context=[
                {"role": "user", "text": "昨天聊了越剧。"},
                {"role": "assistant", "content": "我记住了。"},
            ],
            # 火山克隆音色不能传给阿里，应回退到 longanqian。
            speaker="S_volc_voice_id",
        )
        await client.send_audio(b"\x01\x02" * 320)

        pcm = b"\x10\x20" * 100
        ws.stream = [
            {"type": "response.created", "response": {"id": "r1"}},
            {"type": EVENT_SPEECH_STARTED, "item_id": "u1"},
            # 打断后的旧音频必须被后端抑制。
            {"type": "response.audio.delta", "delta": base64.b64encode(b"old").decode()},
            {"type": "response.done", "response": {"status": "cancelled"}},
            {"type": "response.created", "response": {"id": "r2"}},
            {"type": "response.audio.delta", "delta": base64.b64encode(pcm).decode()},
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "transcript": "今天天气不错",
            },
            {"type": "response.audio_transcript.done", "transcript": "是呀，出去晒晒太阳吧。"},
            {"type": "response.done", "response": {"status": "completed"}},
            {
                "type": EVENT_ERROR,
                "error": {"type": "invalid_request_error", "message": "test warning"},
            },
        ]
        await client.receive_loop()
        await client.finish_session()

        _check("模型写入 WebSocket URL", connect_args["url"].endswith("model=qwen-audio-3.0-realtime-flash"))
        _check("API Key 仅进入后端 Authorization Header", connect_args["extra_headers"]["Authorization"] == "Bearer test-key-not-secret")
        _check("Workspace Header 已发送", connect_args["extra_headers"]["X-DashScope-WorkSpace"] == "ws-test")
        _check("服务端 session id 已保存", client.session_id == "sess_test")

        update = next(event for event in ws.sent if event["type"] == "session.update")
        _check("Smart Turn 已启用", update["session"]["turn_detection"] == {"type": "smart_turn"})
        _check("输入输出格式为现有 16k/24k PCM 契约", update["session"]["input_audio_format"] == update["session"]["output_audio_format"] == "pcm")
        _check("非阿里克隆音色安全回退", update["session"]["voice"] == "longanqian")
        _check("记忆人设写入 instructions", "越剧" in update["session"]["instructions"])
        history = [event for event in ws.sent if event["type"] == "conversation.item.create"]
        _check("历史上下文已注入", len(history) == 2)

        appended = next(event for event in ws.sent if event["type"] == "input_audio_buffer.append")
        _check("上行 PCM 已 Base64 封装", base64.b64decode(appended["audio"]) == b"\x01\x02" * 320)
        _check("打断后旧音频被丢弃，仅转发新响应", audio == [pcm])
        _check("用户和助手最终字幕已映射", texts == [("user", "今天天气不错"), ("assistant", "是呀，出去晒晒太阳吧。")])
        _check("打断事件已透传", any(event_id == EVENT_SPEECH_STARTED for event_id, _ in events))
        _check("非致命错误已透传", any(event_id == EVENT_ERROR for event_id, _ in events))
        _check("结束会话主动关闭 WebSocket", ws.closed)

        engine = create_engine(AppConfig(engine="alibaba", alibaba=cfg))
        _check("工厂可创建 AlibabaRealtimeEngine", isinstance(engine, AlibabaRealtimeEngine))
    finally:
        client_module.websockets.connect = original_connect
        if old_key is None:
            os.environ.pop("DASHSCOPE_API_KEY", None)
        else:
            os.environ["DASHSCOPE_API_KEY"] = old_key


def main() -> None:
    asyncio.run(_run())
    print("\n阿里 Qwen-Audio Realtime 离线测试全部通过 ✅")


if __name__ == "__main__":
    main()
