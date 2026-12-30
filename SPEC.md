# SPEC.md：美国制裁动态监测系统与安卓客户端技术契约

版本 v2.9.0（2026-12-30）。Python 云端引擎和 Android 客户端同步升级，共用 `schema_version=1`，Room 保持版本 3。
适用范围：`软件开发/美国制裁监测/`全栈工程（Python云端监测引擎 + GitHub Actions发布 + 交互式双语Web站/RSS + 原生Android客户端`SanctionsWatch`）

---

## 1. 系统分层与目录边界

系统按 11 个美国官方来源、10 个开源调查平台（WikIran、Kharon、Iran Watch、C4ADS、OCCRP、ICIJ、The Insider、TRM Labs、Chainalysis、Sayari）和 4 家外媒（FT、NYT、Bloomberg、SCMP）共 25 个来源分组组织采集、筛选、归档与通知。联邦公报是多机构共用的采集入口，条目归入主机构。

源码正本全部存放于同步盘项目目录（严禁出现`.git/`、`.gradle/`、`.venv/`、`.github/`、`build/`、`local.properties`、运行态缓存或任何密钥文件）：

```text
美国制裁监测/
├── AGENTS.md
├── CLAUDE.md
├── PROJECT_BASELINE.md
├── DECISIONS.md
├── SPEC.md
├── config/
│   └── rules.yaml                # 分源三轨筛选规则与LLM配置
├── monitor/                      # Python 3.10+ 云端监测/筛选/推送/发布引擎
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── src/sanctions_watch/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   ├── config.py
│   │   ├── collectors/
│   │   │   ├── __init__.py
│   │   │   ├── base.py           # 共享HTTPX/curl_cffi TLS降级、有界get_prefix、多值category RSS与安全PDF提取
│   │   │   ├── whitehouse.py     # 白宫总统行动官方RSS（内嵌全文）
│   │   │   ├── ofac.py           # OFAC index.json + Treasury Press Releases
│   │   │   ├── fincen.py         # FinCEN Advisories/Press/Enforcement (+ PDF文本)
│   │   │   ├── state_dept.py     # 美国国务院新闻通稿 RSS，优先提取内嵌全文与多分类标签
│   │   │   ├── dod.py            # DoD/war.gov RSS + 详情与1260H PDF统一TLS降级提取
│   │   │   ├── bis_commerce.py   # BIS __NEXT_DATA__ + 详情页（支持按源超时与告警阈值）
│   │   │   ├── doj.py            # 美国司法部新闻RSS + 国家安全司NSD新闻页 + 按需OPA详情提取 + 全美检方 JSON API v1
│   │   │   ├── federal_register.py # 核心机构、执法安全组（DOJ/CBP/DHS）、商务部父级的正式稿与提前公示
│   │   │   ├── congress.py       # GovInfo Bills/PLaw RSS+HTM + 可选Congress.gov v3 API
│   │   │   ├── wikiran.py        # WikIran 开源泄密与调查全文（月粒度时间+永久去重）
│   │   │   ├── kharon.py         # Kharon Brief 制裁与出口管制开源情报RSS + 详情全文提取
│   │   │   ├── bank_regulators.py # OCC 新闻与美联储执法公报
│   │   │   ├── uscc.py           # 美中经济与安全审查委员会研究报告
│   │   │   ├── house_ccp.py      # 众议院涉华特设委员会调查函与报告
│   │   │   ├── osint_rss.py      # Iran Watch、C4ADS、OCCRP、ICIJ、The Insider、TRM Labs、Chainalysis、Sayari 公开调查全文
│   │   │   └── media_rss.py      # FT、NYT、Bloomberg、SCMP 官方公开 RSS (+ 可选NYT Article Search API)
│   │   ├── classifier/
│   │   │   ├── __init__.py
│   │   │   ├── rules_engine.py
│   │   │   ├── llm_reviewer.py
│   │   │   └── story_dedup.py    # 72小时窗口跨源事件聚并与延伸报道挂靠（单向权威原则）
│   │   ├── notifiers/
│   │   │   ├── __init__.py
│   │   │   ├── base.py
│   │   │   ├── email_smtp.py     # QQ邮箱SSL SMTP (触发微信QQ邮箱提醒)
│   │   │   ├── feishu.py         # 飞书自定义群机器人卡片
│   │   │   ├── dingtalk_cards.py # 钉钉双模式卡片/ActionCard/合集/周报/自检告警渲染
│   │   │   └── dingtalk.py       # 钉钉自定义群机器人（节流退避、智能@强提醒、批量合集）
│   │   ├── publisher/
│   │   │   ├── __init__.py
│   │   │   ├── state_store.py    # data/state.json 去重状态库
│   │   │   └── feed_builder.py   # feed/index.json + articles/*.json + web/*.html
│   │   ├── pipeline.py
│   │   └── cli.py
│   └── tests/                    # 全量离线Fixture单测
├── ci_workflows/                 # 同步盘非点目录模板，镜像时映射至 .github/workflows/
│   ├── monitor.yml
│   └── android-build.yml
├── scripts/
│   └── workspace_sync.py         # 同步盘->非同步ASCII构建与Git工作区镜像脚本
└── android/                      # Kotlin + Jetpack Compose 原生安卓客户端
    ├── settings.gradle.kts
    ├── build.gradle.kts
    ├── gradle.properties
    ├── gradle/libs.versions.toml
    └── app/
        ├── build.gradle.kts
        └── src/main/... & src/test/...
```

