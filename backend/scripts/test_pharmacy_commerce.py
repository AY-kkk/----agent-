"""Task 4 受约束商品召回与购物车测试。

覆盖：
  - 非 ALLOW_COMMERCE 的安全决定绝不返回商品；
  - 召回最多三个、且全部命中约束（通用名/规格/剂型/处方属性硬过滤）；
  - 排序：原购一致性 → 配送 → 价格；
  - 没有安全决定 decision_id 不得创建购物车；
  - 合法 decision_id 创建的购物车携带 decision_id。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_commerce
"""
from __future__ import annotations


def main() -> None:
    from backend.pharmacy.commerce import CommerceService
    from backend.pharmacy.models import DrugConstraint, RiskLevel, SafetyDecision

    service = CommerceService()

    constraint = DrugConstraint(
        generic_name="硝苯地平控释片",
        strength="30mg",
        dosage_form="控释片",
        prescription_required=True,
        substitution_allowed=False,
    )
    allowed_decision = SafetyDecision.allowed(
        "sd_allow", constraint, ("valid_prescription", "pharmacist_review")
    )

    # 阻断决定 → 无商品。
    blocked = SafetyDecision.blocked("sd_block", RiskLevel.L3, "UNCONFIRMED_DRUG")
    assert service.recommend(blocked, "p1") == []

    # 允许决定 → 命中约束、最多三个。
    items = service.recommend(allowed_decision, "p1")
    assert len(items) <= 3
    assert len(items) == 3, items
    assert all(item.generic_name == "硝苯地平控释片" for item in items)
    assert all(item.strength == "30mg" for item in items)
    assert all(item.dosage_form == "控释片" for item in items)
    assert all(item.prescription_required is True for item in items)

    # 排序：原购优先，其次配送更快，再次价格更低。
    assert items[0].is_original_purchase is True, items
    keys = [(not it.is_original_purchase, it.delivery_hours, it.price_cents) for it in items]
    assert keys == sorted(keys), keys

    # 缺 decision_id 必须被拒绝。
    try:
        service.create_cart("unknown", "p1", items[0].product_id, 1)
        raise AssertionError("missing decision_id must be rejected")
    except ValueError as exc:
        assert str(exc) == "SAFETY_DECISION_REQUIRED"

    # 合法安全决定创建的购物车携带 decision_id。
    cart = service.create_cart(allowed_decision.decision_id, "p1", items[0].product_id, 2)
    assert cart["decision_id"] == "sd_allow", cart
    assert cart["product_id"] == items[0].product_id, cart
    assert cart["quantity"] == 2, cart
    assert cart["prescription_required"] is True, cart

    print("test_pharmacy_commerce: PASS")


if __name__ == "__main__":
    main()
