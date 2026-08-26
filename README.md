# 小暖：老年人语音对话 agent 小助手

面向独居老人的语音陪伴 Agent。老人端通过自然语音对话获得情感陪伴与日常关照，
子女端在隐私硬边界下查看温和的「状态信号」（绝不接触原始对话内容）。

## 架构总览

| 层 | 技术 | 职责 |
|----|------|------|
| 客户端 | Compose Multiplatform + Kotlin Multiplatform（Android / iOS 同源） | 音频采集/播放、本地 VAD 抢跑打断、WebSocket 通话 |
| 网关/后端 | FastAPI + WebSocket | 双向音频转发、会话生命周期、控制信令 |
| 语音引擎 | 阿里 Qwen-Audio Realtime（主）+ 火山 Seeduplex（回退） | 全双工「听 + 说」、智能轮次与可打断发声链路 |
| 文本链路 | 火山方舟 LLM（`ARK_API_KEY` 鉴权，与语音不通用） | L3 记忆蒸馏、L4 信号摘要润色 |
| 记忆/信号 | SQLite 分层记忆（层级 A 重点事项 / B 生活记忆）+ 规则信号引擎 | 跨会话记忆、子女端状态信号 |

> 阿里语音、火山语音和方舟文本的鉴权互相独立、不可混用；缺方舟 key 时自动降级为规则提炼，不阻塞通话。

## 隐私硬边界（PRD 护栏指标 = 0）

子女端 `signals` 表只存等级/心情/话题标签/次数/结论摘要，**绝不写入任何原始对话句子**。
由 [`backend/scripts/test_privacy.py`](backend/scripts/test_privacy.py) 在 CI 中回归把关。

## 角色再生：子女准备，老人选择

让小陪用「老人喜爱对象」的**嗓音**与**口吻**陪伴老人。一个角色 = 声音 + 灵魂，两条链路独立：

| 维度 | 怎么做 | 技术 |
|------|--------|------|
| 声音克隆 | 录一段 TA 的清晰语音上传 → 云端训练音色 → 通话自动用克隆嗓音 | 火山「声音复刻」ICL2.0（复用 `VOLC_*` 鉴权，落后端，端侧零模型） |
| 人格蒸馏（第二蒸馏） | 粘贴一段 TA 的说话/聊天文字 → 蒸馏成五层人格 → 注入 `system_role` | 方舟 LLM 纯 prompt 注入，**无需重训**即让角色再生 |

- 入口：子女端「陪伴角色」模块完成创建、授权录音上传、说话方式整理与同步；老人端只显示「选择陪伴」，不出现克隆、训练、speaker_id、语料上传等复杂配置。
- 多角色：一个老人可绑定多个角色（女儿/老伴/老友），随时切换启用（激活互斥）。
- 隐私：上传的音频/语料仅用于训练/蒸馏，**用完即弃不落库**；DB 只存 `speaker_id` 与人格提示词。
- 降级：缺 `VOLC` 凭证 → 声音克隆 mock；缺 `ARK_API_KEY` → 人格走模板。端口始终可走通。
- 前提：声音克隆需先在火山控制台购买「声音复刻」资源包获取音色代号（`S_xxx`）。

## 目录结构

```
app/        CMP+KMP 客户端（commonMain 共享核心 + Android/iOS actual）
backend/    FastAPI 后端（engine 语音引擎 / memory 记忆 / signals 信号 / session 会话 / pharmacy 药事导购）
docs/       protocol.md —— 客户端↔后端控制帧协议单一真源
.github/    CI 门禁（native-build 三端编译 + backend-test 离线测试）
```

## 🚀 快速开始（即填即用）

### 方式一：一键启动（推荐，零凭证即可跑）

```bash
./run.sh
```

脚本会自动：建虚拟环境 → 装依赖 → （首次）从 `.env.example` 复制 `.env` → 用 **fake 引擎**零凭证启动整条链路。启动后打开：

- 老人端：http://127.0.0.1:8000/elder/
- 子女端：http://127.0.0.1:8000/parent/
- 运维管理台：http://127.0.0.1:8000/admin/

> 老人端「关心我的事」可查看小暖记住的生活点滴；子女端「充值与余额」展示余额、预计可陪伴分钟与计费说明。

> fake 模式用脚本化对话模拟语音链路，无需任何 API 凭证，用于体验/联调全流程。

### 托管邮箱账号（Supabase Auth MVP）

生产 MVP 推荐让 Supabase 管理邮箱密码、邮箱验证、找回密码和 Session，
FastAPI 继续管理家庭/老人绑定与业务权限。配置及 PostgreSQL 渐进迁移步骤见
[`docs/supabase_auth_mvp.md`](docs/supabase_auth_mvp.md)。

### 方式二：接真实阿里 Qwen-Audio（MVP 主路线）

