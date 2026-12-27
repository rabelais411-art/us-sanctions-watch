package com.sanctionswatch.app.data.local

import androidx.room.Dao
import androidx.room.Query
import androidx.room.Upsert
import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import kotlinx.coroutines.flow.Flow

private const val INDEX_COLUMNS =
    "id, source, agencyGroup, agencyLabel, title, publishedAt, fetchedAt, url, " +
        "articlePath, webArchivePath, matchTracks, matchedRules, rawCategory, " +
        "aiSummaryZh, aiReasonZh, contentExcerpt, contentLength, contentTruncated"

@Dao
interface ArticleDao {
    // Search the body in SQLite but keep large bodies out of list cursors.
    @Query(
        """SELECT $INDEX_COLUMNS, updatedAt, isRead, isBookmarked,
                  NULL AS contentText, '[]' AS attachmentsJson
           FROM articles
           WHERE (:agency IS NULL OR agencyGroup = :agency)
             AND (:track IS NULL OR instr(matchTracks, '"' || :track || '"') > 0)
             AND (:bookmarkedOnly = 0 OR isBookmarked = 1)
             AND (:query = ''
                  OR instr(lower(title), lower(:query)) > 0
                  OR instr(lower(agencyLabel), lower(:query)) > 0
                  OR instr(lower(aiSummaryZh), lower(:query)) > 0
                  OR instr(lower(aiReasonZh), lower(:query)) > 0
                  OR instr(lower(matchedRules), lower(:query)) > 0
                  OR instr(lower(contentExcerpt), lower(:query)) > 0
                  OR instr(lower(contentText), lower(:query)) > 0)
           ORDER BY publishedAt DESC, fetchedAt DESC, id DESC"""
    )
    fun observeArticles(
        agency: String?,
        track: String?,
        bookmarkedOnly: Boolean,
        query: String,
    ): Flow<List<ArticleEntity>>

    @Query("SELECT * FROM articles WHERE id = :id")
    fun observeArticle(id: String): Flow<ArticleEntity?>

    @Query("SELECT * FROM articles WHERE id = :id")
    suspend fun article(id: String): ArticleEntity?

    @Query("SELECT $INDEX_COLUMNS FROM articles")
    suspend fun indexItems(): List<FeedIndexItemDto>

    @Upsert(entity = ArticleEntity::class)
    suspend fun mergeIndex(changes: List<IndexUpdate>)

    @Query("UPDATE articles SET isRead = 1 WHERE id = :id AND isRead = 0")
    suspend fun markRead(id: String)

    @Query("UPDATE articles SET isBookmarked = 1 - isBookmarked WHERE id = :id")
    suspend fun toggleBookmark(id: String)

    @Query(
        """UPDATE articles SET contentText = :text, attachmentsJson = :attachments,
               contentTruncated = :truncated, updatedAt = :now
           WHERE id = :id AND contentText IS NULL"""
    )
    suspend fun cacheDetail(id: String, text: String, attachments: String, truncated: Boolean, now: Long)

    @Query(
        """SELECT id FROM (
               SELECT id, contentText IS NULL AS missing FROM articles
               WHERE isRead = 0 ORDER BY publishedAt DESC, fetchedAt DESC, id DESC LIMIT 20
           ) WHERE missing = 1"""
    )
    suspend fun uncachedRecentUnread(): List<String>
}
