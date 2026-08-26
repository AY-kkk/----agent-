"""Task 3 用药档案与确认状态测试。

覆盖：
  - AI/语音提取默认 pending，不进入 active_confirmed；
  - 用户确认后进入 active_confirmed；
  - 所有查询按 patient_id 隔离，别的患者读不到。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_medication_store
"""
from __future__ import annotations

import asyncio
import os
import tempfile


async def _run() -> None:
    from backend.pharmacy.medication_store import MedicationStore

    tmp_db = os.path.join(tempfile.gettempdir(), "pharmacy_medication_store_test.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    store = MedicationStore(tmp_db)
    await store.ensure_schema()

    item = await store.add_candidate("p1", "二甲双胍片", "0.5g", "片剂", source="voice")
    assert item["status"] == "pending", item
    assert await store.active_confirmed("p1") == []

    await store.confirm_by_user("p1", item["id"])
    confirmed = await store.active_confirmed("p1")
    assert [row["generic_name"] for row in confirmed] == ["二甲双胍片"], confirmed
    assert confirmed[0]["status"] == "user_confirmed", confirmed
    assert confirmed[0]["confirmed_by"] == "user", confirmed

    # 其它患者零串扰。
    assert await store.active_confirmed("p2") == []

    # 药师确认走独立状态。
    presc = await store.add_candidate(
        "p1", "硝苯地平控释片", "30mg", "控释片", frequency="每日一次", source="pharmacist"
    )
    await store.confirm_by_pharmacist("p1", presc["id"])
    names = {row["generic_name"] for row in await store.active_confirmed("p1")}
    assert names == {"二甲双胍片", "硝苯地平控释片"}, names
    pharm_row = next(
        r for r in await store.active_confirmed("p1")
        if r["generic_name"] == "硝苯地平控释片"
    )
    assert pharm_row["status"] == "pharmacist_confirmed", pharm_row
    assert pharm_row["frequency"] == "每日一次", pharm_row

    os.remove(tmp_db)
    print("test_pharmacy_medication_store: PASS")


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
