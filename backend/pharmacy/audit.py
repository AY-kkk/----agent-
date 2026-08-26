"""药事审计事件：只记录脱敏、可追溯的决策证据。

隐私硬边界（PRD §7 上线阻断项）：
  - 患者标识一律存 SHA-256 哈希，绝不存明文；
  - 只记录规则结果、知识版本、商品/订单等业务引用 ID；
  - 绝不写入 transcript、原始音频、处方图片或支付数据。
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Optional

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pharmacy_audit_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id       TEXT NOT NULL,
    patient_hash      TEXT NOT NULL,
    event_type        TEXT NOT NULL,
    result            TEXT NOT NULL DEFAULT '',
    knowledge_version TEXT NOT NULL DEFAULT '',
    reference_ids     TEXT NOT NULL DEFAULT '{}',
    created_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pharmacy_audit_patient
ON pharmacy_audit_events(patient_hash, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pharmacy_audit_decision
ON pharmacy_audit_events(decision_id, created_at DESC);
"""


def patient_hash(patient_id: str) -> str:
    """患者标识脱敏：稳定哈希，用于跨事件关联而不泄露身份。"""
    return hashlib.sha256((patient_id or "").encode("utf-8")).hexdigest()


class AuditStore:
    def __init__(self, db_path: str) -> None:
        self._db_path = db_path

    async def ensure_schema(self) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.executescript(_SCHEMA)
            await db.commit()

    async def log(
        self,
        decision_id: str,
        patient_id: str,
        event_type: str,
        refs: Optional[dict] = None,
        result: str = "",
    ) -> dict:
        refs = dict(refs or {})
        knowledge_version = str(refs.pop("knowledge_version", ""))
        reference_ids = json.dumps(refs, ensure_ascii=False)
        now = time.time()
        row = {
            "decision_id": decision_id,
            "patient_hash": patient_hash(patient_id),
            "event_type": event_type,
            "result": result,
            "knowledge_version": knowledge_version,
            "reference_ids": reference_ids,
            "created_at": now,
        }
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "INSERT INTO pharmacy_audit_events"
                "(decision_id, patient_hash, event_type, result, knowledge_version, "
                " reference_ids, created_at) VALUES(?,?,?,?,?,?,?)",
                (
                    row["decision_id"],
                    row["patient_hash"],
                    row["event_type"],
                    row["result"],
                    row["knowledge_version"],
                    row["reference_ids"],
                    row["created_at"],
                ),
            )
            await db.commit()
        return row

    async def list_events(self, patient_id: Optional[str] = None) -> list[dict]:
        query = (
            "SELECT decision_id, patient_hash, event_type, result, knowledge_version, "
            "reference_ids, created_at FROM pharmacy_audit_events"
        )
        params: tuple = ()
        if patient_id is not None:
            query += " WHERE patient_hash=?"
            params = (patient_hash(patient_id),)
        query += " ORDER BY created_at DESC"
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(query, params)
            return [dict(row) for row in await cur.fetchall()]
