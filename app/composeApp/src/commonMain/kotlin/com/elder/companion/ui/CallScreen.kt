package com.elder.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.elder.companion.protocol.ProductCard
import com.elder.companion.session.CallState
import com.elder.companion.session.CallUiState
import com.elder.companion.session.PharmacyCard

/**
 * 适老化通话主界面：一个超大圆形按钮 + 大字状态 + 字幕兜底。
 *
 * 设计对齐 PRD 6.1 适老化：打开即连、语音为主、大字兜底；视觉只做状态指示。
 * 不堆砌信息——老人只需看懂"现在能不能说话"和"要不要点这个大按钮"。
 */
@Composable
fun CallScreen(
    uiState: CallUiState,
    onToggle: () -> Unit,
) {
    // 连接中/通话中/重连中都视为"通话进行"，按钮显示挂断，让老人随时能主动结束。
    val live = uiState.state == CallState.LIVE ||
        uiState.state == CallState.CONNECTING ||
        uiState.state == CallState.RECONNECTING

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
            .padding(24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(40.dp),
        ) {
            Text(
                text = uiState.hint,
                fontSize = 30.sp,
                textAlign = TextAlign.Center,
                color = MaterialTheme.colorScheme.onBackground,
            )

            Button(
                onClick = onToggle,
                shape = CircleShape,
                modifier = Modifier.size(220.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = if (live) Color(0xFFD32F2F) else Color(0xFF2E7D32),
                ),
            ) {
                Text(
                    text = if (live) "挂断" else "开始\n说话",
                    fontSize = 40.sp,
                    textAlign = TextAlign.Center,
                    color = Color.White,
                )
            }

            Subtitle(uiState)

            uiState.pharmacy?.let { PharmacyPanel(it) }
        }
    }
}

/** 适老药事卡片：字号不小于通话主文本（≥30sp）；高危卡不展示商品与购物车。 */
@Composable
private fun PharmacyPanel(card: PharmacyCard) {
    when (card) {
        is PharmacyCard.SafetyBlocked -> InfoCard(
            title = "先别买药，安全第一",
            body = card.text,
            containerColor = Color(0xFFFFEBEE),
            titleColor = Color(0xFFB71C1C),
        )
        is PharmacyCard.DrugConfirmation -> InfoCard(
            title = "请确认药品",
            body = card.text,
            containerColor = Color(0xFFFFF8E1),
            titleColor = Color(0xFF8D6E00),
        )
        is PharmacyCard.Handoff -> InfoCard(
            title = "需要药师审核",
            body = card.text,
            containerColor = Color(0xFFE3F2FD),
            titleColor = Color(0xFF0D47A1),
        )
        is PharmacyCard.CartConfirmation -> InfoCard(
            title = "已加入购物车",
            body = buildString {
                append(card.text)
                card.cart?.let {
                    append("\n${it.genericName} ${it.strength} × ${it.quantity}")
                }
            },
            containerColor = Color(0xFFE8F5E9),
            titleColor = Color(0xFF1B5E20),
        )
        is PharmacyCard.ProductCards -> Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(
                text = card.text,
                fontSize = 30.sp,
                textAlign = TextAlign.Center,
                color = MaterialTheme.colorScheme.onBackground,
            )
            // 一次最多三个，多余项不展示。
            card.items.take(3).forEach { ProductCardView(it) }
        }
    }
}

@Composable
private fun ProductCardView(product: ProductCard) {
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = Color(0xFFF5F5F5)),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            // 通用名 + 规格：核心信息，字号不小于主文本。
            Text(
                text = "${product.genericName}  ${product.strength}",
                fontSize = 32.sp,
                fontWeight = FontWeight.Bold,
                color = Color(0xFF212121),
            )
            Text(
                text = "剂型：${product.dosageForm}  ·  数量：1",
                fontSize = 24.sp,
                color = Color(0xFF424242),
            )
            // 处方标识必须清晰可见。
            Text(
                text = if (product.prescriptionRequired) "⚠ 处方药，需药师审核处方" else "非处方药（OTC）",
                fontSize = 24.sp,
                fontWeight = FontWeight.Bold,
                color = if (product.prescriptionRequired) Color(0xFFB71C1C) else Color(0xFF1B5E20),
            )
        }
    }
}

@Composable
private fun InfoCard(
    title: String,
    body: String,
    containerColor: Color,
    titleColor: Color,
) {
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = containerColor),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(text = title, fontSize = 30.sp, fontWeight = FontWeight.Bold, color = titleColor)
            Text(text = body, fontSize = 30.sp, color = Color(0xFF212121))
        }
    }
}

@Composable
private fun Subtitle(uiState: CallUiState) {
    if (uiState.subtitleText.isBlank()) return
    val who = if (uiState.subtitleRole == "user") "我" else "TA"
    Text(
        text = "$who：${uiState.subtitleText}",
        fontSize = 24.sp,
        textAlign = TextAlign.Center,
        color = MaterialTheme.colorScheme.onBackground.copy(alpha = 0.75f),
        modifier = Modifier.fillMaxWidth(),
    )
}
