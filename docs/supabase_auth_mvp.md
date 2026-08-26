# Supabase Auth MVP 与 PostgreSQL 渐进迁移

## 边界

- Supabase Auth 是唯一身份源：邮箱密码、邮箱验证、找回密码、Session 和 Refresh Token。
- FastAPI 依然是唯一业务权限入口：家庭成员、老人绑定、管理员和 API 访问。
- 新账号不会自动获得任何 `family_id` / `elder_id`，必须经过服务端邀请或后台绑定。
- MVP 不允许浏览器直接读写业务表。PostgreSQL 表开启 RLS 但不配置宽松 policy，默认拒绝 Data API 访问。

## Supabase Dashboard

1. Authentication > Providers > Email：开启 Email/Password 和 Confirm Email。
2. Authentication > URL Configuration：
   - Site URL：生产 Web 域名。
   - Redirect URLs：添加 `https://<domain>/auth-callback.html`。
   - 本地调试添加 `http://127.0.0.1:8000/auth-callback.html`。
3. Authentication > SMTP：配置正式 SMTP，完成 SPF、DKIM 和 DMARC。
4. Authentication > Bot and Abuse Protection：上线前开启 Turnstile 或 hCaptcha。
5. 使用新的非对称 JWT Signing Key，FastAPI 会通过 JWKS 验签。
6. 系统管理员需由受信后端写入 `app_metadata.system_role=admin`；不要写入可由用户修改的 `user_metadata`。

## 环境变量

```ini
AUTH_PROVIDER=supabase
AUTH_REQUIRED=1
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
SUPABASE_EMAIL_REDIRECT_URL=https://<domain>/auth-callback.html
```

`SUPABASE_SECRET_KEY` / `service_role` 不是这一阶段的必需项，不要填入前端文件。

## 迁移顺序

1. **已完成骨架**：Supabase 邮箱注册/登录/验证/重置密码，FastAPI 验证 Supabase JWT，本地 SQLite 建立外部身份映射。
2. **Identity/Family 先迁**：在 Supabase SQL Editor 执行 `backend/migrations/postgres/001_identity_and_family.sql`。把 `users` / `user_bindings` 读写切到 PostgreSQL。
3. **低风险表**：迁移 usage、session_events、jobs，采用双写 + 核对 + 切读。
4. **核心业务表**：迁移 care、character、voice、memory、signals。每个模块独立回滚。
5. **收尾**：数据校验完成后停止 SQLite 双写，移除本地密码、Refresh Token 和调试验证码。

## 每个表的切换门禁

- PostgreSQL 数据量、主键、外键与 SQLite 对账。
- 新老路径并行回归至少一个发布周期。
- 只有服务端能建立家庭/老人绑定。
- 关闭 PostgreSQL 时服务不能静默回退到过期 SQLite 写入。
- 备份、恢复演练和回滚脚本验收后才切主库。
