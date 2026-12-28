package com.sanctionswatch.app.data.repository

import android.content.Context
import androidx.room.withTransaction
import com.sanctionswatch.app.R
import com.sanctionswatch.app.data.local.ArticleEntity
import com.sanctionswatch.app.data.local.IndexUpdate
import com.sanctionswatch.app.data.local.SanctionsDatabase
import com.sanctionswatch.app.data.notificationCandidates
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.prefs.UserSettings
import com.sanctionswatch.app.data.remote.FeedApiClient
import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import com.sanctionswatch.app.data.remote.FeedJson
import com.sanctionswatch.app.data.remote.IndexFetchResult
import com.sanctionswatch.app.data.remote.isArticleId
import com.sanctionswatch.app.worker.SyncScheduler
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString

data class SyncState(
    val running: Boolean = false,
    val error: String? = null,
    val lastSuccess: Long? = null,
)

// Compare the entire index DTO, including China focus and legislative metadata.
// The partial upsert never supplies read/bookmark state, bodies, translations or attachments.
internal fun indexChanges(
    known: Map<String, FeedIndexItemDto>,
    incoming: List<FeedIndexItemDto>,
    now: Long,
): List<IndexUpdate> = incoming.mapNotNull { item ->
    if (known[item.id] == item) null else IndexUpdate(item, now)
}

