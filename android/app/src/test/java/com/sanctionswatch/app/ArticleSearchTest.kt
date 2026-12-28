package com.sanctionswatch.app

import androidx.sqlite.db.SupportSQLiteDatabase
import com.sanctionswatch.app.data.local.ARTICLE_LIST_SQL
import com.sanctionswatch.app.data.local.SanctionsDatabase
import java.lang.reflect.Proxy
import java.sql.Connection
import java.sql.DriverManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ArticleSearchTest {
    private fun withV1Database(test: (Connection, SupportSQLiteDatabase) -> Unit) {
        Class.forName("org.sqlite.JDBC")
        DriverManager.getConnection("jdbc:sqlite::memory:").use { db ->
            db.createStatement().use { sql ->
                sql.execute(
                    """CREATE TABLE articles (
                        id TEXT PRIMARY KEY, source, agencyGroup, agencyLabel, title,
                        publishedAt, fetchedAt, url, articlePath, webArchivePath,
                        matchTracks, matchedRules, rawCategory, aiSummaryZh, aiReasonZh,
                        contentExcerpt, contentLength, contentTruncated, updatedAt,
                        isRead, isBookmarked, contentText, attachmentsJson
                    )"""
                )
                // Run Room's actual migration SQL against the same in-memory database as the queries.
                val type = SupportSQLiteDatabase::class.java
                val sqlite = Proxy.newProxyInstance(type.classLoader, arrayOf(type)) { _, method, args ->
                    require(method.name == "execSQL") { method.toString() }
                    sql.execute(requireNotNull(args).single() as String)
                    null
                } as SupportSQLiteDatabase
                test(db, sqlite)
            }
        }
    }

    @Test
    fun consecutiveMigrationsKeepOfflineContentTranslationAndUserState() {
        withV1Database { db, sqlite ->
            db.createStatement().use { sql ->
                sql.execute(
                    """INSERT INTO articles (id, matchTracks, contentText, attachmentsJson, isRead, isBookmarked)
                       VALUES ('saved', '["CHINA_SANCTIONS"]', 'Original text', '[{"label":"PDF","url":"https://example.org"}]', 1, 1)"""
                )
                SanctionsDatabase.MIGRATION_1_2.migrate(sqlite)
                sql.executeQuery("SELECT aiTitleZh, aiTranslationZh FROM articles").use { rows ->
                    assertTrue(rows.next())
                    assertEquals("", rows.getString("aiTitleZh"))
                    assertEquals("", rows.getString("aiTranslationZh"))
                }
                sql.execute("UPDATE articles SET aiTitleZh = '原有标题', aiTranslationZh = '离线译文'")
                SanctionsDatabase.MIGRATION_2_3.migrate(sqlite)
                val expectedColumns = mapOf(
                    "isChinaRelated" to ("INTEGER" to "0"),
                    "chinaFocusZh" to ("TEXT" to "''"),
                    "legislativeStage" to ("TEXT" to "''"),
                    "legislativeStageLabel" to ("TEXT" to "''"),
                    "isStageUpdate" to ("INTEGER" to "0"),
                )
                sql.executeQuery("PRAGMA table_info(articles)").use { columns ->
                    val found = mutableSetOf<String>()
                    while (columns.next()) {
                        val name = columns.getString("name")
                        val (type, default) = expectedColumns[name] ?: continue
                        assertEquals(type, columns.getString("type"))
                        assertEquals(1, columns.getInt("notnull"))
                        assertEquals(default, columns.getString("dflt_value"))
                        found.add(name)
                    }
                    assertEquals(expectedColumns.keys, found)
                }
                sql.executeQuery("SELECT * FROM articles").use { rows ->
                    assertTrue(rows.next())
                    assertEquals("saved", rows.getString("id"))
                    assertEquals("""["CHINA_SANCTIONS"]""", rows.getString("matchTracks"))
                    assertEquals("Original text", rows.getString("contentText"))
                    assertEquals(
                        """[{"label":"PDF","url":"https://example.org"}]""",
                        rows.getString("attachmentsJson"),
                    )
                    assertEquals(1, rows.getInt("isRead"))
                    assertEquals(1, rows.getInt("isBookmarked"))
                    assertEquals("原有标题", rows.getString("aiTitleZh"))
                    assertEquals("离线译文", rows.getString("aiTranslationZh"))
                    assertEquals("0", rows.getString("isChinaRelated"))
                    assertEquals("", rows.getString("chinaFocusZh"))
                    assertEquals("", rows.getString("legislativeStage"))
                    assertEquals("", rows.getString("legislativeStageLabel"))
                    assertEquals("0", rows.getString("isStageUpdate"))
                    assertFalse(rows.next())
                }
            }
        }
    }

    @Test
    fun bothLanguagesUseTheSameAgencyTrackAndBookmarkFilters() {
        withV1Database { db, sqlite ->
            SanctionsDatabase.MIGRATION_1_2.migrate(sqlite)
            SanctionsDatabase.MIGRATION_2_3.migrate(sqlite)
            db.createStatement().use { sql ->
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
                sql.execute(
                    """INSERT INTO articles (id, agencyGroup, matchTracks, isBookmarked, title,
                                              isChinaRelated, chinaFocusZh, legislativeStage,
                                              legislativeStageLabel, isStageUpdate)
                       VALUES ('bill', 'CONGRESS', '["GLOBAL_SANCTIONS_CONTROL"]', 0, 'Restrictions',
                               1, '限制上海实体采购', 'PASSED_HOUSE', '众议院通过', 1)"""
                )
            }
            db.createStatement().use { sql ->
                sql.execute("UPDATE articles SET isRead = CASE WHEN id = 'legacy' THEN 1 ELSE 0 END")
            }
            fun search(
                query: String,
                agency: String? = null,
                track: String? = null,
                saved: Boolean = false,
                unreadOnly: Boolean = false,
            ): List<String> = db.prepareStatement(ARTICLE_LIST_SQL).use { statement ->
                // SQLite assigns one parameter index per distinct name, in order of appearance.
                statement.setString(1, agency)
                statement.setString(2, track)
                statement.setInt(3, if (saved) 1 else 0)
                statement.setString(4, query)
                statement.setInt(5, if (unreadOnly) 1 else 0)
                statement.executeQuery().use { rows ->
                    buildList {
                        while (rows.next()) {
                            val id = rows.getString("id")
                            assertEquals(if (id == "new") "合规提示" else "", rows.getString("aiTitleZh"))
                            if (id == "bill") {
                                assertEquals(1, rows.getInt("isChinaRelated"))
                                assertEquals("限制上海实体采购", rows.getString("chinaFocusZh"))
                                assertEquals("PASSED_HOUSE", rows.getString("legislativeStage"))
                                assertEquals("众议院通过", rows.getString("legislativeStageLabel"))
                                assertEquals(1, rows.getInt("isStageUpdate"))
                            }
                            assertNull(rows.getString("contentText"))
                            assertEquals("", rows.getString("aiTranslationZh"))
                            add(id)
                        }
                    }
                }
            }

            assertEquals(setOf("new", "bill"), search("", unreadOnly = true).toSet())
            assertEquals(listOf("bill"), search("", track = "CHINA_SANCTIONS", unreadOnly = true))
            assertEquals(listOf("new"), search("报告期限", "OFAC", "GLOBAL_SANCTIONS_GUIDANCE", true, true))
            assertTrue(search("old rule", unreadOnly = true).isEmpty())
            assertEquals(listOf("legacy"), search("EXPORT"))
            assertEquals(listOf("legacy"), search("old rule"))
            assertEquals(listOf("new"), search("合规"))
            assertEquals(listOf("new"), search("报告期限", "OFAC", "GLOBAL_SANCTIONS_GUIDANCE", true))
            assertEquals(listOf("new"), search("导读"))
            assertEquals(listOf("new"), search("依据"))
            assertEquals(listOf("new"), search("rule", saved = true))
            assertEquals(listOf("new"), search("", saved = true))
            assertEquals(setOf("legacy", "bill"), search("", track = "CHINA_SANCTIONS").toSet())
            assertEquals(listOf("bill"), search("", track = "GLOBAL_SANCTIONS_CONTROL"))
            assertEquals(listOf("new"), search("", track = "GLOBAL_SANCTIONS_GUIDANCE"))
            assertEquals(listOf("bill"), search("上海实体", "CONGRESS", "CHINA_SANCTIONS"))
            assertEquals(listOf("bill"), search("众议院", track = "GLOBAL_SANCTIONS_CONTROL"))
            assertEquals(emptyList<String>(), search("上海实体", track = "GLOBAL_SANCTIONS_GUIDANCE"))
            assertEquals(emptyList<String>(), search("众议院", saved = true))
            assertEquals(emptyList<String>(), search("上海实体", agency = "OFAC"))
            assertEquals(emptyList<String>(), search("合规", agency = "COMMERCE"))
            assertEquals(emptyList<String>(), search("冻结", track = "GUIDANCE"))
            assertEquals(emptyList<String>(), search("old", saved = true))
            assertEquals(emptyList<String>(), search("%"))
        }
    }
}
