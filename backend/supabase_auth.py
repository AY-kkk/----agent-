"""Small, stateless Supabase Auth adapter for the FastAPI boundary.

The publishable key is intentionally the only Supabase key used here. Business
authorization remains local to FastAPI; this adapter only delegates identity
proof, password flows, and session rotation to hosted Supabase Auth.
"""
from __future__ import annotations

import time
from typing import Any

import httpx
import jwt


class SupabaseAuthError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 400, code: str = "AUTH_ERROR") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class SupabaseAuthClient:
    def __init__(self, url: str, publishable_key: str, redirect_url: str = "") -> None:
        self.url = (url or "").rstrip("/")
        self.publishable_key = (publishable_key or "").strip()
        self.redirect_url = (redirect_url or "").strip()
        self._jwks: dict[str, Any] | None = None
        self._jwks_loaded_at = 0.0

    @property
    def ready(self) -> bool:
        return bool(self.url and self.publishable_key)

    async def sign_up(self, *, email: str, password: str, display_name: str = "") -> dict:
        payload: dict[str, Any] = {
            "email": email,
            "password": password,
            "data": {"display_name": display_name.strip()[:80]},
        }
        params = {"redirect_to": self.redirect_url} if self.redirect_url else None
        return await self._request("POST", "/auth/v1/signup", json=payload, params=params)

    async def sign_in(self, *, email: str, password: str) -> dict:
        return await self._request(
            "POST",
            "/auth/v1/token",
            params={"grant_type": "password"},
            json={"email": email, "password": password},
        )

    async def refresh(self, refresh_token: str) -> dict:
        return await self._request(
            "POST",
            "/auth/v1/token",
            params={"grant_type": "refresh_token"},
            json={"refresh_token": refresh_token},
        )

    async def recover(self, email: str) -> None:
        params = {"redirect_to": self.redirect_url} if self.redirect_url else None
        await self._request("POST", "/auth/v1/recover", params=params, json={"email": email})

    async def update_password(self, access_token: str, new_password: str) -> None:
        await self._request(
            "PUT",
            "/auth/v1/user",
            access_token=access_token,
            json={"password": new_password},
        )

    async def logout(self, access_token: str, *, all_devices: bool = False) -> None:
        scope = "global" if all_devices else "local"
        await self._request("POST", "/auth/v1/logout", params={"scope": scope}, access_token=access_token)

    async def verify_access_token(self, token: str) -> dict | None:
        """Verify asymmetric JWTs locally; safely fall back to Auth /user for legacy HS256."""
        if not token or not self.ready:
            return None
        try:
            header = jwt.get_unverified_header(token)
            alg = str(header.get("alg") or "")
            kid = str(header.get("kid") or "")
            if alg in {"RS256", "ES256"} and kid:
                jwks = await self._get_jwks()
                jwk = next((item for item in jwks.get("keys", []) if item.get("kid") == kid), None)
                if jwk is None:
                    self._jwks = None
                    jwks = await self._get_jwks()
                    jwk = next((item for item in jwks.get("keys", []) if item.get("kid") == kid), None)
                if jwk is None:
                    return None
                key = jwt.PyJWK.from_dict(jwk).key
                return jwt.decode(
                    token,
                    key=key,
                    algorithms=[alg],
                    audience="authenticated",
                    issuer=f"{self.url}/auth/v1",
                )
            user = await self._request("GET", "/auth/v1/user", access_token=token)
            if not user.get("id"):
                return None
            return {
                "sub": user["id"],
                "email": user.get("email", ""),
                "phone": user.get("phone", ""),
                "user_metadata": user.get("user_metadata") or {},
                "app_metadata": user.get("app_metadata") or {},
                "role": "authenticated",
            }
        except (SupabaseAuthError, jwt.PyJWTError, httpx.HTTPError, ValueError):
            return None

    async def _get_jwks(self) -> dict:
        now = time.time()
        if self._jwks is not None and now - self._jwks_loaded_at < 600:
            return self._jwks
        self._jwks = await self._request("GET", "/auth/v1/.well-known/jwks.json")
        self._jwks_loaded_at = now
        return self._jwks

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict | None = None,
        access_token: str = "",
    ) -> dict:
        if not self.ready:
            raise SupabaseAuthError("未配置 Supabase Auth", status_code=503, code="AUTH_NOT_CONFIGURED")
        headers = {"apikey": self.publishable_key, "Content-Type": "application/json"}
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.request(
                    method,
                    f"{self.url}{path}",
                    headers=headers,
                    json=json,
                    params=params,
                )
        except httpx.HTTPError as exc:
            raise SupabaseAuthError(
                "暂时无法连接认证服务",
                status_code=503,
                code="AUTH_UPSTREAM_UNAVAILABLE",
            ) from exc
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {}
        if response.is_error:
            message = (
                data.get("msg")
                or data.get("message")
                or data.get("error_description")
                or data.get("error")
                or "Supabase Auth 请求失败"
            )
            raise SupabaseAuthError(
                str(message),
                status_code=response.status_code,
                code=str(data.get("error_code") or data.get("code") or "AUTH_ERROR"),
            )
        return data
