"""药事领域契约：枚举、约束与安全决定。

设计原则：
  - 所有值对象不可变（frozen dataclass），跨模块传递不被篡改；
  - SafetyDecision 是安全闸门唯一对外产物，商品层只能消费它；
  - ALLOW_COMMERCE 必须携带 DrugConstraint，从类型层面杜绝“未约束即导购”。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Optional


class RiskLevel(str, Enum):
    """实时风险分级：L3/L4 一律阻断导购。"""

    L0 = "L0"  # 无风险
    L1 = "L1"  # 低（常规导购）
    L2 = "L2"  # 中（需补问/审核）
    L3 = "L3"  # 高（阻断导购）
    L4 = "L4"  # 紧急（阻断 + 就医/急救升级）


class DecisionAction(str, Enum):
    """安全闸门给出的动作。"""

    BLOCK = "block"                    # 停止导购（高危/证据缺失/服务异常）
    ASK_CONFIRMATION = "ask_confirmation"  # 需要用户补充/确认信息
    ALLOW_COMMERCE = "allow_commerce"  # 允许在约束范围内检索商品
    HANDOFF = "handoff"                # 转处方/执业药师


class MedicationStatus(str, Enum):
    """用药档案条目状态：AI 提取默认 pending，确认后才可用于安全判断。"""

    PENDING = "pending"
    USER_CONFIRMED = "user_confirmed"
    PHARMACIST_CONFIRMED = "pharmacist_confirmed"
    ARCHIVED = "archived"


CONFIRMED_STATUSES = (
    MedicationStatus.USER_CONFIRMED.value,
    MedicationStatus.PHARMACIST_CONFIRMED.value,
)


@dataclass(frozen=True)
class DrugConstraint:
    """药事编排器输出的、允许导购的药品约束（药学方案与商品分离）。"""

    generic_name: str
    strength: str
    dosage_form: str
    prescription_required: bool
    substitution_allowed: bool = False


@dataclass(frozen=True)
class ProductCandidate:
    """商品候选值对象：只暴露适老确认与合规展示所需字段。"""

    product_id: str
    generic_name: str
    strength: str
    dosage_form: str
    prescription_required: bool
    price_cents: int
    delivery_hours: float
    is_original_purchase: bool = False
    substitution: bool = False
    tag: str = ""       # original / low_price / fast_delivery
    title: str = ""


@dataclass(frozen=True)
class SafetyDecision:
    """安全闸门的唯一产物；商品与交易层只能基于此决定行动。"""

    decision_id: str
    action: DecisionAction
    risk_level: RiskLevel
    reason_codes: tuple[str, ...] = ()
    required_gates: tuple[str, ...] = ()
    drug_constraint: Optional[DrugConstraint] = None

    @classmethod
    def blocked(
        cls,
        decision_id: str,
        risk_level: RiskLevel,
        reason_code: str,
    ) -> "SafetyDecision":
        return cls(
            decision_id=decision_id,
            action=DecisionAction.BLOCK,
            risk_level=risk_level,
            reason_codes=(reason_code,),
            required_gates=(),
            drug_constraint=None,
        )

    @classmethod
    def ask_confirmation(
        cls,
        decision_id: str,
        reason_code: str,
        *,
        drug_constraint: Optional[DrugConstraint] = None,
    ) -> "SafetyDecision":
        return cls(
            decision_id=decision_id,
            action=DecisionAction.ASK_CONFIRMATION,
            risk_level=RiskLevel.L1,
            reason_codes=(reason_code,),
            required_gates=(),
            drug_constraint=drug_constraint,
        )

    @classmethod
    def allowed(
        cls,
        decision_id: str,
        drug_constraint: Optional[DrugConstraint],
        required_gates: Iterable[str] = (),
    ) -> "SafetyDecision":
        if drug_constraint is None:
            raise ValueError("ALLOW_COMMERCE_REQUIRES_DRUG_CONSTRAINT")
        return cls(
            decision_id=decision_id,
            action=DecisionAction.ALLOW_COMMERCE,
            risk_level=RiskLevel.L1,
            reason_codes=(),
            required_gates=tuple(required_gates),
            drug_constraint=drug_constraint,
        )

    @classmethod
    def handoff(
        cls,
        decision_id: str,
        required_gates: Iterable[str],
        *,
        drug_constraint: Optional[DrugConstraint] = None,
        reason_code: str = "PHARMACIST_REVIEW_REQUIRED",
    ) -> "SafetyDecision":
        return cls(
            decision_id=decision_id,
            action=DecisionAction.HANDOFF,
            risk_level=RiskLevel.L2,
            reason_codes=(reason_code,),
            required_gates=tuple(required_gates),
            drug_constraint=drug_constraint,
        )
