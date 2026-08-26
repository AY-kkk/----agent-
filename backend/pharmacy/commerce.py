"""受安全约束的商品召回与购物车（内存 Fake 适配器）。

铁律：
  - 商品层只能消费 SafetyDecision，且仅在 ALLOW_COMMERCE 时召回；
  - 硬过滤通用名、规格、剂型、处方属性，杜绝禁忌/替代品进入候选；
  - 一次最多三个，排序 = 原购一致性 → 配送 → 价格；
  - 创建购物车必须携带已注册的 decision_id，缺失即 SAFETY_DECISION_REQUIRED；
  - 不接真实支付，购物车只是带安全溯源的内存记录。
"""
from __future__ import annotations

from typing import Iterable, Optional

from .models import DecisionAction, DrugConstraint, ProductCandidate, SafetyDecision


def _default_products() -> list[ProductCandidate]:
    """固定三个可匹配商品 + 两个应被硬过滤剔除的干扰项。"""
    return [
        ProductCandidate(
            product_id="sku_orig", generic_name="硝苯地平控释片", strength="30mg",
            dosage_form="控释片", prescription_required=True, price_cents=3200,
            delivery_hours=24.0, is_original_purchase=True, tag="original",
            title="拜新同 硝苯地平控释片 30mg（原购）",
        ),
        ProductCandidate(
            product_id="sku_cheap", generic_name="硝苯地平控释片", strength="30mg",
            dosage_form="控释片", prescription_required=True, price_cents=2650,
            delivery_hours=48.0, is_original_purchase=False, substitution=True,
            tag="low_price", title="同成分低价 硝苯地平控释片 30mg",
        ),
        ProductCandidate(
            product_id="sku_fast", generic_name="硝苯地平控释片", strength="30mg",
            dosage_form="控释片", prescription_required=True, price_cents=3600,
            delivery_hours=2.0, is_original_purchase=False, substitution=True,
            tag="fast_delivery", title="同成分快送 硝苯地平控释片 30mg",
        ),
        # 干扰项：规格不符，应被硬过滤剔除。
        ProductCandidate(
            product_id="sku_wrong_strength", generic_name="硝苯地平控释片", strength="20mg",
            dosage_form="控释片", prescription_required=True, price_cents=2400,
            delivery_hours=1.0, title="硝苯地平控释片 20mg（规格不符）",
        ),
        # 干扰项：通用名不符，应被硬过滤剔除。
        ProductCandidate(
            product_id="sku_wrong_drug", generic_name="二甲双胍片", strength="0.5g",
            dosage_form="片剂", prescription_required=False, price_cents=1800,
            delivery_hours=1.0, title="二甲双胍片 0.5g（成分不符）",
        ),
        # OTC 白名单商品：支撑“同品补购 → 购物车确认”的完整闭环。
        ProductCandidate(
            product_id="sku_otc_ibuprofen", generic_name="布洛芬缓释胶囊", strength="0.3g",
            dosage_form="缓释胶囊", prescription_required=False, price_cents=1990,
            delivery_hours=3.0, is_original_purchase=True, tag="original",
            title="芬必得 布洛芬缓释胶囊 0.3g（原购）",
        ),
    ]


def _matches(product: ProductCandidate, constraint: DrugConstraint) -> bool:
    """硬过滤：通用名 / 规格 / 剂型 / 处方属性必须完全一致。

    约束里的 substitution_allowed 指跨成分替换；本 MVP 目录内所有候选均同成分同规格，
    低价/快送只是同成分不同品牌，因此不因 substitution_allowed=False 被剔除。
    """
    return (
        product.generic_name == constraint.generic_name
        and product.strength == constraint.strength
        and product.dosage_form == constraint.dosage_form
        and product.prescription_required == constraint.prescription_required
    )


class InMemoryCatalog:
    def __init__(self, products: Optional[Iterable[ProductCandidate]] = None) -> None:
        self._products = list(products) if products is not None else _default_products()

    def search(self, constraint: DrugConstraint) -> list[ProductCandidate]:
        return [p for p in self._products if _matches(p, constraint)]

    def get(self, product_id: str) -> Optional[ProductCandidate]:
        for p in self._products:
            if p.product_id == product_id:
                return p
        return None

    def size(self) -> int:
        return len(self._products)


class CommerceService:
    def __init__(self, catalog: Optional[InMemoryCatalog] = None) -> None:
        self._catalog = catalog or InMemoryCatalog()
        self._decisions: dict[str, SafetyDecision] = {}
        self._carts: list[dict] = []
        self._cart_seq = 0

    def register_decision(self, decision: SafetyDecision) -> None:
        """只登记允许导购的安全决定，作为后续购物车的授权凭证。"""
        if decision.action is DecisionAction.ALLOW_COMMERCE and decision.drug_constraint:
            self._decisions[decision.decision_id] = decision

    def recommend(self, decision: SafetyDecision, patient_id: str) -> list[ProductCandidate]:
        if decision.action is not DecisionAction.ALLOW_COMMERCE or decision.drug_constraint is None:
            return []
        self.register_decision(decision)
        matches = self._catalog.search(decision.drug_constraint)
        matches.sort(
            key=lambda p: (not p.is_original_purchase, p.delivery_hours, p.price_cents)
        )
        return matches[:3]

    def create_cart(
        self, decision_id: str, patient_id: str, product_id: str, quantity: int
    ) -> dict:
        decision = self._decisions.get(decision_id)
        if decision is None:
            raise ValueError("SAFETY_DECISION_REQUIRED")
        if quantity is None or int(quantity) <= 0:
            raise ValueError("INVALID_QUANTITY")
        product = self._catalog.get(product_id)
        if product is None or decision.drug_constraint is None or not _matches(
            product, decision.drug_constraint
        ):
            raise ValueError("PRODUCT_CONSTRAINT_MISMATCH")
        self._cart_seq += 1
        cart = {
            "cart_id": f"cart_{self._cart_seq}",
            "decision_id": decision_id,
            "patient_id": patient_id,
            "product_id": product.product_id,
            "generic_name": product.generic_name,
            "strength": product.strength,
            "dosage_form": product.dosage_form,
            "prescription_required": product.prescription_required,
            "quantity": int(quantity),
            "price_cents": product.price_cents,
        }
        self._carts.append(cart)
        return cart

    def carts_for(self, patient_id: str) -> list[dict]:
        return [c for c in self._carts if c["patient_id"] == patient_id]

    def recommend_ready(self) -> bool:
        """商品目录就绪自检：目录非空即视为可召回（健康检查用）。"""
        return self._catalog.size() > 0
