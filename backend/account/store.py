"""Family account and production-shaped identity store.

The original demo session API is kept for compatibility. New routes use a
user + credential split, short access tokens, rotating refresh tokens, OTP
auditing, and login logs. SQLite is used here to match the current repo; the
schema maps directly to PostgreSQL later.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any, Optional

import aiosqlite

ROLES = ("parent", "elder")
USER_STATUSES = ("active", "disabled", "banned", "deleted")
ACCOUNT_STATUSES = ("active", "locked", "disabled")
PROVIDERS = ("email", "phone")
OTP_PURPOSES = ("login", "bind", "reset_password", "verify_email")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?\d{8,15}$")
_PWD_SCHEME = "pbkdf2_sha256"
_PWD_ITERS = 260_000
_ACCESS_TTL = 15 * 60
_REFRESH_TTL = 30 * 86400
_RESET_TTL = 30 * 60
_OTP_TTL = 5 * 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS account_users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    display_name  TEXT NOT NULL,
    role          TEXT NOT NULL,
    created_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS family_memberships (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    family_id   TEXT NOT NULL,
    elder_id    TEXT NOT NULL,
    role        TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_family_memberships_elder
ON family_memberships(elder_id, role);
CREATE TABLE IF NOT EXISTS account_sessions (
    token       TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    family_id   TEXT NOT NULL,
    elder_id    TEXT NOT NULL,
    role        TEXT NOT NULL,
    expires_at  REAL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_account_sessions_user
ON account_sessions(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    display_name    TEXT NOT NULL DEFAULT '',
    avatar_url      TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'active',
    register_source TEXT NOT NULL,
    last_login_at   REAL,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    deleted_at      REAL
);
CREATE INDEX IF NOT EXISTS idx_users_status ON users(status);
CREATE INDEX IF NOT EXISTS idx_users_created ON users(created_at DESC);

CREATE TABLE IF NOT EXISTS external_auth_identities (
    provider      TEXT NOT NULL,
    subject       TEXT NOT NULL,
    user_id       INTEGER NOT NULL,
    email         TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    PRIMARY KEY (provider, subject)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_external_auth_user_provider
ON external_auth_identities(user_id, provider);
CREATE INDEX IF NOT EXISTS idx_external_auth_email
ON external_auth_identities(provider, email);

CREATE TABLE IF NOT EXISTS user_credentials (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id            INTEGER NOT NULL,
    provider           TEXT NOT NULL,
    identifier         TEXT NOT NULL,
    password_hash      TEXT,
    verified_at        REAL,
    status             TEXT NOT NULL DEFAULT 'active',
    failed_login_count INTEGER NOT NULL DEFAULT 0,
    locked_until       REAL,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL,
    deleted_at         REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_credentials_provider_identifier
ON user_credentials(provider, identifier) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_credentials_user_provider
ON user_credentials(user_id, provider) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_user_credentials_user ON user_credentials(user_id);

CREATE TABLE IF NOT EXISTS verification_codes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    channel      TEXT NOT NULL,
    purpose      TEXT NOT NULL,
    target       TEXT NOT NULL,
    code_hash    TEXT NOT NULL,
    expires_at   REAL NOT NULL,
    consumed_at  REAL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    ip           TEXT NOT NULL DEFAULT '',
    user_agent   TEXT NOT NULL DEFAULT '',
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_verification_target
ON verification_codes(channel, purpose, target, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_verification_ip
ON verification_codes(channel, ip, created_at DESC);

CREATE TABLE IF NOT EXISTS refresh_tokens (
    id           TEXT PRIMARY KEY,
    user_id      INTEGER NOT NULL,
    token_hash   TEXT NOT NULL,
    device_id    TEXT NOT NULL DEFAULT '',
    ip           TEXT NOT NULL DEFAULT '',
    user_agent   TEXT NOT NULL DEFAULT '',
    expires_at   REAL NOT NULL,
    revoked_at   REAL,
    replaced_by  TEXT,
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_refresh_user ON refresh_tokens(user_id, revoked_at);

CREATE TABLE IF NOT EXISTS login_logs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER,
    provider          TEXT,
    identifier_masked TEXT NOT NULL DEFAULT '',
    success           INTEGER NOT NULL,
    fail_reason       TEXT NOT NULL DEFAULT '',
    ip                TEXT NOT NULL DEFAULT '',
    user_agent        TEXT NOT NULL DEFAULT '',
    created_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_logs_user ON login_logs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_login_logs_identifier ON login_logs(identifier_masked, created_at DESC);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    token_hash  TEXT NOT NULL,
    expires_at  REAL NOT NULL,
    consumed_at REAL,
    ip          TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_password_reset_token ON password_reset_tokens(token_hash);

CREATE TABLE IF NOT EXISTS user_bindings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    family_id   TEXT NOT NULL,
    elder_id    TEXT NOT NULL,
    role        TEXT NOT NULL DEFAULT 'parent',
    source      TEXT NOT NULL DEFAULT 'login',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    deleted_at  REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_bindings_unique_active
ON user_bindings(user_id, elder_id, role) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_user_bindings_user
ON user_bindings(user_id, deleted_at);
CREATE INDEX IF NOT EXISTS idx_user_bindings_elder
ON user_bindings(elder_id, deleted_at);

CREATE TABLE IF NOT EXISTS admin_api_configs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    provider     TEXT NOT NULL,
    display_name TEXT NOT NULL,
    base_url     TEXT NOT NULL DEFAULT '',
    model        TEXT NOT NULL DEFAULT '',
    secret_ref   TEXT NOT NULL DEFAULT '',
    enabled      INTEGER NOT NULL DEFAULT 1,
    is_active    INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_api_configs_provider
ON admin_api_configs(provider, is_active);
"""


