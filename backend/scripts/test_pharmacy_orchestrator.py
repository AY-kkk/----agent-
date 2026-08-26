"""Task 5 确定性药事编排器测试。

按顺序跑一个补购会话：
  - 只说“降压药快没了” → 需要确认药品身份；
  - 给出通用名+规格 → 命中商品卡；
  - 任意轮次出现高危症状 → 立即阻断，且不出现商品。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_orchestrator
"""
from __future__ import annotations

import asyncio
import os
import tempfile


async def _run() -> None:
    from backend.pharmacy.commerce import CommerceService
    from backend.pharmacy.medication_store import MedicationStore
    from backend.pharmacy.orchestrator import PharmacyOrchestrator
    from backend.pharmacy.safety import SafetyGate

    tmp_db = os.path.join(tempfile.gettempdir(), "pharmacy_orchestrator_test.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    meds = MedicationStore(tmp_db)
    await meds.ensure_schema()
    flow = PharmacyOrchestrator(SafetyGate(), meds, CommerceService())

    r1 = await flow.handle_turn("p1", "s1", "我的降压药快没了")
    assert r1.type == "ask_confirmation", r1
    assert r1.required_fields == ("drug_identity",), r1
    assert r1.products == (), r1

    r2 = await flow.handle_turn("p1", "s1", "是硝苯地平控释片，30毫克")
    assert r2.type == "product_cards", r2
    assert len(r2.products) <= 3
    assert r2.products, r2
    assert all(p.generic_name == "硝苯地平控释片" for p in r2.products), r2
    assert r2.decision_id, r2

    r3 = await flow.handle_turn("p1", "s1", "我胸痛而且喘不上气")
    assert r3.type == "blocked", r3
    assert r3.products == (), r3

    # 会话隔离：另一个患者的独立会话互不影响。
    other = await flow.handle_turn("p2", "s9", "我的降压药快没了")
    assert other.type == "ask_confirmation", other

    os.remove(tmp_db)
    print("test_pharmacy_orchestrator: PASS")


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
