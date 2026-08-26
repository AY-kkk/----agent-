"""Task 6 受控药事语音会话与 /ws/pharmacy 路由测试。

用 Fake 受控网关（发送最终用户转写文本帧）驱动真实后端：
  - “我的降压药快没了” → 收到 ask_confirmation；
  - “是硝苯地平控释片，30毫克” → 收到 product_cards，商品卡含 decision_id、
    通用名、规格、处方标识；
  - 高危语句 → 收到 blocked，且不含商品；
  - 不修改 /ws/elder 陪伴链路（由 test_e2e 单独保证）。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_voice_session
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile

import httpx
import websockets

PATIENT = "patient-001"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _wait_health(base: str, timeout: float = 15.0) -> None:
    async with httpx.AsyncClient() as c:
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                if (await c.get(f"{base}/healthz")).status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.3)
    raise RuntimeError("服务启动超时")


async def _turn(ws, text: str, want_type: str, timeout: float = 6.0) -> dict:
    """发送一条最终转写，等待指定类型下行帧（跳过 status/其它帧）。"""
    await ws.send(json.dumps({"type": "user_transcript", "text": text}))
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        if isinstance(raw, bytes):
            continue
        data = json.loads(raw)
        if data.get("type") == want_type:
            return data
    raise AssertionError(f"未在超时内收到 {want_type} 帧")


async def main() -> None:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    ws_url = f"ws://127.0.0.1:{port}/ws/pharmacy/{PATIENT}"
    tmp_db = os.path.join(tempfile.gettempdir(), "pharmacy_voice_session_test.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    env = dict(os.environ, VOICE_ENGINE="fake", DB_PATH=tmp_db, PORT=str(port), HOST="127.0.0.1")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "uvicorn", "backend.server:app",
        "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning",
        env=env,
    )
    try:
        await _wait_health(base)
        async with websockets.connect(ws_url, max_size=None) as ws:
            r1 = await _turn(ws, "我的降压药快没了", "ask_confirmation")
            assert r1["required_fields"] == ["drug_identity"], r1

            r2 = await _turn(ws, "是硝苯地平控释片，30毫克", "product_cards")
            assert r2["decision_id"], r2
            assert r2["items"], r2
            card = r2["items"][0]
            assert card["generic_name"] == "硝苯地平控释片", card
            assert card["strength"] == "30mg", card
            assert card["prescription_required"] is True, card

            r3 = await _turn(ws, "我胸痛而且喘不上气", "blocked")
            assert r3.get("items") in (None, []), r3
            assert r3["risk_level"] == "L4", r3

        print("[PASS] /ws/pharmacy：ask_confirmation → product_cards → blocked 全部通过")
        print("test_pharmacy_voice_session: PASS")
    finally:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            proc.kill()


if __name__ == "__main__":
    asyncio.run(main())
