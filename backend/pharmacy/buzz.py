"""Buzz 事件适配器：只发布脱敏任务事件，网络失败绝不放行被阻断的导购。

Buzz 事件字段被严格限定为：event_id、patient_hash、session_id、agent、status、
decision_id、reference_ids、timestamp —— 不含明文患者标识、对话、处方或支付数据。

默认实现为本地内存收集器（无网络副作用）。发布失败在 health() 中可见，
但不影响任务落库，也不改变任何安全决定。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Iterable

from .audit import patient_hash


@dataclass(frozen=True)
class BuzzEvent:
    event_id: str
    patient_hash: str
    session_id: str
    agent: str
    status: str
    decision_id: str
    reference_ids: tuple[str, ...]
    timestamp: float


def build_buzz_event(
    patient_id: str,
    session_id: str,
    agent: str,
    status: str,
    decision_id: str,
    reference_ids: Iterable[str] = (),
) -> BuzzEvent:
    """构造脱敏 Buzz 事件；患者标识一律哈希。"""
    return BuzzEvent(
        event_id="buzz_" + uuid.uuid4().hex,
        patient_hash=patient_hash(patient_id),
        session_id=session_id,
        agent=agent,
        status=status,
        decision_id=decision_id,
        reference_ids=tuple(reference_ids),
        timestamp=time.time(),
    )


class BuzzPublisher:
    """发布器基类：publish() 捕获投递异常并计入健康状态，绝不向上冒泡阻断业务。"""

    def __init__(self) -> None:
        self._published = 0
        self._failures = 0
        self._last_error = ""

    async def publish(self, event: BuzzEvent) -> bool:
        try:
            await self._send(event)
            self._published += 1
            return True
        except Exception as exc:  # 投递失败不得影响任务落库或安全决定
            self._failures += 1
            self._last_error = str(exc)[:200]
            return False

    async def _send(self, event: BuzzEvent) -> None:  # pragma: no cover - 抽象
        raise NotImplementedError

    def health(self) -> dict:
        return {
            "published": self._published,
            "failures": self._failures,
            "last_error": self._last_error,
            "ok": self._failures == 0,
        }


class InMemoryBuzzPublisher(BuzzPublisher):
    """默认本地实现：把事件收集在内存，无任何网络副作用。"""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[BuzzEvent] = []

    async def _send(self, event: BuzzEvent) -> None:
        self.events.append(event)


class NoopBuzzPublisher(BuzzPublisher):
    """空实现：不收集、不发送，仅用于关闭 Buzz 时占位。"""

    async def _send(self, event: BuzzEvent) -> None:
        return None


class FailingBuzzPublisher(BuzzPublisher):
    """模拟网络失败的发布器：始终抛错，用于验证 fail-open 边界。"""

    async def _send(self, event: BuzzEvent) -> None:
        raise RuntimeError("buzz network unavailable")