BIS 列表与详情、国防部 RSS 与详情/PDF、国务院 RSS 与详情、白宫总统行动 RSS 与详情、司法部 RSS/NSD 与详情、众议院涉华特设委员会、Kharon、Iran Watch、C4ADS、OCCRP、ICIJ、The Insider、TRM Labs、Chainalysis、Sayari 的 RSS 与详情共用 `BaseCollector.get_public`。先用 HTTPX 请求，默认超时 12 秒（支持在 `rules.yaml` 的 `sources.<name>` 下通过可选的 `first_timeout_seconds` 与 `fallback_timeout_seconds` 按源覆盖，如 `bis_news` 收敛为 `8.0` / `10.0` 秒）。仅当默认传输遇到 `ConnectError`、`ReadTimeout` 或 `RemoteProtocolError` 时，才用可选的 `curl_cffi` 模拟 Chrome，允许重定向，开启证书校验，超时 20 秒。缺少依赖时保留原异常。HTTP 拒绝响应和注入的 client 或 fetch 均不切换传输。PDF 文本解析统一限制单文件不超过 25MB、最多解析 120 页或 `max_content_chars` 字符，超限保留附件直链并记录告警，不阻塞进程；`get_prefix` 未命中 `marker` 时最多扫描 `max(4 * byte_limit, 1MB)` 即止损。

---

## 2. 核心固定枚举与数据契约（Python与Android严格一致）

### 2.1 `agency_group` 固定枚举（11 个美国官方来源、10 个开源调查来源和 4 个外媒来源，共 25 个）
- `CONGRESS`：美国国会（显示名：`美国国会`，短名：`国会`）
- `WHITEHOUSE`：美国白宫与总统执行办公室（显示名：`白宫 / 总统令`，短名：`白宫`）
- `OFAC`：美国财政部OFAC及财政部制裁通稿（显示名：`财政部 OFAC`，短名：`OFAC`）
- `FINCEN`：美国财政部FinCEN（显示名：`财政部 FinCEN`，短名：`FinCEN`）
- `STATE`：美国国务院（显示名：`美国国务院`，短名：`国务院`）
- `DOD`：美国国防部（显示名：`美国国防部`，短名：`国防部`）
- `COMMERCE`：美国商务部及BIS（显示名：`商务部 / BIS`，钉钉短名：`BIS`，客户端短名：`商务部`）
- `DOJ`：美国司法部及国家安全司（显示名：`美国司法部 / NSD`，短名：`司法部`）
- `DHS`：国土安全部及海关与边境保护局（显示名：`国土安全部 / UFLPA`，短名：`国土部`）
- `OCC` 显示为货币监理署 OCC，短名 OCC。
- `FED` 显示为美联储 FRB，短名美联储。
- `WIKIRAN`：WikIran开源泄密与制裁规避调查平台（显示名：`WikIran 调查`，短名：`WikIran`）
- `KHARON`：Kharon Brief制裁与出口管制开源情报调查平台（显示名：`Kharon 制裁情报`，短名：`Kharon`）
- `IRANWATCH` 显示为 Iran Watch 调查，短名 IranWatch。
- `C4ADS` 显示为 C4ADS 开源调查，短名 C4ADS。
- `OCCRP` 显示为 OCCRP 跨国调查，短名 OCCRP。
- `ICIJ` 显示为 ICIJ 跨国调查，短名 ICIJ。
- `THEINSIDER` 显示为 The Insider 调查，短名 The Insider。
- `TRMLABS` 显示为 TRM Labs 调查，短名 TRM Labs。
- `CHAINALYSIS` 显示为 Chainalysis 调查，短名 Chainalysis。
- `SAYARI` 显示为 Sayari 调查，短名 Sayari。
- `FT`：英国《金融时报》公开 RSS（显示名：`金融时报 FT`，短名：`FT`）
- `NYT`：《纽约时报》公开 RSS 及可选 Article Search API（显示名：`纽约时报 NYT`，短名：`NYT`）
- `BLOOMBERG` 显示为 彭博 Bloomberg，短名 彭博。
- `SCMP` 显示为 南华早报 SCMP，短名 SCMP。

分类集合：`OFFICIAL_AGENCIES` 含前 11 个美国官方来源；`OSINT_AGENCIES = {"WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER", "TRMLABS", "CHAINALYSIS", "SAYARI"}` 为公开全文开源调查平台（统一使用 `🕵️【开源调查·涉华】` 标识，不标注外媒付费墙提示）；`MEDIA_AGENCIES = {"FT", "NYT", "BLOOMBERG", "SCMP"}` 为外媒公开导语源（统一使用 `📰【外媒·涉华】` 标识）；`EXTERNAL_AGENCIES = OSINT_AGENCIES | MEDIA_AGENCIES`。

14 家外部来源（10 家开源调查、4 家外媒）只进入涉华焦点轨（`CHINA_SANCTIONS`）。初筛同时要求涉华线索、制裁或清单等严格信号、具体主体或金融服务线索。具名中企或中资银行可以同时满足第一和第三项，俄、伊、朝等国别词不能单独证明存在交易主体。全部候选均进入灰区，必须经模型复核。缺少配置、超时或响应无效时不推送，也不缓存为否决（Fail-Closed）。

复核只保留两类报道。

