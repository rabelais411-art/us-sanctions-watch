package com.sanctionswatch.app

import com.sanctionswatch.app.data.remote.ArticleDetailDto
import com.sanctionswatch.app.data.remote.AttachmentDto
import com.sanctionswatch.app.data.remote.FeedApiClient
import com.sanctionswatch.app.data.remote.FeedIndexDto
import com.sanctionswatch.app.data.remote.FeedJson
import com.sanctionswatch.app.data.remote.IndexFetchResult
import com.sanctionswatch.app.data.repository.BackupArticleDto
import com.sanctionswatch.app.data.repository.BackupPayloadDto
import com.sanctionswatch.app.data.repository.backupJson
import com.sanctionswatch.app.data.repository.restoreOver
import com.sanctionswatch.app.data.repository.toBackup
import java.io.IOException
import java.net.InetAddress
import java.util.UUID
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class FeedParserAndClientTest {
    private val server = MockWebServer()
    private val id = "ofac-20261218-a1b2c3d4e5"
    private val fields = """
        "id": "$id",
        "source": "ofac_recent",
        "agency_group": "OFAC",
        "agency_label": "财政部 OFAC",
        "title": "Sanctions List Updates",
        "published_at": "2026-12-18T00:00:00Z",
        "fetched_at": "2026-12-27T12:00:00Z",
        "url": "https://ofac.treasury.gov/recent-actions/20261218/",
        "article_path": "articles/$id.json",
        "web_archive_path": "web/$id.html",
        "match_tracks": ["CHINA_SANCTIONS","GLOBAL_SANCTIONS_GUIDANCE"],
        "matched_rules": ["china:PRC","sanctions:SDN"],
        "raw_category": "Sanctions List Updates",
        "ai_summary_zh": null,
        "ai_reason_zh": "命中限制措施",
        "content_excerpt": "China",
        "content_length": 11,
        "content_truncated": false,
        "future_field": {"enabled": true}
    """.trimIndent()
    private val index = """
        {
          "schema_version": 1,
          "generated_at": "2026-12-27T12:00:00Z",
          "feed_title": "US Sanctions & Legislation Watch",
          "base_web_url": "https://example.org/watch/",
          "total_count": 1,
          "items": [{$fields}]
        }
    """.trimIndent()
    private val article = """
        {
          $fields,
          "content_text": "China\n\nOFAC",
          "attachments": [{"label":"PDF","url":"https://example.org/notice.pdf"}],
          "source_metadata": {"bill_id":"hr1","congress":119,"agencies":["OFAC"]}
        }
    """.trimIndent()

    @Before
    fun start() {
        server.start(InetAddress.getLoopbackAddress(), 0)
    }

    @After
    fun stop() {
        server.shutdown()
    }

    @Test
    fun indexAndFlatDetailUseThePublishedRelativePaths() = runTest {
        server.enqueue(MockResponse().setBody(index))
        server.enqueue(MockResponse().setBody(article))
        val client = FeedApiClient(server.url("/watch").toString())
        val feed = client.fetchIndex()
        assertEquals(1, feed.schemaVersion)
        assertEquals(1, feed.totalCount)
        val item = feed.items.single()
        assertEquals(id, item.id)
        assertEquals("财政部 OFAC", item.agencyLabel)
        assertEquals("", item.aiTitleZh)
        assertEquals("", item.aiSummaryZh)
        assertEquals("命中限制措施", item.aiReasonZh)
        assertEquals("web/$id.html", item.webArchivePath)
        assertEquals(listOf("china:PRC", "sanctions:SDN"), item.matchedRules)
        assertEquals(listOf("CHINA_SANCTIONS", "GLOBAL_SANCTIONS_GUIDANCE"), item.matchTracks)
        assertFalse(item.isChinaRelated)
        assertEquals("", item.chinaFocusZh)
        assertEquals("", item.legislativeStage)
        assertEquals("", item.legislativeStageLabel)
        assertFalse(item.isStageUpdate)
        assertFalse(item.contentTruncated)
        val first = server.takeRequest()
        assertEquals("/watch/index.json", first.path)
        assertNull(first.getHeader("Authorization"))

        val body = client.fetchArticle(item.id, item.articlePath)
        assertEquals("/watch/articles/$id.json", server.takeRequest().path)
        assertEquals(item.title, body.title)
        assertEquals("", body.aiTitleZh)
        assertEquals("", body.aiTranslationZh)
        assertFalse(body.isChinaRelated)
        assertEquals("", body.chinaFocusZh)
        assertEquals("", body.legislativeStage)
        assertEquals("", body.legislativeStageLabel)
        assertFalse(body.isStageUpdate)
        assertEquals(item.publishedAt, body.publishedAt)
        assertEquals(item.contentLength, body.contentText.length)
        assertEquals("China\n\nOFAC", body.contentText)
        assertEquals("119", body.sourceMetadata.getValue("congress").jsonPrimitive.content)
        assertEquals(AttachmentDto("PDF", "https://example.org/notice.pdf"), body.attachments.single())
    }

    @Test
    fun conditionalIndexSendsBothValidatorsAndSkipsDecodingOn304() = runTest {
        val client = FeedApiClient(server.url("/watch/").toString())
        val tag = "W/\"revision-2\""
        val date = "Sun, 27 Dec 2026 12:00:00 GMT"
        server.enqueue(MockResponse().setHeader("ETag", tag).setHeader("Last-Modified", date).setBody(index))
        server.enqueue(MockResponse().setResponseCode(304))
        val first = client.fetchIndexConditional("", "   ") as IndexFetchResult.Modified
        assertEquals(FeedJson.decodeFromString<FeedIndexDto>(index), first.feed)
        assertEquals(tag, first.etag)
        assertEquals(date, first.lastModified)
        val initial = server.takeRequest()
        assertNull(initial.getHeader("If-None-Match"))
        assertNull(initial.getHeader("If-Modified-Since"))
        assertEquals(IndexFetchResult.NotModified, client.fetchIndexConditional(first.etag, first.lastModified))
        val next = server.takeRequest()
        assertEquals("/watch/index.json", next.path)
        assertEquals(tag, next.getHeader("If-None-Match"))
        assertEquals(date, next.getHeader("If-Modified-Since"))
    }

    @Test
    fun conditionalIndexValidatesChangedPayloadAndClearsAbsentHeaders() = runTest {
        val client = FeedApiClient(server.url("/").toString())
        server.enqueue(MockResponse().setBody(index))
        server.enqueue(MockResponse().setBody(index.replace("articles/$id.json", "../other.json")))
        server.enqueue(MockResponse().setResponseCode(503))
        val result = client.fetchIndexConditional(etag = "\"old\"") as IndexFetchResult.Modified
        assertEquals(id, result.feed.items.single().id)
        assertNull(result.etag)
        assertNull(result.lastModified)
        assertNull(server.takeRequest().getHeader("If-Modified-Since"))
        expectIo { client.fetchIndexConditional() }
        assertEquals("HTTP 503", expectIo { client.fetchIndexConditional() }.message)
    }

    @Test
    fun backupRoundTripIncludesUserStateDetailsAndLegislativeFields() {
        val saved = BackupArticleDto(
            id = id, source = "govinfo_bills", agencyGroup = "CONGRESS", agencyLabel = "国会",
            title = "Export Control Act", publishedAt = "2026-12-18", fetchedAt = "2026-12-27",
            url = "https://example.org/hr1", articlePath = "articles/$id.json", webArchivePath = "web/$id.html",
            matchTracks = listOf("CHINA_SANCTIONS"), matchedRules = listOf("china:PRC"), rawCategory = "Bill",
            aiTitleZh = "出口管制法", aiSummaryZh = "导读", aiReasonZh = "依据", contentExcerpt = "China",
            contentLength = 5, contentTruncated = true, updatedAt = 42L, isRead = true, isBookmarked = true,
            contentText = "China", aiTranslationZh = "中国",
            attachmentsJson = """[{"label":"PDF","url":"https://example.org/hr1.pdf"}]""",
            isChinaRelated = true, chinaFocusZh = "涉华条款", legislativeStage = "PASSED_HOUSE",
            legislativeStageLabel = "众议院通过", isStageUpdate = true,
        )
        val payload = BackupPayloadDto(
            exportedAt = 123L,
            highlightKeywords = listOf("OFAC", "出口"),
            bookmarkedArticles = listOf(saved),
        )
        val json = backupJson.encodeToString(payload)
        assertTrue(json.contains("\"schemaVersion\":1"))
        val restored = backupJson.decodeFromString<BackupPayloadDto>(json)
        assertEquals(payload, restored)
        val row = restored.bookmarkedArticles.single().toEntity()
        assertEquals(saved, row.toBackup())
        assertEquals("PDF", row.attachments.single().label)
        val complete = row.copy(
            contentText = "China and exports", contentLength = 17, contentTruncated = false,
            isRead = false, isBookmarked = false,
        )
        assertEquals(complete.copy(isBookmarked = true), row.restoreOver(complete))
        assertEquals(row, row.copy(isBookmarked = false).restoreOver(null))
        assertEquals(complete.contentText, complete.restoreOver(row).contentText)
    }

    @Test
    fun schemaOneSupportsOfficialFilingsAndInvestigations() {
        for ((agency, source, category) in listOf(
            Triple("WHITEHOUSE", "whitehouse_rss", "Presidential Actions"),
            Triple("STATE", "state_rss", "Press Release"),
            Triple("STATE", "federal_register", "Notice"),
            Triple("DOJ", "doj_news", "Press Release"),
            Triple("DHS", "federal_register", "Notice · 提前公示"),
            Triple("OCC", "occ_rss", "Enforcement"),
            Triple("FED", "fed_enforcement_rss", "Enforcement"),
            Triple("CONGRESS", "uscc_research", "Research"),
            Triple("TRMLABS", "trmlabs_rss", "Investigation"),
            Triple("CHAINALYSIS", "chainalysis_rss", "Investigation"),
            Triple("SAYARI", "sayari_rss", "Investigation"),
            Triple("ICIJ", "icij_rss", "Investigation"),
            Triple("THEINSIDER", "theinsider_rss", "Investigation"),
            Triple("KHARON", "kharon_rss", "Investigation"),
        )) {
            val prefix = when (source) {
                "federal_register" -> "fr"
                "uscc_research" -> "uscc"
                else -> agency.lowercase()
            }
            val articleId = "$prefix-20261218-a1b2c3d4e5"
            val row = """
                "id": "$articleId",
                "source": "$source",
                "agency_group": "$agency",
                "title": "$agency update",
                "published_at": "2026-12-18T00:00:00Z",
                "fetched_at": "2026-12-27T12:00:00Z",
                "url": "https://example.org/$articleId",
                "article_path": "articles/$articleId.json",
                "match_tracks": ["CHINA_SANCTIONS"],
                "is_china_related": true,
                "raw_category": "$category"
            """.trimIndent()
            val feed = FeedJson.decodeFromString<FeedIndexDto>(index.replace(fields, row))
            val detail = FeedJson.decodeFromString<ArticleDetailDto>(
                """{$row, "content_text": "$agency text",
                    "attachments": [{"label":"PDF","url":"https://example.org/notice.pdf"}]}"""
            )
            val item = feed.items.single()
            assertEquals(1, feed.schemaVersion)
            assertEquals(agency, item.agencyGroup)
            assertEquals(agency, detail.agencyGroup)
            assertEquals(articleId, item.id)
            assertEquals(item.id, detail.id)
            assertEquals("articles/$articleId.json", item.articlePath)
            assertEquals(item.articlePath, detail.articlePath)
            assertEquals(source, item.source)
            assertEquals(source, detail.source)
            assertEquals(category, item.rawCategory)
            assertEquals(category, detail.rawCategory)
            assertEquals("$agency text", detail.contentText)
            assertEquals("PDF", detail.attachments.single().label)
        }
    }

    @Test
    fun schemaOneIndexAndFlatDetailDecodeV2ChinaAndLegislativeFields() {
        val bill = """
            "id": "bill-20261227-0123456789",
            "source": "govinfo_bills",
            "agency_group": "CONGRESS",
            "title": "Export Control Act",
            "published_at": "2026-12-27T00:00:00Z",
            "fetched_at": "2026-12-27T12:00:00Z",
            "url": "https://example.org/hr1",
            "article_path": "articles/bill-20261227-0123456789.json",
            "match_tracks": ["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"],
            "is_china_related": true,
            "china_focus_zh": "限制向上海某企业出口芯片。",
            "legislative_stage": "PASSED_HOUSE",
            "legislative_stage_label": "众议院通过",
            "is_stage_update": true
        """.trimIndent()
        val feed = FeedJson.decodeFromString<FeedIndexDto>(index.replace(fields, bill))
        val item = feed.items.single()
        val detail = FeedJson.decodeFromString<ArticleDetailDto>("""{$bill, "content_text": "Export controls"}""")
        assertEquals(1, feed.schemaVersion)
        assertEquals(listOf("CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"), item.matchTracks)
        assertTrue(item.isChinaRelated)
        assertEquals("限制向上海某企业出口芯片。", item.chinaFocusZh)
        assertEquals("PASSED_HOUSE", item.legislativeStage)
        assertEquals("众议院通过", item.legislativeStageLabel)
        assertTrue(item.isStageUpdate)
        assertEquals(item.matchTracks, detail.matchTracks)
        assertTrue(detail.isChinaRelated)
        assertEquals(item.chinaFocusZh, detail.chinaFocusZh)
        assertEquals(item.legislativeStage, detail.legislativeStage)
        assertEquals(item.legislativeStageLabel, detail.legislativeStageLabel)
        assertTrue(detail.isStageUpdate)
    }

    @Test
    fun chineseTitleAndTranslationSurviveWithoutChangingTheOriginal() = runTest {
        val titled = """$fields, "ai_title_zh": "制裁名单更新" """
        val translated = """$titled, "ai_translation_zh": "中国\n\n外国资产控制办公室" """
        server.enqueue(MockResponse().setBody(index.replace(fields, titled)))
        server.enqueue(MockResponse().setBody(article.replace(fields, translated)))
        val client = FeedApiClient(server.url("/watch/").toString())
        val item = client.fetchIndex().items.single()
        val detail = client.fetchArticle(item.id, item.articlePath)
        assertEquals("制裁名单更新", item.aiTitleZh)
        assertEquals(item.aiTitleZh, detail.aiTitleZh)
        assertEquals("中国\n\n外国资产控制办公室", detail.aiTranslationZh)
        assertEquals("Sanctions List Updates", item.title)
        assertEquals(item.title, detail.title)
        assertEquals("China\n\nOFAC", detail.contentText)
    }

    @Test
    fun eitherChineseFieldMayBeAbsentIndependently() {
        val titleOnly = FeedJson.decodeFromString<ArticleDetailDto>(
            article.replace(fields, """$fields, "ai_title_zh": "名单更新" """)
        )
        val translationOnly = FeedJson.decodeFromString<ArticleDetailDto>(
            article.replace(fields, """$fields, "ai_translation_zh": "译文" """)
        )
        assertEquals("名单更新", titleOnly.aiTitleZh)
        assertEquals("", titleOnly.aiTranslationZh)
        assertEquals("", translationOnly.aiTitleZh)
        assertEquals("译文", translationOnly.aiTranslationZh)
    }

    @Test
    fun testConnectionUsesEditedMirrorPrefixAndActualItemCount() = runTest {
        server.enqueue(MockResponse().setBody(index))
        val client = FeedApiClient("https://example.org/watch/index.json", server.url("/proxy").toString())
        assertEquals(1, client.testConnection())
        assertEquals("/proxy/https://example.org/watch/index.json", server.takeRequest().path)
    }

    @Test
    fun explicitBearerHeaderStaysWithTheConfiguredClient() = runTest {
        val value = UUID.randomUUID().toString()
        val root = server.url("/").toString()
        server.enqueue(MockResponse().setBody(index))
        server.enqueue(MockResponse().setBody(index))
        FeedApiClient(root, bearerToken = value).testConnection()
        FeedApiClient(root).testConnection()
        assertEquals("Bearer $value", server.takeRequest().getHeader("Authorization"))
        assertNull(server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun invalidHttpAndMalformedOrIncompatibleJsonFailClosed() = runTest {
        val client = FeedApiClient(server.url("/").toString())
        server.enqueue(MockResponse().setResponseCode(503))
        server.enqueue(MockResponse().setBody("{broken"))
        server.enqueue(MockResponse().setBody(index.replace("\"schema_version\": 1", "\"schema_version\": 2")))
        server.enqueue(MockResponse().setBody(index.replace("articles/$id.json", "../other.json")))
        server.enqueue(MockResponse().setBody(article.replace(id, "different-id")))
        server.enqueue(MockResponse().setBody(article.replace("China\\n\\nOFAC", "")))
        assertEquals("HTTP 503", expectIo { client.fetchIndex() }.message)
        expectIo { client.fetchIndex() }
        expectIo { client.fetchIndex() }
        expectIo { client.fetchIndex() }
        expectIo { client.fetchArticle(id) }
        expectIo { client.fetchArticle(id) }
        assertEquals(6, server.requestCount)
    }

    @Test
    fun rejectsForeignArticlePathBeforeNetworkAccess() = runTest {
        val item = FeedJson.decodeFromString<FeedIndexDto>(index).items.single()
        val client = FeedApiClient(server.url("/").toString())
        val result = runCatching { client.fetchArticle(item.id, "https://example.org/other.json") }
        assertTrue(result.exceptionOrNull() is IllegalArgumentException)
        assertEquals(0, server.requestCount)
    }

    private suspend fun expectIo(block: suspend () -> Unit): IOException {
        try {
            block()
        } catch (error: IOException) {
            return error
        }
        throw AssertionError("Expected IOException")
    }
}
