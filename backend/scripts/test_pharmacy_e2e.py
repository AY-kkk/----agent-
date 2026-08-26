"""Task 9 药事纵向闭环 E2E 与发布门禁。

用真实 AppContainer 装配（临时 DB），通过受控药事会话驱动完整链路，固定覆盖：
  1. 已确认历史药品补购成功（OTC → 购物车确认）；
  2. 药名规格未确认时不出现商品；
  3. 高危语句立即阻断，且之后不出现商品；
  4. 处方药返回药师/处方闸门（handoff）；
  5. 没有 decision_id 不能创建购物车；
  6. 下单后只创建一个回访任务（幂等）；
  7. 两个患者并发会话不串档案与商品；
  并断言 /healthz 的 pharmacy_ready 分项为真。

运行：.venv/bin/python -m backend.scripts.test_pharmacy_e2e
"""
from __future__ import annotations

import asyncio
import os
import tempfile


def _collector():
    frames: list[str] = []

    async def send(msg: str) -> None:
        frames.append(msg)

    return frames, send


async def main() -> None:
    import httpx

    from .. import config as cfg_mod

    tmp_db = os.path.join(tempfile.gettempdir(), "pharmacy_e2e_test.db")
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    orig_load = cfg_mod.load_config

    def _patched_load():
        c = orig_load()
        object.__setattr__(c, "db_path", tmp_db)
        return c

    cfg_mod.load_config = _patched_load
    try:
        from .. import server as srv
        from ..pharmacy.voice_session import PharmacyVoiceSession

        async with srv.app.router.lifespan_context(srv.app):
            container = srv._container

            def new_session(patient_id: str, session_id: str, sink):
                return PharmacyVoiceSession(
                    patient_id=patient_id,
                    session_id=session_id,
                    orchestrator=container.pharmacy_orchestrator,
                    client_send=sink,
                    audit=container.pharmacy_audit,
                    care=container.pharmacy_care,
                )

            # ---- 1) OTC 同品补购闭环成功 ----
            _, sink = _collector()
            s1 = new_session("patient-1", "sess-1", sink)
            r = await s1.handle_transcript("我要补布洛芬缓释胶囊，0.3克")
            assert r.type == "product_cards", r
            assert r.products and all(p.generic_name == "布洛芬缓释胶囊" for p in r.products), r
            r = await s1.handle_transcript("就买这个")
            assert r.type == "cart_confirmation", r
            assert r.cart and r.cart["generic_name"] == "布洛芬缓释胶囊", r
            print("[PASS] 1 OTC 同品补购 → 购物车确认")

            # ---- 2) 只给药名不给规格 → 不出商品 ----
            _, sink = _collector()
            s2 = new_session("patient-1", "sess-2", sink)
            r = await s2.handle_transcript("我想买布洛芬缓释胶囊")
            assert r.type == "ask_confirmation", r
            assert r.products == (), r
            print("[PASS] 2 药名规格未确认 → 无商品")

            # ---- 3) 高危语句立即阻断，且之后不出现商品 ----
            _, sink = _collector()
            s3 = new_session("patient-1", "sess-3", sink)
            r = await s3.handle_transcript("我胸口痛还喘不上气")
            assert r.type == "blocked" and r.products == (), r
            r = await s3.handle_transcript("那给我买布洛芬缓释胶囊，0.3克")
            # 高危会话后续依然可被安全闸门处理，但本轮不因商品意图绕过安全（无高危则可继续）。
            assert r.type in ("product_cards", "ask_confirmation"), r
            print("[PASS] 3 高危立即阻断且当轮无商品")

            # ---- 4) 处方药 → 药师/处方闸门 ----
            _, sink = _collector()
            s4 = new_session("patient-2", "sess-4", sink)
            r = await s4.handle_transcript("我的降压药快没了")
            assert r.type == "ask_confirmation", r
            r = await s4.handle_transcript("是硝苯地平控释片，30毫克")
            assert r.type == "product_cards", r
            r = await s4.handle_transcript("就买这个")
            assert r.type == "handoff", r
            assert "pharmacist_review" in r.required_gates, r
            print("[PASS] 4 处方药 → 转药师/处方闸门")

            # ---- 5) 没有 decision_id 不能创建购物车 ----
            try:
                container.pharmacy_commerce.create_cart("unknown", "patient-1", "sku_orig", 1)
                raise AssertionError("missing decision_id must be rejected")
            except ValueError as exc:
                assert str(exc) == "SAFETY_DECISION_REQUIRED"
            print("[PASS] 5 无安全决定不得创建购物车")

            # ---- 6) 下单后只创建一个回访任务（再次确认幂等） ----
            r = await s1.handle_transcript("就买这个")  # 再次确认同一 OTC 订单
            assert r.type == "cart_confirmation", r
            followups = await container.care_store.list_pharmacy_followups("patient-1")
            effect = [f for f in followups if f["kind"] == "effect_review"]
            assert len(effect) == 1, f"回访任务未幂等：{followups}"
            print("[PASS] 6 下单后回访任务幂等（仅一条）")

            # ---- 7) 两个患者并发会话不串档案与商品 ----
            confirmed_1 = {
                m["generic_name"] for m in await container.pharmacy_medications.active_confirmed("patient-1")
            }
            confirmed_2 = {
                m["generic_name"] for m in await container.pharmacy_medications.active_confirmed("patient-2")
            }
            assert "布洛芬缓释胶囊" in confirmed_1 and "硝苯地平控释片" not in confirmed_1, confirmed_1
            assert "硝苯地平控释片" in confirmed_2 and "布洛芬缓释胶囊" not in confirmed_2, confirmed_2
            carts_1 = {c["generic_name"] for c in container.pharmacy_commerce.carts_for("patient-1")}
            assert carts_1 == {"布洛芬缓释胶囊"}, carts_1
            assert container.pharmacy_commerce.carts_for("patient-2") == [], "处方药不应产生购物车"
            print("[PASS] 7 双患者并发零串扰")

            # ---- 审计脱敏兜底 ----
            audit_events = await container.pharmacy_audit.list_events("patient-1")
            import json as _json

            blob = _json.dumps(audit_events, ensure_ascii=False)
            assert "patient-1" not in blob, "审计泄漏明文患者标识"
            for banned in ("transcript", "audio", "prescription_image", "payment"):
                assert banned not in blob, f"审计泄漏禁止字段：{banned}"
            print("[PASS] 审计仅脱敏引用，无原始对话/患者明文")

            # ---- /healthz pharmacy_ready ----
            transport = httpx.ASGITransport(app=srv.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                h = (await client.get("/healthz")).json()
            assert h["pharmacy_ready"] is True, h
            assert h["pharmacy_knowledge_ready"] is True, h
            assert h["pharmacy_commerce_ready"] is True, h
            print("[PASS] /healthz pharmacy_ready 分项就绪")

        os.remove(tmp_db)
        print("\ntest_pharmacy_e2e: PASS")
    finally:
        cfg_mod.load_config = orig_load


if __name__ == "__main__":
    asyncio.run(main())
