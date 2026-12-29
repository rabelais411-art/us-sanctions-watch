# SPEC.md：美国制裁动态监测系统与安卓客户端技术契约

版本：v2.3（2026-12-28新增WikIran/FT/NYT涉华制裁监测与钉钉主力升级冻结，向下兼容`schema_version=1`）
适用范围：`软件开发/美国制裁监测/`全栈工程（Python云端监测引擎 + GitHub Actions发布 + 交互式双语Web站/RSS + 原生Android客户端`SanctionsWatch`）

---

## 1. 系统分层与目录边界

源码正本全部存放于同步盘项目目录（严禁出现`.git/`、`.gradle/`、`.venv/`、`.github/`、`build/`、`local.properties`、运行态缓存或任何密钥文件）：

```text
美国制裁监测/
├── AGENTS.md
├── CLAUDE.md
├── PROJECT_BASELINE.md
├── DECISIONS.md
├── SPEC.md
├── config/
│   └── rules.yaml                # 分源双轨筛选规则与LLM配置
├── monitor/                      # Python 3.10+ 云端监测/筛选/推送/发布引擎
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── src/sanctions_watch/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   ├── config.py
│   │   ├── collectors/
│   │   │   ├── __init__.py
│   │   │   ├── base.py
│   │   │   ├── ofac.py           # OFAC index.json + Treasury Press Releases
│   │   │   ├── fincen.py         # FinCEN Advisories/Press/Enforcement (+ PDF文本)
│   │   │   ├── dod.py            # DoD/war.gov RSS (+ TLS降级提取)
│   │   │   ├── bis_commerce.py   # BIS __NEXT_DATA__ + 详情页
│   │   │   ├── federal_register.py # FR API (BIS/OFAC/FinCEN/DoD/Commerce)
│   │   │   ├── congress.py       # GovInfo Bills/PLaw RSS+HTM + 可选Congress.gov v3 API
│   │   │   ├── wikiran.py        # WikIran 开源泄密与调查全文（月粒度时间+永久去重）
│   │   │   └── media_rss.py      # 金融时报FT与纽约时报NYT官方公开RSS (+ 可选NYT Article Search API)
│   │   ├── classifier/
│   │   │   ├── __init__.py
│   │   │   ├── rules_engine.py
│   │   │   └── llm_reviewer.py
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

---

## 2. 核心固定枚举与数据契约（Python与Android严格一致）

### 2.1 `agency_group` 固定枚举（5大美国官方机构 + 3大外部开源调查与外媒）
- `CONGRESS`：美国国会（显示名：`美国国会`）
- `OFAC`：美国财政部OFAC及财政部制裁通稿（显示名：`财政部 OFAC`）
- `FINCEN`：美国财政部FinCEN（显示名：`财政部 FinCEN`）
- `DOD`：美国国防部（显示名：`美国国防部`）
- `COMMERCE`：美国商务部及BIS（显示名：`商务部 / BIS`）
- `WIKIRAN`：WikIran开源泄密与制裁规避调查平台（显示名：`WikIran 调查`，仅收涉制裁/规避制裁且涉华/港澳主体条目）
- `FT` 英国《金融时报》公开 RSS，显示名为「金融时报 FT」。
- `NYT` 《纽约时报》公开 RSS 及可选 Article Search API，显示名为「纽约时报 NYT」。

外部来源仅进入 `CHINA_SANCTIONS`。复核只保留具名中国大陆、香港、澳门主体实质涉及制裁、次级制裁、规避或清单的材料，或中国金融机构（含明确的银行群体）为涉制裁交易对手提供结算、清算、融资等服务或因此面临风险的报道。宏观出口管制、芯片禁令、关税及一般贸易报道排除。

FT、NYT 同时要求涉华、严格制裁或清单信号，以及银行、交易对手或具体主体线索。仅凭公开材料复核，模型不可用时不推送。WikIran 保留涉华与严格制裁或规避信号双重命中的高置信度规则，允许模型否决。

### 2.2 `source` 细分采集器标识
- `ofac_recent`、`treasury_press` -> `agency_group = "OFAC"`
- `fincen_advisories`、`fincen_press`、`fincen_enforcement` -> `agency_group = "FINCEN"`
- `dod_rss` -> `agency_group = "DOD"`
- `bis_news` -> `agency_group = "COMMERCE"`
- `federal_register` -> 按主机构slug动态映射（子局优先于父部委）：`foreign-assets-control-office`->`OFAC`、`investment-security-office`->`OFAC`（E.O. 14105对外投资审查与CFIUS）、`financial-crimes-enforcement-network`->`FINCEN`、`defense-department`->`DOD`、`industry-and-security-bureau`/`commerce-department`->`COMMERCE`
  - 默认启用 `sources.federal_register.include_public_inspection`。核心机构与商务部分组，先查正式刊登，再查 Public Inspection。公示采用 `filed_at`，缺失时取刊登日期，未来日期按本轮时间处理。正文依次取纯文本、PDF、目录摘要，卡片及归档页标注预计刊登日期。
- `govinfo_bills`、`govinfo_plaw`、`congress_api` -> `agency_group = "CONGRESS"`
- `wikiran` -> `agency_group = "WIKIRAN"`（ID前缀`wikiran`）
- `ft_rss` -> `agency_group = "FT"`（ID前缀`ft`，自动剔除`?syn-*`动态分发参数并以`guid`去重）
- `nyt_rss`、`nyt_api` -> `agency_group = "NYT"`（ID前缀`nyt` / `nyt-api`）

### 2.3 `match_tracks` 固定枚举（三类触发轨）
- `CHINA_SANCTIONS`：涉及中国或中国主体（含大陆/港澳/涉军企业等）的制裁、出口管制或限制措施（同时置`is_china_related = true`）
- `GLOBAL_SANCTIONS_CONTROL`：全球制裁措施与出口管制动态（含非涉华OFAC行动、BIS出口管制/实体清单/执法、FinCEN 311条与制裁规避执法、DoD 1260H/军工供应链禁令、国会实质里程碑制裁/出口管制法案）
- `GLOBAL_SANCTIONS_GUIDANCE`：制裁与出口管制相关的Alert、Guidance、Advisory、Analysis、FAQ或合规通告（即使与中国无关）

### 2.3.1 国会立法环节固定枚举（`legislative_stage` / `legislative_stage_label`）
全渠道跳过“提案引入”（`ih`/`is`等初稿），仅追踪以下5大实质里程碑（非国会条目均为空字符串`""`）：
- `COMMITTEE_REPORTED` -> `委员会审议报告`（GPO版本码`rh`/`rs`/`rch`/`rcs`/`rcp`或Congress API委员会报告动作）
- `PASSED_HOUSE` -> `众议院通过`（GPO版本码`eh`/`cph`/`eah`/`rfs`/`ath`或Congress API众议院通过动作）
- `PASSED_SENATE` -> `参议院通过`（GPO版本码`es`/`cps`/`eas`/`rfh`/`ats`或Congress API参议院通过动作）
- `ENROLLED` -> `两院通过·呈送总统`（GPO版本码`enr`或Congress API呈送总统动作）
- `SIGNED_INTO_LAW` -> `总统签署生效`（GovInfo `plaw.xml`且`congress >= 119`，或Congress API `Became Public Law`动作）

### 2.4 规范化文章ID规则与国会分阶段去重
`id = f"{source_prefix}-{YYYYMMDD}-{sha1(canonical_url_or_native_id)[:10]}"`，仅含小写字母、数字和连字符（安全用于文件名与URL路径）。
- 国会条目将`native_id`设为`f"{bill_id}:{legislative_stage}"`（例如`119-s-6088:PASSED_SENATE`），确保同一法案推进到下一实质里程碑时生成新`id`并触发复推（同时将`is_stage_update`置为`true`），而在同一里程碑内跨GovInfo与Congress API仍保持严格去重。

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
      "content_truncated": false
    }
  ]
}
```