1. 中国大陆、香港或澳门的具体个人或商业实体实质涉及制裁、次级制裁、制裁规避、清单增删（含 OFAC、SDN、BIS 实体清单、DoD 1260H、UFLPA），或因涉制裁、违禁向俄伊朝等受制裁对象供货而被点名、调查、起诉、拉黑、警告或处罚。
2. 中资金融机构为涉制裁交易对手或规避行为提供结算、清算、融资、信用证、担保、保险、账户、支付通道或贸易便利等服务，或因此面临制裁风险、审查、警告、处罚或业务收缩。涵盖具名或明确指向中资的银行群体、券商、保险、信托、支付清算机构、融资租赁公司和金融中介。

中国企业、港口或中资金融机构因制裁风险拒绝、中止或收缩与受制裁对象的合作，按合规拒接或合规收缩保留，严禁误写为规避制裁。调查指控保留证据限定。泛称中国、宏观出口管制、芯片禁令、普通关税、外交表态和仅在背景中提及中国的外国制裁、洗钱或腐败调查均排除。

外部灰区包括具名企业向俄、伊、朝供应受限芯片等物项，以及违反、规避出口管制的具体交易。仅有中美芯片政策讨论不触发。`--repair-feed` 对仍命中规则的全部外部灰区条目、OCC、美联储、USCC 灰区条目及 `allow_llm_drop_for_sources` 中缺译或待复核条目执行复核；只要本轮模型有效返回 `drop` 即按否决清退并标记 `retired`（同时无正文条目也能正常回填中文标题、导读与涉华标注）。超时、无效响应或缺少模型配置保留原有归档。

#### 银行监管与调查事实的判定

OCC 和美联储为 T1 一手源。规则同时要求中资银行线索和执法、反洗钱或制裁合规信号。银行线索来自具名机构，或涉华信号与银行、分行、租赁、清算等词的组合。拒绝常规房贷、统计、政策通告及非中资银行案件。模型核对中资身份、分支或关联关系，区分执法、同意令、整改、处罚和终止。

USCC 使用 `congress_investigation=true` 和 `congress_report=true`，无立法阶段。仅收实质点名中国大陆、港澳个人、企业或中资金融机构的制裁、次级制裁、清单或规避个案。宏观政策、AI 术语表和一般行业报告不收录。时间线或报告发布日期不得当作制裁生效日。通知加 `【USCC研究报告】`，钉钉单独静默推送，不并入合集。

以上三路与外部调查均仅返回 `CHINA_SANCTIONS`，设置 `gray_zone=true`、`high_confidence=false`。未通过模型复核的候选不推送。BIS 官网和六个新源均允许模型否决。交通银行、交银租赁等专名可用于识别涉华个案，地下金融、链上交易、稳定币和船舶租赁等通用词不能单独证明中资身份。

`china_focus_zh`、`summary_zh` 和 `reason_zh` 须一致区分四种事实状态。

1. 正式制裁或监管执法，列明机关、对象、措施和法律状态。
2. 监管调查或点名风险，保留原始证据的限定。
3. 调查材料仅在泄露账单或付款指示中提及银行，不能据此认定知情、实际到账、违规或遭美方调查。
4. 主动合规拒接或业务收缩，按合规行动保留。

股权穿透须明确母子公司或其他关联关系。仅凭关联不能断言子公司已被列入 SDN 或实体清单。

### 2.2 `source` 细分采集器标识
- `whitehouse_rss` -> `agency_group = "WHITEHOUSE"`，前缀 `whitehouse`。抓取 `https://www.whitehouse.gov/presidential-actions/feed/`，优先解析 `content:encoded` 全文，回退 `description`，保留全部 `<category>` 与 PDF；正文为 1 至 239 字符时尝试 `get_public` 补全详情；`native_id` 取 `whitehouse:{guid}`（缺失用规范化链接）。
- `ofac_recent`、`treasury_press` -> `agency_group = "OFAC"`
- `fincen_advisories`、`fincen_press`、`fincen_enforcement` -> `agency_group = "FINCEN"`（剔除文末使命套话干扰，过滤本土身份欺诈、支票欺诈等纯国内BSA统计）
- `state_rss` → `STATE`，前缀 `state`。每轮最多 30 条，优先解析 `content:encoded`，回退 `description`，提取 PDF、`dc:creator`、全部 `<category>` 和 `guid`。仅当清洗后正文为 1 至 239 字符时尝试详情补全。`native_id` 取 `state:{guid}`，缺失时用规范化链接。
- `dod_rss` -> `agency_group = "DOD"`（RSS、详情HTML与1260H随附PDF均走 `get_public`）
- `bis_news` 归入 `COMMERCE`。恢复 BIS 行政执法与和解新闻，单轮上限 15 条。依次取 `publishedOn` 或 `created`，两者缺失则跳过，忽略运维修改时间 `changed`。有效的模型否决可以拦截非制裁新闻。
- `doj_news` -> `agency_group = "DOJ"`，前缀 `doj`。聚合 `justice.gov/nsd/nsd-news` 与 `justice.gov/news/rss?type[0]=press_release&m=1`，按规范化 `/opa/pr/...` URL 去重；仅当标题或导语命中制裁/IEEPA/ECRA/AECA/ITAR/走私没收/FARA/14117/敏感数据/涉华国安初筛信号时按需拉取详情全文。
- `federal_register` 分三组依次查询。每组先查 `documents.json`，再查 `public-inspection-documents.json`，后者由 `include_public_inspection` 控制，默认开启。每页 80 条，每轮合计最多收录 80 条。
  1. 核心组含 `executive-office-of-the-president`（WHITEHOUSE），`foreign-assets-control-office`、`investment-security-office`（OFAC），`financial-crimes-enforcement-network`（FINCEN），`state-department`（STATE），`defense-department`（DOD）和 `industry-and-security-bureau`（COMMERCE）。
  2. 执法与国安专项组含 `justice-department`（DOJ），`u-s-customs-and-border-protection`、`homeland-security-department`（DHS）。
  3. 商务部父级 `commerce-department`（COMMERCE）。