class AccountStore:
    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._secret = os.getenv("AUTH_TOKEN_SECRET", "xiaonuan-dev-auth-secret")
        self._external_auth: Any = None

    def bind_external_auth(self, external_auth: Any) -> None:
        """Attach a hosted identity verifier without coupling the store to an SDK."""
        self._external_auth = external_auth

    async def ensure_schema(self) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.executescript(_SCHEMA)
            await db.commit()

    # ---- compatibility demo auth ----
    async def login_demo(
        self,
        *,
        display_name: str,
        role: str,
        elder_id: str,
        family_id: str = "family-default",
    ) -> dict:
        if role not in ROLES:
            raise ValueError("角色必须是 parent 或 elder")
        name = (display_name or ("家人" if role == "parent" else "长辈")).strip()[:40]
        if not name:
            raise ValueError("姓名不能为空")
        now = time.time()
        token = secrets.token_urlsafe(32)
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute(
                "INSERT INTO account_users(display_name, role, created_at) VALUES(?,?,?)",
                (name, role, now),
            )
            user_id = int(cur.lastrowid)
            await db.execute(
                "INSERT INTO family_memberships(user_id, family_id, elder_id, role, created_at) "
                "VALUES(?,?,?,?,?)",
                (user_id, family_id, elder_id, role, now),
            )
            await db.execute(
                "INSERT INTO account_sessions(token, user_id, family_id, elder_id, role, expires_at, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (token, user_id, family_id, elder_id, role, now + 30 * 86400, now),
            )
            await db.commit()
        return {
            "token": token,
            "user": {"id": user_id, "display_name": name, "role": role},
            "family_id": family_id,
            "elder_id": elder_id,
        }

    async def session(self, token: str) -> Optional[dict]:
        if not token:
            return None
        # 切到托管身份源后不再接受历史本地 JWT/演示 session，避免迁移旁路。
        if self._external_auth is not None:
            claims = await self._external_auth.verify_access_token(token)
            return await self.session_from_external_claims(claims, token=token) if claims else None
        jwt_session = await self._session_from_access_token(token)
        if jwt_session:
            return jwt_session
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT s.token, s.user_id, s.family_id, s.elder_id, s.role, s.expires_at, "
                "u.display_name FROM account_sessions s "
                "JOIN account_users u ON u.id=s.user_id WHERE s.token=?",
                (token,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            data = dict(row)
            if data["expires_at"] and data["expires_at"] < now:
                return None
            return data

    async def sync_external_user(
        self,
        *,
        provider: str,
        subject: str,
        email: str = "",
        display_name: str = "",
        email_verified: bool = True,
    ) -> dict:
        """Map a hosted identity to the existing business user without granting family access."""
        provider = (provider or "").strip().lower()
        subject = (subject or "").strip()
        email = _normalize_email(email) if email else ""
        if not provider or not subject:
            raise ValueError("VALIDATION_ERROR")
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT user_id FROM external_auth_identities WHERE provider=? AND subject=?",
                (provider, subject),
            )
            identity = await cur.fetchone()
            if identity:
                user_id = int(identity["user_id"])
                await db.execute(
                    "UPDATE external_auth_identities SET email=?, updated_at=? WHERE provider=? AND subject=?",
                    (email, now, provider, subject),
                )
            else:
                local_credential = await _credential_by_identifier(db, "email", email) if email else None
                if local_credential:
                    user_id = int(local_credential["user_id"])
                else:
                    cur = await db.execute(
                        "INSERT INTO users(display_name, status, register_source, created_at, updated_at) "
                        "VALUES(?,?,?,?,?)",
                        ((display_name or "").strip()[:80], "active", provider, now, now),
                    )
                    user_id = int(cur.lastrowid)
                await db.execute(
                    "INSERT INTO external_auth_identities(provider, subject, user_id, email, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (provider, subject, user_id, email, now, now),
                )
            if display_name:
                await db.execute(
                    "UPDATE users SET display_name=CASE WHEN display_name='' THEN ? ELSE display_name END, updated_at=? WHERE id=?",
                    (display_name.strip()[:80], now, user_id),
                )
            if email:
                credential = await _credential_by_user_provider(db, user_id, "email")
                verified_at = now if email_verified else None
                if credential:
                    await db.execute(
                        "UPDATE user_credentials SET identifier=?, verified_at=COALESCE(verified_at, ?), updated_at=? WHERE id=?",
                        (email, verified_at, now, credential["id"]),
                    )
                else:
                    await db.execute(
                        "INSERT INTO user_credentials(user_id, provider, identifier, verified_at, created_at, updated_at) "
                        "VALUES(?,?,?,?,?,?)",
                        (user_id, "email", email, verified_at, now, now),
                    )
            await db.commit()
        return await self.current_user(user_id)

    async def session_from_external_claims(self, claims: dict, *, token: str = "") -> Optional[dict]:
        subject = str(claims.get("sub") or "")
        if not subject:
            return None
        metadata = claims.get("user_metadata") or {}
        user = await self.sync_external_user(
            provider="supabase",
            subject=subject,
            email=str(claims.get("email") or ""),
            display_name=str(metadata.get("display_name") or metadata.get("name") or ""),
            email_verified=True,
        )
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT family_id, elder_id, role FROM user_bindings "
                "WHERE user_id=? AND deleted_at IS NULL ORDER BY created_at ASC LIMIT 1",
                (user["id"],),
            )
            binding = await cur.fetchone()
        app_metadata = claims.get("app_metadata") or {}
        return {
            "token": token,
            "user_id": user["id"],
            "family_id": binding["family_id"] if binding else "",
            "elder_id": binding["elder_id"] if binding else "",
            "role": binding["role"] if binding else "unbound",
            "is_admin": app_metadata.get("system_role") == "admin",
            "auth_provider": "supabase",
            "token_type": "access",
            "expires_at": claims.get("exp"),
            "display_name": user.get("display_name") or "用户",
        }

    async def allowed(self, token: str, *, elder_id: str, required_role: str) -> bool:
        sess = await self.session(token)
        if not sess:
            return False
        if sess.get("auth_provider") == "supabase":
            return await self._binding_allowed_for_user(
                int(sess["user_id"]), elder_id=elder_id, required_role=required_role
            )
        if sess["elder_id"] != elder_id:
            return False
        role = sess["role"]
        if sess.get("token_type") == "access":
            return await self._binding_allowed(
                int(sess["user_id"]), elder_id=elder_id, role=str(role), required_role=required_role
            )
        if required_role == "parent":
            return role == "parent"
        if required_role == "elder":
            return role in ("elder", "parent")
        return False

    # ---- production auth ----
    async def register_email(
        self,
        *,
        email: str,
        password: str,
        display_name: str = "",
        elder_id: str = "elder-001",
        family_id: str = "family-default",
        ip: str = "",
        user_agent: str = "",
    ) -> dict:
        email = _normalize_email(email)
        _validate_password(password)
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            if await _credential_by_identifier(db, "email", email):
                raise ValueError("EMAIL_EXISTS")
            cur = await db.execute(
                "INSERT INTO users(display_name, status, register_source, created_at, updated_at) "
                "VALUES(?,?,?,?,?)",
                ((display_name or "").strip()[:80], "active", "email", now, now),
            )
            user_id = int(cur.lastrowid)
            await db.execute(
                "INSERT INTO user_credentials(user_id, provider, identifier, password_hash, verified_at, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (user_id, "email", email, _hash_password(password), None, now, now),
            )
            await db.commit()
        return await self._issue_login(user_id, "email", email, elder_id, family_id, ip, user_agent, is_new=True)

    async def login_email(
        self,
        *,
        email: str,
        password: str,
        elder_id: str = "elder-001",
        family_id: str = "family-default",
        ip: str = "",
        user_agent: str = "",
    ) -> dict:
        email = _normalize_email(email)
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            account = await _credential_by_identifier(db, "email", email)
            if not account or not account["password_hash"]:
                await self._log_login(db, None, "email", email, False, "INVALID_CREDENTIALS", ip, user_agent)
                await db.commit()
                raise ValueError("INVALID_CREDENTIALS")
            user = await _user_by_id(db, int(account["user_id"]))
            _assert_active(user, account)
            if account["locked_until"] and float(account["locked_until"]) > now:
                raise ValueError("ACCOUNT_LOCKED")
            if not _verify_password(account["password_hash"], password):
                failed = int(account["failed_login_count"] or 0) + 1
                locked_until = now + 15 * 60 if failed >= 5 else account["locked_until"]
                await db.execute(
                    "UPDATE user_credentials SET failed_login_count=?, locked_until=?, updated_at=? WHERE id=?",
                    (failed, locked_until, now, account["id"]),
                )
                await self._log_login(db, account["user_id"], "email", email, False, "INVALID_CREDENTIALS", ip, user_agent)
                await db.commit()
                raise ValueError("INVALID_CREDENTIALS")
            await db.execute(
                "UPDATE user_credentials SET failed_login_count=0, locked_until=NULL, updated_at=? WHERE id=?",
                (now, account["id"]),
            )
            await db.commit()
        return await self._issue_login(int(account["user_id"]), "email", email, elder_id, family_id, ip, user_agent)

    async def send_sms_code(
        self,
        *,
        phone: str,
        purpose: str = "login",
        ip: str = "",
        user_agent: str = "",
    ) -> dict:
        phone = _normalize_phone(phone)
        if purpose not in OTP_PURPOSES:
            raise ValueError("VALIDATION_ERROR")
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            await self._assert_otp_send_allowed(db, "sms", phone, ip, now)
            code = os.getenv("AUTH_DEV_SMS_CODE") or f"{secrets.randbelow(1_000_000):06d}"
            await db.execute(
                "INSERT INTO verification_codes(channel, purpose, target, code_hash, expires_at, ip, user_agent, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                ("sms", purpose, phone, _hash_secret(code), now + _OTP_TTL, ip, user_agent, now),
            )
            await db.commit()
        result = {"cooldownSeconds": 60, "expiresIn": _OTP_TTL}
        if os.getenv("AUTH_HIDE_DEBUG_CODE", "0") != "1":
            result["debug_code"] = code
        return result

    async def login_phone_otp(
        self,
        *,
        phone: str,
        code: str,
        elder_id: str = "elder-001",
        family_id: str = "family-default",
        ip: str = "",
        user_agent: str = "",
    ) -> dict:
        phone = _normalize_phone(phone)
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            await self._verify_otp(db, "sms", "login", phone, code)
            account = await _credential_by_identifier(db, "phone", phone)
            is_new = False
            if account:
                user_id = int(account["user_id"])
                user = await _user_by_id(db, user_id)
                _assert_active(user, account)
            else:
                now = time.time()
                is_new = True
                cur = await db.execute(
                    "INSERT INTO users(display_name, status, register_source, created_at, updated_at) VALUES(?,?,?,?,?)",
                    ("", "active", "phone", now, now),
                )
                user_id = int(cur.lastrowid)
                await db.execute(
                    "INSERT INTO user_credentials(user_id, provider, identifier, verified_at, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (user_id, "phone", phone, now, now, now),
                )
            await db.commit()
        return await self._issue_login(user_id, "phone", phone, elder_id, family_id, ip, user_agent, is_new=is_new)

    async def bind_email(self, *, user_id: int, email: str, password: str) -> dict:
        email = _normalize_email(email)
        _validate_password(password)
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            existing = await _credential_by_identifier(db, "email", email)
            if existing and int(existing["user_id"]) != user_id:
                raise ValueError("BINDING_CONFLICT")
            current = await _credential_by_user_provider(db, user_id, "email")
            if current and current["identifier"] != email:
                raise ValueError("BINDING_CONFLICT")
            if current:
                await db.execute(
                    "UPDATE user_credentials SET identifier=?, password_hash=?, updated_at=? WHERE id=?",
                    (email, _hash_password(password), now, current["id"]),
                )
            else:
                await db.execute(
                    "INSERT INTO user_credentials(user_id, provider, identifier, password_hash, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (user_id, "email", email, _hash_password(password), now, now),
                )
            await db.commit()
        return await self.current_user(user_id)

    async def bind_phone(self, *, user_id: int, phone: str, code: str) -> dict:
        phone = _normalize_phone(phone)
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            await self._verify_otp(db, "sms", "bind", phone, code)
            existing = await _credential_by_identifier(db, "phone", phone)
            if existing and int(existing["user_id"]) != user_id:
                raise ValueError("BINDING_CONFLICT")
            current = await _credential_by_user_provider(db, user_id, "phone")
            if current and current["identifier"] != phone:
                raise ValueError("BINDING_CONFLICT")
            if current:
                await db.execute(
                    "UPDATE user_credentials SET identifier=?, verified_at=?, updated_at=? WHERE id=?",
                    (phone, now, now, current["id"]),
                )
            else:
                await db.execute(
                    "INSERT INTO user_credentials(user_id, provider, identifier, verified_at, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (user_id, "phone", phone, now, now, now),
                )
            await db.commit()
        return await self.current_user(user_id)

    async def forgot_password(self, *, email: str, ip: str = "") -> dict:
        email = _normalize_email(email)
        token = secrets.token_urlsafe(32)
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            account = await _credential_by_identifier(db, "email", email)
            if account:
                await db.execute(
                    "INSERT INTO password_reset_tokens(user_id, token_hash, expires_at, ip, created_at) VALUES(?,?,?,?,?)",
                    (account["user_id"], _hash_secret(token), now + _RESET_TTL, ip, now),
                )
                await db.commit()
        result = {"message": "如果邮箱存在，重置链接已发送", "expiresIn": _RESET_TTL}
        if os.getenv("AUTH_HIDE_DEBUG_CODE", "0") != "1":
            result["debug_token"] = token
        return result

    async def reset_password(self, *, token: str, new_password: str) -> None:
        _validate_password(new_password)
        now = time.time()
        token_hash = _hash_secret(token)
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM password_reset_tokens WHERE token_hash=? AND consumed_at IS NULL ORDER BY created_at DESC LIMIT 1",
                (token_hash,),
            )
            row = await cur.fetchone()
            if not row or float(row["expires_at"]) < now:
                raise ValueError("TOKEN_EXPIRED")
            account = await _credential_by_user_provider(db, int(row["user_id"]), "email")
            if not account:
                raise ValueError("INVALID_CREDENTIALS")
            await db.execute(
                "UPDATE user_credentials SET password_hash=?, failed_login_count=0, locked_until=NULL, updated_at=? WHERE id=?",
                (_hash_password(new_password), now, account["id"]),
            )
            await db.execute("UPDATE password_reset_tokens SET consumed_at=? WHERE id=?", (now, row["id"]))
            await db.execute("UPDATE refresh_tokens SET revoked_at=COALESCE(revoked_at, ?) WHERE user_id=?", (now, row["user_id"]))
            await db.commit()

    async def current_user(self, user_id: int) -> dict:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            user = await _user_by_id(db, user_id)
            if not user:
                raise ValueError("NOT_FOUND")
            cur = await db.execute(
                "SELECT provider, identifier, verified_at, status FROM user_credentials "
                "WHERE user_id=? AND deleted_at IS NULL",
                (user_id,),
            )
            accounts = [dict(r) for r in await cur.fetchall()]
        email = next((a for a in accounts if a["provider"] == "email"), None)
        phone = next((a for a in accounts if a["provider"] == "phone"), None)
        return {
            "id": user["id"],
            "display_name": user["display_name"],
            "status": user["status"],
            "register_source": user["register_source"],
            "email_bound": bool(email),
            "phone_bound": bool(phone),
            "email_masked": _mask_email(email["identifier"]) if email else "",
            "phone_masked": _mask_phone(phone["identifier"]) if phone else "",
            "created_at": user["created_at"],
            "last_login_at": user["last_login_at"],
        }

    async def refresh(self, refresh_token: str, *, ip: str = "", user_agent: str = "") -> dict:
        payload = _decode_token(refresh_token, self._secret)
        if not payload or payload.get("typ") != "refresh":
            raise ValueError("TOKEN_EXPIRED")
        now = time.time()
        jti = str(payload.get("jti") or "")
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM refresh_tokens WHERE id=?", (jti,))
            row = await cur.fetchone()
            if not row or row["revoked_at"] or float(row["expires_at"]) < now:
                raise ValueError("TOKEN_EXPIRED")
            if not hmac.compare_digest(row["token_hash"], _hash_secret(refresh_token)):
                raise ValueError("TOKEN_EXPIRED")
            new_tokens = self._make_tokens(int(row["user_id"]), str(payload.get("role", "parent")), str(payload.get("elder_id", "elder-001")))
            await db.execute("UPDATE refresh_tokens SET revoked_at=?, replaced_by=? WHERE id=?", (now, new_tokens["refresh_jti"], jti))
            await self._store_refresh(db, int(row["user_id"]), new_tokens, ip, user_agent)
            await db.commit()
        user = await self.current_user(int(row["user_id"]))
        return {"user": user, "accessToken": new_tokens["access"], "refreshToken": new_tokens["refresh"]}

    async def logout(self, *, refresh_token: str = "", user_id: Optional[int] = None, all_devices: bool = False) -> None:
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            if all_devices and user_id:
                await db.execute("UPDATE refresh_tokens SET revoked_at=COALESCE(revoked_at, ?) WHERE user_id=?", (now, user_id))
            elif refresh_token:
                payload = _decode_token(refresh_token, self._secret)
                jti = str((payload or {}).get("jti") or "")
                if jti:
                    await db.execute("UPDATE refresh_tokens SET revoked_at=COALESCE(revoked_at, ?) WHERE id=?", (now, jti))
            await db.commit()

    # ---- admin ----
    async def admin_users(self, *, q: str = "", status: str = "", limit: int = 50) -> list[dict]:
        args = []
        where = ["u.deleted_at IS NULL"]
        if status:
            where.append("u.status=?")
            args.append(status)
        sql = (
            "SELECT u.* FROM users u WHERE " + " AND ".join(where) +
            " ORDER BY u.created_at DESC LIMIT ?"
        )
        args.append(max(1, min(limit, 200)))
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, tuple(args))
            rows = [dict(r) for r in await cur.fetchall()]
        users = [await self.current_user(int(r["id"])) for r in rows]
        if q:
            needle = q.strip().lower()
            users = [u for u in users if needle in str(u).lower()]
        return users

    async def admin_set_user_status(self, user_id: int, status: str) -> dict:
        if status not in USER_STATUSES:
            raise ValueError("VALIDATION_ERROR")
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("UPDATE users SET status=?, updated_at=? WHERE id=?", (status, now, user_id))
            if status in ("disabled", "banned", "deleted"):
                await db.execute("UPDATE refresh_tokens SET revoked_at=COALESCE(revoked_at, ?) WHERE user_id=?", (now, user_id))
            await db.commit()
        return await self.current_user(user_id)

    async def admin_login_logs(self, *, limit: int = 100) -> list[dict]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM login_logs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 500)),),
            )
            return [dict(r) for r in await cur.fetchall()]

    async def admin_verification_codes(self, *, limit: int = 100) -> list[dict]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT id, channel, purpose, target, expires_at, consumed_at, attempts, ip, created_at "
                "FROM verification_codes ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 500)),),
            )
            rows = [dict(r) for r in await cur.fetchall()]
        for row in rows:
            row["target"] = _mask_email(row["target"]) if "@" in row["target"] else _mask_phone(row["target"])
        return rows

    async def admin_search_identity(self, identifier: str) -> Optional[dict]:
        provider = "email" if "@" in identifier else "phone"
        normalized = _normalize_email(identifier) if provider == "email" else _normalize_phone(identifier)
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            account = await _credential_by_identifier(db, provider, normalized)
        if not account:
            return None
        return await self.current_user(int(account["user_id"]))

    async def admin_bindings(self, *, user_id: Optional[int] = None, elder_id: str = "", include_deleted: bool = False) -> list[dict]:
        where = []
        args: list[object] = []
        if not include_deleted:
            where.append("b.deleted_at IS NULL")
        if user_id:
            where.append("b.user_id=?")
            args.append(user_id)
        if elder_id:
            where.append("b.elder_id=?")
            args.append(elder_id.strip())
        sql = (
            "SELECT b.*, u.display_name, u.status, "
            "MAX(CASE WHEN c.provider='email' THEN c.identifier END) AS email, "
            "MAX(CASE WHEN c.provider='phone' THEN c.identifier END) AS phone "
            "FROM user_bindings b "
            "JOIN users u ON u.id=b.user_id "
            "LEFT JOIN user_credentials c ON c.user_id=b.user_id AND c.deleted_at IS NULL "
        )
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " GROUP BY b.id ORDER BY b.created_at DESC LIMIT 500"
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, tuple(args))
            rows = [dict(r) for r in await cur.fetchall()]
        for row in rows:
            row["email_masked"] = _mask_email(row.pop("email")) if row.get("email") else ""
            row["phone_masked"] = _mask_phone(row.pop("phone")) if row.get("phone") else ""
            row["active"] = row.get("deleted_at") is None
        return rows

    async def admin_bind_user(
        self,
        *,
        user_id: int,
        elder_id: str,
        role: str = "parent",
        family_id: str = "family-default",
        source: str = "admin",
    ) -> dict:
        if role not in ROLES:
            raise ValueError("VALIDATION_ERROR")
        elder_id = (elder_id or "").strip()
        family_id = (family_id or "family-default").strip()
        if not elder_id or not family_id:
            raise ValueError("VALIDATION_ERROR")
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            user = await _user_by_id(db, user_id)
            if not user:
                raise ValueError("NOT_FOUND")
            cur = await db.execute(
                "SELECT id FROM user_bindings WHERE user_id=? AND elder_id=? AND role=?",
                (user_id, elder_id, role),
            )
            row = await cur.fetchone()
            if row:
                await db.execute(
                    "UPDATE user_bindings SET family_id=?, source=?, updated_at=?, deleted_at=NULL WHERE id=?",
                    (family_id, source, now, row["id"]),
                )
                binding_id = int(row["id"])
            else:
                cur = await db.execute(
                    "INSERT INTO user_bindings(user_id, family_id, elder_id, role, source, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (user_id, family_id, elder_id, role, source, now, now),
                )
                binding_id = int(cur.lastrowid)
            await db.commit()
        return (await self.admin_bindings(user_id=user_id, elder_id=elder_id))[0] | {"id": binding_id}

    async def admin_unbind_user(self, binding_id: int) -> dict:
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM user_bindings WHERE id=?", (binding_id,))
            row = await cur.fetchone()
            if not row:
                raise ValueError("NOT_FOUND")
            await db.execute("UPDATE user_bindings SET deleted_at=?, updated_at=? WHERE id=?", (now, now, binding_id))
            await db.commit()
        data = dict(row)
        data["deleted_at"] = now
        data["active"] = False
        return data

    async def admin_api_configs(self) -> list[dict]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM admin_api_configs ORDER BY provider ASC, is_active DESC, updated_at DESC")
            return [dict(r) for r in await cur.fetchall()]

    async def admin_create_api_config(
        self,
        *,
        provider: str,
        display_name: str,
        base_url: str = "",
        model: str = "",
        secret_ref: str = "",
        enabled: bool = True,
        activate: bool = False,
    ) -> dict:
        provider = (provider or "").strip().lower()
        display_name = (display_name or "").strip()[:80]
        if provider not in ("ark", "volc", "openai", "custom") or not display_name:
            raise ValueError("VALIDATION_ERROR")
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            if activate:
                await db.execute("UPDATE admin_api_configs SET is_active=0, updated_at=? WHERE provider=?", (now, provider))
            cur = await db.execute(
                "INSERT INTO admin_api_configs(provider, display_name, base_url, model, secret_ref, enabled, is_active, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    provider,
                    display_name,
                    (base_url or "").strip(),
                    (model or "").strip(),
                    (secret_ref or "").strip()[:120],
                    1 if enabled else 0,
                    1 if activate else 0,
                    now,
                    now,
                ),
            )
            config_id = int(cur.lastrowid)
            await db.commit()
        configs = await self.admin_api_configs()
        return next(c for c in configs if int(c["id"]) == config_id)

    async def admin_activate_api_config(self, config_id: int) -> dict:
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM admin_api_configs WHERE id=?", (config_id,))
            row = await cur.fetchone()
            if not row or not int(row["enabled"]):
                raise ValueError("VALIDATION_ERROR")
            await db.execute("UPDATE admin_api_configs SET is_active=0, updated_at=? WHERE provider=?", (now, row["provider"]))
            await db.execute("UPDATE admin_api_configs SET is_active=1, updated_at=? WHERE id=?", (now, config_id))
            await db.commit()
        configs = await self.admin_api_configs()
        return next(c for c in configs if int(c["id"]) == config_id)

    # ---- internals ----
    async def _session_from_access_token(self, token: str) -> Optional[dict]:
        payload = _decode_token(token, self._secret)
        if not payload or payload.get("typ") != "access":
            return None
        user_id = int(payload.get("sub") or 0)
        try:
            user = await self.current_user(user_id)
        except Exception:
            return None
        if user["status"] != "active":
            return None
        return {
            "token": token,
            "user_id": user_id,
            "family_id": payload.get("family_id", "family-default"),
            "elder_id": payload.get("elder_id", "elder-001"),
            "role": payload.get("role", "parent"),
            "token_type": "access",
            "expires_at": payload.get("exp"),
            "display_name": user.get("display_name") or "用户",
        }

    async def _issue_login(
        self,
        user_id: int,
        provider: str,
        identifier: str,
        elder_id: str,
        family_id: str,
        ip: str,
        user_agent: str,
        *,
        is_new: bool = False,
    ) -> dict:
        now = time.time()
        role = "parent"
        tokens = self._make_tokens(user_id, role, elder_id, family_id)
        async with aiosqlite.connect(self._db_path) as db:
            await self._ensure_user_binding(db, user_id=user_id, family_id=family_id, elder_id=elder_id, role=role, source="login")
            await self._store_refresh(db, user_id, tokens, ip, user_agent)
            await db.execute("UPDATE users SET last_login_at=?, updated_at=? WHERE id=?", (now, now, user_id))
            await self._log_login(db, user_id, provider, identifier, True, "", ip, user_agent)
            await db.commit()
        user = await self.current_user(user_id)
        return {
            "user": user,
            "accessToken": tokens["access"],
            "refreshToken": tokens["refresh"],
            "token": tokens["access"],
            "isNewUser": is_new,
            "elder_id": elder_id,
            "family_id": family_id,
        }

    def _make_tokens(self, user_id: int, role: str, elder_id: str, family_id: str = "family-default") -> dict:
        access_jti = secrets.token_urlsafe(12)
        refresh_jti = secrets.token_urlsafe(12)
        now = int(time.time())
        access = _encode_token(
            {"sub": user_id, "role": role, "elder_id": elder_id, "family_id": family_id, "typ": "access", "jti": access_jti, "iat": now, "exp": now + _ACCESS_TTL},
            self._secret,
        )
        refresh = _encode_token(
            {"sub": user_id, "role": role, "elder_id": elder_id, "family_id": family_id, "typ": "refresh", "jti": refresh_jti, "iat": now, "exp": now + _REFRESH_TTL},
            self._secret,
        )
        return {"access": access, "refresh": refresh, "refresh_jti": refresh_jti}

    async def _store_refresh(self, db: aiosqlite.Connection, user_id: int, tokens: dict, ip: str, user_agent: str) -> None:
        now = time.time()
        await db.execute(
            "INSERT INTO refresh_tokens(id, user_id, token_hash, ip, user_agent, expires_at, created_at) VALUES(?,?,?,?,?,?,?)",
            (tokens["refresh_jti"], user_id, _hash_secret(tokens["refresh"]), ip, user_agent, now + _REFRESH_TTL, now),
        )

    async def _ensure_user_binding(
        self,
        db: aiosqlite.Connection,
        *,
        user_id: int,
        family_id: str,
        elder_id: str,
        role: str,
        source: str,
    ) -> None:
        now = time.time()
        cur = await db.execute(
            "SELECT id FROM user_bindings WHERE user_id=? AND elder_id=? AND role=?",
            (user_id, elder_id, role),
        )
        row = await cur.fetchone()
        if row:
            binding_id = int(row["id"] if isinstance(row, aiosqlite.Row) else row[0])
            await db.execute(
                "UPDATE user_bindings SET family_id=?, source=?, updated_at=?, deleted_at=NULL WHERE id=?",
                (family_id, source, now, binding_id),
            )
            return
        await db.execute(
            "INSERT INTO user_bindings(user_id, family_id, elder_id, role, source, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (user_id, family_id, elder_id, role, source, now, now),
        )

    async def _binding_allowed(self, user_id: int, *, elder_id: str, role: str, required_role: str) -> bool:
        if required_role == "parent":
            allowed_roles = ("parent",)
        elif required_role == "elder":
            allowed_roles = ("parent", "elder")
        else:
            return False
        if role not in allowed_roles:
            return False
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute(
                "SELECT 1 FROM user_bindings WHERE user_id=? AND elder_id=? AND role=? AND deleted_at IS NULL LIMIT 1",
                (user_id, elder_id, role),
            )
            return await cur.fetchone() is not None

    async def _binding_allowed_for_user(self, user_id: int, *, elder_id: str, required_role: str) -> bool:
        if required_role == "parent":
            allowed_roles = ("parent",)
        elif required_role == "elder":
            allowed_roles = ("parent", "elder")
        else:
            return False
        placeholders = ",".join("?" for _ in allowed_roles)
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute(
                f"SELECT 1 FROM user_bindings WHERE user_id=? AND elder_id=? "
                f"AND role IN ({placeholders}) AND deleted_at IS NULL LIMIT 1",
                (user_id, elder_id, *allowed_roles),
            )
            return await cur.fetchone() is not None

    async def _assert_otp_send_allowed(self, db: aiosqlite.Connection, channel: str, target: str, ip: str, now: float) -> None:
        cur = await db.execute(
            "SELECT COUNT(*) FROM verification_codes WHERE channel=? AND target=? AND created_at>=?",
            (channel, target, now - 60),
        )
        if int((await cur.fetchone())[0]) > 0:
            raise ValueError("OTP_TOO_FREQUENT")
        cur = await db.execute(
            "SELECT COUNT(*) FROM verification_codes WHERE channel=? AND target=? AND created_at>=?",
            (channel, target, now - 3600),
        )
        if int((await cur.fetchone())[0]) >= 5:
            raise ValueError("OTP_TOO_FREQUENT")
        if ip:
            cur = await db.execute(
                "SELECT COUNT(*) FROM verification_codes WHERE channel=? AND ip=? AND created_at>=?",
                (channel, ip, now - 3600),
            )
            if int((await cur.fetchone())[0]) >= 30:
                raise ValueError("OTP_TOO_FREQUENT")

    async def _verify_otp(self, db: aiosqlite.Connection, channel: str, purpose: str, target: str, code: str) -> None:
        now = time.time()
        cur = await db.execute(
            "SELECT * FROM verification_codes WHERE channel=? AND purpose=? AND target=? AND consumed_at IS NULL "
            "ORDER BY created_at DESC LIMIT 1",
            (channel, purpose, target),
        )
        row = await cur.fetchone()
        if not row:
            raise ValueError("OTP_EXPIRED")
        data = dict(row)
        if float(data["expires_at"]) < now:
            raise ValueError("OTP_EXPIRED")
        if int(data["attempts"] or 0) >= 5:
            raise ValueError("OTP_INVALID")
        if not hmac.compare_digest(data["code_hash"], _hash_secret(code)):
            await db.execute("UPDATE verification_codes SET attempts=attempts+1 WHERE id=?", (data["id"],))
            raise ValueError("OTP_INVALID")
        await db.execute("UPDATE verification_codes SET consumed_at=? WHERE id=?", (now, data["id"]))

    async def _log_login(
        self,
        db: aiosqlite.Connection,
        user_id: Optional[int],
        provider: str,
        identifier: str,
        success: bool,
        fail_reason: str,
        ip: str,
        user_agent: str,
    ) -> None:
        masked = _mask_email(identifier) if provider == "email" else _mask_phone(identifier)
        await db.execute(
            "INSERT INTO login_logs(user_id, provider, identifier_masked, success, fail_reason, ip, user_agent, created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (user_id, provider, masked, 1 if success else 0, fail_reason, ip, user_agent, time.time()),
        )


