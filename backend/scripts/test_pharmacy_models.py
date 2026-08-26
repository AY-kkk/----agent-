"""Task 1 药事领域契约测试。

覆盖 SafetyDecision 的阻断/允许构造器与不变式：
  - blocked() 不携带 drug_constraint；
  - allowed() 必须携带 drug_constraint，否则拒绝（fail-closed 契约）。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_models
"""
from __future__ import annotations


def main() -> None:
    from backend.pharmacy.models import (
        DecisionAction,
        DrugConstraint,
        MedicationStatus,
        ProductCandidate,
        RiskLevel,
        SafetyDecision,
    )

    decision = SafetyDecision.blocked(
        decision_id="sd_1",
        risk_level=RiskLevel.L4,
        reason_code="EMERGENCY_SYMPTOM",
    )
    assert decision.action is DecisionAction.BLOCK
    assert decision.reason_codes == ("EMERGENCY_SYMPTOM",)
    assert decision.drug_constraint is None
    assert decision.required_gates == ()

    allowed = SafetyDecision.allowed(
        decision_id="sd_2",
        drug_constraint=DrugConstraint(
            generic_name="硝苯地平控释片",
            strength="30mg",
            dosage_form="控释片",
            prescription_required=True,
            substitution_allowed=False,
        ),
        required_gates=("valid_prescription", "pharmacist_review"),
    )
    assert allowed.action is DecisionAction.ALLOW_COMMERCE
    assert allowed.required_gates == ("valid_prescription", "pharmacist_review")
    assert allowed.drug_constraint is not None
    assert allowed.drug_constraint.prescription_required is True

    # 不变式：ALLOW_COMMERCE 缺少 drug_constraint 必须被拒绝。
    try:
        SafetyDecision.allowed(decision_id="sd_bad", drug_constraint=None)
        raise AssertionError("ALLOW_COMMERCE without drug_constraint must be rejected")
    except ValueError as exc:
        assert str(exc) == "ALLOW_COMMERCE_REQUIRES_DRUG_CONSTRAINT"

    # 枚举成员齐备，供各子模块引用。
    assert MedicationStatus.PENDING.value == "pending"
    assert MedicationStatus.USER_CONFIRMED.value == "user_confirmed"
    assert MedicationStatus.PHARMACIST_CONFIRMED.value == "pharmacist_confirmed"
    assert RiskLevel.L4 is RiskLevel("L4")

    # 商品候选是不可变值对象，承载导购必备字段。
    product = ProductCandidate(
        product_id="sku_1",
        generic_name="硝苯地平控释片",
        strength="30mg",
        dosage_form="控释片",
        prescription_required=True,
        price_cents=3200,
        delivery_hours=24.0,
    )
    assert product.product_id == "sku_1"
    assert product.is_original_purchase is False

    print("test_pharmacy_models: PASS")


if __name__ == "__main__":
    main()
