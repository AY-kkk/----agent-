# 声音克隆与克隆音色对话调用示例

以下示例假设后端已启动在 `http://localhost:8000`，真实密钥只配置在项目根目录 `.env`。

## 1. 创建角色

```bash
curl -X POST "http://localhost:8000/api/parent/elder-001/characters" \
  -H "Content-Type: application/json" \
  -d '{"name":"女儿小芳","relation":"女儿","elder_alias":"小芳"}'
```

记录返回的 `character.id`，下文用 `1` 代替。

## 2. 上传授权参考音频

旧版火山声音复刻要求音频不超过 10MB，格式建议使用 `wav`、`mp3` 或 `m4a`。

```bash
curl -X POST "http://localhost:8000/api/parent/elder-001/characters/1/voice/sample" \
  -F "consent=true" \
  -F "consent_text=已获得该声音本人或合法代理人授权" \
  -F "audio=@/absolute/path/to/sample.wav"
```

记录返回的 `sample.id`。

## 3. 提交声音克隆训练

`speaker_id` 是火山控制台音色代号，例如 `S_xxx`。

```bash
curl -X POST "http://localhost:8000/api/parent/elder-001/characters/1/voice/clone" \
  -H "Content-Type: application/json" \
  -d '{"sample_id":1,"speaker_id":"S_xxx","text":"爸，今天慢慢来，别着急。"}'
```

## 4. 查询训练状态

```bash
curl "http://localhost:8000/api/parent/elder-001/characters/1/voice/status"
```

当返回的 `profile.status` 或 `character.voice_status` 为 `ready` 时，可用于试听和对话。

## 5. 使用克隆音色合成试听

```bash
curl -X POST "http://localhost:8000/api/parent/elder-001/characters/1/voice/preview" \
  -H "Content-Type: application/json" \
  -d '{"text":"小暖，陪你唠唠。声音已经准备好了。"}' \
  --output preview.mp3
```

## 6. 让实时对话使用克隆音色

先同步并激活角色：

```bash
curl -X POST "http://localhost:8000/api/parent/elder-001/characters/1/sync"
curl -X POST "http://localhost:8000/api/parent/elder-001/characters/1/activate"
```

老人端已有页面会连接：

```text
ws://localhost:8000/ws/elder/elder-001
```

会话启动时，后端会读取当前激活角色的 `speaker_id` 并注入火山实时语音 `tts.speaker`。如果要用脚本测试，可以发送 16k 单声道 `pcm_s16le` 音频帧：

```python
import asyncio
import websockets


async def main():
    async with websockets.connect("ws://localhost:8000/ws/elder/elder-001") as ws:
        with open("/absolute/path/to/input_16k_mono_s16le.pcm", "rb") as audio:
            while chunk := audio.read(640):
                await ws.send(chunk)
        async for message in ws:
            print(type(message), len(message) if isinstance(message, bytes) else message)


asyncio.run(main())
```
