"""确定性药事对话编排器（状态机）。

铁律：
  - 任意轮次“先跑安全闸门，再处理业务”；
  - 会话状态按 patient_id + session_id 隔离；
  - 药品身份来自用户明确陈述才落为 user_confirmed，绝不用大模型直接选药；
  - 处方药购买必经处方/药师闸门（handoff），OTC 才进入购物车确认；
  - 没有 decision_id 不得创建购物车（由 CommerceService 兜底强校验）。

首版仅支持 repeat_purchase（补购）意图；药品知识为 MVP 内置白名单，
真实说明书/证据接口后续独立立项接入。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .commerce import CommerceService
from .medication_store import MedicationStore
from .models import DecisionAction, DrugConstraint, ProductCandidate, SafetyDecision
from .safety import SafetyGate

# MVP 内置药品白名单：通用名 -> (剂型, 是否处方药)。
_KNOWN_DRUGS: dict[str, tuple[str, bool]] = {
    "硝苯地平控释片": ("控释片", True),
    "二甲双胍片": ("片剂", True),
    "阿莫西林胶囊": ("胶囊", True),
    "布洛芬缓释胶囊": ("缓释胶囊", False),
    "对乙酰氨基酚片": ("片剂", False),
}

# 规格解析：数字 + 单位；多字符中文单位排在前，避免“毫克/微克”被“克”截断。
_STRENGTH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(毫克|微克|mg|μg|ug|g|克)", re.IGNORECASE)
_UNIT_MAP = {"毫克": "mg", "微克": "μg", "克": "g", "mg": "mg", "μg": "μg", "ug": "μg", "g": "g"}

_PURCHASE_INTENT = (
    "就买这个", "买这个", "买第一个", "就要这个", "买它", "下单", "确认购买",
    "可以下单", "就这个", "要这个",
)

_ALLOWED_TYPES = (
    "ask_confirmation", "blocked", "product_cards", "handoff", "cart_confirmation",
)


@dataclass(frozen=True)
class TurnResult:
    type: str
    decision_id: str = ""
    risk_level: str = ""
    reason_codes: tuple[str, ...] = ()
    required_fields: tuple[str, ...] = ()
    required_gates: tuple[str, ...] = ()
    products: tuple[ProductCandidate, ...] = ()
    drug: Optional[DrugConstraint] = None
    cart: Optional[dict] = None
    message: str = ""

    def __post_init__(self) -> None:
        if self.type not in _ALLOWED_TYPES:
            raise ValueError(f"UNSUPPORTED_TURN_TYPE:{self.type}")


@dataclass
class _SessionState:
    last_decision: Optional[SafetyDecision] = None
    last_products: tuple[ProductCandidate, ...] = ()
    last_drug: Optional[DrugConstraint] = None
    cart: Optional[dict] = None  # 本会话已建购物车；重复确认返回同一车，保证下单幂等


def _parse_strength(text: str) -> str:
    m = _STRENGTH_RE.search(text or "")
    if not m:
        return ""
    number, unit = m.group(1), m.group(2).lower()
    return f"{number}{_UNIT_MAP.get(unit, unit)}"


def parse_drug(text: str) -> Optional[DrugConstraint]:
    """从明确陈述中解析药品；必须同时给出白名单通用名与规格，否则视为未识别。"""
    name = next((g for g in _KNOWN_DRUGS if g in (text or "")), None)
    if name is None:
        return None
    strength = _parse_strength(text)
    if not strength:
        return None
    dosage_form, prescription_required = _KNOWN_DRUGS[name]
    return DrugConstraint(
        generic_name=name,
        strength=strength,
        dosage_form=dosage_form,
        prescription_required=prescription_required,
    )


class PharmacyOrchestrator:
    def __init__(
        self,
        gate: SafetyGate,
        medication_store: MedicationStore,
        commerce: CommerceService,
    ) -> None:
        self._gate = gate
        self._meds = medication_store
        self._commerce = commerce
        self._sessions: dict[tuple[str, str], _SessionState] = {}

    def _state(self, patient_id: str, session_id: str) -> _SessionState:
        return self._sessions.setdefault((patient_id, session_id), _SessionState())

    async def handle_turn(self, patient_id: str, session_id: str, text: str) -> TurnResult:
        state = self._state(patient_id, session_id)

        # 用户明确说出白名单药名+规格 → 落为 user_confirmed 档案。
        parsed = parse_drug(text)
        if parsed is not None:
            item = await self._meds.add_candidate(
                patient_id,
                parsed.generic_name,
                parsed.strength,
                parsed.dosage_form,
                source="voice",
            )
            await self._meds.confirm_by_user(patient_id, item["id"])
            state.last_drug = parsed

        effective_drug = parsed or state.last_drug

        # 安全闸门永远先行。
        profile = await self._meds.active_confirmed(patient_id)
        decision = self._gate.evaluate(text, profile, effective_drug)
        state.last_decision = decision

        if decision.action is DecisionAction.BLOCK:
            return TurnResult(
                type="blocked",
                decision_id=decision.decision_id,
                risk_level=decision.risk_level.value,
                reason_codes=decision.reason_codes,
                message=_block_message(decision),
            )

        if decision.action is DecisionAction.ASK_CONFIRMATION:
            return TurnResult(
                type="ask_confirmation",
                decision_id=decision.decision_id,
                required_fields=("drug_identity",),
                message="请告诉我具体的药名和规格，比如“硝苯地平控释片，30毫克”。",
            )

        if decision.action is DecisionAction.ALLOW_COMMERCE:
            # 已确认药品 + 明确购买意图 + 已有候选 → 走结算/转接。
            if state.last_products and _is_purchase_intent(text):
                return self._checkout(patient_id, state)
            products = tuple(self._commerce.recommend(decision, patient_id))
            state.last_products = products
            return TurnResult(
                type="product_cards",
                decision_id=decision.decision_id,
                required_gates=decision.required_gates,
                products=products,
                drug=decision.drug_constraint,
                message=_product_message(products),
            )

        # 兜底（理论不可达）：任何未知动作一律阻断。
        return TurnResult(
            type="blocked",
            decision_id=decision.decision_id,
            reason_codes=("UNHANDLED_DECISION",),
            message="抱歉，这次没法帮您买药，我先不操作了。",
        )

    def _checkout(self, patient_id: str, state: _SessionState) -> TurnResult:
        decision = state.last_decision
        assert decision is not None
        # 处方药 / 需药师审核 → 转接闸门，不直接建购物车。
        if decision.required_gates:
            return TurnResult(
                type="handoff",
                decision_id=decision.decision_id,
                required_gates=decision.required_gates,
                drug=decision.drug_constraint,
                message="这是处方药，需要执业药师审核处方后才能购买，我帮您转接药师。",
            )
        # 购买意图轮次未走 recommend，需在建购物车前显式注册安全决定。
        self._commerce.register_decision(decision)
        # 同一会话重复确认返回同一购物车，避免重复下单与重复回访。
        if state.cart is None:
            product = state.last_products[0]
            state.cart = self._commerce.create_cart(
                decision.decision_id, patient_id, product.product_id, 1
            )
        cart = state.cart
        return TurnResult(
            type="cart_confirmation",
            decision_id=decision.decision_id,
            drug=decision.drug_constraint,
            cart=cart,
            message=(
                f"已把{cart['generic_name']} {cart['strength']} 放进购物车，数量 1，"
                "请在屏幕上确认后我再帮您下单。"
            ),
        )


def _is_purchase_intent(text: str) -> bool:
    return any(kw in (text or "") for kw in _PURCHASE_INTENT)


def _block_message(decision: SafetyDecision) -> str:
    reason = decision.reason_codes[0] if decision.reason_codes else ""
    if reason == "EMERGENCY_SYMPTOM":
        return "您描述的情况可能有危险，请立刻拨打 120 或就近就医，我先不帮您买药了。"
    if reason == "OVERDOSE_SUSPECTED":
        return "怀疑用药过量很危险，请立即联系医生或拨打 120，先不要再自行服药。"
    if reason == "SAFETY_SERVICE_UNAVAILABLE":
        return "安全检查暂时不可用，为了您的安全，这次先不帮您买药。"
    return "为了您的安全，这次先不帮您买药了。"


def _product_message(products: tuple[ProductCandidate, ...]) -> str:
    if not products:
        return "暂时没有找到完全匹配的商品，我先不推荐了。"
    name = products[0].generic_name
    return f"为您找到 {len(products)} 个{name}的选项，请在屏幕上看清药名和规格再确认。"
