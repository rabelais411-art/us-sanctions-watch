package com.sanctionswatch.app.ui.settings

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.repository.SanctionsRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch

internal data class Endpoint(val baseUrl: String, val mirrorPrefix: String)

internal sealed interface EndpointStatus {
    data object Testing : EndpointStatus
    data object Saving : EndpointStatus
    data object Saved : EndpointStatus
    data object Invalid : EndpointStatus
    data object TestFailed : EndpointStatus
    data object SaveFailed : EndpointStatus
    data class Tested(val count: Int) : EndpointStatus
}

internal class SettingsViewModel(
    private val repository: SanctionsRepository,
    private val settings: SettingsRepository,
) : ViewModel() {
    val preferences = settings.settings
    val syncState = repository.syncState
    private val failures = Channel<Unit>(Channel.CONFLATED)
    val writeErrors = failures.receiveAsFlow()

    var draft by mutableStateOf<Endpoint?>(null)
        private set
    var status by mutableStateOf<EndpointStatus?>(null)
        private set
    private var testJob: Job? = null

    fun edit(value: Endpoint?) {
        if (status == EndpointStatus.Saving) return
        testJob?.cancel()
        status = null
        draft = value
    }

    fun test(value: Endpoint) {
        if (status == EndpointStatus.Saving) return
        testJob?.cancel()
        testJob = viewModelScope.launch {
            status = EndpointStatus.Testing
            val result = try {
                EndpointStatus.Tested(repository.testConnection(value.baseUrl, value.mirrorPrefix))
            } catch (e: CancellationException) {
                throw e
            } catch (_: IllegalArgumentException) {
                EndpointStatus.Invalid
            } catch (_: Exception) {
                EndpointStatus.TestFailed
            }
            // A network call may finish after the form has changed.
            ensureActive()
            status = result
        }
    }

    fun save(value: Endpoint) {
        if (status == EndpointStatus.Saving) return
        testJob?.cancel()
        viewModelScope.launch {
            status = EndpointStatus.Saving
            status = try {
                settings.setEndpoint(value.baseUrl, value.mirrorPrefix)
                draft = null
                EndpointStatus.Saved
            } catch (e: CancellationException) {
                throw e
            } catch (_: IllegalArgumentException) {
                EndpointStatus.Invalid
            } catch (_: Exception) {
                EndpointStatus.SaveFailed
            }
        }
    }

    fun refresh() = repository.refresh()
    fun setInterval(minutes: Int) = write { settings.setSyncInterval(minutes) }
    fun setNotifications(enabled: Boolean) = write { settings.setNotificationsEnabled(enabled) }
    fun mute(agency: String, muted: Boolean) = write { settings.setAgencyMuted(agency, muted) }
    fun add(keyword: String) = write { settings.addKeyword(keyword) }
    fun remove(keyword: String) = write { settings.removeKeyword(keyword) }

    private fun write(action: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                action()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                failures.trySend(Unit)
            }
        }
    }
}