### 2.6 `feed/articles/<id>.json` 契约
在`items[]`单条全部字段基础上，追加：
- `ai_translation_zh`（string，默认`""`）：可选LLM生成的忠实中文译文（中短篇公告完整译出，超长法案译出前段核心条款；不写入`index.json`以保持索引轻量）
- `content_text`（string）：完整清洗后的英文官方原文（保留自然段换行，严禁删改原意；若原法案超200,000字符可截断至200,000字符并置`content_truncated = true`且在文末附官方全文直链提示）
- `attachments`（array of `{"label": string, "url": string}`）：如FinCEN PDF原文或法案XML/PDF直链
- `source_metadata`（object）：如`document_number`、`bill_id`、`congress`、`fr_type`、`agencies`

### 2.7 去重状态文件 `data/state.json` 契约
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
幂等红线：同一URL（规范化去尾斜杠与跟踪参数）或同一`id`或同日同机构同标题指纹（财政部系`OFAC`与`FINCEN`之间额外对剥离转发前缀后的规范化标题做跨源合并，同批优先保留正文更完整者；国会条目另附`legislative_stage`）已记录在`state.json`中时，绝不重复推送；国会同一`bill_id`首次进入新里程碑时将`is_stage_update`置为`true`并追加进`bill_stages[bill_id]`；若本次推送部分通道失败，记录已成功通道，下次仅对未成功且处于有效窗口（48小时内）的条目补推，或在全部通道均未开启时仅记`notified: false`。采集器连续失败健康计数与自检告警冷却时间戳独立记录于`data/health.json`（含采集源故障键与可选`_llm_review`故障键，记录`consecutive_failures`、`last_error`及可选`last_alerted_at`；仅在失败计数或告警状态变化时更新，正常无故障空跑零文件写入，避免污染`state.json`与`index.json`）。
联邦公报同批优先正式稿。跨日以 `seen_ids` 中可选的 `document_number` 合并回执，旧记录按 `fr-*` 末尾的 10 位文号摘要识别。公示已推送后，正式稿不重复通知，保持 `schema_version=1`。

