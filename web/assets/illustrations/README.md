# 小暖卡通素材

本目录保存项目内可直接引用的轻量卡通陪伴对象与空状态素材。页面统一引用压缩后的 `.jpg`，避免静态资源过大。

| 文件 | 用途 |
| --- | --- |
| `companion-mascot.jpg` | 通用陪伴对象头像、后台页头部点缀 |
| `companion-role-set.jpg` | 角色/陪伴对象选择与创建引导 |
| `empty-roles.jpg` | 还没有角色、还没有绑定关系 |
| `empty-voice-logs.jpg` | 还没有声音样本、对话日志、验证码/登录记录 |
| `empty-api-usage.jpg` | 还没有 token 用量或 API 配置 |

风格约束：卡通非真人、暖米色背景、赤陶橙点睛、鼠尾草绿辅助色、柔和黏土质感、无文字、无水印。

前端引用请优先走 `web/shared/illustrations.js` 的语义 key：

- `mascot`
- `roleSet`
- `roles`
- `voiceLogs`
- `apiUsage`

这样页面只关心后端状态含义，例如“无绑定关系”“无 token 用量”，不直接散写具体文件名。
