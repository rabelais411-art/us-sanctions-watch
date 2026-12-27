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
import com.sanctionswatch.app.worker.SyncScheduler
import java.io.IOException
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
import kotlinx.serialization.encodeToString

data class SyncState(
    val running: Boolean = false,
    val error: String? = null,
    val lastSuccess: Long? = null,
)

class SanctionsRepository(
    private val context: Context,
    private val db: SanctionsDatabase,
    private val preferences: SettingsRepository,
) {
    private val dao = db.articles()
    private val syncMutex = Mutex()
    private val detailLocks = Array(32) { Mutex() }
    private val state = MutableStateFlow(SyncState())
    val syncState = state.asStateFlow()

    fun observeArticles(
        agency: String?,
        track: String?,
        bookmarkedOnly: Boolean,
        query: String,
    ): Flow<List<ArticleEntity>> =
        dao.observeArticles(agency, track, bookmarkedOnly, query.trim()).distinctUntilChanged()

    fun observeArticle(id: String): Flow<ArticleEntity?> = dao.observeArticle(id).distinctUntilChanged()

    suspend fun toggleBookmark(id: String) = dao.toggleBookmark(id)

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
            val incoming = endpoint.api().fetchIndex().items.distinctBy { it.id }
            val current = preferences.settings.first()
            if (endpoint.feedBaseUrl != current.feedBaseUrl || endpoint.mirrorPrefix != current.mirrorPrefix) {
                throw IOException("Feed endpoint changed")
            }
            val now = System.currentTimeMillis()
            val previous = db.withTransaction {
                val known = dao.indexItems().associateBy { it.id }
                val changes = incoming.filter { known[it.id] != it }.map { IndexUpdate(it, now) }
                if (changes.isNotEmpty()) dao.mergeIndex(changes)
                known
            }
            val fresh = incoming.filterNot { previous.containsKey(it.id) }
            val notices = if (fresh.isEmpty()) emptyList() else notificationCandidates(
                previous.values, fresh, current.notificationsEnabled, current.mutedAgencies
            )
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
        ensureCached(id)
        dao.markRead(id)
    }

    private suspend fun ensureCached(id: String) {
        // Bounded lock striping coalesces a notification tap and a prefetch for the same ID.
        val lock = detailLocks[(id.hashCode() and Int.MAX_VALUE) % detailLocks.size]
        lock.withLock {
            val row = dao.article(id) ?: throw IOException("Unknown article")
            if (row.contentText != null) return
            val detail = preferences.settings.first().api().fetchArticle(id, row.articlePath)
            if (row.contentLength > 0 && detail.contentText.isBlank()) {
                throw IOException("Incomplete article")
            }
            dao.cacheDetail(
                id, detail.contentText, FeedJson.encodeToString(detail.attachments),
                detail.contentTruncated, System.currentTimeMillis()
            )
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