主机构优先取核心组，其次海关与边境保护局、司法部、国土安全部、商务部。取正文前过滤 NOAA 例行公告、DHS 日常子局（FEMA、海岸警卫队、运输安全局、移民局、特勤局）以及 DOJ 纯内政子局（DEA、ATF、监狱局、OJP 等，不含核心组时跳过）。

提前公示按 `filed_at` 定时，缺失时取 `publication_date`，未来时间钳制到本轮时间。除常规 UTC 日期窗口外，若预计刊登日不早于窗口起日，提交日从窗口起日前 14 天至今天（含两端），也予保留。正文依次取纯文本、PDF、目录摘要。

- `govinfo_bills`、`govinfo_plaw`、`congress_api` -> `agency_group = "CONGRESS"`。常规强信号查标题与正文前 `bill_scan_chars`（默认 18,000）字符。未命中时在标题与已采集全文中专项查 1260H、中国军工企业、NS-CMIC、UFLPA、SDN、Entity List、E.O. 14105、对外投资、Section 311、香港自治法及 CAATSA。一般制裁词不扩大扫描范围。
- `wikiran` -> `agency_group = "WIKIRAN"`（ID前缀`wikiran`）
- `kharon_rss` -> `agency_group = "KHARON"`（ID前缀`kharon`，从 `kharon.com/brief/rss.xml` 提取多值 `<category>` 与 `guid`，时间窗口内条目经 `get_public` 提取 `<article>` 详情全文，失败回退导语，`native_id` 取 `kharon:{guid}`）
- `ft_rss` -> `agency_group = "FT"`（ID前缀`ft`，自动剔除`?syn-*`动态分发参数并以`guid`去重）
- `nyt_rss`、`nyt_api` -> `agency_group = "NYT"`（ID前缀`nyt` / `nyt-api`）

#### 检方、委员会、调查与外媒采集入口

