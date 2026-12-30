# US Sanctions & Legislation Watch（美国制裁动态监测 v2.9.0）

系统按 **25 个来源分组**归档。11 个美国官方来源中，OCC 和美联储只收中资银行监管个案，其余来源覆盖全球制裁、出口管制、限制措施、国会涉华调查与合规提示。10 个开源调查平台和 4 家外媒只收录涉华制裁线索。钉钉、飞书、QQ 邮箱推送双语导读和译文，GitHub Pages 提供归档页和 Atom 订阅源 `feed.xml`。SanctionsWatch 客户端读取同一份 Feed。

## 监测范围

| 分组 | 来源 | 采集入口与筛选范围 |
| --- | --- | --- |
| CONGRESS | 美国国会 | GovInfo 的 `bills.xml`、`plaw.xml`、可选 Congress.gov API 及[众议院涉华特设委员会 RSS](https://chinaselectcommittee.house.gov/rss.xml)。正式法案跳过提案引入，跟踪委员会报告至总统签署生效五个里程碑；涉华特设委调查函与报告以 6 小时低频巡检并标为 `【国会调查函】` 静默入群。[USCC 研究报告](https://www.uscc.gov/research)标为 `【USCC研究报告】`，只收点名中国主体的制裁个案，单独静默推送。 |
| WHITEHOUSE | 白宫 / 总统令 | [总统行动 RSS](https://www.whitehouse.gov/presidential-actions/feed/) 与联邦公报。关注 IEEPA、涉外制裁紧急状态、出口管制、对外投资和大宗敏感个人数据限制。 |
| OFAC | 财政部 OFAC | Recent Actions、财政部新闻通稿和联邦公报，含投资安全局的 E.O. 14105 对外投资审查。 |
| FINCEN | 财政部 FinCEN | 提示、执法公告、新闻和联邦公报。排除纯本土身份、支票、医疗和养老欺诈等例行报告。检索时忽略文末机构使命介绍，归档保留原文。 |
| STATE | 美国国务院 | 新闻通稿 RSS 与联邦公报，关注 ITAR、DDTC、CAATSA、军品出口和防扩散措施。 |
| DOD | 美国国防部 | 国防部 RSS、详情、Section 1260H 随附 PDF 和联邦公报，跟踪涉军企业与供应链禁令。 |
| COMMERCE | 商务部 / BIS | 联邦公报（`industry-and-security-bureau` 与 `commerce-department` 正式稿及提前公示）与恢复巡检的 [BIS 官网新闻](https://www.bis.gov/news-updates)（行政执法与和解只按发布或创建日期入窗），覆盖出口管制、实体清单、ICTS 与执法，默认排除普通反倾销和反补贴复审。 |
| DOJ | 美国司法部 / NSD | [国家安全司新闻](https://www.justice.gov/nsd/nsd-news)、司法部新闻 RSS、全美 94 个联邦检察官办公室 JSON API v1（`doj_api`）与联邦公报。关注 IEEPA、ECRA、AECA、ITAR、芯片与军品走私、制裁规避和没收、E.O. 14117 数据规则，排除普通国内刑案与常规反垄断。 |
| DHS | 国土安全部 / UFLPA | 国土部与海关公报中的 UFLPA 实体清单、强迫劳动执法工作组和暂扣令等措施。 |
| OCC | [货币监理署 OCC](https://www.occ.gov/rss/occ_news.xml) | 按标题或摘要选取执法及涉华详情，逐月核对汇总正文中的银行名称。 |
| FED | [美联储 FRB](https://www.federalreserve.gov/feeds/press_enforcement.xml) | 逐条读取执法公报详情，保留 PDF 令文链接。 |
| WIKIRAN | [WikIran 调查](https://wikiran.org/) | 公开调查与泄密档案全文。 |
| KHARON | [Kharon 制裁情报](https://www.kharon.com/brief/rss.xml) | Kharon Brief 的 RSS 分类、调查全文与附件，详情抓取失败时保留导语。 |
| IRANWATCH | [Iran Watch 调查](https://www.iranwatch.org/rss.xml) | 政策简报与中国供应商档案全文（跳过纯播客，每 6 小时巡检）。 |
| C4ADS | [C4ADS 开源调查](https://c4ads.org/feed/) | 主站与 Reports 双 RSS 完整调查正文（每 6 小时巡检）。 |
| OCCRP | [OCCRP 跨国调查](https://www.occrp.org/en/investigations/feed) | 深度调查与主站双 RSS 完整正文（每 6 小时巡检）。 |
| ICIJ | [ICIJ 跨国调查](https://www.icij.org/feed/) | 每 6 小时巡检，最多 15 条。跳过捐款与站务页面，提取详情正文，剔除推荐、订阅和捐款组件。 |
| THEINSIDER | [The Insider 调查](https://theins.press/en/feed) | 每轮最多 35 条。优先读取 RSS 内嵌正文，剔除侧栏推荐。 |
| TRMLABS | [TRM Labs 调查](https://www.trmlabs.com/resources/blog/rss.xml) | 逐篇读正文，优先取文章区域，剔除相关推荐和订阅栏。 |
| CHAINALYSIS | [Chainalysis 调查](https://www.chainalysis.com/blog/feed/) | 逐篇核对链上调查正文，排除推荐卡片。 |
| SAYARI | [Sayari 调查](https://sayari.com/feed/) | 优先读内嵌全文，去除文末转载样板句，区分股权关联和正式列名。 |
| FT | 金融时报 FT | 6 个频道的公开 RSS 导语，按 `guid` 跨频道去重。 |
| NYT | 纽约时报 NYT | 5 个频道的公开 RSS 导语与分类标签，可选 NYT Article Search API。 |
| BLOOMBERG | 彭博 Bloomberg | 5 个频道的公开 RSS 导语，按 `guid` 跨频道去重。 |
| SCMP | 南华早报 SCMP | 6 个频道（含中国、香港、外交、美国、商金、科技）公开 RSS 导语，按文章号跨频道去重。 |

**联邦公报**是多个机构共用的入口。每轮按核心机构、执法与国安组（司法部、海关、国土部）、商务部父级的顺序查询，每组先查正式稿，再查提前公示，合计最多收录 80 条。预计刊登日仍在窗口内或更晚的公示，可向前多查 14 天。正式稿沿用公示 ID、归档路径、原时间和回执，更新标题、正文、链接和 PDF，记录正式刊登日期。公示期缺译或复核失败时可静默补译，转正本身不产生新通知。

国会法案先查标题与正文前 18,000 字符，再对已采集全文补查 Section 1260H、UFLPA、实体清单、对外投资等专项条款。法案进入下一里程碑时重新通知。

OCC、美联储、USCC、BIS 官网、TRM Labs、Chainalysis 和 Sayari 每 6 小时巡检一次，连续 3 次失败告警。USCC 归入国会，BIS 官网归入商务部。两者沿用既有分组。

## 三轨筛选和复核

- **涉华焦点**（`CHINA_SANCTIONS`）标记涉及中国大陆、香港、澳门主体或条款的制裁、出口管制和限制措施。
- **全球制裁与管制**（`GLOBAL_SANCTIONS_CONTROL`）覆盖全球制裁行动、执法、出口管制及相关立法进展。
- **合规提示与分析**（`GLOBAL_SANCTIONS_GUIDANCE`）要求实质关联经济制裁、出口管制、Section 311、涉恐或防扩散制裁融资、跨境管制规避。常规国内 BSA 反洗钱统计排除在外。

14 家外部来源（10 家开源调查、4 家外媒）只进入涉华焦点轨（`CHINA_SANCTIONS`）。初筛同时要求涉华线索、制裁或清单等严格信号、具体主体或金融服务线索。具名中企或中资银行可以同时满足第一和第三项，俄、伊、朝等国别词不能单独证明存在交易主体。全部候选均进入灰区，必须经模型复核。缺少配置、超时或响应无效时不推送，也不缓存为否决（Fail-Closed）。

复核只保留两类报道。

1. 中国大陆、香港或澳门的具体个人或商业实体实质涉及制裁、次级制裁、制裁规避、清单增删（含 OFAC、SDN、BIS 实体清单、DoD 1260H、UFLPA），或因涉制裁、违禁向俄伊朝等受制裁对象供货而被点名、调查、起诉、拉黑、警告或处罚。
2. 中资金融机构为涉制裁交易对手或规避行为提供结算、清算、融资、信用证、担保、保险、账户、支付通道或贸易便利等服务，或因此面临制裁风险、审查、警告、处罚或业务收缩。涵盖具名或明确指向中资的银行群体、券商、保险、信托、支付清算机构、融资租赁公司和金融中介。

中国企业、港口或中资金融机构因制裁风险拒绝、中止或收缩与受制裁对象的合作，按合规拒接或合规收缩保留，严禁误写为规避制裁。调查指控保留证据限定。泛称中国、宏观出口管制、芯片禁令、普通关税、外交表态和仅在背景中提及中国的外国制裁、洗钱或腐败调查均排除。

OCC 和美联储只收实质涉及中资银行、分支机构或金融租赁关联实体的执法与合规行动，覆盖同意令、整改协议、处罚和终止令。USCC 只收具体涉华制裁个案，排除宏观报告与术语表。报告发布日期与制裁生效日分别核对。这三路均须通过模型复核，复核失败不推送。

分析交通银行及其他中资金融机构时，区分正式制裁或执法、监管调查或风险点名、付款指示提及、主动合规拒接或收缩。泄露发票上的收款账号只能证明单据如此记载，无法据此认定银行知情、实际到账、违规或受到调查。股权关联也不能单独证明子公司已被列入 SDN 或实体清单。

模型可生成中文标题、涉华专项标注、导读和正文译文。仅经校验并实际生效的模型否决写入去重状态，保存时清理超过 60 天的未推送否决记录。超时和无效响应不记作否决。高置信度条目可按规则保留英文原文。

### 跨源事件聚并与延伸报道挂靠（v2.9.0）

为避免热点事件引发多渠道刷屏，系统在 72 小时窗口内按 **T1 官方一手源 > T2 开源调查、国会调查函与 USCC 研究报告 > T3 商业外媒** 的单向权威顺序自动执行跨源事件判重（`config/rules.yaml` 中 `story_dedup`）：

- **官方一手源永不被压制**：官方涉华通稿若对应此前 72 小时内的外媒放风或调查预告，会照常独立推送，并自动将此前报道以“此前报道”挂入官方详情页形成时间线。
- **商业外媒无新事实自动挂靠**：当官方或其他媒体已报道同一事件且后发外媒仅换标题复述、无新增具名实体或实质反转时，系统将其挂靠至主条目的“同期与其他信源报道”区块，**不重复占位、不发钉钉推送**；历史主条目重绘 Web 页但绝不重复推送。
- **开源调查默认独立推送**：WikIran、Kharon、Iran Watch、C4ADS、OCCRP、ICIJ、The Insider、TRM Labs、Chainalysis、Sayari 只要提供股权穿透、新增关联实体、船舶轨迹等独立证据即独立推送，仅在纯复述已有报道且无新证据时挂靠。
- **实质新进展标 `【进展更新】` 推送**：同事件后续报道如披露新主体、新证据或状态反转，仍独立推送并在卡片与详情页标注 `【进展更新】`、一句话增量说明及前情主报道链接。

## 调度、采集和维护

常规每 30 分钟巡检推荐由外部 Cloudflare Workers Cron Trigger（UTC `18,48 * * * *`，见 `cloudflare_trigger/README.md`）调用 `workflow_dispatch` 触发，GitHub Actions 自带 `schedule` 保留每 2 小时一次（UTC `23 */2 * * *`）作双保险兜底。每轮先运行 `--no-notify`，仅当归档确有变化、存在待发通知或手动勾选 `force_publish` 时才通过 `actions/upload-pages-artifact@v4` 部署 Pages，部署成功后再用 `--notify-only` 派发待推文章和自检告警。两个任务均缓存 pip 依赖。推送提交遇到并发冲突时，先备份本地状态，再取远端最新提交，合并通道回执与健康记录。采集任务还会合并归档变动并重建索引。

白宫、国务院、国防部、BIS、司法部和 Kharon 的公开请求优先使用 HTTPX。连接失败、读取超时或远端协议错误时，可通过 `curl_cffi` 模拟 Chrome 重试并校验证书。HTTP 拒绝响应和注入的传输不切换。默认首次请求与重试分别限时 12 秒、20 秒，BIS 为 8 秒、10 秒。可在 `config/rules.yaml` 的 `sources.<name>` 下覆盖 `first_timeout_seconds`、`fallback_timeout_seconds` 和 `failure_alert_threshold`。PDF 单文件超过 25 MB 时保留附件链接并告警，解析最多 120 页，默认正文上限 200,000 字符。

- `sanctions-watch --repair-feed` 清洗、补抓、重筛并补译既有归档，不发通知。外部调查及媒体、OCC、美联储和 USCC 的灰区条目以及允许模型否决的待复核条目经有效否决后移出索引，保留底层归档。正文缺失时也可回填标题、导读和涉华标注。
- `sanctions-watch --state-dir data --merge-state-from <DIR>` 仅合并两个状态目录的去重记录、法案阶段、通知回执和健康记录，不采集、不发通知。

## 钉钉提醒

默认策略 `direct_china_and_major_law` 对直接涉华、呈送总统和签署生效的法案触发强提醒。仅在 D:5 等国家组中附带提及中国的官方条目标为 `🔴【涉华】【附带提及】`，默认静默入群。开源调查与外媒默认也不触发提醒。其他策略可选 `china_and_major_law`、`china_only`、`all` 或 `none`。

`config/rules.yaml` 当前已启用 `quiet_hours_bj: "23:00-08:00"`。北京时间 23:00 至次日 08:00 不触发 @，改以静默 `ActionCard` 入群，置空 `""` 可关闭。通知标题带机构短名，移除清单和提前公示另有标识。紧凑卡默认展示不超过 `inline_translation_max_chars`（650 字符）的完整译文，设为 0 可关闭。无中文导读时优先摘录涉华原文证据。

### 独立运维群与自检

仓库配置同时启用 `ops_alerts_enabled: true` 和 `ops_alerts_require_ops_webhook: true`。信源及模型巡检异常、恢复只发到运维群。缺少运维地址时仍记录健康状态，不向正式群发告警。若需要兼容旧单群模式，可将后者改为 `false`（程序内置缺省值），仅在未配置运维地址时才回落至正式群。

仓库启用 `ops_mirror_articles: true`，正式群文章同步镜像到测试/运维群。两群沿用相同的排版、提醒、静默时段、突发合集和限流策略。`dingtalk` 与 `dingtalk_ops` 独立记录回执，只补推未成功的通道。仅配置运维群时也可接收文章。两群地址相同时只推送一份。改为 `false`（程序内置缺省值）后，运维群仅接收运维告警和手动自检。

在 **Actions → Monitor US sanctions → Run workflow** 勾选 `ops_test`，可将 `ops_preview_count` 设为非负整数，默认 0。此模式只运行自检作业，不采集、不写回仓库、不部署 Pages，也不读取正式群凭据。自检卡显示北京时间、归档索引条目数和信源健康摘要。预览按发布时间从新到旧逐条静默发送，不触发 @。

本地先在环境变量中配置运维机器人，再从项目根目录任选一条命令运行。

```text
sanctions-watch --config config/rules.yaml --state-dir data --feed-dir feed --test-ops
sanctions-watch --config config/rules.yaml --state-dir data --feed-dir feed --test-ops --ops-preview 2
```

两种自检都只读现有归档和健康记录。没有归档时仅发连通卡，缺少运维地址时报错。即使允许巡检告警回落，自检和预览也不会回落。`--test-notify` 会测试已配置的正式通道，不能与 `--test-ops` 同用。

## GitHub Secrets 配置说明

在GitHub仓库 **Settings -> Secrets and variables -> Actions -> New repository secret** 中按需添加以下凭据（未配置的通道自动跳过）：

### 1. 钉钉或飞书自定义群机器人
- **钉钉正式群**使用 `DINGTALK_WEBHOOK_URL`，开启加签时填写 `DINGTALK_WEBHOOK_SECRET`。可用 `DINGTALK_AT_MOBILES` 指定提醒手机号，或用 `DINGTALK_AT_ALL=false` 关闭默认的全员提醒。CI 已关闭每周汇总。仅手动运行 `sanctions-watch --weekly-digest` 时生成周报，默认无新增不发心跳。
- **钉钉运维与测试群**使用独立机器人的 `DINGTALK_OPS_WEBHOOK_URL`，开启加签时填写对应的 `DINGTALK_OPS_WEBHOOK_SECRET`。不要复用正式群机器人。常规工作流的 `monitor`、`deploy` 或 `notify` 作业失败时，运维群会收到附运行日志链接的告警。取消、跳过或仅自检失败不会触发此卡。作业失败告警独立于巡检开关，缺少运维地址时跳过。Cloudflare 定时触发失败告警需在 [Worker 设置](cloudflare_trigger/README.md) 中另配同一组运维凭据。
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

## Web 双语归档站与客户端

GitHub Pages 静态站使用纯 CSS，支持 25 个来源和三轨筛选、展开中文导读、深色模式以及详情页中英对照、仅看中文、仅看英文三种阅读模式。查找关键词可使用浏览器的页内查找。纯日期条目只显示年月日，公示期展示预计刊登日期，转正后展示正式刊登日期。

Feed 保持 `schema_version=1`。SanctionsWatch 客户端可按 ETag 同步，支持离线阅读、关键词检索、收藏和通知筛选。Android 版本为 v2.9.0（versionCode 10），Room 保持版本 3。
