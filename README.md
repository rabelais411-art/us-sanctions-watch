# US Sanctions & Legislation Watch（美国制裁动态监测与安卓客户端）

自动监测美国五大官方渠道的涉华制裁法规、出口管制、主体限制及全球制裁合规提示/指引/分析，通过**QQ邮箱（触发微信「QQ邮箱提醒」）+飞书/钉钉群机器人**实时推送完整原文与官方链接，并发布静态归档供原生Android客户端**SanctionsWatch（美制裁动态）**离线阅读与检索。

## 监测范围与筛选逻辑

- **五大官方信源**：
  1. **美国国会**：GovInfo Bills RSS及法案全文HTM（配置免费`CONGRESS_API_KEY`后叠加Congress.gov v3 API与CRS摘要）；
  2. **美国财政部 OFAC**：OFAC `recent-actions/index.json` + 财政部新闻通稿 + Federal Register；
  3. **美国财政部 FinCEN**：Advisories/Alerts/Bulletins/Fact Sheets（含PDF正文提取）、Press Releases、Enforcement Actions + Federal Register；
  4. **美国国防部（DoD）**：国防部官方RSS（`war.gov`）+ Federal Register（含Section 1260H涉军企业公告）；
  5. **美国商务部 / BIS**：BIS `news-updates`结构化公告 + Federal Register（聚焦BIS出口管制/实体清单/ICTS，默认排除普通ITA反倾销/反补贴税例行复审，可在`config/rules.yaml`一键开启）。
- **双轨触发规则**（词典见`config/rules.yaml`）：
  - **涉华制裁轨（`CHINA_SANCTIONS`）**：凡涉及中国的制裁法规、出口管制、实体清单、1260H或对中国主体实施制裁/限制；
  - **全局合规提示轨（`GLOBAL_SANCTIONS_GUIDANCE`）**：凡属制裁相关的Alert、Guidance、Advisory、Analysis、FAQ或合规通告，即使与中国无关均推送。
  - **可选AI二次研判与中文导读**：配置OpenAI兼容接口后自动对边缘条目复核并附中文要点导读；异常或未配置时按高置信度规则Fail-Open保底放行，始终保留完整英文官方原文与直达链接。

## GitHub Secrets 配置说明

在GitHub仓库 **Settings -> Secrets and variables -> Actions -> New repository secret** 中按需添加以下凭据（未配置的通道自动跳过）：

### 1. 微信直达提醒（QQ邮箱SMTP -> 微信「QQ邮箱提醒」）
- `SMTP_HOST`：`smtp.qq.com`（可省略，默认即为QQ邮箱）
- `SMTP_PORT`：`465`（可省略，默认465 SSL）
- `SMTP_USER`：您的QQ邮箱地址（如`123456@qq.com`）
- `SMTP_PASS`：QQ邮箱设置 -> 账号 -> POP3/IMAP/SMTP服务 生成的**16位授权码**
- `SMTP_TO`：收件邮箱（留空默认发给自己`SMTP_USER`；支持逗号分隔多地址）
> 手机微信中搜索并启用官方功能「QQ邮箱提醒」，收到新邮件即可走微信系统级通道弹窗，点击直接阅读完整原文（超60KB长法案自动附完整`.txt`原文附件）与官方链接。

### 2. 飞书或钉钉自定义群机器人
- **飞书**：`FEISHU_WEBHOOK_URL`（群设置 -> 群机器人 -> 自定义机器人Webhook），如开启签名校验再填`FEISHU_WEBHOOK_SECRET`。
- **钉钉**：`DINGTALK_WEBHOOK_URL`，如开启加签再填`DINGTALK_WEBHOOK_SECRET`（`SEC...`开头）。

### 3. 可选增强凭据
- **美国国会实时API（免费）**：在[api.data.gov/signup](https://api.data.gov/signup/)免费申请后填入`CONGRESS_API_KEY`。
- **AI语义复核与中文导读（兼容DeepSeek / Gemini / OpenAI）**：填入`LLM_API_BASE`（如`https://api.deepseek.com/v1`）、`LLM_API_KEY`与`LLM_MODEL`（如`deepseek-chat`）。

## 安卓客户端安装与使用

- 客户端位于`android/`（包名`com.sanctionswatch.app`，最低Android 8.0 / targetSdk 35）。
- 默认云端Feed地址指向本仓库GitHub Pages，安装APK后即可按五大机构与两类命中轨筛选、全文搜索、离线阅读完整英文原文、调节字号、自定义高亮词并一键跳转官方原文链接。
- 如国内移动网络偶发访问GitHub Pages较慢，可在App设置页填写自定义镜像前缀，一键生效。
