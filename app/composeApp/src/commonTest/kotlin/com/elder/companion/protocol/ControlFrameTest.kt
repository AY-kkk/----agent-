package com.elder.companion.protocol

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.assertIs

/**
 * 控制帧契约单测（R5）：KMP 端 ControlFrame 必须与 docs/protocol.md 一致。
 *
 * 覆盖 docs/protocol.md §4 全部下行 type（barge_in/text/status）+ 未知帧降级，
 * 以及 §3 上行 hangup 编码。任一处与文档/后端漂移即失败。
 *
 * 注：本测试随 `gradle :composeApp:testDebugUnitTest` 在 CI 运行（见 native-build.yml）。
 */
class ControlFrameTest {

    @Test
    fun parse_barge_in() {
        assertIs<ServerFrame.BargeIn>(ControlFrame.parse("""{"type":"barge_in"}"""))
    }

    @Test
    fun parse_text_carries_role_and_text() {
        val frame = ControlFrame.parse("""{"type":"text","role":"assistant","text":"今天天气不错呢"}""")
        assertIs<ServerFrame.Text>(frame)
        assertEquals("assistant", frame.role)
        assertEquals("今天天气不错呢", frame.text)
    }

    @Test
    fun parse_status_carries_status_and_detail() {
        val frame = ControlFrame.parse("""{"type":"status","status":"error","detail":"connect_failed"}""")
        assertIs<ServerFrame.Status>(frame)
        assertEquals("error", frame.status)
        assertEquals("connect_failed", frame.detail)
    }

    @Test
    fun parse_unknown_type_falls_back() {
        assertIs<ServerFrame.Unknown>(ControlFrame.parse("""{"type":"future_frame"}"""))
    }

    @Test
    fun parse_malformed_json_falls_back() {
        assertIs<ServerFrame.Unknown>(ControlFrame.parse("not a json"))
    }

    @Test
    fun hangup_encodes_upstream_type() {
        assertTrue(ControlFrame.hangup().contains("\"type\":\"hangup\""))
    }

    // ---- 药事链路帧（docs/protocol.md §7） ----

    @Test
    fun parse_product_cards_carries_decision_and_items() {
        val frame = ControlFrame.parse(
            """{"type":"product_cards","decision_id":"sd_2","items":[{"product_id":"sku_1","generic_name":"硝苯地平控释片","strength":"30mg","prescription_required":true}]}"""
        )
        assertIs<ServerFrame.ProductCards>(frame)
        assertEquals("sd_2", frame.decisionId)
        assertEquals("30mg", frame.items.single().strength)
        assertEquals("硝苯地平控释片", frame.items.single().genericName)
        assertTrue(frame.items.single().prescriptionRequired)
    }

    @Test
    fun parse_ask_confirmation_carries_required_fields() {
        val frame = ControlFrame.parse(
            """{"type":"ask_confirmation","decision_id":"sd_1","required_fields":["drug_identity"],"text":"请告诉我药名"}"""
        )
        assertIs<ServerFrame.AskConfirmation>(frame)
        assertEquals("sd_1", frame.decisionId)
        assertEquals(listOf("drug_identity"), frame.requiredFields)
    }

    @Test
    fun parse_blocked_carries_risk_level() {
        val frame = ControlFrame.parse(
            """{"type":"blocked","decision_id":"sd_3","risk_level":"L4","reason_codes":["EMERGENCY_SYMPTOM"],"text":"请就医"}"""
        )
        assertIs<ServerFrame.Blocked>(frame)
        assertEquals("L4", frame.riskLevel)
        assertEquals(listOf("EMERGENCY_SYMPTOM"), frame.reasonCodes)
    }

    @Test
    fun parse_handoff_carries_required_gates() {
        val frame = ControlFrame.parse(
            """{"type":"handoff","decision_id":"sd_4","required_gates":["valid_prescription","pharmacist_review"],"text":"转药师"}"""
        )
        assertIs<ServerFrame.Handoff>(frame)
        assertEquals(listOf("valid_prescription", "pharmacist_review"), frame.requiredGates)
    }

    @Test
    fun parse_cart_confirmation_carries_cart() {
        val frame = ControlFrame.parse(
            """{"type":"cart_confirmation","decision_id":"sd_5","cart":{"cart_id":"cart_1","product_id":"sku_otc","generic_name":"布洛芬缓释胶囊","strength":"0.3g","quantity":1},"text":"已加入购物车"}"""
        )
        assertIs<ServerFrame.CartConfirmation>(frame)
        assertEquals("cart_1", frame.cart?.cartId)
        assertEquals("布洛芬缓释胶囊", frame.cart?.genericName)
        assertEquals(1, frame.cart?.quantity)
    }

    @Test
    fun userTranscript_encodes_upstream_type_and_text() {
        val encoded = ControlFrame.userTranscript("我的降压药快没了")
        assertTrue(encoded.contains("\"type\":\"user_transcript\""))
        assertTrue(encoded.contains("我的降压药快没了"))
    }
}