1. 在[阿里云百炼 API Key 页面](https://bailian.console.aliyun.com/?apiKey=1)创建北京地域 API Key。
2. 编辑项目根目录 `.env`：

   ```ini
   DASHSCOPE_API_KEY=你的APIKey
   VOICE_ENGINE=alibaba
   ```

3. 启动：

   ```bash
   ./run.sh --real
   ```

如需切回已保留的火山链路，在 `.env` 配置 `VOLC_APP_ID`、`VOLC_ACCESS_TOKEN`，
然后运行 `./run.sh --volc`。详细步骤见
[`docs/alibaba_qwen_audio接入说明.md`](docs/alibaba_qwen_audio接入说明.md)。

### 手动启动（不想用脚本时）

```bash
cp .env.example .env                      # 首次：复制配置模板
pip install -r backend/requirements.txt   # 装依赖
VOICE_ENGINE=fake python -m backend.server  # fake 模式
VOICE_ENGINE=alibaba python -m backend.server  # 阿里真实语音
```

健康检查 `GET /healthz` 返回引擎与凭证的分项状态（`engine` / `alibaba_ready` / `volc_ready` / `ark_enabled`）。

## 前后端分离部署（选填）

默认后端用 `StaticFiles` 同源托管两个前端，无需任何额外配置。若要把前端单独部署到别的域名：

1. 后端 `.env` 填 `CORS_ALLOW_ORIGINS=https://你的前端域名`（逗号分隔多个）。
2. 前端 [`web/elder/config.js`](web/elder/config.js) 与 [`web/parent/config.js`](web/parent/config.js) 把 `API_BASE` 填成后端地址（不带末尾斜杠）。

留空即同源，二者互不影响。

## 测试

```bash
python -m backend.scripts.test_e2e                # 端到端（fake 引擎跑通全链路）
python -m backend.scripts.test_privacy            # 隐私回归（阻断项）
python -m backend.scripts.test_session_isolation  # 多会话隔离（防串线阻断项）
python -m backend.scripts.test_usage              # 用量记账+成本折算+隐私边界
python -m backend.scripts.test_character          # 角色再生（声音克隆+人格蒸馏+隐私边界）
python -m backend.scripts.test_protocol_contract  # 控制帧契约（与 docs/protocol.md 一致）
python -m backend.scripts.test_alibaba_realtime   # 阿里实时协议与引擎映射（离线）
python -m backend.scripts.test_signals
```

客户端契约单测 `ControlFrameTest` 随 `native-build` CI 在编译时运行。

## 药事导购 MVP（语音 AI 药事管家）

在不改动陪伴链路的前提下新增独立药事领域模块 [`backend/pharmacy/`](backend/pharmacy/)，
跑通「已确认历史药品补购 → 实时安全校验 → 商品确认 → 模拟下单 → 主动回访」的纵向闭环。

标准链路：**语音理解 → 用药确认 → 安全检查 → 合规商品匹配 → 用户确认 → 处方/药师审核 → 下单 → 主动关怀**。
大模型不直接选药；确定性状态机先给出安全决定，商品层只能在允许约束内检索。

### 启动与体验

药事链路随主服务一起启动（`./run.sh` 或 `VOICE_ENGINE=fake python -m backend.server` 即可），
受控会话端点为 `/ws/pharmacy/{patient_id}`，与 `/ws/elder/{elder_id}` 完全独立。

- 上行：受控语音网关的最终转写文本帧 `{"type":"user_transcript","text":"..."}`；药事链路**不传输麦克风音频**。
- 下行：`ask_confirmation` / `blocked` / `product_cards` / `handoff` / `cart_confirmation`（见 [`docs/protocol.md`](docs/protocol.md) §7）。

### 当前边界（首个闭环 = 全部 Fake 适配器）

- 商品、库存、订单：内存 Fake 目录（`backend/pharmacy/commerce.py`），**未接真实电商/支付**；
- 药品知识：MVP 内置白名单（`backend/pharmacy/orchestrator.py`），**未接真实说明书/证据库**；
- Buzz 事件：本地内存收集器（`backend/pharmacy/buzz.py`），**未接真实 Buzz 服务**；
- 语音：由受控网关提供最终转写，**未接真实受控 ASR/TTS**，也不复用会直接生成回答的端到端模型；
- 处方药只会走到 `handoff`（转执业药师/处方闸门），MVP 不做真实处方核验。

上述四类外部集成后续分别独立立项，不与核心状态机耦合，缺测试环境时不得伪装为已上线能力。

### 药事测试命令

```bash
python -m backend.scripts.test_pharmacy_models            # 领域契约
python -m backend.scripts.test_pharmacy_safety            # 安全闸门（高危默认阻断，阻断项）
python -m backend.scripts.test_pharmacy_medication_store  # 用药档案与确认状态（阻断项）
python -m backend.scripts.test_pharmacy_commerce          # 受约束商品召回与购物车（阻断项）
python -m backend.scripts.test_pharmacy_orchestrator      # 确定性编排器
python -m backend.scripts.test_pharmacy_voice_session     # 受控会话与 /ws/pharmacy 路由
python -m backend.scripts.test_pharmacy_audit_care        # 审计脱敏 + 回访幂等（阻断项）
python -m backend.scripts.test_pharmacy_e2e               # 纵向闭环 E2E（发布门禁）
```

`GET /healthz` 增加 `pharmacy_ready` / `pharmacy_knowledge_ready` / `pharmacy_commerce_ready`：
任一安全依赖（安全闸门、药品知识、商品目录）未就绪时 `pharmacy_ready=false`。

### 生产上线阻断项（灰度前必须 = 0）

高危 Query 漏拦截率、禁忌商品进入候选率、处方药绕过审核率、未确认药名/规格直接下单率、
无证据药品关键事实率、家属端原始对话泄露数。审计与 Buzz 事件只含脱敏患者哈希与业务引用 ID，
绝不含原始对话、处方图片或支付数据。

## 交付安全网（R1–R5）

详见 [交付风险解决方案_R1-R5.md](交付风险解决方案_R1-R5.md)：协议真源、契约测试、凭证 fail-fast、隐私护栏、CI 三端编译门禁。
