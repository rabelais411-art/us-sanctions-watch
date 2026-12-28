package com.sanctionswatch.app.ui.settings

import android.content.ContentResolver
import android.net.Uri
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.repository.SanctionsRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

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

internal sealed interface BackupStatus {
    data object Busy : BackupStatus
    data object Exported : BackupStatus
    data class Imported(val articles: Int, val keywords: Int) : BackupStatus
    data object ExportFailed : BackupStatus
    data object ImportFailed : BackupStatus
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
    var backupStatus by mutableStateOf<BackupStatus?>(null)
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
    fun muteTrack(track: String, muted: Boolean) = write { settings.setTrackMuted(track, muted) }
    fun chinaOnly(enabled: Boolean) = write { settings.setChinaOnlyNotifications(enabled) }
    fun add(keyword: String) = write { settings.addKeyword(keyword) }
    fun remove(keyword: String) = write { settings.removeKeyword(keyword) }

    fun exportBackup(resolver: ContentResolver, uri: Uri) = backup(BackupStatus.ExportFailed) {
        val json = repository.exportBackupJson()
        checkNotNull(resolver.openOutputStream(uri, "wt")).bufferedWriter(Charsets.UTF_8).use { it.write(json) }
        BackupStatus.Exported
    }

    fun importBackup(resolver: ContentResolver, uri: Uri) = backup(BackupStatus.ImportFailed) {
        val json = checkNotNull(resolver.openInputStream(uri)).bufferedReader(Charsets.UTF_8).use { it.readText() }
        val (articles, keywords) = repository.importBackupJson(json)
        BackupStatus.Imported(articles, keywords)
    }

    private fun backup(failure: BackupStatus, action: suspend () -> BackupStatus) {
        if (backupStatus == BackupStatus.Busy) return
        backupStatus = BackupStatus.Busy
        viewModelScope.launch {
            backupStatus = try {
                withContext(Dispatchers.IO) { action() }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                failure
            }
        }
    }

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
