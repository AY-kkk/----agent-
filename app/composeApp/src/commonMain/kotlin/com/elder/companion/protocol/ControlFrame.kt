package com.elder.companion.protocol

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * 适老端 <-> 后端的文本控制帧编解码。
 *
 * 陪伴链路（backend/session/manager.py，/ws/elder）：
 *  - 上行：{"type":"hangup"}
 *  - 下行：{"type":"barge_in"}
 *          {"type":"text","role":"user"|"assistant","text":"..."}
 *          {"type":"status","status":"connected"|"ended"|"error","detail":"..."}
 *
 * 药事链路（backend/pharmacy/voice_session.py，/ws/pharmacy，见 docs/protocol.md §7）：
 *  - 上行：{"type":"user_transcript","text":"..."}
 *          {"type":"hangup"}
 *  - 下行：ask_confirmation / blocked / product_cards / handoff / cart_confirmation / status
 *
 * 二进制帧（PCM 音频）不走这里；药事链路不传输音频。
 */
object ControlFrame {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = false }

    /** 上行挂断信令。 */
    fun hangup(): String = buildJsonObject { put("type", "hangup") }.toString()

    /** 上行：药事受控网关最终用户转写。 */
    fun userTranscript(text: String): String = buildJsonObject {
        put("type", "user_transcript")
        put("text", text)
    }.toString()

    /** 解析下行文本帧；无法识别时返回 [ServerFrame.Unknown]，调用方安全忽略。 */
    fun parse(raw: String): ServerFrame {
        val obj: JsonObject = try {
            json.parseToJsonElement(raw).jsonObject
        } catch (_: Exception) {
            return ServerFrame.Unknown
        }
        return when (obj.str("type")) {
            "barge_in" -> ServerFrame.BargeIn
            "text" -> ServerFrame.Text(
                role = obj.str("role") ?: "assistant",
                text = obj.str("text") ?: "",
            )
            "status" -> ServerFrame.Status(
                status = obj.str("status") ?: "",
                detail = obj.str("detail") ?: "",
            )
            "ask_confirmation" -> ServerFrame.AskConfirmation(
                decisionId = obj.str("decision_id") ?: "",
                requiredFields = obj.strList("required_fields"),
                text = obj.str("text") ?: "",
            )
            "blocked" -> ServerFrame.Blocked(
                decisionId = obj.str("decision_id") ?: "",
                riskLevel = obj.str("risk_level") ?: "",
                reasonCodes = obj.strList("reason_codes"),
                text = obj.str("text") ?: "",
            )
            "product_cards" -> ServerFrame.ProductCards(
                decisionId = obj.str("decision_id") ?: "",
                requiredGates = obj.strList("required_gates"),
                items = obj.objList("items").map { it.toProductCard() },
                text = obj.str("text") ?: "",
            )
            "handoff" -> ServerFrame.Handoff(
                decisionId = obj.str("decision_id") ?: "",
                requiredGates = obj.strList("required_gates"),
                text = obj.str("text") ?: "",
            )
            "cart_confirmation" -> ServerFrame.CartConfirmation(
                decisionId = obj.str("decision_id") ?: "",
                cart = obj.obj("cart")?.toCartInfo(),
                text = obj.str("text") ?: "",
            )
            else -> ServerFrame.Unknown
        }
    }

    private fun JsonObject.str(key: String): String? =
        try { this[key]?.jsonPrimitive?.content } catch (_: Exception) { null }

    private fun JsonObject.boolOr(key: String, default: Boolean): Boolean =
        try { this[key]?.jsonPrimitive?.booleanOrNull ?: default } catch (_: Exception) { default }

    private fun JsonObject.intOr(key: String, default: Int): Int =
        try { this[key]?.jsonPrimitive?.intOrNull ?: default } catch (_: Exception) { default }

    private fun JsonObject.doubleOr(key: String, default: Double): Double =
        try { this[key]?.jsonPrimitive?.doubleOrNull ?: default } catch (_: Exception) { default }

    private fun JsonObject.strList(key: String): List<String> =
        try {
            (this[key] as? JsonArray)?.mapNotNull { it.jsonPrimitive.content } ?: emptyList()
        } catch (_: Exception) {
            emptyList()
        }

    private fun JsonObject.obj(key: String): JsonObject? =
        try { this[key]?.jsonObject } catch (_: Exception) { null }

    private fun JsonObject.objList(key: String): List<JsonObject> =
        try {
            (this[key] as? JsonArray)?.mapNotNull { runCatching { it.jsonObject }.getOrNull() }
                ?: emptyList()
        } catch (_: Exception) {
            emptyList()
        }

    private fun JsonObject.toProductCard(): ProductCard = ProductCard(
        productId = str("product_id") ?: "",
        genericName = str("generic_name") ?: "",
        strength = str("strength") ?: "",
        dosageForm = str("dosage_form") ?: "",
        prescriptionRequired = boolOr("prescription_required", false),
        priceCents = intOr("price_cents", 0),
        deliveryHours = doubleOr("delivery_hours", 0.0),
        isOriginalPurchase = boolOr("is_original_purchase", false),
        tag = str("tag") ?: "",
        title = str("title") ?: "",
    )

    private fun JsonObject.toCartInfo(): CartInfo = CartInfo(
        cartId = str("cart_id") ?: "",
        productId = str("product_id") ?: "",
        genericName = str("generic_name") ?: "",
        strength = str("strength") ?: "",
        quantity = intOr("quantity", 1),
    )
}

/** 药事商品卡（下行 product_cards.items 元素）。 */
data class ProductCard(
    val productId: String,
    val genericName: String,
    val strength: String,
    val dosageForm: String = "",
    val prescriptionRequired: Boolean = false,
    val priceCents: Int = 0,
    val deliveryHours: Double = 0.0,
    val isOriginalPurchase: Boolean = false,
    val tag: String = "",
    val title: String = "",
)

/** 药事购物车信息（下行 cart_confirmation.cart）。 */
data class CartInfo(
    val cartId: String,
    val productId: String,
    val genericName: String,
    val strength: String,
    val quantity: Int,
)

/** 下行文本帧的结构化表示。 */
sealed interface ServerFrame {
    // 陪伴链路
    data object BargeIn : ServerFrame
    data class Text(val role: String, val text: String) : ServerFrame
    data class Status(val status: String, val detail: String) : ServerFrame

    // 药事链路（/ws/pharmacy）
    data class AskConfirmation(
        val decisionId: String,
        val requiredFields: List<String>,
        val text: String,
    ) : ServerFrame

    data class Blocked(
        val decisionId: String,
        val riskLevel: String,
        val reasonCodes: List<String>,
        val text: String,
    ) : ServerFrame

    data class ProductCards(
        val decisionId: String,
        val requiredGates: List<String>,
        val items: List<ProductCard>,
        val text: String,
    ) : ServerFrame

    data class Handoff(
        val decisionId: String,
        val requiredGates: List<String>,
        val text: String,
    ) : ServerFrame

    data class CartConfirmation(
        val decisionId: String,
        val cart: CartInfo?,
        val text: String,
    ) : ServerFrame

    data object Unknown : ServerFrame
}