class SanctionsRepository(
    private val context: Context,
    private val db: SanctionsDatabase,
    private val preferences: SettingsRepository,
) {
    private val dao = db.articles()
    private val syncMutex = Mutex()
    private val detailLocks = Array(32) { Mutex() }
    private var validators: IndexValidators? = null
    private data class IndexValidators(
        val endpoint: Pair<String, String>,
        val etag: String?,
        val lastModified: String?,
    )

    private val checkedDetails = ConcurrentHashMap<String, Long>()
    private val state = MutableStateFlow(SyncState())
    val syncState = state.asStateFlow()

    fun observeArticles(
        agency: String?,
        track: String?,
        bookmarkedOnly: Boolean,
        query: String,
        unreadOnly: Boolean = false,
    ): Flow<List<ArticleEntity>> =
        dao.observeArticles(agency, track, bookmarkedOnly, query.trim(), unreadOnly).distinctUntilChanged()

    suspend fun setRead(id: String, read: Boolean) = dao.setRead(id, read)

    suspend fun markAllRead(agency: String?, track: String?, bookmarkedOnly: Boolean) =
        dao.markAllRead(agency, track, bookmarkedOnly)

    suspend fun markAllRead(agency: String?, track: String?, bookmarkedOnly: Boolean, query: String) {
        if (query.isBlank()) markAllRead(agency, track, bookmarkedOnly)
        else dao.markSearchRead(agency, track, bookmarkedOnly, query.trim())
    }

    fun observeArticle(id: String): Flow<ArticleEntity?> = dao.observeArticle(id).distinctUntilChanged()

    suspend fun toggleBookmark(id: String) = dao.toggleBookmark(id)

    suspend fun exportBackupJson(): String = withContext(Dispatchers.IO) {
        val payload = BackupPayloadDto(
            exportedAt = System.currentTimeMillis(),
            highlightKeywords = preferences.settings.first().highlightKeywords.sorted(),
            bookmarkedArticles = dao.bookmarks().map { it.toBackup() },
        )
        backupJson.encodeToString(payload)
    }

    suspend fun importBackupJson(rawJson: String): Pair<Int, Int> = withContext(Dispatchers.IO) {
        val payload = backupJson.decodeFromString<BackupPayloadDto>(rawJson)
        require(payload.schemaVersion == 1 && payload.exportedAt >= 0)
        val ids = HashSet<String>()
        val articles = payload.bookmarkedArticles.map { dto ->
            require(isArticleId(dto.id) && dto.articlePath == "articles/${dto.id}.json")
            require(dto.contentLength >= 0 && ids.add(dto.id))
            dto.toEntity().also { row ->
                // Validate nested JSON before starting any writes.
                require(row.attachments.all { it.url.isNotBlank() })
            }
        }
        syncMutex.withLock {
            db.withTransaction {
                for (article in articles) {
                    dao.restoreBookmark(article.restoreOver(dao.article(article.id)))
                }
            }
            ids.forEach { checkedDetails.remove(it) }
            validators = null
            articles.size to preferences.mergeKeywords(payload.highlightKeywords)
        }
    }

    fun refresh() = SyncScheduler.now(context)

    suspend fun testConnection(baseUrl: String, mirrorPrefix: String): Int = withContext(Dispatchers.IO) {
        FeedApiClient(baseUrl, mirrorPrefix).testConnection()
    }

    private fun UserSettings.api() = FeedApiClient(feedBaseUrl, mirrorPrefix)

    // One-shot and periodic workers can overlap. Read the old identities and commit
    // the new rows together so a second worker will not redeliver the first batch.
    suspend fun sync(): List<FeedIndexItemDto> = syncMutex.withLock {
        state.update { it.copy(running = true, error = null) }
        try {
            val endpoint = preferences.settings.first()
            val key = endpoint.feedBaseUrl to endpoint.mirrorPrefix
            if (validators?.endpoint != key || !dao.hasArticles()) validators = null
            val result = endpoint.api().fetchIndexConditional(validators?.etag, validators?.lastModified)
            val current = preferences.settings.first()
            if (endpoint.feedBaseUrl != current.feedBaseUrl || endpoint.mirrorPrefix != current.mirrorPrefix) {
                validators = null
                throw IOException("Feed endpoint changed")
            }
            val modified = when (result) {
                IndexFetchResult.NotModified -> {
                    state.value = SyncState(lastSuccess = System.currentTimeMillis())
                    return@withLock emptyList()
                }
                is IndexFetchResult.Modified -> result
            }
            val incoming = modified.feed.items.distinctBy { it.id }
            val now = System.currentTimeMillis()
            val previous = db.withTransaction {
                val known = dao.indexItems().associateBy { it.id }
                val changes = indexChanges(known, incoming, now)
                if (changes.isNotEmpty()) dao.mergeIndex(changes)
                if (incoming.isNotEmpty()) {
                    val activeIds = incoming.map { it.id }
                    if (activeIds.size <= 500) {
                        dao.pruneRemovedUnbookmarked(activeIds)
                    } else {
                        // Chunk the difference, never independent NOT IN lists.
                        val removed = known.keys - activeIds.toHashSet()
                        for (batch in removed.chunked(500)) dao.pruneRemovedBatch(batch)
                    }
                }
                known
            }
            val fresh = incoming.filterNot { previous.containsKey(it.id) }
            val notices = if (fresh.isEmpty()) emptyList() else notificationCandidates(
                previous.values, fresh, current.notificationsEnabled, current.mutedAgencies, current.mutedTracks,
            )
            validators = IndexValidators(key, modified.etag, modified.lastModified)
            state.value = SyncState(lastSuccess = now)
            notices
        } catch (e: CancellationException) {
            state.update { it.copy(running = false) }
            throw e
        } catch (e: Exception) {
            state.update { it.copy(running = false, error = context.getString(R.string.sync_failed)) }
            throw e
        }
    }

    suspend fun openArticle(id: String) = withContext(Dispatchers.IO) {
        ensureCached(id, markRead = true)
    }

    private suspend fun ensureCached(id: String, markRead: Boolean = false) {
        // Bounded lock striping coalesces a notification tap and a prefetch for the same ID.
        val lock = detailLocks[(id.hashCode() and Int.MAX_VALUE) % detailLocks.size]
        lock.withLock {
            val row = dao.article(id) ?: throw IOException("Unknown article")
            val cachedText = row.contentText
            if (cachedText != null) {
                if (!markRead) return
                dao.markRead(id)
                if (checkedDetails[id] == row.updatedAt && row.aiTranslationZh.isNotBlank() &&
                    cachedText.length == row.contentLength
                ) return
            }
            val detail = try {
                preferences.settings.first().api().fetchArticle(id, row.articlePath).also {
                    if ((row.contentLength > 0 || !cachedText.isNullOrBlank()) && it.contentText.isBlank()) {
                        throw IOException("Incomplete article")
                    }
                }
            } catch (e: IOException) {
                if (cachedText != null) return // Keep the offline copy readable.
                throw e
            }
            val text = detail.contentText
            val title = detail.aiTitleZh.ifBlank { "" }
            val translation = detail.aiTranslationZh.ifBlank { "" }
            val attachments = FeedJson.encodeToString(detail.attachments)
            if (row.contentText != text || row.contentLength != text.length ||
                row.contentTruncated != detail.contentTruncated || row.attachmentsJson != attachments ||
                (title.isNotEmpty() && title != row.aiTitleZh) ||
                (translation.isNotEmpty() && translation != row.aiTranslationZh)
            ) {
                val now = System.currentTimeMillis()
                dao.cacheDetail(
                    id = id,
                    text = text,
                    contentLength = text.length,
                    titleZh = title,
                    translation = translation,
                    attachments = attachments,
                    truncated = detail.contentTruncated,
                    now = now,
                )
                checkedDetails[id] = now
            } else {
                checkedDetails[id] = row.updatedAt
            }
            if (markRead && cachedText == null) dao.markRead(id)
        }
    }

    suspend fun prefetchUnread() = coroutineScope {
        val slots = Semaphore(3)
        dao.uncachedRecentUnread().forEach { id ->
            launch(Dispatchers.IO) {
                slots.withPermit {
                    try {
                        ensureCached(id)
                    } catch (_: IOException) {
                        // Keep the index usable. The next sync or a tap can retry this article.
                    }
                }
            }
        }
    }
}
