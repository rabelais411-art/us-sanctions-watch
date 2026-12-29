# Cloudflare Workers 外部定时触发器接入说明

用 Cloudflare Workers Cron Trigger 替代 GitHub Actions 容易掉点的自带高频 `schedule`，每 30 分钟（UTC `18,48 * * * *`，紧贴联邦公报美东 08:45 / 11:15 / 16:15 放出后 3 分钟）调用 `workflow_dispatch` 触发 `Monitor US sanctions`。

GitHub 仓库内的 `monitor.yml` 保留每 2 小时一次的 `23 */2 * * *` 作为双保险兜底，并已关闭无变更 `workflow_dispatch` 的空跑 GitHub Pages 部署。

## 第一步：创建最小权限的 GitHub Fine-grained PAT

1. 打开 GitHub：**Settings -> Developer settings -> Personal access tokens -> Fine-grained tokens -> Generate new token**。
2. 填写基础信息：
   - **Token name**：`sanctions-watch-cf-cron`
   - **Expiration**：选最长有效期（如 1 年，建议在日历记一条到期前轮换提醒）
   - **Repository access**：选 **Only select repositories** -> 仅勾选 `rabelais411-art/us-sanctions-watch`
3. 展开 **Permissions -> Repository permissions**：
   - 只将 **Actions** 设为 **Read and write**（其余权限全部保持 `No access`，`Metadata` 会自动设为 `Read-only`）。
4. 点击 **Generate token** 并复制生成的 `github_pat_...`（页面关闭后不可再查看）。

> 该 Token 无法读写代码、无法改 Secrets、无法操作其他仓库，只能触发该仓库的 Actions 工作流。

## 第二步：部署到 Cloudflare Workers（二选一）

### 方式一：纯网页 3 分钟完成（推荐，免装 Node / CLI）

1. 登录 [Cloudflare Dashboard](https://dash.cloudflare.com/) -> 左侧 **Workers & Pages** -> **Create** -> **Create Worker**（选 Hello World 模板即可）。
2. 命名如 `sanctions-watch-trigger`，点 **Deploy**，再点 **Edit code**。
3. 全选替换默认代码为本目录 [src/worker.js](src/worker.js) 的全部内容，点右上角 **Deploy** 保存。
4. 回到该 Worker 页面，打开 **Settings**：
   - **Variables and Secrets** -> **Add** -> Type 选 **Secret**，Variable name 填 `GITHUB_TOKEN`，Value 粘贴刚才的 `github_pat_...` -> **Deploy**。
     （`worker.js` 内已写好默认目标 `rabelais411-art/us-sanctions-watch/monitor.yml@main`。）
   - 在 **Settings -> Variables and Secrets** 分别新增 Secret `DINGTALK_OPS_WEBHOOK_URL` 和 `DINGTALK_OPS_WEBHOOK_SECRET`。使用与 GitHub Actions 相同的独立运维群机器人地址和加签密钥。未开启加签时可省略密钥。两个平台需分别保存凭据。
   - 如需手动测试，再新增独立的 Secret `TRIGGER_KEY`，用于保护 `/test-ops` 和 `/trigger`。保存并部署。
   - **Trigger Events** -> **Cron Triggers** -> **Add Cron Trigger** -> 输入 `18,48 * * * *` -> **Add Trigger**。
5. 打开 `https://<你的worker域名>/health` 或根路径。确认 `tokenConfigured`、`opsAlertConfigured` 为 `true`，已配置加签时 `opsAlertSigned` 也应为 `true`。这些布尔值只说明对应配置非空。若要验证实际调度，可在 **Trigger Events** 测试 Cron，再去 GitHub 仓库的 **Actions -> Monitor US sanctions** 查看新的 `workflow_dispatch` 运行记录。这会执行正常监测并可能向正式群推送。

### 方式二：命令行 `wrangler` 一键部署

在非同步盘镜像目录（或本目录复制出的临时目录，避免在同步盘生成 `.wrangler/` 缓存）执行：

```bash
cd cloudflare_trigger
npx wrangler login
npx wrangler deploy
npx wrangler secret put GITHUB_TOKEN
npx wrangler secret put DINGTALK_OPS_WEBHOOK_URL
npx wrangler secret put DINGTALK_OPS_WEBHOOK_SECRET
npx wrangler secret put TRIGGER_KEY
```

## 独立运维群测试与告警

只测试 Worker 到运维群的连通性时，向 `/test-ops` 发起 `POST` 并带上 `Authorization: Bearer <TRIGGER_KEY>`。成功时返回 JSON，运维群收到测试卡，不触发 GitHub 工作流。缺少或未通过鉴权返回 403，缺少运维地址返回 400，推送失败返回 502。请勿将密钥放在 URL 中。

Cron 调用 GitHub 遇到网络错误、429 或 5xx 时，等待 3 秒再试一次。重试仍失败、收到其他拒绝响应或未配置 GitHub 令牌时，Worker 向运维群发一张失败卡。卡片包含北京时间、Cron、工作流链接、错误摘要和每 2 小时一次的 GitHub 定时兜底提示。401 或 403 会提示检查令牌有效期与权限。未设置运维地址时跳过通知，发送异常仅记录异常类型，原调度失败仍计入 Worker 日志。

手动 `POST /trigger` 的错误直接返回调用方。GitHub 接受调度后若采集、部署或派发作业失败，由 GitHub Actions 独立告警。

## 常见返回码速查

- **204 No Content**：触发成功（可在 Cloudflare Worker 的 **Logs / Observability** 看到 `workflow_dispatch_ok`）。
- **401 / 403**：`GITHUB_TOKEN` 已过期，或未勾选该仓库的 `Actions: Read and write` 权限。
- **404**：`GITHUB_OWNER`、`GITHUB_REPO` 或 `GITHUB_WORKFLOW` 拼写错误，或 PAT 未选定目标仓库。
- **422**：`GITHUB_REF` 分支不存在，或目标分支的 `monitor.yml` 缺少 `workflow_dispatch`。
