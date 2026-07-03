"""Production-shaped account auth smoke tests.

Run: .venv/bin/python -m backend.scripts.test_account_auth
"""
from __future__ import annotations

import asyncio
import os
import tempfile


async def main() -> None:
    import httpx

    from .. import config as cfg_mod

    tmp_db = os.path.join(tempfile.gettempdir(), "account_auth_test.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    orig_load = cfg_mod.load_config

    def _patched_load():
        c = orig_load()
        object.__setattr__(c, "db_path", tmp_db)
        object.__setattr__(c, "auth_required", True)
        object.__setattr__(c, "family_api_token", "family-test-token")
        return c

    cfg_mod.load_config = _patched_load

    from .. import server as srv

    transport = httpx.ASGITransport(app=srv.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with srv.app.router.lifespan_context(srv.app):
            r = await client.post(
                "/api/auth/register/email",
                json={
                    "email": "user@example.com",
                    "password": "Passw0rd!",
                    "displayName": "测试家人",
                    "elderId": "elder-auth",
                },
            )
            assert r.status_code == 200, r.text
            data = r.json()["data"]
            access = data["accessToken"]
            refresh = data["refreshToken"]
            assert data["user"]["email_bound"], data

            r = await client.post(
                "/api/auth/login/email",
                json={"email": "user@example.com", "password": "wrong-password"},
            )
            assert r.status_code == 401, r.text

            r = await client.post(
                "/api/auth/login/email",
                json={"email": "user@example.com", "password": "Passw0rd!", "elderId": "elder-auth"},
            )
            assert r.status_code == 200, r.text

            r = await client.get("/api/me", headers={"Authorization": f"Bearer {access}"})
            assert r.status_code == 200 and r.json()["data"]["email_bound"], r.text
            r = await client.get("/api/parent/elder-auth/key_facts", headers={"Authorization": f"Bearer {access}"})
            assert r.status_code == 200, r.text

            r = await client.post("/api/auth/otp/sms/send", json={"phone": "13800138000", "purpose": "login"})
            assert r.status_code == 200, r.text
            code = r.json()["data"]["debug_code"]
            r = await client.post(
                "/api/auth/login/phone-otp",
                json={"phone": "13800138000", "code": code, "elderId": "elder-auth"},
            )
            assert r.status_code == 200 and r.json()["data"]["isNewUser"], r.text

            r = await client.post("/api/auth/otp/sms/send", json={"phone": "13900139000", "purpose": "bind"})
            assert r.status_code == 200, r.text
            bind_code = r.json()["data"]["debug_code"]
            r = await client.post(
                "/api/me/bind/phone",
                headers={"Authorization": f"Bearer {access}"},
                json={"phone": "13900139000", "code": bind_code},
            )
            assert r.status_code == 200 and r.json()["data"]["phone_bound"], r.text

            r = await client.post("/api/auth/token/refresh", json={"refreshToken": refresh})
            assert r.status_code == 200 and r.json()["data"]["accessToken"], r.text
            new_access = r.json()["data"]["accessToken"]

            r = await client.get("/api/admin/users", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200 and len(r.json()["data"]["items"]) >= 2, r.text
            r = await client.get("/api/admin/login-logs", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200 and r.json()["data"]["items"], r.text
            r = await client.get("/api/admin/verification-codes", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200 and r.json()["data"]["items"], r.text

            uid = data["user"]["id"]
            await srv._usage_store.record("elder-auth", "admin-test", "model-x", 7, 8, 15)
            r = await client.get("/api/admin/bindings", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200, r.text
            bindings = r.json()["data"]["items"]
            assert any(b["user_id"] == uid and b["elder_id"] == "elder-auth" for b in bindings), bindings
            binding_id = next(b["id"] for b in bindings if b["user_id"] == uid and b["elder_id"] == "elder-auth")

            r = await client.get(f"/api/admin/users/{uid}/data", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200, r.text
            user_data = r.json()["data"]
            assert user_data["usage"][0]["summary"]["total_tokens"] >= 15, user_data

            r = await client.delete(f"/api/admin/bindings/{binding_id}", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200, r.text
            r = await client.post(
                "/api/admin/bindings",
                headers={"Authorization": f"Bearer {new_access}"},
                json={"userId": uid, "elderId": "elder-auth", "familyId": "family-default", "role": "parent"},
            )
            assert r.status_code == 200 and r.json()["data"]["binding"]["elder_id"] == "elder-auth", r.text

            r = await client.post(
                "/api/admin/api-configs",
                headers={"Authorization": f"Bearer {new_access}"},
                json={
                    "provider": "ark",
                    "displayName": "测试 Ark",
                    "baseUrl": "https://ark.example.test/api/v3",
                    "model": "model-test",
                    "secretRef": "ARK_API_KEY",
                    "activate": True,
                },
            )
            assert r.status_code == 200 and r.json()["data"]["config"]["is_active"] == 1, r.text
            config_id = r.json()["data"]["config"]["id"]
            r = await client.post(f"/api/admin/api-configs/{config_id}/activate", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200, r.text
            r = await client.get("/api/admin/api-configs", headers={"Authorization": f"Bearer {new_access}"})
            assert r.status_code == 200 and r.json()["data"]["items"], r.text

            r = await client.patch(
                f"/api/admin/users/{uid}/status",
                headers={"Authorization": f"Bearer {new_access}"},
                json={"status": "disabled"},
            )
            assert r.status_code == 200 and r.json()["data"]["user"]["status"] == "disabled", r.text

    print("[PASS] 邮箱/手机号账号体系接口自测通过")


if __name__ == "__main__":
    asyncio.run(main())
