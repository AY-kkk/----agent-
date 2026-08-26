"""用药档案存储：结构化 + 确认状态（沿用现有 aiosqlite 模式）。

护栏：
  - AI/语音提取默认 pending，只有用户或药师确认后才进入 active_confirmed；
  - 所有查询强制带 patient_id，杜绝跨患者串扰；
  - pending 数据永远不出现在 active_confirmed()。
"""
from __future__ import annotations

import time
from typing import Optional

import aiosqlite

from .models import CONFIRMED_STATUSES, MedicationStatus

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pharmacy_medications (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    TEXT NOT NULL,
    generic_name  TEXT NOT NULL,
    strength      TEXT NOT NULL DEFAULT '',
    dosage_form   TEXT NOT NULL DEFAULT '',
    frequency     TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'pending',
    confirmed_by  TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pharmacy_medications_patient
ON pharmacy_medications(patient_id, status, updated_at DESC);
"""

_COLUMNS = (
    "id, patient_id, generic_name, strength, dosage_form, frequency, "
    "source, status, confirmed_by, created_at, updated_at"
)


class MedicationStore:
    def __init__(self, db_path: str) -> None:
        self._db_path = db_path

    async def ensure_schema(self) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.executescript(_SCHEMA)
            await db.commit()

    async def add_candidate(
        self,
        patient_id: str,
        generic_name: str,
        strength: str,
        dosage_form: str,
        *,
        frequency: str = "",
        source: str = "",
    ) -> dict:
        name = (generic_name or "").strip()[:80]
        if not name:
            raise ValueError("通用名不能为空")
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute(
                "INSERT INTO pharmacy_medications"
                "(patient_id, generic_name, strength, dosage_form, frequency, source, "
                " status, confirmed_by, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    patient_id,
                    name,
                    (strength or "").strip()[:40],
                    (dosage_form or "").strip()[:40],
                    (frequency or "").strip()[:60],
                    (source or "").strip()[:30],
                    MedicationStatus.PENDING.value,
                    "",
                    now,
                    now,
                ),
            )
            await db.commit()
            item_id = int(cur.lastrowid)
        row = await self.get(patient_id, item_id)
        if row is None:
            raise RuntimeError("用药档案写入失败")
        return row

    async def confirm_by_user(self, patient_id: str, item_id: int) -> Optional[dict]:
        return await self._set_status(
            patient_id, item_id, MedicationStatus.USER_CONFIRMED.value, "user"
        )

    async def confirm_by_pharmacist(self, patient_id: str, item_id: int) -> Optional[dict]:
        return await self._set_status(
            patient_id, item_id, MedicationStatus.PHARMACIST_CONFIRMED.value, "pharmacist"
        )

    async def active_confirmed(self, patient_id: str) -> list[dict]:
        placeholders = ",".join("?" for _ in CONFIRMED_STATUSES)
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"SELECT {_COLUMNS} FROM pharmacy_medications "
                f"WHERE patient_id=? AND status IN ({placeholders}) "
                "ORDER BY updated_at DESC",
                (patient_id, *CONFIRMED_STATUSES),
            )
            return [dict(row) for row in await cur.fetchall()]

    async def get(self, patient_id: str, item_id: int) -> Optional[dict]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"SELECT {_COLUMNS} FROM pharmacy_medications WHERE patient_id=? AND id=?",
                (patient_id, item_id),
            )
            row = await cur.fetchone()
            return dict(row) if row else None

    async def _set_status(
        self, patient_id: str, item_id: int, status: str, confirmed_by: str
    ) -> Optional[dict]:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "UPDATE pharmacy_medications SET status=?, confirmed_by=?, updated_at=? "
                "WHERE patient_id=? AND id=?",
                (status, confirmed_by, time.time(), patient_id, item_id),
            )
            await db.commit()
        return await self.get(patient_id, item_id)
