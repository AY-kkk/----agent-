"""Task 8 药事审计、Buzz 事件与主动回访测试。

覆盖：
  - 审计只记录脱敏患者哈希、规则结果、知识版本、商品引用 ID；
  - 审计不含 transcript / audio / 处方图片 / 支付数据字段；
  - 模拟下单成功后创建一次回访任务；
  - 相同 order_ref + kind 幂等：重复提交只产生一个任务；
  - Buzz 事件只含脱敏字段；发布失败不影响任务落库，但健康状态可见。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_audit_care
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import tempfile
import time

_BANNED = ("transcript", "audio", "prescription_image", "prescription", "payment", "text")


async def _run() -> None:
    from backend.care.service import ElderCareService
    from backend.care.store import CareStore
    from backend.memory.store import MemoryStore
    from backend.pharmacy.audit import AuditStore
    from backend.pharmacy.buzz import (
        FailingBuzzPublisher,
        InMemoryBuzzPublisher,
    )

    tmp_db = os.path.join(tempfile.gettempdir(), "pharmacy_audit_care_test.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    # ---- 审计脱敏 ----
    audit = AuditStore(tmp_db)
    await audit.ensure_schema()
    await audit.log(
        "sd_1",
        "patient-1",
        "safety_decision",
        {"product_ids": ["sku_orig"], "knowledge_version": "kb-2026.08"},
        result="ALLOW_COMMERCE",
    )
    events = await audit.list_events("patient-1")
    assert len(events) == 1, events
    blob = json.dumps(events, ensure_ascii=False)
    assert "patient-1" not in blob, "审计不得存明文患者标识"
    assert events[0]["patient_hash"] and events[0]["patient_hash"] != "patient-1", events[0]
    assert events[0]["result"] == "ALLOW_COMMERCE", events[0]
    assert "kb-2026.08" in blob, "缺知识版本"
    assert "sku_orig" in blob, "缺商品引用 ID"
    for banned in _BANNED:
        assert banned not in blob, f"审计泄漏禁止字段：{banned}"

    # ---- 回访任务幂等 + Buzz 脱敏 ----
    care_store = CareStore(tmp_db)
    await care_store.ensure_schema()
    memory_store = MemoryStore(tmp_db)
    await memory_store.ensure_schema()
    buzz = InMemoryBuzzPublisher()
    care = ElderCareService(memory_store, care_store, buzz_publisher=buzz)

    trigger_at = time.time() + 3600
    for _ in range(3):
        await care.create_pharmacy_followup(
            "patient-1",
            order_ref="order_1",
            trigger_at=trigger_at,
            kind="effect_review",
            session_id="sess-9",
            decision_id="sd_1",
            reference_ids=("order_1",),
        )
    followups = await care_store.list_pharmacy_followups("patient-1")
    same = [f for f in followups if f["order_ref"] == "order_1" and f["kind"] == "effect_review"]
    assert len(same) == 1, f"回访任务未幂等：{followups}"

    assert buzz.events, "Buzz 事件未发布"
    e = buzz.events[0]
    ev_blob = json.dumps(dataclasses.asdict(e), ensure_ascii=False)
    assert "patient-1" not in ev_blob, "Buzz 事件不得含明文患者标识"
    assert e.patient_hash and e.patient_hash != "patient-1", e
    assert e.decision_id == "sd_1", e
    for banned in _BANNED:
        assert banned not in ev_blob, f"Buzz 事件泄漏禁止字段：{banned}"

    # ---- Buzz 发布失败不影响任务落库，但健康可见 ----
    failing = FailingBuzzPublisher()
    care2 = ElderCareService(memory_store, care_store, buzz_publisher=failing)
    await care2.create_pharmacy_followup(
        "patient-2",
        order_ref="order_2",
        trigger_at=trigger_at,
        kind="effect_review",
        session_id="sess-2",
        decision_id="sd_2",
        reference_ids=("order_2",),
    )
    persisted = await care_store.get_pharmacy_followup("order_2", "effect_review")
    assert persisted is not None, "Buzz 失败不应阻止任务落库"
    health = failing.health()
    assert health["failures"] >= 1 and not health["ok"], health

    os.remove(tmp_db)
    print("test_pharmacy_audit_care: PASS")


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