CI 每 30 分钟以 `--no-notify` 采集归档，需要部署时待 Pages 成功后再用 `--notify-only` 发送待推文章和自检告警，回写通道回执。CI 关闭钉钉周报，CLI 保留手动 `--weekly-digest`，空周心跳默认关闭。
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
- **核心界面（4大功能视图，v2.1）**：
  1. **动态流（FeedScreen）**：顶部关键词搜索 + 5大机构横向FilterChip（全部/国会/OFAC/FinCEN/国防部/商务部）+ 三轨FilterChip（涉华焦点/全球制裁·管制/合规提示·分析）+「仅看未读」FilterChip + 顶栏「全部已读」快捷操作 + 下拉刷新 + 未读角标 + 红色「涉华专项标注」3行预览与立法推进胶囊徽章；
  2. **原文详情（DetailScreen）**：标题/机构/发布时间/立法里程碑与涉华徽章 + 顶部红框「涉华专项标注」卡片 + 可折叠「中文要点导读与命中规则」卡片 +「中文译文/英文原文/中英对照」三模切换 + 长文「文内查找（计数与↑/↓段落跳转）」+ 可调字号`14sp~22sp`、长按复制与本地自定义词高亮 + 顶栏已读/未读切换、收藏与结构化双语简报分享 + 顶部与底部「打开官方原文链接」按钮（Chrome Custom Tabs）；
  3. **收藏夹（BookmarksScreen）**：已收藏文章离线列表，完整支持关键词检索、5大机构筛选、三轨筛选与未读筛选；
  4. **设置页（SettingsScreen）**：云端Feed地址与镜像前缀、`ETag`条件同步与定时周期（15/30/60分钟）、通知总开关 +「仅提醒涉华动态」/分轨道静音 + 分机构静音开关、本地自定义高亮关键词增删、收藏与高亮配置SAF JSON导出/导入、系统电池优化/通知设置快捷入口。
- **离线、缓存与瘦身策略**：`FeedApiClient`支持`ETag`/`If-None-Match`（`304 Not Modified`零流量短路）；云端补译或修复正文后客户端自动无损刷新本地详情缓存，并同步清理云端已剔除的未收藏历史误报条目；提供开启R8代码与资源压缩的`release`构建配置。
- **通知分组**：`SyncWorker`发现新命中文章时，按机构与命中轨发出高优先级Android通知（Android 13+按需申请`POST_NOTIFICATIONS`权限），点击通知经DeepLink直接打开对应`DetailScreen`。
