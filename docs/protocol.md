# 适老端 ↔ 后端 控制帧契约 v1

> **单一真源**：本文档是适老端客户端与后端之间通信协议的唯一权威定义。
> 任何协议变更 **必须先改本文档并评审**，再同步三端实现（后端 `session/manager.py`、
> Web 端 `web/elder/app.js`、KMP 端 `ControlFrame.kt`）与契约测试常量。文档是裁判。

## 1. 连接

| 项 | 值 |
|----|----|
| 端点 | `/ws/elder/{elder_id}` |
| 协议 | WebSocket |
| 鉴权 | 由后端网关持有外部凭证，客户端永不接触（隐私/安全硬边界） |

## 2. 帧类型总览

WebSocket 帧分两类：**二进制帧 = 音频 PCM**，**文本帧 = 控制信令(JSON)**。

| 方向 | 帧形态 | 内容 | 格式 |
|------|--------|------|------|
| 上行 | 二进制 | 麦克风 PCM | 16kHz / mono / 16bit / 小端，建议 20ms/帧 |
| 上行 | 文本 | 控制信令 | 见 §3 |
| 下行 | 二进制 | TTS PCM | 24kHz / mono / 16bit / 小端 |
| 下行 | 文本 | 控制信令/字幕 | 见 §4 |

> ⚠️ 上行 16k、下行 24k 采样率不同，播放器需按 24k 配置。

## 3. 上行控制帧（客户端 → 后端）

| type | 字段 | 说明 |
|------|------|------|
| `hangup` | 无 | 主动挂断，后端收到后结束会话 |

## 4. 下行控制帧（后端 → 客户端）

| type | 字段 | 说明 |
|------|------|------|
| `barge_in` | 无 | 服务端检测到用户插话，客户端应立即停播（本地 VAD 为抢跑，此为兜底） |
| `text` | `role`, `text` | 字幕。`role` ∈ {`user`,`assistant`} |
| `status` | `status`, `detail` | 会话状态。`status` ∈ {`connected`,`ended`,`error`}，`detail` 为补充信息（如错误码 `connect_failed`） |

## 5. 帧示例

```json
// 上行：挂断
{"type":"hangup"}

// 下行：打断
{"type":"barge_in"}

// 下行：字幕
{"type":"text","role":"assistant","text":"今天天气不错呢"}

// 下行：状态
{"type":"status","status":"connected","detail":""}
{"type":"status","status":"error","detail":"connect_failed"}
```

## 6. 一致性保障

- 后端契约测试：`backend/scripts/test_protocol_contract.py` 静态扫描 `manager.py`，
  断言出现的 type 均在本文档声明集合内。
- 客户端契约测试：`app/composeApp/src/commonTest/.../ControlFrameTest.kt` 断言
  `ControlFrame.parse` 覆盖全部下行 type。
- 任一处新增/修改 type 而未同步本文档与测试常量，对应测试将失败。

## 7. 药事受控语音会话帧契约 v1（`/ws/pharmacy/{patient_id}`）

> 药事链路与陪伴链路 **完全独立**：端点、会话、语音引擎均不共享。
> 药事链路 **不传输麦克风音频**——由受控语音网关在服务端完成 ASR 后，只把
> **最终用户转写文本** 交给后端；后端只播报编排器批准的文本，绝不让端到端模型直接生成药品建议。

### 7.1 连接

| 项 | 值 |
|----|----|
| 端点 | `/ws/pharmacy/{patient_id}` |
| 协议 | WebSocket（仅文本帧 JSON；二进制帧被忽略） |
| 鉴权 | 与 `/ws/elder` 同网关策略，客户端永不接触外部凭证 |

### 7.2 上行控制帧（受控网关 → 后端）

| type | 字段 | 说明 |
|------|------|------|
| `user_transcript` | `text` | 受控网关产生的最终用户转写 |
| `hangup` | 无 | 主动结束药事会话 |

### 7.3 下行控制帧（后端 → 客户端）

所有下行帧都带 `decision_id`（安全决定溯源）与 `text`（编排器批准的播报文本）。

| type | 关键字段 | 说明 |
|------|----------|------|
| `status` | `status`, `detail` | 会话状态，`status` ∈ {`connected`,`ended`} |
| `ask_confirmation` | `required_fields` | 需要用户补充信息，如 `["drug_identity"]` |
| `blocked` | `risk_level`, `reason_codes` | 高危/证据缺失/服务异常，停止导购；无商品字段 |
| `product_cards` | `required_gates`, `items[]` | 允许导购的商品卡（最多 3 个）。每个 item 含 `product_id`、`generic_name`、`strength`、`dosage_form`、`prescription_required`、`price_cents`、`delivery_hours`、`is_original_purchase`、`tag`、`title` |
| `handoff` | `required_gates` | 转处方/执业药师（处方药必经此闸门），不展示购物车操作 |
| `cart_confirmation` | `cart` | OTC 补购的购物车确认（携带 `decision_id`），等待用户屏幕确认 |

### 7.4 帧示例

```json
// 上行：最终转写
{"type":"user_transcript","text":"是硝苯地平控释片，30毫克"}

// 下行：需要确认药品身份
{"type":"ask_confirmation","decision_id":"sd_ab12","required_fields":["drug_identity"],"text":"请告诉我具体的药名和规格"}

// 下行：商品卡
{"type":"product_cards","decision_id":"sd_ab12","required_gates":["valid_prescription","pharmacist_review"],
 "items":[{"product_id":"sku_orig","generic_name":"硝苯地平控释片","strength":"30mg","dosage_form":"控释片","prescription_required":true,"price_cents":3200,"delivery_hours":24.0,"is_original_purchase":true,"tag":"original","title":"拜新同 硝苯地平控释片 30mg（原购）"}],
 "text":"为您找到 3 个硝苯地平控释片的选项"}

// 下行：高危阻断
{"type":"blocked","decision_id":"sd_cd34","risk_level":"L4","reason_codes":["EMERGENCY_SYMPTOM"],"text":"请立刻拨打 120 或就近就医"}

// 下行：转药师
{"type":"handoff","decision_id":"sd_ab12","required_gates":["valid_prescription","pharmacist_review"],"text":"这是处方药，需要执业药师审核"}

// 下行：购物车确认（OTC）
{"type":"cart_confirmation","decision_id":"sd_ef56","cart":{"cart_id":"cart_1","decision_id":"sd_ef56","product_id":"sku_otc_ibuprofen","generic_name":"布洛芬缓释胶囊","strength":"0.3g","quantity":1},"text":"已把布洛芬缓释胶囊 0.3g 放进购物车"}
```

### 7.5 一致性保障

- `PHARMACY_DOWNSTREAM_TYPES` / `PHARMACY_UPSTREAM_TYPES` 定义在
  `backend/pharmacy/voice_session.py`，是本节 §7.2/§7.3 的机器可校验镜像；
- `backend/scripts/test_pharmacy_voice_session.py` 端到端校验帧流；
- `backend/scripts/test_protocol_contract.py` 断言上述常量集合与本文档一致。
