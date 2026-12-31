package com.sanctionswatch.app

import com.sanctionswatch.app.ui.sourceChannelLabel
import com.sanctionswatch.app.ui.sourceDisplay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SourceDisplayTest {
    @Test
    fun eachSourceHasItsOwnChannelResource() {
        val expected = mapOf(
            "whitehouse_rss" to R.string.source_whitehouse_rss,
            "ofac_recent" to R.string.source_ofac_recent,
            "treasury_press" to R.string.source_treasury_press,
            "fincen_advisories" to R.string.source_fincen_advisories,
            "fincen_press" to R.string.source_fincen_press,
            "fincen_enforcement" to R.string.source_fincen_enforcement,
            "state_rss" to R.string.source_state_rss,
            "dod_rss" to R.string.source_dod_rss,
            "bis_news" to R.string.source_bis_news,
            "occ_rss" to R.string.source_occ_rss,
            "fed_enforcement_rss" to R.string.source_fed_enforcement_rss,
            "doj_news" to R.string.source_doj_news,
            "doj_api" to R.string.source_doj_api,
            "federal_register" to R.string.source_federal_register,
            "govinfo_bills" to R.string.source_govinfo_bills,
            "govinfo_plaw" to R.string.source_govinfo_plaw,
            "congress_api" to R.string.source_congress_api,
            "house_ccp_rss" to R.string.source_house_ccp_rss,
            "uscc_research" to R.string.source_uscc_research,
            "wikiran" to R.string.source_wikiran,
            "kharon_rss" to R.string.source_kharon_rss,
            "iranwatch_rss" to R.string.source_iranwatch_rss,
            "c4ads_rss" to R.string.source_c4ads_rss,
            "occrp_rss" to R.string.source_occrp_rss,
            "icij_rss" to R.string.source_icij_rss,
            "theinsider_rss" to R.string.source_theinsider_rss,
            "trmlabs_rss" to R.string.source_trmlabs_rss,
            "chainalysis_rss" to R.string.source_chainalysis_rss,
            "sayari_rss" to R.string.source_sayari_rss,
            "ft_rss" to R.string.source_ft_rss,
            "nyt_rss" to R.string.source_nyt_rss,
            "nyt_api" to R.string.source_nyt_api,
            "bloomberg_rss" to R.string.source_bloomberg_rss,
            "scmp_rss" to R.string.source_scmp_rss,
        )
        assertEquals(34, expected.size)
        expected.forEach { (key, id) -> assertEquals(key, id, sourceChannelLabel(key)) }
        assertNull(sourceChannelLabel("future_channel"))
    }

    @Test
    fun formatsChannelWithHostAndFallsBackForMissingData() {
        val resolve: (Int) -> String = { id ->
            assertEquals(R.string.source_govinfo_plaw, id)
            "GovInfo 美国国会公法库"
        }
        val url = "https://WWW.GovInfo.gov:443/law?id=123"
        assertEquals("GovInfo 美国国会公法库 (govinfo.gov)", sourceDisplay("govinfo_plaw", url, resolve))
        assertEquals("GovInfo 美国国会公法库", sourceDisplay("govinfo_plaw", "bad url", resolve))
        assertEquals("govinfo.gov", sourceDisplay("future_channel", url, resolve))
        assertEquals("future_channel", sourceDisplay("future_channel", "", resolve))
    }
}