| 采集源 | 分组 | 采集与去重 | 单轮上限 |
| --- | --- | --- | --- |
| `doj_api` | DOJ | 全美检方 API v1（`Accept: application/json`）按日期倒序，每页 50 条，最多 6 页。优先取 `created` 内的时间标签，回退到 `date` 秒级时间戳。整页最新日期早于窗口时停止。按制裁/出口管制/国安专用信号前置过滤全国日常刑案，按 `doj-api:{uuid}` 或规范化 URL 识别，同日同标题与 `doj_news` 合并。 | 40 |
| `occ_rss` | OCC | 前缀 `occ`。标题或摘要含执法、反洗钱、涉华线索时抓取详情，含月度执法汇总。其他新闻只读摘要。 | 15 |
| `fed_enforcement_rss` | FED | 前缀 `fed`。逐条读取窗口内详情，优先取 `#article`，提取 PDF 令文链接。 | 20 |
| `uscc_research` | CONGRESS | 按列表卡片日期筛选本站报告，详情依次取 `article`、`main`，保留附件和摘要。以 `uscc:{canonical_url}` 去重。 | 10 |
| `house_ccp_rss` | CONGRESS | 众议院涉华特设委员会 RSS，前缀 `house-ccp`，抓取详情和 PDF，失败保留导语。 | 15 |
| `iranwatch_rss` | IRANWATCH | 排除访谈播客，保留政策简报和供应商档案，按 `iranwatch:{guid}` 识别。 | 15 |
| `c4ads_rss` | C4ADS | 合并主站与报告频道，以 `c4ads:{guid}` 去重。 | 15 |
| `occrp_rss` | OCCRP | 合并调查与英文主频道，以 `occrp:{canonical_url}` 去重。 | 25 |
| `icij_rss` | ICIJ | [RSS](https://www.icij.org/feed/) 排除路径以 `/donate`、`/inside-icij` 开头的页面，抓取详情页，优先使用 `.post-content`，按 `icij:{guid}` 识别。 | 15 |
| `theinsider_rss` | THEINSIDER | [英文 RSS](https://theins.press/en/feed) 优先提取 `content:encoded`，按 `theinsider:{guid}` 识别。 | 35 |
| `trmlabs_rss` | TRMLABS | 前缀 `trmlabs`。全读窗口内正文，优先 `article`，剔除侧栏、推荐与订阅。 | 20 |
| `chainalysis_rss` | CHAINALYSIS | 前缀 `chainalysis`。逐篇取 `.single-post__content`、`.post-content` 或 `.entry-content`，排除 `article` 推荐卡。 | 15 |
| `sayari_rss` | SAYARI | 前缀 `sayari`。优先取 RSS 内嵌全文，剥离末尾 Yoast 转载样板句。 | 15 |
| `bloomberg_rss` | BLOOMBERG | 5 个频道按 `bloomberg:{guid}` 去重，缺失时使用链接。 | 40 |
| `scmp_rss` | SCMP | 6 个频道按路径中的 `scmp:{article_id}` 去重，缺失时使用链接。 | 50 |

DOJ 在应用条数上限前检查标题和正文的 `needs_detail` 信号，或部门、主题中的 National Security、Export、Sanctions、Foreign、Counterintelligence。接口直接提供正文、导语和附件，不额外抓取详情。单独调用 `DOJCollector.collect()` 保持旧的新闻采集行为，常规全源巡检同时采集两个入口。

ICIJ 和 The Insider 在提取 PDF 附件与正文前剔除侧栏推荐，ICIJ 还剔除订阅、捐款和内嵌推广。上表除 ICIJ、TRM Labs 和 Chainalysis 外的开源调查源优先读取内嵌正文，缺失时读取 `description`，清洗后仅 1 至 239 个字符时补抓详情。新增外媒只收公开导语，标记 `paywalled=true` 和 `content_scope=rss_summary`。多频道采集允许部分失败，全部失败才记源故障。

众议院涉华特设委员会材料标记 `congress_investigation=true`，须有制裁强信号、专项法条及清单信号或外部制裁信号。命中后进入全球制裁与管制，涉及中国时同时标注涉华。模型可否决泛泛产业和外交表态，标题和导读须区分调查、建议与已生效措施。归档修复和补推均免查立法阶段及最低届次。网页和通知加 `【国会调查函】`，钉钉智能模式始终使用静默 ActionCard，不触发 @。全部 14 家外部来源也默认静默。全美检方接口和委员会来源不标联邦公报兜底。

### 2.3 `match_tracks` 固定枚举（三类触发轨）
白宫仅放行涉经济制裁、IEEPA国家紧急状态、出口管制、对外投资、涉华/受关注国家限制措施的总统令与备忘录。国务院 RSS 与公报适用三轨规则，ITAR、DDTC、AECA、CAATSA、防扩散措施、法定禁入及相关行政令可构成强信号。司法部仅放行 IEEPA、ECRA、AECA/ITAR、颠覆性技术打击小组芯片/军工走私、制裁规避与没收、E.O. 14117 大宗敏感数据规则相关行动。DHS 仅放行 UFLPA、FLETF、暂扣令或强迫劳动与实体清单、新疆、维吾尔、中国、PRC 的组合。`GLOBAL_SANCTIONS_GUIDANCE` 必须实质关联制裁、出口管制、Section 311、涉恐/防扩散制裁融资或跨境管制规避，排除纯美国本土欺诈与常规反洗钱统计。

- `CHINA_SANCTIONS`：涉及中国或中国主体（含大陆/港澳/涉军企业等）的制裁、出口管制或限制措施（同时置`is_china_related = true`）
- `GLOBAL_SANCTIONS_CONTROL`：全球制裁措施与出口管制动态（含非涉华OFAC行动、BIS出口管制/实体清单/执法、FinCEN 311条与制裁规避执法、DoD 1260H/军工供应链禁令、国会实质里程碑制裁/出口管制法案）
- `GLOBAL_SANCTIONS_GUIDANCE`：制裁与出口管制相关的Alert、Guidance、Advisory、Analysis、FAQ或合规通告（即使与中国无关）

### 2.3.1 国会立法环节固定枚举（`legislative_stage` / `legislative_stage_label`）
全渠道跳过“提案引入”（`ih`/`is`等初稿），仅追踪以下5大实质里程碑（调查函及其他非法案条目均为空字符串`""`）：
- `COMMITTEE_REPORTED` -> `委员会审议报告`（GPO版本码`rh`/`rs`/`rch`/`rcs`/`rcp`或Congress API委员会报告动作）
- `PASSED_HOUSE` -> `众议院通过`（GPO版本码`eh`/`cph`/`eah`/`rfs`/`ath`或Congress API众议院通过动作）
- `PASSED_SENATE` -> `参议院通过`（GPO版本码`es`/`cps`/`eas`/`rfh`/`ats`或Congress API参议院通过动作）
- `ENROLLED` -> `两院通过·呈送总统`（GPO版本码`enr`或Congress API呈送总统动作）
- `SIGNED_INTO_LAW` -> `总统签署生效`（GovInfo `plaw.xml`且`congress >= 119`，或Congress API `Became Public Law`动作）

### 2.4 规范化文章ID规则与国会分阶段去重
`id = f"{source_prefix}-{YYYYMMDD}-{sha1(canonical_url_or_native_id)[:10]}"`，仅含小写字母、数字和连字符（安全用于文件名与URL路径）。
- 国会法案将`native_id`设为`f"{bill_id}:{legislative_stage}"`（例如`119-s-6088:PASSED_SENATE`），确保同一法案推进到下一实质里程碑时生成新`id`并触发复推（同时将`is_stage_update`置为`true`），而在同一里程碑内跨GovInfo与Congress API仍保持严格去重。

### 2.5 `feed/index.json` 契约（schema_version = 1）
```json
{
  "schema_version": 1,
  "generated_at": "2026-12-27T12:00:00Z",
  "feed_title": "US Sanctions & Legislation Watch",
  "base_web_url": "https://<owner>.github.io/<repo>/",
  "total_count": 1,
  "items": [
    {
      "id": "ofac-20261218-a1b2c3d4e5",
      "source": "ofac_recent",
      "agency_group": "OFAC",
      "agency_label": "财政部 OFAC",
      "title": "Sanctions List Updates...",
      "published_at": "2026-12-18T00:00:00Z",
      "fetched_at": "2026-12-27T12:00:00Z",
      "url": "https://ofac.treasury.gov/recent-actions/20261218/",
      "article_path": "articles/ofac-20261218-a1b2c3d4e5.json",
      "web_archive_path": "web/ofac-20261218-a1b2c3d4e5.html",
      "match_tracks": ["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"],
      "matched_rules": ["china:PRC", "sanctions:SDN"],
      "is_china_related": true,
      "china_focus_zh": "涉及上海与香港2家实体，因涉伊朗采购网络被列入OFAC SDN清单。",
      "legislative_stage": "",
      "legislative_stage_label": "",
      "is_stage_update": false,
      "raw_category": "Sanctions List Updates",
      "ai_title_zh": "",
      "ai_summary_zh": "",
      "ai_reason_zh": "",
      "content_excerpt": "前400字符官方原文摘录...",
      "content_length": 4820,
      "content_truncated": false,
      "story_parent_id": "",
      "story_update_note_zh": "",
      "related_coverage_count": 0
    }
  ]
}
```

### 2.6 `feed/articles/<id>.json` 契约
在`items[]`单条全部字段基础上，追加（`related_coverage_count`仅写入索引项，完整列表写入文章详情JSON）：
- `ai_translation_zh`（string，默认`""`）：可选LLM生成的忠实中文译文（中短篇公告完整译出，超长法案译出前段核心条款；不写入`index.json`以保持索引轻量）
- `content_text`（string）：完整清洗后的英文官方原文（保留自然段换行，严禁删改原意；若原法案超200,000字符可截断至200,000字符并置`content_truncated = true`且在文末附官方全文直链提示）
- `attachments`（array of `{"label": string, "url": string}`）：如FinCEN PDF原文或法案XML/PDF直链
- `source_metadata`（object）：如`document_number`、`bill_id`、`congress`、`fr_type`、`agencies`
- `related_coverage`（array of object，默认`[]`）：挂靠至本主条目的同期延伸报道或此前预告报道（每条含`id`/`source`/`agency_group`/`agency_label`/`title`/`ai_title_zh`/`url`/`published_at`/`ai_summary_zh`/`relation`，`relation`取`"coverage"`或`"prior_report"`，默认上限15条，按`id`与规范化`url`去重）；CI三方合并时自动并集合并双方挂靠项

### 2.6.1 跨源事件聚并与延伸报道挂靠契约（v2.9.0）
- **配置与窗口**：由`config/rules.yaml`的`story_dedup`节控制，默认`enabled: true`、`window_hours: 72`、`max_candidates: 40`、`dedup_media_sources: true`、`dedup_osint_sources: true`、`max_related_coverage: 15`。
- **单向权威层级**：T1官方一手源（从 `OFFICIAL_AGENCIES` 中排除 `house_ccp_rss` 和 `uscc_research`）> T2开源调查、国会调查函和 USCC 报告（`OSINT_AGENCIES`、`house_ccp_rss`、`uscc_research`）> T3商业外媒（`MEDIA_AGENCIES`）。同轮通过复核的候选按`(tier, published_at, stage_order, -content_length, id)`升序入库，确保官方优先站稳主位。
- **三类判定与兜底**：
  1. **T1官方源永不被压制**：对涉华官方条目，仅在72小时内存在外部报道时反向关联此前预告/调查（以`relation="prior_report"`写入官方条目的`related_coverage`），官方自身照常独立归档并按原策略通知。`house_ccp_rss` 与 `uscc_research` 豁免压制。
  2. **T3商业外媒与T2开源调查**：T3外媒无新增具名实体/处罚/法律阶段反转时判`SAME_EVENT_NO_NEW_INFO`，挂靠至主条目`related_coverage`并由`StateStore.record_merged()`记为`retired: true, merged_into: <parent_id>`（永久防重抓、永不进推送队列、不受60天否决清理影响）；T2开源调查默认独立推送，仅在纯复述已有报道且无任何新实体/穿透证据时挂靠。若后发报道有实质新进展，判`SAME_EVENT_MATERIAL_UPDATE`，写入`story_parent_id`与`story_update_note_zh`并独立推送（前缀自动加`【进展更新】`）。
  3. **Fail-Open与重绘克制**：任何LLM异常、超时、无效JSON、越级匹配或主条目读取失败均降级为`NEW_EVENT`独立放行；历史主条目追加`related_coverage`时仅重绘归档与Pages（列表显示`+N 家同期报道`、详情页渲染“同期与其他信源报道”区块），绝不改动主条目推送回执，绝不重推历史主条目。

### 2.7 去重状态文件 `data/state.json` 契约

可选映射 `source_polled_at` 以采集源为键，值为上次常规巡检尝试的 UTC 时间字符串。旧文件缺省为空，空映射不写出，合并时每源取较晚时间。配置 `poll_interval_hours` 接受有限正数。众议院涉华特设委员会、USCC、OCC、美联储、BIS 官网、Iran Watch、C4ADS、OCCRP、ICIJ、TRM Labs、Chainalysis 和 Sayari 每 6 小时巡检，连续 3 次失败告警。首次或到期尝试后即使无命中或采集失败也记录时间。按半小时调度时中间 11 轮跳过采集和该源健康评估，保留失败计数，已入队通知可照常补发。`--sources`、`--dry-run`、`--force-poll` 均绕过间隔且不改变常规巡检时间，试运行不写盘。
```json
{
  "schema_version": 1,
  "updated_at": "2026-12-27T12:00:00Z",
  "seen_ids": {
    "ofac-20261218-a1b2c3d4e5": {
      "url": "https://ofac.treasury.gov/recent-actions/20261218/",
      "title_hash": "sha1...",
      "first_seen_at": "2026-12-27T12:00:00Z",
      "notified": true,
      "pushed_channels": ["email", "feishu"]
    }
  },
  "seen_urls": {
    "https://ofac.treasury.gov/recent-actions/20261218/": "ofac-20261218-a1b2c3d4e5"
  },
  "bill_stages": {
    "119-s-6088": ["PASSED_SENATE"]
  }
}
```
幂等红线：同一URL（规范化去尾斜杠与跟踪参数）或同一`id`或同日同机构同标题指纹（财政部系`OFAC`与`FINCEN`之间额外对剥离转发前缀后的规范化标题做跨源合并，同批优先保留正文更完整者；国会法案另附`legislative_stage`）已记录在`state.json`中时，绝不重复推送；国会同一`bill_id`首次进入新里程碑时将`is_stage_update`置为`true`并追加进`bill_stages[bill_id]`；若本次推送部分通道失败，记录已成功通道，下次仅对未成功且处于有效窗口（48小时内）的条目补推，或在全部通道均未开启时仅记`notified: false`。采集器连续失败健康计数与自检告警冷却时间戳独立记录于`data/health.json`（含采集源故障键与可选`_llm_review`故障键，记录`consecutive_failures`、`last_error`及可选`last_alerted_at`；仅在失败计数或告警状态变化时更新，未到期且没有其他变更时不改写`state.json`与`index.json`）。
联邦公报同批优先正式稿，跨日按 `document_number` 识别，旧记录兼容 `fr-*` 末尾的 10 位文号摘要。正式稿到达时原位刷新公示的英文标题（同步更新 `state.json` 的 `title_hash` 与内存标题索引）、类别、URL、可用正文及附件，合并元数据并记录 `formal_publication_date`，置 `public_inspection=false`、`previously_public_inspection=true`。保留 ID、路径、原始时间、已有中文内容、涉华标注与回执（若此前公示期因 LLM 故障缺译且正文非空，转正时静默补译），更新 URL 索引、归档 JSON、HTML 和订阅索引。仅转正时触发 Pages 部署，不新增通知。

真实 LLM 否决缓存：常规 `run_pipeline` 中经真实 LLM 有效校验返回 `decision == "drop"`（严格排除 LLM 超时/网络异常触发的 Fail-Closed `"未取得有效复核结果"`）的条目，以 `retired=true, vetoed=true, notified=false, pushed_channels=[]` 写入 `state.json`（保留超过 60 天的纯 `vetoed` 记录可在保存时滚动清理），避免在回溯窗口内每 30 分钟重复调用 LLM 及偶发超时时 Fail-Open 误放；因 LLM 异常暂未放行的灰区条目不写 `state.json`，确保下一轮自动重试。`StateStore` 与 `SourceHealthStore` 支持跨并发分支的无损并集合并（`--merge-state-from`），替代 CI 中的 `git rebase -X theirs` 文本覆盖。

钉钉、飞书、邮件和网页在公示期显示预计刊登日期，转正后网页显示正式刊登日期。钉钉卡片：`safe_structured_markdown` 将段内单换行转为 CommonMark 硬换行 `  \n`、规范列表空行且不转义普通圆括号 `()`；通知栏 `title` 带机构短名，自动识别区分 `【清单移除】` 与 `【提前公示】`；`compact` 模式当中文译文不超过 `inline_translation_max_chars`（默认 650）时直出完整中文译文；Markdown 强提醒卡底部链接采用单行 `·` 分隔紧凑栏；`mention_policy` 支持 `direct_china_and_major_law`（默认：直接涉华与呈送/签署法案触发 `@`，纯 D:5 国家组例行附带提及标 `🔴【涉华·附带提及】` 走 `ActionCard` 静默入群；`config/rules.yaml` 当前启用 `quiet_hours_bj: "23:00-08:00"` 北京时间夜间免 `@` 时段，代码缺省回退仍为 `""`）；运维告警显示中文源名并标注联邦公报兜底状态。涉华条目缺少中文导读时，钉钉优先摘录至多 500 字符的涉华证据，缺失时回退至正文前 400 字符。白宫、司法部、国务院和国土安全部均适用官方涉华提醒策略。

CI 按 UTC `13,43 * * * *` 错峰运行，使用 `actions/upload-pages-artifact@v4` 上传归档。每轮以 `--no-notify` 采集归档，需要部署时待 Pages 成功后再用 `--notify-only` 发送待推文章和自检告警，回写通道回执。CI 关闭钉钉周报，CLI 保留手动 `--weekly-digest`，空周心跳默认关闭。
归档维护契约：`sanctions-watch --repair-feed`支持在不重发任何外部通知的前提下，对既有`feed/`执行正文浮层清洗、残缺正文重抓、按现行规则重筛清退历史残留误报/跨版本重复项（保留底层归档文件不物理删除，仅移出`index.json`/`index.html`/`feed.xml`），以及对Fail-Open缺译或涉华标注残缺（如规则兜底线索或未抓全混合清单主体名称）条目调用LLM回填中文标题、涉华专项标注、导读与译文。

---

## 3. 环境变量与密钥契约（GitHub Secrets / 本地运行）

所有敏感信息仅通过环境变量传入，禁止硬编码或写入同步盘文件：

| 环境变量 | 用途 | 必填 |
|---|---|---|
| `SMTP_HOST` / `SMTP_PORT` | SMTP服务器（默认`smtp.qq.com` / `465`） | 邮件通道开启时 |
| `SMTP_USER` / `SMTP_PASS` | QQ邮箱账号与16位SMTP授权码 | 邮件通道开启时 |
| `SMTP_TO` | 收件邮箱（支持逗号分隔多地址；默认同`SMTP_USER`） | 可选 |
| `FEISHU_WEBHOOK_URL` | 飞书自定义群机器人Webhook | 飞书通道开启时 |
| `FEISHU_WEBHOOK_SECRET` | 飞书机器人加签密钥 | 可选 |
| `DINGTALK_WEBHOOK_URL` | 钉钉自定义群机器人Webhook | 钉钉通道开启时 |
| `DINGTALK_WEBHOOK_SECRET` | 钉钉机器人加签密钥（`SEC...`） | 可选 |
| `DINGTALK_AT_MOBILES` | 钉钉分级强提醒`@`成员手机号列表（英文逗号分隔；配置后优先`@`指定手机号而非所有人） | 可选 |
| `DINGTALK_AT_ALL` | 钉钉分级强提醒是否`@所有人`（`true`/`false`，覆盖`rules.yaml`中的`dingtalk.at_all_on_mention`） | 可选 |
| `CONGRESS_API_KEY` | `api.data.gov` 免费Congress.gov v3 API Key | 可选（不填用GovInfo RSS） |
| `NYT_API_KEY` | `developer.nytimes.com` 免费NYT Article Search API Key | 可选（不填用NYT官方5频道RSS） |
| `LLM_API_BASE` | OpenAI兼容接口Base URL（如DeepSeek/OpenAI/Gemini兼容地址） | 可选 |
| `LLM_API_KEY` | 大模型API Key | 可选 |
| `LLM_MODEL` | 模型名（如`deepseek-chat`） | 可选 |
| `FEED_BASE_WEB_URL` | GitHub Pages根地址（用于生成卡片中的云端全文阅读链接） | 可选 |

---

## 4. 原生安卓客户端规格（`android/`）

- **包名**：`com.sanctionswatch.app`
- **应用名**：`SanctionsWatch`（中文展示名：`美制裁动态`）
- **SDK目标**：`minSdk = 26`，`compileSdk = 35`，`targetSdk = 35`，Java/Kotlin JVM Target `17`
- **架构**：单Activity Jetpack Compose + Material 3 + Room + DataStore + OkHttp + Kotlinx Serialization + WorkManager + Chrome Custom Tabs
- **版本** `versionName = 2.9.0`，`versionCode = 10`。Room `version = 3`，本次无数据库迁移。相同 ID 的公示转正沿用已读和收藏状态，不重复通知；当索引检测到已有条目的 `url`、`rawCategory`、`contentLength`、`contentTruncated` 或 `aiTitleZh` 变更时，自动标记详情缓存过期并由 `PrefetchWorker` / `openArticle` 强制重拉 `articles/<id>.json` 刷新正文与正式 PDF 附件。
- **核心界面（4 个视图）**
  1. **动态流（FeedScreen）**：顶部关键词搜索 + “全部”及 25 个来源横向 FilterChip（国会、白宫、OFAC、FinCEN、国务院、国防部、商务部、司法部、国土部、OCC、美联储、WikIran、Kharon、IranWatch、C4ADS、OCCRP、ICIJ、The Insider、TRM Labs、Chainalysis、Sayari、FT、NYT、彭博、SCMP）+ 三轨FilterChip（涉华焦点/全球制裁·管制/合规提示·分析）+「仅看未读」FilterChip + 顶栏「全部已读」快捷操作 + 下拉刷新 + 未读角标 + 红色「涉华专项标注」3行预览与立法推进胶囊徽章；
  2. **原文详情（DetailScreen）**：标题/机构/发布时间（`T00:00:00Z` 纯日历日期隐藏 `00:00 UTC` 冗余后缀，非零时刻按本地时区展示）/立法里程碑与涉华徽章 + 顶部红框「涉华专项标注」卡片 + 可折叠「中文要点导读与命中规则」卡片 +「中文译文/英文原文/中英对照」三模切换 + 长文「文内查找（计数与↑/↓段落跳转）」+ 可调字号`14sp~22sp`、长按复制与本地自定义词高亮 + 顶栏已读/未读切换、收藏与结构化双语简报分享 + 顶部与底部原文按钮（Chrome Custom Tabs）。按钮、系统通知和分享简报严格区分官方（`🔴【涉华】`）、十家开源调查（`🕵️【开源调查·涉华】`）和四家外媒（`📰【外媒·涉华】`）。只有四家外媒显示公开导语提示。`raw_category` 包含「提前公示」时提示正式刊登后链接与附件将更新。
  3. **收藏夹（BookmarksScreen）**：已收藏文章离线列表，完整支持关键词检索、25 个来源筛选、三轨筛选与未读筛选；
  4. **设置页（SettingsScreen）**：云端Feed地址与镜像前缀、`ETag`条件同步与定时周期（15/30/60分钟）、通知总开关 +「仅提醒涉华动态」/分轨道静音 + 25 个分机构静音开关、本地自定义高亮关键词增删、收藏与高亮配置SAF JSON导出/导入、系统电池优化/通知设置快捷入口。
- **离线、缓存与瘦身策略**：`FeedApiClient`支持`ETag`/`If-None-Match`（`304 Not Modified`零流量短路）；云端补译或修复正文后客户端自动无损刷新本地详情缓存，并同步清理云端已剔除的未收藏历史误报条目；提供开启R8代码与资源压缩的`release`构建配置。
- **通知分组**：`SyncWorker`发现新命中文章时，按机构与命中轨发出高优先级Android通知（Android 13+按需申请`POST_NOTIFICATIONS`权限），点击通知经DeepLink直接打开对应`DetailScreen`。
