"""Authentication API: demo boundary plus production-shaped identity routes."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..account import AccountStore
from ..supabase_auth import SupabaseAuthError

router = APIRouter(prefix="/api/auth", tags=["auth"])
me_router = APIRouter(prefix="/api/me", tags=["me"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin"])

_accounts: Optional[AccountStore] = None
_usage: Any = None
_cfg: Any = None
_external_auth: Any = None


def bind(accounts: AccountStore, usage: Any = None, cfg: Any = None, external_auth: Any = None) -> None:
    global _accounts, _usage, _cfg, _external_auth
    _accounts = accounts
    _usage = usage
    _cfg = cfg
    _external_auth = external_auth


class LoginIn(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=40)
    role: str = Field(..., description="parent/elder")
    elder_id: str = Field("elder-001", min_length=1, max_length=80)
    family_id: str = Field("family-default", min_length=1, max_length=80)


class EmailRegisterIn(BaseModel):
    email: str = Field(..., max_length=320)
    password: str = Field(..., min_length=8, max_length=128)
    displayName: str = Field("", max_length=80)
    elderId: str = Field("elder-001", max_length=80)
    familyId: str = Field("family-default", max_length=80)


class EmailLoginIn(BaseModel):
    email: str = Field(..., max_length=320)
    password: str = Field(..., min_length=1, max_length=128)
    elderId: str = Field("elder-001", max_length=80)
    familyId: str = Field("family-default", max_length=80)


class SendSmsIn(BaseModel):
    phone: str = Field(..., max_length=30)
    purpose: str = Field("login", max_length=40)


class PhoneOtpLoginIn(BaseModel):
    phone: str = Field(..., max_length=30)
    code: str = Field(..., min_length=4, max_length=8)
    elderId: str = Field("elder-001", max_length=80)
    familyId: str = Field("family-default", max_length=80)


class BindEmailIn(BaseModel):
    email: str = Field(..., max_length=320)
    password: str = Field(..., min_length=8, max_length=128)


class BindPhoneIn(BaseModel):
    phone: str = Field(..., max_length=30)
    code: str = Field(..., min_length=4, max_length=8)


class ForgotPasswordIn(BaseModel):
    email: str = Field(..., max_length=320)


class ResetPasswordIn(BaseModel):
    token: str = Field(..., min_length=10, max_length=4096)
    newPassword: str = Field(..., min_length=8, max_length=128)


class RefreshIn(BaseModel):
    refreshToken: str = Field(..., min_length=10)


class LogoutIn(BaseModel):
    refreshToken: str = Field("", max_length=4096)
    allDevices: bool = False


class StatusIn(BaseModel):
    status: str = Field(..., description="active/disabled/banned/deleted")


class SearchIdentityIn(BaseModel):
    identifier: str = Field(..., max_length=320)


class AdminBindingIn(BaseModel):
    userId: int = Field(..., ge=1)
    elderId: str = Field(..., min_length=1, max_length=80)
    familyId: str = Field("family-default", min_length=1, max_length=80)
    role: str = Field("parent", max_length=20)


class AdminApiConfigIn(BaseModel):
    provider: str = Field("ark", max_length=40)
    displayName: str = Field(..., min_length=1, max_length=80)
    baseUrl: str = Field("", max_length=300)
    model: str = Field("", max_length=160)
    secretRef: str = Field("", max_length=120)
    enabled: bool = True
    activate: bool = False


def _require_accounts() -> AccountStore:
    if _accounts is None:
        raise HTTPException(status_code=404, detail="账号服务未启用")
    return _accounts


def _using_supabase() -> bool:
    return getattr(_cfg, "auth_provider", "local") == "supabase"


def _raise_external(exc: SupabaseAuthError) -> None:
    message = str(exc)
    lowered = message.lower()
    if "invalid login" in lowered or "invalid credentials" in lowered:
        message = "邮箱或密码错误"
    elif "email not confirmed" in lowered:
        message = "请先前往邮箱完成验证"
    elif "already registered" in lowered or "already been registered" in lowered:
        message = "该邮箱已注册"
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": message},
    )


async def _supabase_result(data: dict, *, display_name: str = "", is_new: bool = False) -> dict:
    remote_user = data.get("user") or {}
    subject = str(remote_user.get("id") or "")
    if not subject:
        raise HTTPException(status_code=502, detail={"code": "AUTH_RESPONSE_INVALID", "message": "认证服务返回异常"})
    access_token = str(data.get("access_token") or "")
    # Confirm Email 开启时注册响应没有 session。暂不在业务库建档，
    # 避免 Supabase 的防邮箱枚举伪用户响应产生幽灵账号。首次真实登录时再同步。
    user = {}
    if access_token:
        metadata = remote_user.get("user_metadata") or {}
        user = await _require_accounts().sync_external_user(
            provider="supabase",
            subject=subject,
            email=str(remote_user.get("email") or ""),
            display_name=display_name or str(metadata.get("display_name") or metadata.get("name") or ""),
            email_verified=bool(remote_user.get("email_confirmed_at")),
        )
    return {
        "user": user,
        "accessToken": access_token,
        "refreshToken": str(data.get("refresh_token") or ""),
        "token": access_token,
        "expiresIn": data.get("expires_in"),
        "isNewUser": is_new,
        "emailConfirmationRequired": not bool(access_token),
        "onboardingRequired": True,
    }


def _runtime_config_snapshot() -> dict:
    if _cfg is None:
        return {}
    ark_enabled = False
    volc_ready = False
    try:
        ark_enabled = bool(_cfg.ark.enabled)
    except Exception:
        ark_enabled = False
    try:
        volc_ready = bool(_cfg.volc.app_id and _cfg.volc.access_token)
    except Exception:
        volc_ready = False
    return {
        "engine": getattr(_cfg, "engine", ""),
        "auth_required": bool(getattr(_cfg, "auth_required", False)),
        "ark": {
            "enabled": ark_enabled,
            "base_url": getattr(getattr(_cfg, "ark", None), "base_url", ""),
            "text_model": getattr(getattr(_cfg, "ark", None), "text_model", ""),
            "price_per_mtoken": getattr(_cfg, "ark_price_per_mtoken", 0),
        },
        "volc": {
            "ready": volc_ready,
            "model_version": getattr(getattr(_cfg, "volc", None), "model_version", ""),
            "speaker": getattr(getattr(_cfg, "volc", None), "speaker", ""),
        },
    }


def _ctx(request: Request) -> dict:
    return {
        "ip": request.client.host if request.client else "",
        "user_agent": request.headers.get("user-agent", ""),
    }


def _ok(data: dict | None = None) -> dict:
    return {"code": "OK", "message": "ok", "data": data or {}}


def _raise(exc: Exception) -> None:
    code = str(exc)
    status = {
        "EMAIL_EXISTS": 409,
        "PHONE_EXISTS": 409,
        "OTP_INVALID": 400,
        "OTP_EXPIRED": 400,
        "OTP_TOO_FREQUENT": 429,
        "ACCOUNT_DISABLED": 403,
        "ACCOUNT_BANNED": 403,
        "ACCOUNT_LOCKED": 403,
        "BINDING_CONFLICT": 409,
        "INVALID_CREDENTIALS": 401,
        "TOKEN_EXPIRED": 401,
        "PASSWORD_WEAK": 400,
        "VALIDATION_ERROR": 400,
        "NOT_FOUND": 404,
    }.get(code, 400)
    raise HTTPException(status_code=status, detail={"code": code, "message": _message(code)})


def _message(code: str) -> str:
    return {
        "EMAIL_EXISTS": "邮箱已存在",
        "PHONE_EXISTS": "手机号已存在",
        "OTP_INVALID": "验证码错误",
        "OTP_EXPIRED": "验证码已过期",
        "OTP_TOO_FREQUENT": "验证码发送过于频繁",
        "ACCOUNT_DISABLED": "账号已禁用",
        "ACCOUNT_BANNED": "账号已封禁",
        "ACCOUNT_LOCKED": "账号临时锁定",
        "BINDING_CONFLICT": "账号绑定冲突",
        "INVALID_CREDENTIALS": "账号或密码错误",
        "TOKEN_EXPIRED": "登录态已过期",
        "PASSWORD_WEAK": "密码强度不足",
        "VALIDATION_ERROR": "参数错误",
        "NOT_FOUND": "资源不存在",
    }.get(code, "请求失败")


async def _current_session(authorization: str = Header("")) -> dict:
    token = authorization.replace("Bearer ", "").strip()
    session = await _require_accounts().session(token)
    if not session:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "未登录"})
    return session


@router.post("/login")
async def login(body: LoginIn) -> dict:
    if _using_supabase():
        raise HTTPException(status_code=404, detail="Supabase 模式不提供演示登录")
    try:
        return {"ok": True, **await _require_accounts().login_demo(**body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/me")
async def legacy_me(authorization: str = Header("")) -> dict:
    token = authorization.replace("Bearer ", "").strip()
    session = await _require_accounts().session(token)
    if not session:
        raise HTTPException(status_code=401, detail="未登录")
    return {"ok": True, "session": session}


@router.get("/config")
async def auth_config() -> dict:
    return _ok(
        {
            "provider": "supabase" if _using_supabase() else "local",
            "emailConfirmation": _using_supabase(),
            "phoneEnabled": not _using_supabase(),
        }
    )


@router.post("/register/email")
async def register_email(body: EmailRegisterIn, request: Request) -> dict:
    try:
        if _using_supabase():
            remote = await _external_auth.sign_up(
                email=body.email,
                password=body.password,
                display_name=body.displayName,
            )
            return _ok(await _supabase_result(remote, display_name=body.displayName, is_new=True))
        data = await _require_accounts().register_email(
            email=body.email,
            password=body.password,
            display_name=body.displayName,
            elder_id=body.elderId,
            family_id=body.familyId,
            **_ctx(request),
        )
        return _ok(data)
    except SupabaseAuthError as exc:
        _raise_external(exc)
    except ValueError as exc:
        _raise(exc)


@router.post("/login/email")
async def login_email(body: EmailLoginIn, request: Request) -> dict:
    try:
        if _using_supabase():
            remote = await _external_auth.sign_in(email=body.email, password=body.password)
            return _ok(await _supabase_result(remote))
        data = await _require_accounts().login_email(
            email=body.email,
            password=body.password,
            elder_id=body.elderId,
            family_id=body.familyId,
            **_ctx(request),
        )
        return _ok(data)
    except SupabaseAuthError as exc:
        _raise_external(exc)
    except ValueError as exc:
        _raise(exc)


@router.post("/otp/sms/send")
async def send_sms(body: SendSmsIn, request: Request) -> dict:
    if _using_supabase():
        raise HTTPException(status_code=404, detail={"code": "PHONE_DISABLED", "message": "MVP 暂仅支持邮箱登录"})
    try:
        return _ok(await _require_accounts().send_sms_code(phone=body.phone, purpose=body.purpose, **_ctx(request)))
    except ValueError as exc:
        _raise(exc)


@router.post("/login/phone-otp")
async def login_phone_otp(body: PhoneOtpLoginIn, request: Request) -> dict:
    if _using_supabase():
        raise HTTPException(status_code=404, detail={"code": "PHONE_DISABLED", "message": "MVP 暂仅支持邮箱登录"})
    try:
        data = await _require_accounts().login_phone_otp(
            phone=body.phone,
            code=body.code,
            elder_id=body.elderId,
            family_id=body.familyId,
            **_ctx(request),
        )
        return _ok(data)
    except ValueError as exc:
        _raise(exc)


@router.post("/password/forgot")
async def forgot_password(body: ForgotPasswordIn, request: Request) -> dict:
    try:
        if _using_supabase():
            await _external_auth.recover(body.email)
            return _ok({"message": "如果邮箱存在，重置链接已发送"})
        return _ok(await _require_accounts().forgot_password(email=body.email, ip=_ctx(request)["ip"]))
    except SupabaseAuthError as exc:
        _raise_external(exc)
    except ValueError as exc:
        _raise(exc)


@router.post("/password/reset")
async def reset_password(body: ResetPasswordIn) -> dict:
    try:
        if _using_supabase():
            await _external_auth.update_password(body.token, body.newPassword)
            return _ok()
        await _require_accounts().reset_password(token=body.token, new_password=body.newPassword)
        return _ok()
    except SupabaseAuthError as exc:
        _raise_external(exc)
    except ValueError as exc:
        _raise(exc)


@router.post("/token/refresh")
async def refresh(body: RefreshIn, request: Request) -> dict:
    try:
        if _using_supabase():
            remote = await _external_auth.refresh(body.refreshToken)
            return _ok(await _supabase_result(remote))
        return _ok(await _require_accounts().refresh(body.refreshToken, **_ctx(request)))
    except SupabaseAuthError as exc:
        _raise_external(exc)
    except ValueError as exc:
        _raise(exc)


@router.post("/logout")
async def logout(body: LogoutIn, authorization: str = Header("")) -> dict:
    token = authorization.replace("Bearer ", "").strip()
    if _using_supabase():
        if token:
            try:
                await _external_auth.logout(token, all_devices=body.allDevices)
            except SupabaseAuthError as exc:
                _raise_external(exc)
        return _ok()
    sess = await _require_accounts().session(token)
    await _require_accounts().logout(
        refresh_token=body.refreshToken,
        user_id=int(sess["user_id"]) if sess else None,
        all_devices=body.allDevices,
    )
    return _ok()


@me_router.get("")
async def current_user(session: dict = Depends(_current_session)) -> dict:
    return _ok(await _require_accounts().current_user(int(session["user_id"])))


@me_router.post("/bind/email")
async def bind_email(body: BindEmailIn, session: dict = Depends(_current_session)) -> dict:
    if session.get("auth_provider") == "supabase":
        raise HTTPException(status_code=409, detail={"code": "MANAGED_IDENTITY", "message": "邮箱由 Supabase Auth 管理"})
    try:
        return _ok(await _require_accounts().bind_email(user_id=int(session["user_id"]), email=body.email, password=body.password))
    except ValueError as exc:
        _raise(exc)


@me_router.post("/bind/phone")
async def bind_phone(body: BindPhoneIn, session: dict = Depends(_current_session)) -> dict:
    try:
        return _ok(await _require_accounts().bind_phone(user_id=int(session["user_id"]), phone=body.phone, code=body.code))
    except ValueError as exc:
        _raise(exc)


@admin_router.get("/users")
async def admin_users(q: str = "", status: str = "", limit: int = Query(50, ge=1, le=200), session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    return _ok({"items": await _require_accounts().admin_users(q=q, status=status, limit=limit)})


@admin_router.get("/users/{uid}")
async def admin_user_detail(uid: int, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    return _ok({"user": await _require_accounts().current_user(uid)})


@admin_router.patch("/users/{uid}/status")
async def admin_user_status(uid: int, body: StatusIn, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    try:
        return _ok({"user": await _require_accounts().admin_set_user_status(uid, body.status)})
    except ValueError as exc:
        _raise(exc)


@admin_router.get("/login-logs")
async def admin_login_logs(limit: int = Query(100, ge=1, le=500), session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    return _ok({"items": await _require_accounts().admin_login_logs(limit=limit)})


@admin_router.get("/verification-codes")
async def admin_verification_codes(limit: int = Query(100, ge=1, le=500), session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    return _ok({"items": await _require_accounts().admin_verification_codes(limit=limit)})


@admin_router.post("/users/search-identity")
async def admin_search_identity(body: SearchIdentityIn, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    return _ok({"user": await _require_accounts().admin_search_identity(body.identifier)})


@admin_router.get("/bindings")
async def admin_bindings(
    userId: int = Query(0, ge=0),
    elderId: str = "",
    includeDeleted: bool = False,
    session: dict = Depends(_current_session),
) -> dict:
    _require_admin(session)
    return _ok(
        {
            "items": await _require_accounts().admin_bindings(
                user_id=userId or None, elder_id=elderId, include_deleted=includeDeleted
            )
        }
    )


@admin_router.post("/bindings")
async def admin_bind_user(body: AdminBindingIn, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    try:
        binding = await _require_accounts().admin_bind_user(
            user_id=body.userId,
            elder_id=body.elderId,
            family_id=body.familyId,
            role=body.role,
        )
        return _ok({"binding": binding})
    except ValueError as exc:
        _raise(exc)


@admin_router.delete("/bindings/{binding_id}")
async def admin_unbind_user(binding_id: int, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    try:
        return _ok({"binding": await _require_accounts().admin_unbind_user(binding_id)})
    except ValueError as exc:
        _raise(exc)


@admin_router.get("/users/{uid}/data")
async def admin_user_data(uid: int, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    accounts = _require_accounts()
    user = await accounts.current_user(uid)
    bindings = await accounts.admin_bindings(user_id=uid)
    usage_items = []
    if _usage is not None:
        for binding in bindings:
            elder_id = binding["elder_id"]
            summary = await _usage.summary(elder_id)
            recent = await _usage.recent(elder_id, limit=20)
            wallet = await _usage.wallet(elder_id)
            usage_items.append({"elder_id": elder_id, "summary": summary, "recent": recent, "wallet": wallet})
    return _ok({"user": user, "bindings": bindings, "usage": usage_items})


@admin_router.get("/api-configs")
async def admin_api_configs(session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    return _ok({"runtime": _runtime_config_snapshot(), "items": await _require_accounts().admin_api_configs()})


@admin_router.post("/api-configs")
async def admin_create_api_config(body: AdminApiConfigIn, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    try:
        config = await _require_accounts().admin_create_api_config(
            provider=body.provider,
            display_name=body.displayName,
            base_url=body.baseUrl,
            model=body.model,
            secret_ref=body.secretRef,
            enabled=body.enabled,
            activate=body.activate,
        )
        return _ok({"config": config})
    except ValueError as exc:
        _raise(exc)


@admin_router.post("/api-configs/{config_id}/activate")
async def admin_activate_api_config(config_id: int, session: dict = Depends(_current_session)) -> dict:
    _require_admin(session)
    try:
        return _ok({"config": await _require_accounts().admin_activate_api_config(config_id)})
    except ValueError as exc:
        _raise(exc)


def _require_admin(session: dict) -> None:
    # Supabase 模式的系统管理员必须由 app_metadata.system_role=admin 授权。
    # local 模式仍保留 parent 兼家庭管理员，用于离线演示和旧测试。
    allowed = bool(session.get("is_admin")) if session.get("auth_provider") == "supabase" else session.get("role") == "parent"
    if not allowed:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无后台权限"})
