# US Sanctions & Legislation Watch（美国制裁动态监测与安卓客户端 v2.3）

自动监测**美国五大官方渠道**的全球制裁措施、出口管制、涉华限制与合规提示，并专项监测**[WikIran](https://wikiran.org/)、金融时报（FT）与纽约时报（NYT）**三大外部开源调查与国际权威媒体中**同时涉及制裁/出口管制且涉及中国或中国主体**的动态，支持**🔴官方涉华 / 🕵️开源调查·涉华 / 📰外媒·涉华**分级标注与**国会5大实质立法里程碑追踪**，通过**钉钉（主力增强） / 飞书群机器人 + QQ邮箱（触发微信「QQ邮箱提醒」）**实时推送双语导读与忠实中译，并自动发布**交互式GitHub Pages双语归档站（含RSS/Atom订阅源`feed.xml`）**，供原生Android客户端**SanctionsWatch（美制裁动态 v2.3.0）**离线阅读、文内检索与精细化通知提醒。

## 监测范围与三轨筛选逻辑

- **五大官方信源**：
  1. **美国国会**：GovInfo `bills.xml` / `plaw.xml`全文及可选`api.congress.gov`（跳过`IH`/`IS`初稿引入，仅追踪委员会报告→众议院通过→参议院通过→呈交签署→总统签署生效5大实质里程碑，推进至新环节自动复推）；
  2. **美国财政部 OFAC & 投资安全**：OFAC `recent-actions/index.json` + 财政部新闻通稿 + Federal Register（含`foreign-assets-control-office`与E.O. 14105对外投资审查`investment-security-office`）；
  3. **美国财政部 FinCEN**：Advisories/Alerts/Bulletins/Fact Sheets（含PDF正文提取）、Press Releases、Enforcement Actions + Federal Register（自动滤除BOI、FBAR及纯本土非制裁反欺诈例行通告）；
  4. **美国国防部（DoD）**：国防部官方RSS（`defense.gov` / `war.gov`，自动提取Section 1260H涉军清单随附PDF全文）+ Federal Register `defense-department`；
  5. **美国商务部 / BIS**：BIS `news-updates`结构化公告 + Federal Register（聚焦BIS出口管制/实体清单/ICTS，默认排除普通ITA反倾销/反补贴税例行复审）。
- **三大涉华制裁专项外部信源（严格「涉制裁/出口管制 AND 涉华/港澳主体」双重把关）**：
  6. **WikIran 开源调查（`wikiran.org`）**：抓取公开调查文章与泄密档案全文，仅收录同时涉及制裁/规避制裁（影子船队、前线公司、跨境结算、受控物项）且涉及中国大陆/港澳主体的深度报告；
  7. **金融时报（`ft.com`）**：采集6大核心频道官方公开RSS导语（自动剥离`?syn-*`动态后缀并以`guid`跨频道去重），严格排除普通商品关税与一般宏观贸易评论；
  8. **纽约时报（`nytimes.com`）**：采集5大核心频道官方公开RSS导语与`<category>`分类标签（支持选配免费官方`NYT_API_KEY`增强检索），同样仅收涉制裁/出口管制且涉华报道。
- **三轨精准覆盖与双语复核**（词典见`config/rules.yaml`）：
  - **涉华焦点轨（`CHINA_SANCTIONS`）**：涉及中国大陆、香港、澳门主体或条款的制裁、出口管制、1260H或对外投资限制，全链路置顶`🔴【涉华】`标识与具体涉华主体专项标注；
  - **全球制裁·管制轨（`GLOBAL_SANCTIONS_CONTROL`）**：全球范围内的OFAC制裁行动、BIS出口管制与执法、FinCEN 311条/制裁规避执法、DoD军工禁令及国会实质立法里程碑；
  - **合规提示·分析轨（`GLOBAL_SANCTIONS_GUIDANCE`）**：制裁与出口管制相关的Alert、Guidance、Advisory、Analysis、FAQ及合规指引；
  - **AI二次语义复核与忠实中译**：连接池复用+指数退避重试，单次调用输出中文标题、涉华专项标注、中文导读与正文忠实中译（长文结合前段正文+全文涉华证据段防超时，异常时Fail-Open保底推送，并支持`sanctions-watch --repair-feed`离线清洗历史归档与回填缺译条目）。

## GitHub Secrets 配置说明

在GitHub仓库 **Settings -> Secrets and variables -> Actions -> New repository secret** 中按需添加以下凭据（未配置的通道自动跳过）：

### 1. 钉钉或飞书自定义群机器人
- **钉钉（主力增强 v2.2）**：`DINGTALK_WEBHOOK_URL`，如开启加签再填`DINGTALK_WEBHOOK_SECRET`（`SEC...`开头）；可选填`DINGTALK_AT_MOBILES`（逗号分隔手机号，未填时默认对🔴涉华与呈送/签署重大立法自动`@所有人`强提醒，亦可通过`DINGTALK_AT_ALL=false`或`config/rules.yaml`关闭）。默认采用「先部署GitHub Pages后推送（零404）+ 决策速览卡（`compact`/`full`可切换）+ 智能`ActionCard`独立大按钮/`Markdown`强提醒自动切换 + 官方PDF附件直达 + 3.1秒限流节流与突发常规动态防刷屏合集 + 每周一09:00态势汇总周报（兼存活心跳）+ 信源/LLM异常自检告警」。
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
