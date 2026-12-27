package com.sanctionswatch.app

import com.sanctionswatch.app.data.local.ARTICLE_LIST_SQL
import java.sql.DriverManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ArticleSearchTest {
    @Test
    fun bothLanguagesUseTheSameAgencyTrackAndBookmarkFilters() {
        Class.forName("org.sqlite.JDBC")
        DriverManager.getConnection("jdbc:sqlite::memory:").use { db ->
            db.createStatement().use { sql ->
                sql.execute(
                    """CREATE TABLE articles (
                        id TEXT PRIMARY KEY, source, agencyGroup, agencyLabel, title,
                        publishedAt, fetchedAt, url, articlePath, webArchivePath,
                        matchTracks, matchedRules, rawCategory, aiSummaryZh, aiReasonZh,
                        contentExcerpt, contentLength, contentTruncated, updatedAt,
                        isRead, isBookmarked, contentText, attachmentsJson,
                        aiTitleZh TEXT NOT NULL DEFAULT '', aiTranslationZh TEXT NOT NULL DEFAULT ''
                    )"""
                )
                sql.execute(
                    """INSERT INTO articles (id, agencyGroup, matchTracks, isBookmarked, title, contentText)
                       VALUES ('legacy', 'COMMERCE', '["CHINA_SANCTIONS"]', 0, 'Export controls', 'Old rule')"""
                )
                sql.execute(
                    """INSERT INTO articles (id, agencyGroup, matchTracks, isBookmarked, title, contentText,
                                              aiTitleZh, aiTranslationZh, aiSummaryZh, aiReasonZh)
                       VALUES ('new', 'OFAC', '["GLOBAL_SANCTIONS_GUIDANCE"]', 1, 'Advisory', 'New rule',
                               '合规提示', '冻结财产的报告期限', '机构导读', '命中依据')"""
                )
            }
            fun search(
                query: String,
                agency: String? = null,
                track: String? = null,
                saved: Boolean = false,
            ): List<String> = db.prepareStatement(ARTICLE_LIST_SQL).use { statement ->
                // SQLite assigns one parameter index per distinct name, in order of appearance.
                statement.setString(1, agency)
                statement.setString(2, track)
                statement.setInt(3, if (saved) 1 else 0)
                statement.setString(4, query)
                statement.executeQuery().use { rows ->
                    buildList {
                        while (rows.next()) {
                            val id = rows.getString("id")
                            assertEquals(if (id == "new") "合规提示" else "", rows.getString("aiTitleZh"))
                            assertNull(rows.getString("contentText"))
                            assertEquals("", rows.getString("aiTranslationZh"))
                            add(id)
                        }
                    }
                }
            }

            assertEquals(listOf("legacy"), search("EXPORT"))
            assertEquals(listOf("legacy"), search("old rule"))
            assertEquals(listOf("new"), search("合规"))
            assertEquals(listOf("new"), search("报告期限", "OFAC", "GLOBAL_SANCTIONS_GUIDANCE", true))
            assertEquals(listOf("new"), search("导读"))
            assertEquals(listOf("new"), search("依据"))
            assertEquals(listOf("new"), search("rule", saved = true))
            assertEquals(listOf("new"), search("", saved = true))
            assertEquals(emptyList<String>(), search("合规", agency = "COMMERCE"))
            assertEquals(emptyList<String>(), search("冻结", track = "GUIDANCE"))
            assertEquals(emptyList<String>(), search("old", saved = true))
            assertEquals(emptyList<String>(), search("%"))
        }
    }
}
