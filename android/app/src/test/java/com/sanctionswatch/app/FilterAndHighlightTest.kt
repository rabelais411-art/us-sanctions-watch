package com.sanctionswatch.app

import com.sanctionswatch.app.data.AGENCIES
import com.sanctionswatch.app.data.EXTERNAL_AGENCIES
import com.sanctionswatch.app.data.MEDIA_AGENCIES
import com.sanctionswatch.app.data.OSINT_AGENCIES
import com.sanctionswatch.app.data.TRACKS
import com.sanctionswatch.app.data.canonicalUrl
import com.sanctionswatch.app.data.local.IndexUpdate
import com.sanctionswatch.app.data.matchesTrack
import com.sanctionswatch.app.data.notificationCandidates
import com.sanctionswatch.app.data.remote.DEFAULT_FEED_BASE_URL
import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import com.sanctionswatch.app.data.remote.isArticleId
import com.sanctionswatch.app.data.remote.normalizeBaseUrl
import com.sanctionswatch.app.data.remote.normalizeMirrorPrefix
import com.sanctionswatch.app.data.repository.detailRefreshNeeded
import com.sanctionswatch.app.data.repository.indexChanges
import com.sanctionswatch.app.ui.agencyLabel
import com.sanctionswatch.app.ui.chinaPrefixRes
import com.sanctionswatch.app.ui.detail.SearchMatch
import com.sanctionswatch.app.ui.detail.bilingualText
import com.sanctionswatch.app.ui.detail.findMatchesInBlocks
import com.sanctionswatch.app.ui.detail.highlightRanges
import com.sanctionswatch.app.ui.detail.readingBlocks
import com.sanctionswatch.app.ui.formatDate
import com.sanctionswatch.app.ui.formatPublication
import com.sanctionswatch.app.ui.isPublicInspection
import com.sanctionswatch.app.ui.showsMediaLead
import com.sanctionswatch.app.ui.sourceLabel
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class FilterAndHighlightTest {
    private val china = "CHINA_SANCTIONS"
    private val control = "GLOBAL_SANCTIONS_CONTROL"
    private val guidance = "GLOBAL_SANCTIONS_GUIDANCE"

    @Test
    fun twentyFiveAgenciesUseDistinctLabelsAndRespectMutes() {
        assertEquals(
            listOf(
                "CONGRESS", "WHITEHOUSE", "OFAC", "FINCEN", "STATE", "DOD", "COMMERCE",
                "DOJ", "DHS", "OCC", "FED", "WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER",
                "TRMLABS", "CHAINALYSIS", "SAYARI", "FT", "NYT", "BLOOMBERG", "SCMP",
            ),
            AGENCIES,
        )
        assertEquals(setOf("WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER",
            "TRMLABS", "CHAINALYSIS", "SAYARI"), OSINT_AGENCIES)
        assertEquals(setOf("FT", "NYT", "BLOOMBERG", "SCMP"), MEDIA_AGENCIES)
        assertEquals(AGENCIES.drop(11).toSet(), EXTERNAL_AGENCIES)
        for ((agency, full, short) in listOf(
            Triple("WHITEHOUSE", R.string.whitehouse, R.string.short_whitehouse),
            Triple("STATE", R.string.state, R.string.short_state),
            Triple("DOJ", R.string.doj, R.string.short_doj),
            Triple("OCC", R.string.occ, R.string.short_occ),
            Triple("FED", R.string.fed, R.string.short_fed),
            Triple("TRMLABS", R.string.trmlabs, R.string.short_trmlabs),
            Triple("CHAINALYSIS", R.string.chainalysis, R.string.short_chainalysis),
            Triple("SAYARI", R.string.sayari, R.string.short_sayari),
            Triple("DHS", R.string.dhs, R.string.short_dhs),
            Triple("KHARON", R.string.kharon, R.string.short_kharon),
            Triple("CONGRESS", R.string.congress, R.string.short_congress),
            Triple("OFAC", R.string.ofac, R.string.short_ofac),
            Triple("FINCEN", R.string.fincen, R.string.short_fincen),
            Triple("DOD", R.string.dod, R.string.short_dod),
            Triple("COMMERCE", R.string.commerce, R.string.short_commerce),
            Triple("WIKIRAN", R.string.wikiran, R.string.short_wikiran),
            Triple("FT", R.string.ft, R.string.short_ft),
            Triple("NYT", R.string.nyt, R.string.short_nyt),
            Triple("IRANWATCH", R.string.iranwatch, R.string.short_iranwatch),
            Triple("C4ADS", R.string.c4ads, R.string.short_c4ads),
            Triple("OCCRP", R.string.occrp, R.string.short_occrp),
            Triple("ICIJ", R.string.icij, R.string.short_icij),
            Triple("THEINSIDER", R.string.theinsider, R.string.short_theinsider),
            Triple("BLOOMBERG", R.string.bloomberg, R.string.short_bloomberg),
            Triple("SCMP", R.string.scmp, R.string.short_scmp),
        )) {
            assertEquals(full, agencyLabel(agency))
            assertEquals(short, agencyLabel(agency, short = true))
        }
        val rows = AGENCIES.map { item(it).copy(agencyGroup = it) }
        for (muted in AGENCIES) {
            assertEquals(rows.filterNot { it.agencyGroup == muted },
                notificationCandidates(emptyList(), rows, true, setOf(muted)))
        }
    }

    @Test
    fun sourceButtonsAndShareLabelsDistinguishInvestigationsAndMedia() {
        for (agency in AGENCIES - EXTERNAL_AGENCIES) {
            if (agency !in setOf("OCC", "FED")) {
                assertEquals(R.string.detail_official, sourceLabel(agency))
                assertEquals(R.string.detail_share_source, sourceLabel(agency, share = true))
            }
            assertFalse(showsMediaLead(agency))
            assertEquals(R.string.notification_china, chinaPrefixRes(agency))
        }
        assertEquals(R.string.detail_wikiran, sourceLabel("WIKIRAN"))
        assertEquals(R.string.detail_share_wikiran, sourceLabel("WIKIRAN", share = true))
        assertEquals(R.string.detail_kharon, sourceLabel("KHARON"))
        assertEquals(R.string.detail_share_kharon, sourceLabel("KHARON", share = true))
        for (agency in OSINT_AGENCIES) {
            assertFalse(showsMediaLead(agency))
            assertEquals(R.string.notification_china_osint, chinaPrefixRes(agency))
        }
        for ((agency, button, share) in listOf(
            Triple("OCC", R.string.detail_occ, R.string.detail_share_occ),
            Triple("FED", R.string.detail_fed, R.string.detail_share_fed),
            Triple("TRMLABS", R.string.detail_trmlabs, R.string.detail_share_trmlabs),
            Triple("CHAINALYSIS", R.string.detail_chainalysis, R.string.detail_share_chainalysis),
            Triple("SAYARI", R.string.detail_sayari, R.string.detail_share_sayari),
            Triple("IRANWATCH", R.string.detail_iranwatch, R.string.detail_share_iranwatch),
            Triple("C4ADS", R.string.detail_c4ads, R.string.detail_share_c4ads),
            Triple("OCCRP", R.string.detail_occrp, R.string.detail_share_occrp),
            Triple("ICIJ", R.string.detail_icij, R.string.detail_share_icij),
            Triple("THEINSIDER", R.string.detail_theinsider, R.string.detail_share_theinsider),
            Triple("BLOOMBERG", R.string.detail_bloomberg, R.string.detail_share_bloomberg),
            Triple("SCMP", R.string.detail_scmp, R.string.detail_share_scmp),
        )) {
            assertEquals(button, sourceLabel(agency))
            assertEquals(share, sourceLabel(agency, share = true))
        }
        for (agency in listOf("FT", "NYT")) {
            assertEquals(R.string.detail_media, sourceLabel(agency))
            assertEquals(R.string.detail_share_media, sourceLabel(agency, share = true))
        }
        for (agency in MEDIA_AGENCIES) {
            assertTrue(showsMediaLead(agency))
            assertEquals(R.string.notification_china_media, chinaPrefixRes(agency))
        }
    }

    @Test
    fun formalPublicationUpdatesExistingIndexWithoutNotifyingAgain() {
        val filing = item("fr-20261223-0123456789").copy(
            source = "federal_register", agencyGroup = "DHS", rawCategory = "Notice · 提前公示",
        )
        val formal = filing.copy(
            title = "UFLPA notice", rawCategory = "Notice", url = "https://example.org/formal", contentLength = 1024,
        )
        assertTrue(isPublicInspection(filing.rawCategory))
        assertFalse(isPublicInspection(formal.rawCategory))
        assertTrue(detailRefreshNeeded(filing, formal))
        assertEquals(listOf(IndexUpdate(formal, 42L)), indexChanges(mapOf(filing.id to filing), listOf(formal), 42L))
        assertTrue(notificationCandidates(listOf(filing), listOf(formal), true, emptySet()).isEmpty())
    }

    @Test
    fun onlyChangesToDetailFieldsInvalidateAnExistingArticle() {
        val filing = item("fr-20261223-0123456789").copy(
            source = "federal_register", agencyGroup = "DHS", rawCategory = "Notice · 提前公示", contentLength = 42,
        )
        assertFalse(detailRefreshNeeded(null, filing))
        assertFalse(detailRefreshNeeded(filing, filing.copy()))
        assertFalse(detailRefreshNeeded(filing, filing.copy(fetchedAt = "2026-12-28T12:00:00Z")))
        listOf(
            filing.copy(url = "https://example.org/formal"),
            filing.copy(rawCategory = "Notice"),
            filing.copy(title = "UFLPA Entity List update"),
            filing.copy(contentLength = 43),
            filing.copy(contentTruncated = true),
            filing.copy(aiTitleZh = "清单更新"),
            filing.copy(aiSummaryZh = "正式刊登"),
            filing.copy(chinaFocusZh = "涉及中国企业"),
        ).forEach { changed ->
            assertTrue(detailRefreshNeeded(filing, changed))
        }
    }

    @Test
    fun canonicalUrlSortsRepeatedParametersAndLimitsSyndicationStrippingToFt() {
        for (host in listOf("ft.com", "www.ft.com")) {
            val base = "https://$host/content/story"
            assertEquals(
                "$base?a=1&a=2&b=3",
                canonicalUrl("$base/?b=3&syn-id=x&a=2&_ga=y&SyN-link=z&a=1&utm_source=rss#top"),
            )
        }
        assertEquals(
            "https://notft.com/news?flag=&id=42&syn-id=keep",
            canonicalUrl("https://notft.com/news?syn-id=keep&_GA=x&id=42&flag"),
        )
        assertEquals("https://ft.com?q=a+b", canonicalUrl("https://ft.com/?q=a%20b&syn-ref=rss"))
    }

    @Test
    fun publicationKeepsCalendarDatesAndFormatsRealTimesInTheLocalZone() {
        val date = "2026-12-18"
        for (iso in listOf(date, "${date}T00:00:00Z", "${date}T00:00:00.000+00:00")) {
            assertEquals(formatDate(date), formatPublication(iso))
        }
        val local = DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT)
            .withLocale(Locale.getDefault()).withZone(ZoneId.systemDefault())
        for (iso in listOf("2026-12-18T23:45:30Z", "2026-12-18T00:00:00.000000001Z")) {
            assertEquals(local.format(Instant.parse(iso)), formatPublication(iso))
        }
        assertEquals(
            local.format(Instant.parse("2026-12-18T22:00:00Z")),
            formatPublication("2026-12-19T00:00:00+02:00"),
        )
    }

    @Test
    fun threeTracksMatchExactNamesAndAllowMultipleHits() {
        assertEquals(listOf(china, control, guidance), TRACKS)
        assertTrue(matchesTrack(listOf(china, guidance), china))
        assertTrue(matchesTrack(listOf(china, guidance), guidance))
        assertTrue(matchesTrack(listOf(control), control))
        assertTrue(matchesTrack(listOf(china), null))
        assertFalse(matchesTrack(listOf(china), guidance))
        assertFalse(matchesTrack(listOf(control), guidance))
        assertFalse(matchesTrack(listOf(guidance), control))
        assertFalse(matchesTrack(listOf(guidance), "GUIDANCE"))
        assertFalse(matchesTrack(emptyList(), china))
        assertTrue(matchesTrack(emptyList(), china, isChinaRelated = true))
        assertTrue(matchesTrack(listOf(control), china, isChinaRelated = true))
        assertFalse(matchesTrack(listOf(control), guidance, isChinaRelated = true))
    }

    @Test
    fun eachNewFieldAloneTriggersAnIndexUpdate() {
        val old = item("bill").copy(agencyGroup = "CONGRESS", source = "govinfo_bills")
        val known = mapOf(old.id to old)
        val now = 1234L
        assertTrue(indexChanges(known, listOf(old.copy()), now).isEmpty())
        listOf(
            old.copy(isChinaRelated = true),
            old.copy(chinaFocusZh = "限制出口"),
            old.copy(legislativeStage = "PASSED_HOUSE"),
            old.copy(legislativeStageLabel = "众议院通过"),
            old.copy(isStageUpdate = true),
        ).forEach { changed ->
            assertEquals(listOf(IndexUpdate(changed, now)), indexChanges(known, listOf(changed), now))
        }
    }

    @Test
    fun highlightsLiteralTermsWithCorrectUtf16OffsetsAndNoOverlaps() {
        val text = "📎 PRC and ENTITY LIST [BIS] C++ prc"
        val terms = setOf(" PRC ", "Entity", "entity list", "[BIS]", "c++", "")
        val spans = highlightRanges(text, terms)
        assertEquals(listOf("PRC", "ENTITY LIST", "[BIS]", "C++", "prc"), spans.map { text.substring(it) })
        assertEquals(3..5, spans.first())
        assertTrue(spans.zipWithNext().all { (a, b) -> a.last < b.first })
        assertEquals(listOf(0..2, 3..4), highlightRanges("ababa", setOf("aba", "ba")))
        assertTrue(highlightRanges("OFAC", emptySet()).isEmpty())
        assertTrue(highlightRanges("", setOf("OFAC")).isEmpty())
    }

    @Test
    fun literalSearchMapsStartsAcrossBlocksAndKeepsUtf16Offsets() {
        val text = "📎 OFAC\nofac\n[OfAc]"
        val blocks = listOf(0..4, 5..7, 8..12, 13..18)
        assertEquals(
            listOf(SearchMatch(3..6, 0), SearchMatch(8..11, 2), SearchMatch(14..17, 3)),
            findMatchesInBlocks(text, blocks, "  oFaC "),
        )
        assertEquals(listOf(SearchMatch(13..18, 3)), findMatchesInBlocks(text, blocks, "[OFAC]"))
        assertEquals(listOf(SearchMatch(5..9, 1)), findMatchesInBlocks(text, blocks, "AC\nOF"))
        assertTrue(findMatchesInBlocks(text, blocks, " ").isEmpty())
        assertTrue(findMatchesInBlocks(text, blocks, ".*").isEmpty())
        assertTrue(findMatchesInBlocks(text, emptyList(), "OFAC").isEmpty())
    }

    @Test
    fun bilingualReadingKeepsBothLanguagesAndAllUntranslatedParagraphs() {
        val original = "OFAC\r\nExports"
        val paired = bilingualText("财政部\n出口", original, "中文", "English")
        assertEquals("财政部\nOFAC\r\n\n出口\nExports", paired)
        val hits = highlightRanges(paired, setOf("出口", "ofac"))
        assertEquals(listOf("OFAC", "出口"), hits.map { paired.substring(it) })

        val longOriginal = original + "\r\n" + "📎".repeat(5_000) + "\nFinal clause."
        val partial = bilingualText("节译", longOriginal, "中文", "English")
        assertEquals("中文\n节译\n\nEnglish\n$longOriginal", partial)
        assertEquals(partial, readingBlocks(partial).joinToString("") { partial.substring(it) })
    }

    @Test
    fun longArticleBlocksDoNotDropTextOrBreakSurrogatePairs() {
        val text = "A".repeat(3999) + "📎" + "China\r\nOFAC\n".repeat(15000)
        val blocks = readingBlocks(text)
        assertEquals(text, blocks.joinToString("") { text.substring(it) })
        assertTrue(blocks.all { !text[it.last].isHighSurrogate() && it.last - it.first < 4000 })
        assertTrue(readingBlocks("").isEmpty())
    }

    @Test
    fun baseAndMirrorAreNormalizedWithoutChangingTheRepositoryName() {
        assertEquals(DEFAULT_FEED_BASE_URL, normalizeBaseUrl(" "))
        assertEquals("https://example.org/feed/", normalizeBaseUrl(" example.org/feed/// "))
        assertEquals("https://example.org/", normalizeBaseUrl("https://example.org/index.json"))
        assertEquals("https://example.org/myindex.json/", normalizeBaseUrl("https://example.org/myindex.json"))
        assertEquals("", normalizeMirrorPrefix(" "))
        assertEquals("https://proxy.example.org/p/", normalizeMirrorPrefix("https://proxy.example.org/p"))
        assertThrows(IllegalArgumentException::class.java) { normalizeBaseUrl("file:///private") }
        assertThrows(IllegalArgumentException::class.java) { normalizeBaseUrl("https://user@example.org/") }
        assertThrows(IllegalArgumentException::class.java) { normalizeMirrorPrefix("https://host/?q=1") }
        assertTrue(isArticleId("ofac-20261218-a1b2c3d4e5"))
        assertFalse(isArticleId("../article"))
    }

    @Test
    fun muteAndGlobalSwitchControlOnlyNewRecognizedMatches() {
        val old = item("old")
        val news = item("new")
        val muted = item("bill").copy(agencyGroup = "CONGRESS", matchTracks = listOf(china))
        val unknown = item("unknown").copy(matchTracks = listOf("OTHER"))
        val incoming = listOf(old, news, muted, unknown, news)
        assertEquals(
            listOf(news),
            notificationCandidates(listOf(old), incoming, true, setOf("CONGRESS"))
        )
        assertEquals(listOf(news, muted), notificationCandidates(listOf(old), incoming, true, emptySet()))
        assertTrue(notificationCandidates(emptyList(), incoming, false, emptySet()).isEmpty())
    }

    @Test
    fun chinaOnlyKeepsMultiTrackAndFlaggedItemsButMutesBothGlobalTracks() {
        val dual = item("dual").copy(matchTracks = listOf(china, control))
        val flagged = item("flagged").copy(matchTracks = listOf(guidance), isChinaRelated = true)
        val global = item("global").copy(matchTracks = listOf(control, "OTHER"))
        val incoming = listOf(global, dual, item("guidance"), flagged)
        val muted = setOf(control, guidance)
        assertEquals(listOf(dual, flagged), notificationCandidates(emptyList(), incoming, true, emptySet(), muted))
        assertTrue(notificationCandidates(emptyList(), incoming, true, emptySet(), TRACKS.toSet()).isEmpty())
        assertTrue(notificationCandidates(emptyList(), incoming, true, setOf("OFAC"), muted).isEmpty())
        assertEquals(incoming, notificationCandidates(emptyList(), incoming, true, emptySet(), setOf(china)))
    }

    @Test
    fun controlAndFlagOnlyItemsAreEligibleForNotifications() {
        val action = item("control").copy(matchTracks = listOf(control))
        val flagged = item("flagged").copy(matchTracks = emptyList(), isChinaRelated = true)
        val incoming = listOf(action, flagged)
        assertEquals(incoming, notificationCandidates(emptyList(), incoming, true, emptySet()))
        assertTrue(notificationCandidates(emptyList(), incoming, true, setOf("OFAC")).isEmpty())
    }

    @Test
    fun aNewBillStageCanReuseTheSameDayTitleAndUrlButCannotNotifyTwice() {
        val committee = item("committee").copy(
            source = "govinfo_bills",
            agencyGroup = "CONGRESS",
            title = "Export Control Act",
            matchTracks = listOf(control),
            legislativeStage = "COMMITTEE_REPORTED",
            legislativeStageLabel = "委员会审议报告",
        )
        val house = committee.copy(
            id = "house",
            legislativeStage = "PASSED_HOUSE",
            legislativeStageLabel = "众议院通过",
            isStageUpdate = true,
        )
        val sameTitle = house.copy(id = "other-source", source = "congress_api", url = "https://example.org/hr1")
        val sameUrl = house.copy(id = "other-title", title = "H.R. 1")
        val incoming = listOf(house, sameTitle, sameUrl, house)
        assertEquals(listOf(house), notificationCandidates(listOf(committee), incoming, true, emptySet()))
        assertTrue(notificationCandidates(listOf(house), incoming, true, emptySet()).isEmpty())
    }

    @Test
    fun aNewChineseTitleDoesNotChangeTheOriginalNotificationIdentity() {
        val old = item("old")
        val revised = old.copy(aiTitleZh = "名单更新")
        val duplicate = item("duplicate").copy(title = old.title, aiTitleZh = "另一译名")
        val fresh = item("fresh").copy(aiTitleZh = revised.aiTitleZh)
        assertEquals(
            listOf(fresh),
            notificationCandidates(listOf(old), listOf(revised, duplicate, fresh), true, emptySet())
        )
    }

    @Test
    fun deduplicatesUrlAndSameDayAgencyTitleWithoutLosingNewDates() {
        val old = item("first").copy(title = "Entity List")
        val sameUrl = item("second").copy(url = old.url + "/?utm_source=abc#top")
        val sameTitle = item("third").copy(title = "  ENTITY  list ")
        val otherDay = item("fourth").copy(title = old.title, publishedAt = "2026-12-19T00:00:00Z")
        val otherAgency = item("fifth").copy(title = old.title, agencyGroup = "FINCEN")
        assertEquals(
            listOf(otherDay, otherAgency),
            notificationCandidates(listOf(old), listOf(sameUrl, sameTitle, otherDay, otherAgency), true, emptySet())
        )
    }

    private fun item(id: String) = FeedIndexItemDto(
        id = id,
        source = "ofac_recent",
        agencyGroup = "OFAC",
        title = "Sanctions list $id",
        publishedAt = "2026-12-18T00:00:00Z",
        fetchedAt = "2026-12-27T12:00:00Z",
        url = "https://example.org/$id",
        articlePath = "articles/$id.json",
        matchTracks = listOf(guidance),
    )
}
