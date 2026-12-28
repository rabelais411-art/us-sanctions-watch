package com.sanctionswatch.app.ui.feed

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.sanctionswatch.app.data.local.ArticleEntity
import com.sanctionswatch.app.data.repository.SanctionsRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

private data class Filter(val query: String, val agency: String?, val track: String?, val unreadOnly: Boolean)

class FeedViewModel(
    private val repository: SanctionsRepository,
    private val bookmarkedOnly: Boolean,
    private val savedState: SavedStateHandle,
) : ViewModel() {
    val query = savedState.getStateFlow("query", "")
    val agency = savedState.getStateFlow<String?>("agency", null)
    val track = savedState.getStateFlow<String?>("track", null)
    val unreadOnly = savedState.getStateFlow("unreadOnly", false)
    val syncState = repository.syncState
    private val writeErrors = Channel<Unit>(Channel.CONFLATED)
    val saveFailures = writeErrors.receiveAsFlow()

    // Keep the previous list visible while the user types. A null initial value
    // distinguishes the first Room read from a successful query with no matches.
    @OptIn(ExperimentalCoroutinesApi::class)
    val articles: StateFlow<List<ArticleEntity>?> = combine(query, agency, track, unreadOnly) { text, group, path, unread ->
        Filter(text.trim(), group, path, unread)
    }.distinctUntilChanged().flatMapLatest { filter ->
        if (filter.query.isNotEmpty()) delay(160)
        repository.observeArticles(filter.agency, filter.track, bookmarkedOnly, filter.query, filter.unreadOnly)
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    fun search(value: String) {
        savedState["query"] = value
    }

    fun selectAgency(value: String?) {
        savedState["agency"] = value
    }

    fun toggleTrack(value: String) {
        savedState["track"] = value.takeUnless { it == track.value }
    }

    fun toggleUnreadOnly() {
        savedState["unreadOnly"] = !unreadOnly.value
    }

    fun clearFilters() {
        search("")
        selectAgency(null)
        savedState.set<String?>("track", null)
        savedState["unreadOnly"] = false
    }

    fun markAllRead() = write {
        repository.markAllRead(agency.value, track.value, bookmarkedOnly, query.value)
    }

    fun toggleBookmark(id: String) = write { repository.toggleBookmark(id) }

    private fun write(action: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                action()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                writeErrors.trySend(Unit)
            }
        }
    }

    fun refresh() {
        repository.refresh()
    }
}
