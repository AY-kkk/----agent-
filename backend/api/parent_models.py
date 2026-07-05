"""Request models and constants for parent-facing APIs."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_CHAT_RECORD_BYTES = 20 * 1024 * 1024
ALLOWED_AUDIO_FORMATS = {"wav", "mp3", "ogg", "m4a", "aac", "pcm", "webm", "flac", "mp4"}


def infer_audio_format(filename: str) -> str:
    name = (filename or "").lower()
    return name.rsplit(".", 1)[1] if "." in name else ""


class KeyFactIn(BaseModel):
    category: str = Field(..., description="用药/慢病/忌口/重要日期/紧急联系人/其他")
    content: str = Field(..., min_length=1, max_length=200)


class MemoryStatusIn(BaseModel):
    status: str = Field(..., description="active/pending/archived")
    expires_days: Optional[int] = Field(None, ge=1, le=3650)


class ParentCharacterIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    relation: str = Field("", max_length=40)
    elder_alias: str = Field("", max_length=40)


class ParentPersonaIn(BaseModel):
    corpus: str = Field(..., min_length=1, max_length=8000)


class ParentVoiceCloneIn(BaseModel):
    sample_id: Optional[int] = Field(None, description="不传则使用最新授权录音")
    speaker_id: str = Field("", max_length=256, description="旧版火山声音复刻必填：控制台音色代号")
    text: str = Field("", max_length=200, description="可选朗读文本")


class ParentVoicePreviewIn(BaseModel):
    text: str = Field("小暖，陪你唠唠。声音已经准备好了。", max_length=120)


class DailyGreetingIn(BaseModel):
    sender_name: str = Field("家人", min_length=1, max_length=30)
    text: str = Field(..., min_length=1, max_length=160)


class EmergencyContactIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    phone: str = Field(..., min_length=1, max_length=30)
    relation: str = Field("", max_length=40)
    priority: int = Field(1, ge=1, le=20)


class MedicationReminderIn(BaseModel):
    medicine_name: str = Field(..., min_length=1, max_length=60)
    schedule_text: str = Field(..., min_length=1, max_length=80)
    dosage: str = Field("", max_length=60)
    note: str = Field("", max_length=120)


class RechargeIn(BaseModel):
    amount_cents: int = Field(..., ge=100, le=1000000)
    title: str = Field("家庭陪伴充值", max_length=40)
