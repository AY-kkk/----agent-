# 阿里 Qwen-Audio 3.0 Realtime 接入说明

## 当前状态

项目已实现阿里 Qwen-Audio Realtime 后端 Provider，并保留火山 Seeduplex 作为回退：

- 上行继续使用客户端现有的 16kHz、单声道、16bit PCM。
- 下行继续输出客户端现有的 24kHz、单声道、16bit PCM。
- 支持 `smart_turn` / `server_vad`、用户打断、最终字幕、记忆与人格指令注入。
- DashScope 长期 API Key 只保存在 FastAPI 后端，不发送给 Web 或 App。
- 现有火山克隆音色 ID 不会误传给阿里；未配置阿里复刻音色时使用系统音色。

## 1. 控制台准备

1. 登录[阿里云百炼控制台](https://bailian.console.aliyun.com/)。
2. 选择**华北 2（北京）**地域。
3. 在[API Key 管理](https://bailian.console.aliyun.com/?apiKey=1)创建业务空间 API Key。
4. 确认业务空间可以调用 `qwen-audio-3.0-realtime-flash`。
5. 记录 Workspace ID。它不是密钥，可以写入 `.env`；API Key 只能写入本地 `.env` 或部署平台 Secret。

不要把 API Key 发到聊天、前端配置、截图、Git 提交或日志中。如需协助登录，可由用户在浏览器页面自行完成账号、短信或 MFA 验证。

## 2. 本地配置

从模板复制配置：

```bash
cp .env.example .env
```

填写：

```ini
VOICE_ENGINE=alibaba
DASHSCOPE_API_KEY=sk-你的真实APIKey
ALIBABA_WORKSPACE_ID=你的WorkspaceID
ALIBABA_REALTIME_MODEL=qwen-audio-3.0-realtime-flash
ALIBABA_REALTIME_VOICE=longanqian
ALIBABA_TURN_DETECTION=smart_turn
```

默认通用域名可以直接使用：

```ini
ALIBABA_REALTIME_ENDPOINT=wss://dashscope.aliyuncs.com/api-ws/v1/realtime
```

生产环境建议按控制台 Workspace ID 改为专属域名：

```ini
ALIBABA_REALTIME_ENDPOINT=wss://你的WorkspaceID.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime
```

## 3. 启动与验证

离线协议测试，不消耗额度：

```bash
.venv/bin/python -m backend.scripts.test_alibaba_realtime
```

启动完整 App/Web：

```bash
./run.sh --alibaba
```

检查健康状态：

```bash
curl http://127.0.0.1:8000/healthz
```

预期关键字段：

```json
{
  "status": "ok",
  "engine": "alibaba",
  "alibaba_ready": true,
  "model": "qwen-audio-3.0-realtime-flash",
  "speaker": "longanqian"
}
```

使用真实 16k PCM 做后端 L0 验证：

```bash
.venv/bin/python -m backend.scripts.test_alibaba_l0 /absolute/path/input.pcm
```

然后打开 `http://127.0.0.1:8000/elder/` 做浏览器麦克风实测。

## 4. 轮次模式建议

### smart_turn（默认）

结合声学与语义判断老人是否说完，能过滤电视背景音和无意义的“嗯”“啊”。适合自然陪伴，但需要用真实老人长停顿语料验证不会抢话。

```ini
ALIBABA_TURN_DETECTION=smart_turn
```

### server_vad

只按声音和静音时长判停，行为更可预测。若 smart_turn 对方言或老人表达判断不稳定，可切换：

```ini
ALIBABA_TURN_DETECTION=server_vad
ALIBABA_VAD_THRESHOLD=0.5
ALIBABA_SILENCE_DURATION_MS=900
```

建议针对老人语速压测 800、1,000、1,200ms 三档静音窗口。

## 5. 音色与声音复刻

系统音色可选：

- `longanqian`
- `longanlingxin`
- `longanlingxi`
- `longanxiaoxin`
- `longanlufeng`

阿里声音复刻必须以 `qwen-audio-3.0-realtime-flash` 为 `target_model` 创建，得到的 `voice_id` 才能用于本模型。现有 `S_...` 火山音色 ID 与阿里不兼容，代码会自动忽略并回退到 `ALIBABA_REALTIME_VOICE`。

## 6. 回退火山

若阿里出现故障、配额不足或真实 A/B 体验不达标，可以不改代码直接切换：

```bash
./run.sh --volc
```

前提是 `.env` 已配置 `VOLC_APP_ID` 和 `VOLC_ACCESS_TOKEN`。

## 7. 验收指标

至少完成 1,000 轮脱敏真实语料测试：

| 指标 | 准入线 |
|---|---:|
| 首音延迟 P50 / P95 | ≤800ms / ≤1,200ms |
| 端到端延迟 P50 / P95 | ≤1,200ms / ≤1,800ms |
| 用户打断成功率 | ≥95% |
| 普通话 CER | ≤8% |
| 真实老人语料 CER | ≤15% |
| 主观自然度 MOS | ≥4.0/5 |
| 10分钟实付成本 P50 / P95 | ≤¥0.80 / ≤¥1.00 |

## 8. 官方资料

- [Qwen-Audio 实时语音用户指南](https://help.aliyun.com/zh/model-studio/qwen-audio-realtime-user-guides)
- [Qwen-Audio WebSocket API](https://help.aliyun.com/zh/model-studio/qwen-audio-realtime-websocket-api)
- [客户端事件](https://help.aliyun.com/zh/model-studio/fun-audiochat-client-events)
- [服务端事件](https://help.aliyun.com/zh/model-studio/qwen-audio-realtime-server-events)
- [百炼模型价格](https://help.aliyun.com/zh/model-studio/model-pricing)
