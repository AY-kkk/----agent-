const PATIENT_ID = "elder-001";
const input = document.getElementById("medicine-input");
const form = document.getElementById("medicine-form");
const chatLog = document.getElementById("chat-log");
const productPanel = document.getElementById("product-panel");
const productList = document.getElementById("product-list");
const cartPanel = document.getElementById("cart-panel");
const cartSummary = document.getElementById("cart-summary");
const sessionStatus = document.getElementById("session-status");
const safetyStatus = document.getElementById("safety-status");
const safetyNote = document.getElementById("safety-note");
const voiceBtn = document.getElementById("voice-btn");
const cartConfirm = document.getElementById("cart-confirm");
const cartCancel = document.getElementById("cart-cancel");
let ws = null;
let connecting = null;
let recognition = null;

function apiBase() { return (window.APP_CONFIG?.API_BASE || "").trim(); }
function tokenQuery() {
  const token = (window.APP_CONFIG?.FAMILY_TOKEN || "").trim() || localStorage.getItem("xiaonuan_session_token") || "";
  return token ? `?${window.APP_CONFIG?.FAMILY_TOKEN ? "family_token" : "session_token"}=${encodeURIComponent(token)}` : "";
}
function wsUrl() {
  if (apiBase()) {
    const base = new URL(apiBase());
    return `${base.protocol === "https:" ? "wss" : "ws"}://${base.host}/ws/pharmacy/${PATIENT_ID}${tokenQuery()}`;
  }
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/pharmacy/${PATIENT_ID}${tokenQuery()}`;
}
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function toast(message) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = message;
  el.classList.add("show");
  setTimeout(() => el.classList.remove("show"), 2200);
}
function appendBubble(role, text) {
  const bubble = document.createElement("div");
  bubble.className = `bubble ${role === "user" ? "user" : "assistant"}`;
  bubble.innerHTML = `<small>${role === "user" ? "我" : "小暖药师助手"}</small>${escapeHtml(text)}`;
  chatLog.appendChild(bubble);
  chatLog.scrollTop = chatLog.scrollHeight;
}
function setSessionStatus(text, isError = false) {
  sessionStatus.textContent = text;
  sessionStatus.classList.toggle("error", isError);
}
function setSafetyState(risky = false) {
  safetyStatus.classList.toggle("warn", risky);
  safetyStatus.textContent = risky ? "已拦截高风险" : "安全模式";
  safetyNote.style.background = risky ? "rgba(194,70,45,.12)" : "var(--color-tint)";
}
function connect() {
  if (ws?.readyState === WebSocket.OPEN) return Promise.resolve();
  if (connecting) return connecting;
  setSessionStatus("正在连接安全药事会话…");
  connecting = new Promise((resolve, reject) => {
    ws = new WebSocket(wsUrl());
    ws.onopen = () => { connecting = null; setSessionStatus("安全会话已连接 · 仅发送最终转写"); resolve(); };
    ws.onmessage = handleFrame;
    ws.onerror = () => { connecting = null; setSessionStatus("连接失败，请稍后重试", true); reject(new Error("pharmacy_ws_error")); };
    ws.onclose = () => { connecting = null; if (sessionStatus.textContent.includes("已连接")) setSessionStatus("会话已结束，可重新发送"); };
  });
  return connecting;
}
function sendTranscript(text) {
  return connect().then(() => ws.send(JSON.stringify({ type: "user_transcript", text })));
}
function handleFrame(event) {
  let frame;
  try { frame = JSON.parse(event.data); } catch (_) { return; }
  if (frame.type === "status") {
    if (frame.status === "connected") setSessionStatus("安全会话已连接 · 仅发送最终转写");
    if (frame.status === "ended") setSessionStatus("会话已结束，可重新发送");
    return;
  }
  if (frame.text) appendBubble("assistant", frame.text);
  if (frame.type === "blocked") {
    productPanel.hidden = true;
    cartPanel.hidden = true;
    setSafetyState(true);
    toast(frame.risk_level === "L4" ? "请立即就医或拨打 120" : "这次先不帮您买药");
  } else if (frame.type === "ask_confirmation") {
    setSafetyState(false);
    productPanel.hidden = true;
  } else if (frame.type === "handoff") {
    productPanel.hidden = true;
    cartPanel.hidden = true;
    setSafetyState(false);
  } else if (frame.type === "product_cards") {
    setSafetyState(false);
    renderProducts(frame.items || []);
  } else if (frame.type === "cart_confirmation") {
    setSafetyState(false);
    renderCart(frame.cart || {});
  }
}
function renderProducts(items) {
  productPanel.hidden = false;
  cartPanel.hidden = true;
  if (!items.length) {
    productList.innerHTML = '<div class="product"><div class="product-title">暂时没有完全匹配的商品</div><div class="product-meta">请先确认药品通用名、规格和剂型。</div></div>';
    return;
  }
  productList.innerHTML = items.map((item, index) => {
    const price = (Number(item.price_cents || 0) / 100).toFixed(2);
    const rx = item.prescription_required ? "处方药 · 需药师审核" : "非处方药（OTC）";
    return `<article class="product"><div class="product-top"><div class="product-title">${escapeHtml(item.title || item.generic_name)}</div><span class="product-tag">${escapeHtml(item.tag === "original" ? "原购" : index === 0 ? "优先推荐" : "同成分")}</span></div><div class="product-meta">${escapeHtml(item.generic_name)} · ${escapeHtml(item.strength)} · ${escapeHtml(item.dosage_form)}<br>${rx} · 预计 ${escapeHtml(item.delivery_hours)} 小时送达</div><div class="product-footer"><span class="price">${price}</span><button class="buy-btn" type="button" data-buy="${escapeHtml(item.product_id)}">${item.prescription_required ? "转药师审核" : "我要购买"}</button></div></article>`;
  }).join("");
  productList.querySelectorAll("[data-buy]").forEach((button) => button.addEventListener("click", () => {
    input.value = "我要购买";
    form.requestSubmit();
  }));
}
function renderCart(cart) {
  productPanel.hidden = true;
  cartPanel.hidden = false;
  cartSummary.textContent = `${cart.generic_name || "药品"} ${cart.strength || ""} · 数量 ${cart.quantity || 1} · ¥${(Number(cart.price_cents || 0) / 100).toFixed(2)}`;
  cartConfirm.dataset.cartId = cart.cart_id || "";
}
async function submitText(text) {
  const value = String(text || "").trim();
  if (!value) { toast("请先说说您想了解什么药"); return; }
  input.value = "";
  appendBubble("user", value);
  document.querySelectorAll(".quick-btn").forEach((button) => { button.disabled = true; });
  try { await sendTranscript(value); }
  catch (_) { setSessionStatus("暂时没连上，请检查网络后重试", true); }
  finally { document.querySelectorAll(".quick-btn").forEach((button) => { button.disabled = false; }); }
}
form.addEventListener("submit", (event) => { event.preventDefault(); submitText(input.value); });
document.querySelectorAll(".quick-btn").forEach((button) => button.addEventListener("click", () => submitText(button.dataset.query)));
cartConfirm.addEventListener("click", () => { toast("已确认，下一步进入订单确认"); cartConfirm.textContent = "已确认，可继续下单"; cartConfirm.disabled = true; });
cartCancel.addEventListener("click", () => { cartPanel.hidden = true; appendBubble("assistant", "好的，我先不下单。需要时再叫我。"); });

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Recognition) {
  recognition = new Recognition();
  recognition.lang = "zh-CN";
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;
  recognition.onstart = () => { voiceBtn.classList.add("listening"); setSessionStatus("正在听，请说药名或您的问题…"); };
  recognition.onresult = (event) => { input.value = event.results[0][0].transcript; submitText(input.value); };
  recognition.onerror = () => { voiceBtn.classList.remove("listening"); setSessionStatus("没有听清，请再说一次或直接输入", true); };
  recognition.onend = () => voiceBtn.classList.remove("listening");
  voiceBtn.addEventListener("click", () => { if (voiceBtn.classList.contains("listening")) recognition.stop(); else recognition.start(); });
} else {
  voiceBtn.addEventListener("click", () => { toast("当前浏览器不支持语音输入，请直接输入"); input.focus(); });
}
