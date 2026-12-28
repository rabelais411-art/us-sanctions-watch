package com.sanctionswatch.app.data.local

import androidx.room.Dao
import androidx.room.Query
import androidx.room.Upsert
import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import kotlinx.coroutines.flow.Flow

private const val INDEX_COLUMNS =
    "id, source, agencyGroup, agencyLabel, title, publishedAt, fetchedAt, url, " +
        "articlePath, webArchivePath, matchTracks, matchedRules, rawCategory, " +
        "aiTitleZh, aiSummaryZh, aiReasonZh, contentExcerpt, contentLength, contentTruncated, " +
        "isChinaRelated, chinaFocusZh, legislativeStage, legislativeStageLabel, isStageUpdate"

private const val ARTICLE_SCOPE = """
    WHERE (:agency IS NULL OR agencyGroup = :agency)
      AND (:track IS NULL
           OR (:track = 'CHINA_SANCTIONS' AND isChinaRelated = 1)
           OR instr(matchTracks, '"' || :track || '"') > 0)
      AND (:bookmarkedOnly = 0 OR isBookmarked = 1)
"""
private const val QUERY_FILTER = """
      AND (:query = ''
           OR instr(lower(title), lower(:query)) > 0
           OR instr(lower(aiTitleZh), lower(:query)) > 0
           OR instr(lower(agencyLabel), lower(:query)) > 0
           OR instr(lower(aiSummaryZh), lower(:query)) > 0
           OR instr(lower(aiReasonZh), lower(:query)) > 0
           OR instr(lower(chinaFocusZh), lower(:query)) > 0
           OR instr(lower(legislativeStageLabel), lower(:query)) > 0
           OR instr(lower(matchedRules), lower(:query)) > 0
           OR instr(lower(contentExcerpt), lower(:query)) > 0
           OR instr(lower(contentText), lower(:query)) > 0
           OR instr(lower(aiTranslationZh), lower(:query)) > 0)
"""

// Search both bodies in SQLite without loading either into the list cursor.
internal const val ARTICLE_LIST_SQL = """
    SELECT $INDEX_COLUMNS, updatedAt, isRead, isBookmarked,
           NULL AS contentText, '' AS aiTranslationZh, '[]' AS attachmentsJson
    FROM articles
    $ARTICLE_SCOPE
    $QUERY_FILTER
      AND (:unreadOnly = 0 OR isRead = 0)
    ORDER BY publishedAt DESC, fetchedAt DESC, id DESC
"""

@Dao
interface ArticleDao {
    @Query(ARTICLE_LIST_SQL)
    fun observeArticles(
        agency: String?,
        track: String?,
        bookmarkedOnly: Boolean,
        query: String,
        unreadOnly: Boolean = false,
    ): Flow<List<ArticleEntity>>

    @Query("SELECT * FROM articles WHERE id = :id")
    fun observeArticle(id: String): Flow<ArticleEntity?>

    @Query("SELECT * FROM articles WHERE id = :id")
    suspend fun article(id: String): ArticleEntity?

    @Query("SELECT EXISTS(SELECT 1 FROM articles)")
    suspend fun hasArticles(): Boolean

    @Query("SELECT * FROM articles WHERE isBookmarked = 1 ORDER BY id")
    suspend fun bookmarks(): List<ArticleEntity>

    @Upsert
    suspend fun restoreBookmark(article: ArticleEntity)

    @Query("SELECT $INDEX_COLUMNS FROM articles")
    suspend fun indexItems(): List<FeedIndexItemDto>

    @Upsert(entity = ArticleEntity::class)
    suspend fun mergeIndex(changes: List<IndexUpdate>)

    @Query("UPDATE articles SET isRead = 1 WHERE id = :id AND isRead = 0")
    suspend fun markRead(id: String)

    @Query("UPDATE articles SET isRead = :read WHERE id = :id")
    suspend fun setRead(id: String, read: Boolean)

    @Query("UPDATE articles SET isRead = 1 $ARTICLE_SCOPE AND isRead = 0")
    suspend fun markAllRead(agency: String?, track: String?, bookmarkedOnly: Boolean)

    @Query("UPDATE articles SET isRead = 1 $ARTICLE_SCOPE $QUERY_FILTER AND isRead = 0")
    suspend fun markSearchRead(agency: String?, track: String?, bookmarkedOnly: Boolean, query: String)

    // Only use NOT IN with the complete, nonempty active set.
    @Query("DELETE FROM articles WHERE isBookmarked = 0 AND id NOT IN (:activeIds)")
    suspend fun pruneRemovedUnbookmarked(activeIds: List<String>)

    @Query("DELETE FROM articles WHERE isBookmarked = 0 AND id IN (:removedIds)")
    suspend fun pruneRemovedBatch(removedIds: List<String>)

    @Query("UPDATE articles SET isBookmarked = 1 - isBookmarked WHERE id = :id")
    suspend fun toggleBookmark(id: String)

    @Query(
        """UPDATE articles SET
               aiTitleZh = CASE WHEN :titleZh != '' THEN :titleZh ELSE aiTitleZh END,
               aiTranslationZh = CASE WHEN :translation != '' THEN :translation ELSE aiTranslationZh END,
               contentText = :text,
               contentLength = :contentLength,
               attachmentsJson = :attachments,
               contentTruncated = :truncated,
               updatedAt = :now
           WHERE id = :id"""
    )
    suspend fun cacheDetail(
        id: String,
        text: String,
        contentLength: Int,
        titleZh: String,
        translation: String,
        attachments: String,
        truncated: Boolean,
        now: Long,
    )

    @Query(
        """SELECT id FROM (
               SELECT id, contentText IS NULL AS missing FROM articles
               WHERE isRead = 0 ORDER BY publishedAt DESC, fetchedAt DESC, id DESC LIMIT 20
           ) WHERE missing = 1"""
    )
    suspend fun uncachedRecentUnread(): List<String>
}