async def _credential_by_identifier(db: aiosqlite.Connection, provider: str, identifier: str) -> Optional[dict]:
    cur = await db.execute(
        "SELECT * FROM user_credentials WHERE provider=? AND identifier=? AND deleted_at IS NULL",
        (provider, identifier),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _credential_by_user_provider(db: aiosqlite.Connection, user_id: int, provider: str) -> Optional[dict]:
    cur = await db.execute(
        "SELECT * FROM user_credentials WHERE user_id=? AND provider=? AND deleted_at IS NULL",
        (user_id, provider),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _user_by_id(db: aiosqlite.Connection, user_id: int) -> Optional[dict]:
    cur = await db.execute("SELECT * FROM users WHERE id=? AND deleted_at IS NULL", (user_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


def _assert_active(user: Optional[dict], account: Optional[dict]) -> None:
    if not user or not account:
        raise ValueError("INVALID_CREDENTIALS")
    if user["status"] == "disabled":
        raise ValueError("ACCOUNT_DISABLED")
    if user["status"] == "banned":
        raise ValueError("ACCOUNT_BANNED")
    if account["status"] != "active":
        raise ValueError("ACCOUNT_DISABLED")


def _normalize_email(email: str) -> str:
    value = (email or "").strip().lower()
    if not _EMAIL_RE.match(value):
        raise ValueError("VALIDATION_ERROR")
    return value


def _normalize_phone(phone: str) -> str:
    raw = re.sub(r"[\s\-()]", "", phone or "")
    if raw.startswith("00"):
        raw = "+" + raw[2:]
    if raw.startswith("1") and len(raw) == 11:
        raw = "+86" + raw
    if not raw.startswith("+"):
        raw = "+" + raw
    if not _PHONE_RE.match(raw):
        raise ValueError("VALIDATION_ERROR")
    return raw


def _validate_password(password: str) -> None:
    if len(password or "") < 8:
        raise ValueError("PASSWORD_WEAK")


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PWD_ITERS)
    return "$".join(
        [
            _PWD_SCHEME,
            str(_PWD_ITERS),
            _b64(salt),
            _b64(digest),
        ]
    )


def _verify_password(stored: str, password: str) -> bool:
    try:
        scheme, iters, salt_b64, digest_b64 = stored.split("$", 3)
        if scheme != _PWD_SCHEME:
            return False
        salt = _b64decode(salt_b64)
        expected = _b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _hash_secret(value: str) -> str:
    return hmac.new(os.getenv("AUTH_TOKEN_SECRET", "xiaonuan-dev-auth-secret").encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def _encode_token(payload: dict, secret: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    h = _b64(json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    p = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), f"{h}.{p}".encode("utf-8"), hashlib.sha256).digest()
    return f"{h}.{p}.{_b64(sig)}"


def _decode_token(token: str, secret: str) -> Optional[dict]:
    try:
        h, p, sig = token.split(".", 2)
        expected = _b64(hmac.new(secret.encode("utf-8"), f"{h}.{p}".encode("utf-8"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64decode(p).decode("utf-8"))
        if float(payload.get("exp", 0)) < time.time():
            return None
        return payload
    except Exception:
        return None


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _mask_email(email: str) -> str:
    if not email or "@" not in email:
        return ""
    name, domain = email.split("@", 1)
    return f"{name[:1]}***@{domain}"


def _mask_phone(phone: str) -> str:
    if not phone:
        return ""
    return phone[:3] + "****" + phone[-4:]
