package com.elder.companion.session

import com.elder.companion.protocol.CartInfo
import com.elder.companion.protocol.ProductCard

/** 通话状态（驱动适老化 UI 的单一状态源）。 */
enum class CallState {
    IDLE,          // 未通话，显示"开始说话"
    CONNECTING,    // 正在连接
    LIVE,          // 通话中
    RECONNECTING,  // 网络抖动断开，正在自动重连（不需老人操作）
    ERROR,         // 出错
}

/**
 * 药事卡片 UI 状态（消费 /ws/pharmacy 结构化帧）。
 *
 * 适老化约束：字号不小于通话主文本；商品卡必须同时展示通用名/规格/数量/处方标识；
 * 高危卡（[Blocked]）隐藏商品与购物车操作。
 */
sealed interface PharmacyCard {
    val decisionId: String
    val text: String

    /** 需要老人确认药品身份等信息。 */
    data class DrugConfirmation(
        override val decisionId: String,
        val requiredFields: List<String>,
        override val text: String,
    ) : PharmacyCard

    /** 高危阻断：只展示就医/急救提示，不展示商品与购物车。 */
    data class SafetyBlocked(
        override val decisionId: String,
        val riskLevel: String,
        val reasonCodes: List<String>,
        override val text: String,
    ) : PharmacyCard

    /** 商品卡（一次最多 3 个）。 */
    data class ProductCards(
        override val decisionId: String,
        val requiredGates: List<String>,
        val items: List<ProductCard>,
        override val text: String,
    ) : PharmacyCard

    /** 转处方/执业药师。 */
    data class Handoff(
        override val decisionId: String,
        val requiredGates: List<String>,
        override val text: String,
    ) : PharmacyCard

    /** 购物车确认（OTC 补购）。 */
    data class CartConfirmation(
        override val decisionId: String,
        val cart: CartInfo?,
        override val text: String,
    ) : PharmacyCard
}

/** UI 可观察的通话快照。 */
data class CallUiState(
    val state: CallState = CallState.IDLE,
    val hint: String = "轻触开始说话",
    val subtitleRole: String = "",   // "user" | "assistant" | ""
    val subtitleText: String = "",
    val pharmacy: PharmacyCard? = null,  // 药事链路当前卡片；陪伴链路恒为 null
)
