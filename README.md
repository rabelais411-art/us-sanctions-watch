# US Sanctions & Legislation Watch（美国制裁动态监测与安卓客户端 v2.3）

监测美国五大官方渠道的制裁、出口管制、涉华限制与合规提示，追踪国会五个立法里程碑。另从 [WikIran](https://wikiran.org/)、金融时报（FT）和纽约时报（NYT）筛选具体中国主体涉制裁、中资银行参与涉制裁交易的报道。通过钉钉、飞书、QQ 邮箱推送双语导读和译文，并发布 GitHub Pages 归档、`feed.xml` 订阅源，供 SanctionsWatch 客户端离线阅读与检索。

## 监测范围与三轨筛选逻辑

- **五大官方信源**：
  1. **美国国会**：GovInfo `bills.xml` / `plaw.xml`全文及可选`api.congress.gov`（跳过`IH`/`IS`初稿引入，仅追踪委员会报告→众议院通过→参议院通过→呈交签署→总统签署生效5大实质里程碑，推进至新环节自动复推）；
  2. **美国财政部 OFAC & 投资安全**：OFAC `recent-actions/index.json` + 财政部新闻通稿 + Federal Register（含`foreign-assets-control-office`与E.O. 14105对外投资审查`investment-security-office`）；
  3. **美国财政部 FinCEN**：Advisories/Alerts/Bulletins/Fact Sheets（含PDF正文提取）、Press Releases、Enforcement Actions + Federal Register（自动滤除BOI、FBAR及纯本土非制裁反欺诈例行通告）；
  4. **美国国防部（DoD）**：国防部官方RSS（`defense.gov` / `war.gov`，自动提取Section 1260H涉军清单随附PDF全文）+ Federal Register `defense-department`；
  5. **美国商务部 / BIS**：BIS `news-updates`结构化公告 + Federal Register（聚焦BIS出口管制/实体清单/ICTS，默认排除普通ITA反倾销/反补贴税例行复审）。
- **联邦公报**默认同时采集正式刊登与提前公示（Public Inspection）。提前公示按提交时间纳入巡检，钉钉卡片和归档页标注预计刊登日期。同批优先正式稿，跨日按 `document_number` 去重，已推送的公示不再重推。
- **外部信源**仅收录具体中国大陆、香港、澳门主体涉及制裁、规避或清单的材料，以及中资银行或明确的中国银行群体为涉制裁交易对手办理结算、融资等业务或因此面临风险的报道。
  6. **WikIran** 采集公开调查与泄密档案全文。涉华且有严格制裁或规避信号时按高置信度处理，模型可否决泛泛提及。
  7. **FT** 采集 6 个频道的公开 RSS 导语，按 `guid` 跨频道去重。
  8. **NYT** 采集 5 个频道的公开 RSS 导语和分类，可选配 `NYT_API_KEY` 增强检索。

  FT、NYT 必须通过模型复核，未配置或复核失败时不推送。仅谈出口管制、芯片禁令、关税或宏观贸易的报道不收录。
- **三轨精准覆盖与双语复核**（词典见`config/rules.yaml`）：
  - **涉华焦点轨（`CHINA_SANCTIONS`）**：涉及中国大陆、香港、澳门主体或条款的制裁、出口管制、1260H或对外投资限制，全链路置顶`🔴【涉华】`标识与具体涉华主体专项标注；
  - **全球制裁·管制轨（`GLOBAL_SANCTIONS_CONTROL`）**：全球范围内的OFAC制裁行动、BIS出口管制与执法、FinCEN 311条/制裁规避执法、DoD军工禁令及国会实质立法里程碑；
  - **合规提示·分析轨（`GLOBAL_SANCTIONS_GUIDANCE`）**：制裁与出口管制相关的Alert、Guidance、Advisory、Analysis、FAQ及合规指引；
  - **AI 语义复核与翻译**生成中文标题、涉华标注、导读和译文。复核异常时仅高置信度命中可按规则放行。可用 `sanctions-watch --repair-feed` 清洗历史归档、回填缺译。

## GitHub Secrets 配置说明

在GitHub仓库 **Settings -> Secrets and variables -> Actions -> New repository secret** 中按需添加以下凭据（未配置的通道自动跳过）：

### 1. 钉钉或飞书自定义群机器人
- **钉钉**使用 `DINGTALK_WEBHOOK_URL`，开启加签时填写 `DINGTALK_WEBHOOK_SECRET`。可用 `DINGTALK_AT_MOBILES` 指定提醒手机号，或用 `DINGTALK_AT_ALL=false` 关闭默认的全员提醒。CI 每 30 分钟巡检，保留待推通知和信源、模型自检告警，已关闭每周汇总。仅手动运行 `sanctions-watch --weekly-digest` 时生成周报，默认无新增不发心跳。
- **飞书**：`FEISHU_WEBHOOK_URL`，如开启签名校验再填`FEISHU_WEBHOOK_SECRET`。

### 2. 微信直达提醒（QQ邮箱SMTP -> 微信「QQ邮箱提醒」）
- `SMTP_HOST`：`smtp.qq.com`（可省略，默认即为QQ邮箱）
- `SMTP_PORT`：`465`（可省略，默认465 SSL）
- `SMTP_USER`：您的QQ邮箱地址（如`123456@qq.com`）
- `SMTP_PASS`：QQ邮箱设置 -> 账号 -> POP3/IMAP/SMTP服务 生成的**16位授权码**
- `SMTP_TO`：收件邮箱（留空默认发给自己`SMTP_USER`；支持逗号分隔多地址）

### 3. 可选增强凭据
- **AI语义复核与双语翻译（兼容DeepSeek / Gemini / OpenAI）**：填入`LLM_API_BASE`、`LLM_API_KEY`与`LLM_MODEL`。
- **美国国会实时API（免费）**：在[api.data.gov/signup](https://api.data.gov/signup/)免费申请后填入`CONGRESS_API_KEY`。
- **纽约时报检索API（免费，可选）**：在[developer.nytimes.com](https://developer.nytimes.com/)免费申请后填入`NYT_API_KEY`（不填默认使用NYT官方公开RSS）。

## Web双语归档站与安卓客户端（SanctionsWatch v2.1）

- **Web静态站与RSS**：部署于GitHub Pages，支持关键词即时搜索、`🔴仅看涉华`筛选、五大机构与三轨过滤、深色模式自适应、详情页「中文译文 / 英文原文 / 中英对照」三模切换，以及标准Atom/RSS订阅源`feed.xml`。
- **原生Android客户端**：位于`android/`（包名`com.sanctionswatch.app`，`minSdk 26` / `targetSdk 35`），支持`ETag`省流同步、未读筛选与一键全部已读、「仅提醒涉华动态」按轨通知过滤、中文/英文/双语三模离线阅读、万字长文「文内查找（↑/↓段落跳转）」、双语简报一键分享、收藏与高亮词JSON备份导入导出及R8轻量Release安装包。
