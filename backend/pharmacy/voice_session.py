"""受控药事语音会话。

与陪伴链路的根本区别：
  - 只接收“受控语音网关产生的最终用户转写”（文本），绝不把用户音频交给会直接
    生成医学回答的端到端模型；
  - 每轮调用确定性编排器得到 TurnResult，只下发结构化帧并播报编排器批准的文本；
  - 下行帧类型严格等于编排器 TurnResult.type 集合 + 连接状态帧。

上行帧（受控网关 → 后端）：
  - {"type":"user_transcript","text":"..."}  最终用户转写
  - {"type":"hangup"}                          结束会话
下行帧见 docs/protocol.md §7 与 PHARMACY_DOWNSTREAM_TYPES。
"""
from __future__ import annotations

import json
import logging
import time
from typing import Awaitable, Callable, Optional

from .models import ProductCandidate
from .orchestrator import PharmacyOrchestrator, TurnResult

logger = logging.getLogger(__name__)

# 药品知识版本（MVP 内置白名单版本号，进入审计以满足“有证据可追溯”）。
KNOWLEDGE_VERSION = "kb-mvp-2026.08"
# 下单后回访触发延迟（秒）；MVP 固定 6 小时后回访服药与效果。
_FOLLOWUP_DELAY_SECONDS = 6 * 3600

ClientSend = Callable[[str], Awaitable[None]]

# docs/protocol.md §7 的机器可校验镜像（协议变更须同步文档与契约测试常量）。
PHARMACY_DOWNSTREAM_TYPES = (
    "status",
    "ask_confirmation",
    "blocked",
    "product_cards",
    "handoff",
    "cart_confirmation",
)
PHARMACY_UPSTREAM_TYPES = ("user_transcript", "hangup")


def _product_to_dict(p: ProductCandidate) -> dict:
    return {
        "product_id": p.product_id,
        "generic_name": p.generic_name,
        "strength": p.strength,
        "dosage_form": p.dosage_form,
        "prescription_required": p.prescription_required,
        "price_cents": p.price_cents,
        "delivery_hours": p.delivery_hours,
        "is_original_purchase": p.is_original_purchase,
        "tag": p.tag,
        "title": p.title,
    }


def turn_to_frame(result: TurnResult) -> dict:
    """把编排器结果映射为下行帧；只暴露适老确认与合规展示所需字段。"""
    frame: dict = {"type": result.type, "decision_id": result.decision_id, "text": result.message}
    if result.type == "ask_confirmation":
        frame["required_fields"] = list(result.required_fields)
    elif result.type == "blocked":
        frame["risk_level"] = result.risk_level
        frame["reason_codes"] = list(result.reason_codes)
    elif result.type == "product_cards":
        frame["required_gates"] = list(result.required_gates)
        frame["items"] = [_product_to_dict(p) for p in result.products]
    elif result.type == "handoff":
        frame["required_gates"] = list(result.required_gates)
    elif result.type == "cart_confirmation":
        frame["cart"] = result.cart
    return frame


class PharmacyVoiceSession:
    def __init__(
        self,
        patient_id: str,
        session_id: str,
        orchestrator: PharmacyOrchestrator,
        client_send: ClientSend,
        *,
        audit=None,
        care=None,
        knowledge_version: str = KNOWLEDGE_VERSION,
    ) -> None:
        self._patient_id = patient_id
        self._session_id = session_id
        self._orchestrator = orchestrator
        self._client_send = client_send
        # 可选协作方：审计与交易关怀（下单回访）。缺省 None = 纯会话，无副作用。
        self._audit = audit
        self._care = care
        self._knowledge_version = knowledge_version
        self._closed = False

    async def start(self) -> None:
        await self._send({"type": "status", "status": "connected", "detail": ""})

    async def handle_client_text(self, message: str) -> Optional[TurnResult]:
        try:
            data = json.loads(message)
        except json.JSONDecodeError:
            return None
        frame_type = data.get("type")
        if frame_type == "hangup":
            self._closed = True
            await self._send({"type": "status", "status": "ended", "detail": ""})
            return None
        if frame_type == "user_transcript":
            return await self.handle_transcript(str(data.get("text", "")))
        return None

    async def handle_transcript(self, text: str) -> TurnResult:
        result = await self._orchestrator.handle_turn(
            self._patient_id, self._session_id, text
        )
        await self._send(turn_to_frame(result))
        await self._record_side_effects(result)
        return result

    async def _record_side_effects(self, result: TurnResult) -> None:
        """脱敏审计每一轮决策；OTC 下单（cart_confirmation）时创建幂等回访任务。"""
        if self._audit is not None:
            refs: dict = {"knowledge_version": self._knowledge_version}
            if result.products:
                refs["product_ids"] = [p.product_id for p in result.products]
            if result.cart:
                refs["order_ref"] = result.cart.get("cart_id", "")
            result_code = (
                ",".join(result.reason_codes) if result.reason_codes else result.type
            )
            await self._audit.log(
                result.decision_id,
                self._patient_id,
                f"turn_{result.type}",
                refs,
                result=result_code,
            )
        if result.type == "cart_confirmation" and self._care is not None and result.cart:
            order_ref = result.cart.get("cart_id", "")
            await self._care.create_pharmacy_followup(
                self._patient_id,
                order_ref=order_ref,
                trigger_at=time.time() + _FOLLOWUP_DELAY_SECONDS,
                kind="effect_review",
                session_id=self._session_id,
                decision_id=result.decision_id,
                reference_ids=(order_ref,),
            )

    @property
    def closed(self) -> bool:
        return self._closed

    async def _send(self, frame: dict) -> None:
        await self._client_send(json.dumps(frame, ensure_ascii=False))
