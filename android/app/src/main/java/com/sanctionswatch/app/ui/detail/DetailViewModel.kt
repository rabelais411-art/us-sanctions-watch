package com.sanctionswatch.app.ui.detail

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.repository.SanctionsRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

internal enum class DetailLoad { LOADING, READY, ERROR }

internal class DetailViewModel(
    private val articleId: String,
    private val repository: SanctionsRepository,
    private val settings: SettingsRepository,
) : ViewModel() {
    val article = repository.observeArticle(articleId)
    val preferences = settings.settings.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    private val load = MutableStateFlow(DetailLoad.LOADING)
    val loadState = load.asStateFlow()
    private val writeErrors = Channel<Unit>(Channel.CONFLATED)
    val saveFailures = writeErrors.receiveAsFlow()
    private var request: Job? = null

    init {
        retry()
    }

    fun retry() {
        if (request?.isActive == true) return
        request = viewModelScope.launch {
            load.value = DetailLoad.LOADING
            try {
                repository.openArticle(articleId)
                load.value = DetailLoad.READY
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                load.value = DetailLoad.ERROR
            }
        }
    }

    fun toggleRead(currentlyRead: Boolean) = update { repository.setRead(articleId, !currentlyRead) }

    fun toggleBookmark() = update { repository.toggleBookmark(articleId) }

    fun setFontSize(sp: Int) = update { settings.setReaderFontSize(sp.coerceIn(14, 22)) }

    private fun update(operation: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                operation()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                writeErrors.trySend(Unit)
            }
        }
    }
}
