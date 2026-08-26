"""Offline contract test for the hosted Supabase Auth boundary.

No Supabase project or network is required; only the adapter contract is faked.
Run: .venv/bin/python -m backend.scripts.test_supabase_auth
"""
from __future__ import annotations

import asyncio
import os
import tempfile


async def main() -> None:
    import httpx

    from .. import config as cfg_mod

    tmp_db = os.path.join(tempfile.gettempdir(), "supabase_auth_test.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    orig_load = cfg_mod.load_config

    def _patched_load():
        c = orig_load()
        object.__setattr__(c, "db_path", tmp_db)
        object.__setattr__(c, "auth_provider", "supabase")
        object.__setattr__(c, "auth_required", True)
        object.__setattr__(c, "supabase_url", "https://project.example.supabase.co")
        object.__setattr__(c, "supabase_publishable_key", "sb_publishable_test")
        return c

    cfg_mod.load_config = _patched_load

    from .. import server as srv

    remote_user = {
        "id": "00000000-0000-4000-8000-000000000001",
        "email": "hosted@example.com",
        "user_metadata": {"display_name": "托管家人"},
    }

    async def sign_up(**_kwargs):
        return {"user": remote_user}

    async def sign_in(**_kwargs):
        return {
            "user": remote_user | {"email_confirmed_at": "2026-07-14T00:00:00Z"},
            "access_token": "user-access-token",
            "refresh_token": "user-refresh-token",
            "expires_in": 3600,
        }

    async def verify(token: str):
        if token not in {"user-access-token", "admin-access-token"}:
            return None
        return {
            "sub": remote_user["id"],
            "email": remote_user["email"],
            "user_metadata": remote_user["user_metadata"],
            "app_metadata": {"system_role": "admin"} if token == "admin-access-token" else {},
            "role": "authenticated",
            "exp": 2_000_000_000,
        }

    srv._supabase_auth.sign_up = sign_up
    srv._supabase_auth.sign_in = sign_in
    srv._supabase_auth.verify_access_token = verify

    transport = httpx.ASGITransport(app=srv.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with srv.app.router.lifespan_context(srv.app):
            response = await client.get("/api/auth/config")
            assert response.json()["data"] == {
                "provider": "supabase",
                "emailConfirmation": True,
                "phoneEnabled": False,
            }

            response = await client.post(
                "/api/auth/register/email",
                json={"email": remote_user["email"], "password": "Passw0rd!", "displayName": "托管家人"},
            )
            assert response.status_code == 200, response.text
            registered = response.json()["data"]
            assert registered["emailConfirmationRequired"] is True
            assert not registered["accessToken"]

            response = await client.post(
                "/api/auth/login/email",
                json={"email": remote_user["email"], "password": "Passw0rd!", "elderId": "forged-elder"},
            )
            assert response.status_code == 200, response.text
            access = response.json()["data"]["accessToken"]

            response = await client.get("/api/me", headers={"Authorization": f"Bearer {access}"})
            assert response.status_code == 200, response.text
            user_id = response.json()["data"]["id"]

            # A client-supplied elderId must not create a business authorization binding.
            response = await client.get(
                "/api/parent/forged-elder/key_facts",
                headers={"Authorization": f"Bearer {access}"},
            )
            assert response.status_code == 401, response.text
            response = await client.get(
                "/api/parent/forged-elder/key_facts?family_token=demo-family-token"
            )
            assert response.status_code == 401, response.text

            await srv._account_store.admin_bind_user(
                user_id=user_id,
                elder_id="elder-approved",
                family_id="family-approved",
                role="parent",
            )
            response = await client.get(
                "/api/parent/elder-approved/key_facts",
                headers={"Authorization": f"Bearer {access}"},
            )
            assert response.status_code == 200, response.text

            response = await client.get("/api/admin/users", headers={"Authorization": f"Bearer {access}"})
            assert response.status_code == 403, response.text
            response = await client.get(
                "/api/admin/users", headers={"Authorization": "Bearer admin-access-token"}
            )
            assert response.status_code == 200, response.text

    print("[PASS] Supabase Auth 托管边界离线契约测试通过")


if __name__ == "__main__":
    asyncio.run(main())
