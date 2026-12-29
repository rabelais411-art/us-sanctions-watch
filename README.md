# US Sanctions & Legislation Watch（美国制裁动态监测与安卓客户端 v2.4.0）

系统覆盖十个来源。监测美国七个官方渠道的制裁、出口管制、涉华限制与合规提示，追踪国会五个立法里程碑。另从 [WikIran](https://wikiran.org/)、金融时报（FT）和纽约时报（NYT）筛选具体中国主体涉制裁、中资银行参与涉制裁交易的报道。通过钉钉、飞书、QQ 邮箱推送双语导读和译文，并发布 GitHub Pages 归档、`feed.xml` 订阅源，供 SanctionsWatch 客户端离线阅读与检索。

## 监测范围与三轨筛选逻辑

- **七个官方来源**
  1. **美国国会**：GovInfo `bills.xml` / `plaw.xml`全文及可选`api.congress.gov`（跳过`IH`/`IS`初稿引入，仅追踪委员会报告→众议院通过→参议院通过→呈交签署→总统签署生效5大实质里程碑，推进至新环节自动复推）。常规信号查标题和正文前 18,000 字符，未命中时对已采集全文补查 Section 1260H、UFLPA、实体清单、对外投资等专项条款，覆盖 NDAA 等长法案。
  2. **美国财政部 OFAC & 投资安全**：OFAC `recent-actions/index.json` + 财政部新闻通稿 + Federal Register（含`foreign-assets-control-office`与E.O. 14105对外投资审查`investment-security-office`）；
  3. **美国财政部 FinCEN**：Advisories/Alerts/Bulletins/Fact Sheets（含PDF正文提取）、Press Releases、Enforcement Actions + Federal Register（自动滤除BOI、FBAR及纯本土非制裁反欺诈例行通告）；
  4. **美国国务院（STATE）** 从新闻通稿 RSS 直接提取全文和 PDF，短文按需补抓详情。同步采集联邦公报，关注 ITAR、DDTC、CAATSA、军品出口和防扩散措施。
  5. **美国国防部（DoD）**：国防部官方RSS（`defense.gov` / `war.gov`，自动提取Section 1260H涉军清单随附PDF全文）+ Federal Register `defense-department`；
  6. **美国商务部 / BIS**：BIS `news-updates`结构化公告 + Federal Register（聚焦BIS出口管制/实体清单/ICTS，默认排除普通ITA反倾销/反补贴税例行复审）。
  7. **美国国土安全部（DHS）** 仅收录国土部与海关的 UFLPA、强迫劳动执法工作组、暂扣令等相关公报，排除移民、救灾与海岸警卫队例行公告。
- **联邦公报** 依次查询核心机构、国土安全部、商务部父级，每组先查正式稿再查提前公示，每轮合计上限 80 条。长假期间，预计刊登日仍在窗口内或更晚的公示可往前多查 14 天。钉钉、飞书、邮件和网页显示预计刊登日期。正式稿按同一文号更新原链接、英文内容和 PDF，保留归档地址、中文内容、涉华标注和收藏，不重复复核或推送。
- **外部信源**仅收录具体中国大陆、香港、澳门主体涉及制裁、规避或清单的材料，以及中资银行或明确的中国银行群体为涉制裁交易对手办理结算、融资等业务或因此面临风险的报道。
  8. **WikIran** 采集公开调查与泄密档案全文。涉华且有严格制裁或规避信号时按高置信度处理，模型可否决泛泛提及。
  9. **FT** 采集 6 个频道的公开 RSS 导语，按 `guid` 跨频道去重。
  10. **NYT** 采集 5 个频道的公开 RSS 导语和分类，可选配 `NYT_API_KEY` 增强检索。

  FT、NYT 必须通过模型复核，未配置或复核失败时不推送。仅谈出口管制、芯片禁令、关税或宏观贸易的报道不收录。 向俄、伊、朝输送受限芯片、无人机等物项及规避出口限制的报道可进入复核。`--repair-feed` 会复核已有译文的灰区外媒，模型明确否决才清退，复核故障保留原归档。
- **三轨精准覆盖与双语复核**（词典见`config/rules.yaml`）：
  - **涉华焦点轨（`CHINA_SANCTIONS`）**：涉及中国大陆、香港、澳门主体或条款的制裁、出口管制、1260H或对外投资限制，全链路置顶`🔴【涉华】`标识与具体涉华主体专项标注；
  - **全球制裁·管制轨（`GLOBAL_SANCTIONS_CONTROL`）**：全球范围内的OFAC制裁行动、BIS出口管制与执法、FinCEN 311条/制裁规避执法、DoD军工禁令及国会实质立法里程碑；
  - **合规提示·分析轨（`GLOBAL_SANCTIONS_GUIDANCE`）**：制裁与出口管制相关的Alert、Guidance、Advisory、Analysis、FAQ及合规指引；
  - **AI 语义复核与翻译**生成中文标题、涉华标注、导读和译文。复核异常时仅高置信度命中可按规则放行。可用 `sanctions-watch --repair-feed` 清洗历史归档、回填缺译。 涉华条目缺少中文导读时，钉钉优先展示涉华原文证据。

## 调度和公开站点请求

GitHub Actions 使用 `13,43 * * * *`，每小时第 13、43 分钟错峰巡检。归档变更通过 `actions/upload-pages-artifact@v4` 发布到 Pages，单纯公示转正不触发通知。

BIS 列表及详情、国防部 RSS、国务院通稿使用 HTTPX，默认超时 12 秒。连接失败、读取超时或远端协议错误时，可通过 `curl_cffi` 模拟 Chrome 重试，超时 20 秒，保留 TLS 证书校验。注入传输或遇 HTTP 拒绝时不切换。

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

## Web 双语归档站与安卓客户端（SanctionsWatch v2.4.0）

- **Web静态站与RSS**：部署于GitHub Pages，支持关键词即时搜索、`🔴仅看涉华`筛选、十个来源与三轨过滤、深色模式自适应、详情页「中文译文 / 英文原文 / 中英对照」三模切换，以及标准Atom/RSS订阅源`feed.xml`。
- **原生Android客户端**：位于`android/`（包名`com.sanctionswatch.app`，`minSdk 26` / `targetSdk 35`），支持`ETag`省流同步、未读筛选与一键全部已读、「仅提醒涉华动态」按轨通知过滤、中文/英文/双语三模离线阅读、万字长文「文内查找（↑/↓段落跳转）」、双语简报一键分享、收藏与高亮词JSON备份导入导出及R8轻量Release安装包。
- Android `versionCode = 6`，Room 仍为版本 3，Feed 仍为 `schema_version=1`。动态流、收藏和静音设置覆盖十个来源。详情页按来源区分官方、WikIran 和外媒链接及分享标签，提示外媒仅含公开导语、公示链接与附件将在正式刊登后更新。
