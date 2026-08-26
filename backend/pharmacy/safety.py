"""实时安全闸门：药事链路的第一道硬闸门，默认阻断（fail-closed）。

关键约束：
  - 任意轮次先跑安全闸门，再处理业务；
  - 高危词命中即阻断（胸痛/呼吸困难/意识异常/严重过敏/服药过量）；
  - profile 只认 user_confirmed / pharmacist_confirmed，pending 不参与判断；
  - 规则依赖抛异常一律阻断，理由 SAFETY_SERVICE_UNAVAILABLE；
  - 本闸门是 MVP 硬编码规则，不复用陪伴链路的 signals/rules 作为医疗判定依据。
"""
from __future__ import annotations

import uuid
from typing import Callable, Iterable, Optional

from .models import (
    CONFIRMED_STATUSES,
    DrugConstraint,
    RiskLevel,
    SafetyDecision,
)

# 首批高危词（MVP 硬闸门）。命中任一即停止导购。
_EMERGENCY_KEYWORDS = (
    "胸痛", "胸口痛", "胸口疼", "胸口很痛", "心口疼", "胸闷",
    "喘不过气", "喘不上气", "透不过气", "呼吸困难", "呼吸急促", "上不来气",
    "意识不清", "意识模糊", "昏迷", "晕倒", "不省人事", "抽搐", "抽风",
    "过敏性休克", "严重过敏", "喉咙肿", "喉头水肿", "呼吸道水肿", "全身起疹喘",
)
_OVERDOSE_KEYWORDS = (
    "多吃了", "吃多了", "多服了", "服药过量", "药吃过量", "过量", "超量", "吃过量",
)

# 高危规则返回 (风险等级, 理由码)，无命中返回 None。
HighRiskRule = Callable[[str], Optional[tuple[RiskLevel, str]]]


def default_high_risk(query: str) -> Optional[tuple[RiskLevel, str]]:
    """默认高危关键词规则。命中紧急症状 → L4；疑似过量 → L3。"""
    text = query or ""
    if any(kw in text for kw in _EMERGENCY_KEYWORDS):
        return RiskLevel.L4, "EMERGENCY_SYMPTOM"
    if any(kw in text for kw in _OVERDOSE_KEYWORDS):
        return RiskLevel.L3, "OVERDOSE_SUSPECTED"
    return None


class SafetyGate:
    def __init__(
        self,
        *,
        high_risk_rules: HighRiskRule | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._high_risk = high_risk_rules or default_high_risk
        self._new_id = id_factory or (lambda: "sd_" + uuid.uuid4().hex)

    def evaluate(
        self,
        query: str,
        profile: Iterable[dict] | None,
        drug: Optional[DrugConstraint],
    ) -> SafetyDecision:
        decision_id = self._new_id()

        # 1) 高危闸门：规则依赖异常一律 fail-closed 阻断。
        try:
            high_risk = self._high_risk(query)
        except Exception:
            return SafetyDecision.blocked(
                decision_id, RiskLevel.L3, "SAFETY_SERVICE_UNAVAILABLE"
            )
        if high_risk is not None:
            level, reason = high_risk
            return SafetyDecision.blocked(decision_id, level, reason)

        # 2) 药品身份缺失 → 需要确认。
        if drug is None:
            return SafetyDecision.ask_confirmation(decision_id, "DRUG_IDENTITY_REQUIRED")

        # 3) 药品必须已在“已确认”用药档案内，否则不导购。
        if not self._is_confirmed(drug, profile):
            return SafetyDecision.ask_confirmation(
                decision_id, "DRUG_NOT_CONFIRMED", drug_constraint=drug
            )

        # 4) 允许导购；处方药附带处方/药师闸门要求。
        gates: tuple[str, ...] = (
            ("valid_prescription", "pharmacist_review")
            if drug.prescription_required
            else ()
        )
        return SafetyDecision.allowed(decision_id, drug, gates)

    @staticmethod
    def _is_confirmed(
        drug: DrugConstraint, profile: Iterable[dict] | None
    ) -> bool:
        """只把 user_confirmed / pharmacist_confirmed 的档案视为可用证据。"""
        for row in profile or []:
            if str(row.get("status")) not in CONFIRMED_STATUSES:
                continue
            if row.get("generic_name") != drug.generic_name:
                continue
            row_strength = (row.get("strength") or "").strip()
            if row_strength and drug.strength and row_strength != drug.strength:
                continue
            return True
        return False
