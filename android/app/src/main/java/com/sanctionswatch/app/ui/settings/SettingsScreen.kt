package com.sanctionswatch.app.ui.settings

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings as SystemSettings
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.Backup
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Highlight
import androidx.compose.material.icons.outlined.Notifications
import androidx.compose.material.icons.outlined.Public
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Sync
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.app.NotificationManagerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.sanctionswatch.app.R
import com.sanctionswatch.app.data.AGENCIES
import com.sanctionswatch.app.data.CHINA_SANCTIONS
import com.sanctionswatch.app.data.TRACKS
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.prefs.UserSettings
import com.sanctionswatch.app.data.remote.DEFAULT_FEED_BASE_URL
import com.sanctionswatch.app.data.repository.SanctionsRepository
import com.sanctionswatch.app.ui.agencyName
import com.sanctionswatch.app.ui.trackName
import java.text.DateFormat
import java.util.Date
import kotlinx.coroutines.flow.collect

@Composable
fun SettingsScreen(
    repository: SanctionsRepository,
    settings: SettingsRepository,
    onRequestNotifications: () -> Unit,
) {
    val factory = remember(repository, settings) {
        viewModelFactory { initializer { SettingsViewModel(repository, settings) } }
    }
    val vm = viewModel<SettingsViewModel>(factory = factory)
    val prefs = vm.preferences.collectAsStateWithLifecycle<UserSettings?>(initialValue = null).value
    val sync by vm.syncState.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val createBackup = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
        if (uri != null) vm.exportBackup(context.contentResolver, uri)
    }
    val openBackup = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) vm.importBackup(context.contentResolver, uri)
    }
    val notifications = remember(context) { NotificationManagerCompat.from(context) }
    var systemEnabled by remember { mutableStateOf(notifications.areNotificationsEnabled()) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        systemEnabled = notifications.areNotificationsEnabled()
    }
    LaunchedEffect(vm, context) {
        vm.writeErrors.collect {
            Toast.makeText(context, R.string.settings_write_failed, Toast.LENGTH_SHORT).show()
        }
    }
    if (prefs == null) {
        LinearProgressIndicator(Modifier.fillMaxWidth())
        return
    }

    val saved = Endpoint(prefs.feedBaseUrl, prefs.mirrorPrefix)
    val edited = vm.draft ?: saved
    LazyColumn(
        modifier = Modifier.fillMaxSize().imePadding(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Text(
                stringResource(R.string.settings_title),
                style = MaterialTheme.typography.headlineMedium,
                fontWeight = FontWeight.SemiBold,
            )
        }
        item { EndpointCard(edited, edited != saved, vm) }
        item {
            Section(Icons.Outlined.Sync, R.string.settings_sync) {
                IntervalPicker(prefs.syncIntervalMinutes, vm::setInterval)
                val last = sync.lastSuccess
                if (last != null) {
                    val date = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT)
                    Note(stringResource(R.string.settings_last_sync, date.format(Date(last))))
                }
                if (edited != saved) Note(stringResource(R.string.settings_unsaved))
                if (sync.running) {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                } else if (sync.error != null) {
                    Note(stringResource(R.string.settings_sync_failed), error = true)
                }
                Button(
                    onClick = vm::refresh,
                    enabled = !sync.running && edited == saved && vm.status != EndpointStatus.Saving,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(stringResource(if (sync.running) R.string.settings_syncing else R.string.settings_sync_now))
                }
            }
        }
        item {
            Section(Icons.Outlined.Notifications, R.string.settings_notifications) {
                Toggle(stringResource(R.string.settings_push), prefs.notificationsEnabled) { enabled ->
                    vm.setNotifications(enabled)
                    if (enabled) onRequestNotifications()
                }
                if (prefs.notificationsEnabled && !systemEnabled) {
                    Note(stringResource(R.string.notification_denied), error = true)
                }
                HorizontalDivider()
                Toggle(
                    stringResource(R.string.settings_china_only),
                    prefs.mutedTracks == (TRACKS.toSet() - CHINA_SANCTIONS),
                    vm::chinaOnly,
                )
                Note(stringResource(R.string.settings_track_hint))
                Column {
                    TRACKS.forEach { code ->
                        Toggle(trackName(code), code in prefs.mutedTracks) { vm.muteTrack(code, it) }
                    }
                }
                HorizontalDivider()
                Note(stringResource(R.string.settings_mute_hint))
                Column {
                    AGENCIES.forEach { code ->
                        Toggle(agencyName(code), code in prefs.mutedAgencies) { vm.mute(code, it) }
                    }
                }
            }
        }
        item { KeywordCard(prefs.highlightKeywords, vm::add, vm::remove) }
        item {
            Section(Icons.Outlined.Backup, R.string.settings_backup) {
                Note(stringResource(R.string.settings_backup_hint))
                val status = vm.backupStatus
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedButton(
                        onClick = { launchPicker(context) { createBackup.launch("SanctionsWatch.json") } },
                        enabled = status != BackupStatus.Busy,
                        modifier = Modifier.weight(1f),
                    ) { Text(stringResource(R.string.settings_export)) }
                    OutlinedButton(
                        onClick = { launchPicker(context) { openBackup.launch(arrayOf("application/json", "text/plain")) } },
                        enabled = status != BackupStatus.Busy,
                        modifier = Modifier.weight(1f),
                    ) { Text(stringResource(R.string.settings_import)) }
                }
                when (status) {
                    BackupStatus.Busy -> LinearProgressIndicator(Modifier.fillMaxWidth())
                    BackupStatus.Exported -> Note(stringResource(R.string.settings_exported))
                    is BackupStatus.Imported -> Note(
                        stringResource(R.string.settings_imported, status.articles, status.keywords)
                    )
                    BackupStatus.ExportFailed -> Note(stringResource(R.string.settings_export_failed), error = true)
                    BackupStatus.ImportFailed -> Note(stringResource(R.string.settings_import_failed), error = true)
                    null -> Unit
                }
            }
        }
        item {
            Section(Icons.Outlined.Settings, R.string.settings_system) {
                Column {
                    SystemLink(R.string.settings_system_notifications) {
                        openSettings(
                            context,
                            Intent(SystemSettings.ACTION_APP_NOTIFICATION_SETTINGS)
                                .putExtra(SystemSettings.EXTRA_APP_PACKAGE, context.packageName),
                        )
                    }
                    HorizontalDivider()
                    SystemLink(R.string.settings_battery) {
                        openSettings(context, Intent(SystemSettings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                    }
                }
            }
        }
    }
}

@Composable
private fun Section(icon: ImageVector, title: Int, content: @Composable () -> Unit) {
    val colors = MaterialTheme.colorScheme
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.large,
        color = colors.surfaceContainerLow,
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    icon, contentDescription = null, tint = colors.onPrimaryContainer,
                    modifier = Modifier.background(colors.primaryContainer, CircleShape).padding(8.dp).size(20.dp),
                )
                Text(stringResource(title), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            }
            content()
        }
    }
}

@Composable
private fun Note(message: String, error: Boolean = false) {
    Text(
        message,
        style = MaterialTheme.typography.bodySmall,
        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

@Composable
private fun EndpointCard(value: Endpoint, dirty: Boolean, vm: SettingsViewModel) {
    val status = vm.status
    val saving = status == EndpointStatus.Saving
    val busy = saving || status == EndpointStatus.Testing
    val default = Endpoint(DEFAULT_FEED_BASE_URL, "")
    Section(Icons.Outlined.Public, R.string.settings_feed) {
        OutlinedTextField(
            value = value.baseUrl,
            onValueChange = { vm.edit(value.copy(baseUrl = it)) },
            label = { Text(stringResource(R.string.settings_base)) },
            modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
            singleLine = true,
            enabled = !saving,
        )
        OutlinedTextField(
            value = value.mirrorPrefix,
            onValueChange = { vm.edit(value.copy(mirrorPrefix = it)) },
            label = { Text(stringResource(R.string.settings_mirror)) },
            modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
            singleLine = true,
            enabled = !saving,
        )
        Note(stringResource(R.string.settings_mirror_hint))
        if (dirty || value != default) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (value != default) {
                    TextButton(onClick = { vm.edit(default) }, enabled = !saving) {
                        Text(stringResource(R.string.settings_defaults))
                    }
                }
                if (dirty) {
                    TextButton(onClick = { vm.edit(null) }, enabled = !saving) {
                        Text(stringResource(R.string.settings_discard))
                    }
                }
            }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(
                onClick = { vm.test(value) },
                enabled = !busy && value.baseUrl.isNotBlank(),
                modifier = Modifier.weight(1f),
            ) { Text(stringResource(R.string.settings_test)) }
            Button(
                onClick = { vm.save(value) },
                enabled = dirty && !busy && value.baseUrl.isNotBlank(),
                modifier = Modifier.weight(1f),
            ) { Text(stringResource(R.string.settings_save)) }
        }
        when (status) {
            EndpointStatus.Saving, EndpointStatus.Testing -> LinearProgressIndicator(Modifier.fillMaxWidth())
            EndpointStatus.Saved -> Note(stringResource(R.string.settings_saved))
            EndpointStatus.Invalid -> Note(stringResource(R.string.settings_invalid), error = true)
            EndpointStatus.TestFailed -> Note(stringResource(R.string.settings_test_failed), error = true)
            EndpointStatus.SaveFailed -> Note(stringResource(R.string.settings_write_failed), error = true)
            is EndpointStatus.Tested -> Text(
                stringResource(R.string.settings_test_result, status.count),
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.secondary,
            )
            null -> Unit
        }
    }
}

@Composable
private fun IntervalPicker(minutes: Int, onPick: (Int) -> Unit) {
    Column {
        Note(stringResource(R.string.settings_intervals))
        Row(Modifier.fillMaxWidth().selectableGroup()) {
            listOf(15, 30, 60).forEach { option ->
                val active = option == minutes
                Row(
                    modifier = Modifier.weight(1f).heightIn(min = 48.dp)
                        .selectable(active, role = Role.RadioButton, onClick = { onPick(option) }),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    RadioButton(selected = active, onClick = null)
                    Text(stringResource(R.string.settings_minutes, option), style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
    }
}

@Composable
private fun Toggle(label: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp)
            .toggleable(checked, role = Role.Switch, onValueChange = onChange),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(label, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
        Switch(checked = checked, onCheckedChange = null)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun KeywordCard(keywords: Set<String>, onAdd: (String) -> Unit, onRemove: (String) -> Unit) {
    var input by rememberSaveable { mutableStateOf("") }
    val term = input.trim()
    val duplicate = keywords.any { it.equals(term, ignoreCase = true) }
    val canAdd = term.isNotEmpty() && !duplicate
    val add: () -> Unit = {
        if (canAdd) {
            onAdd(term)
            input = ""
        }
    }
    Section(Icons.Outlined.Highlight, R.string.settings_highlights) {
        Note(stringResource(R.string.settings_highlights_hint))
        OutlinedTextField(
            value = input,
            onValueChange = { input = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text(stringResource(R.string.settings_keyword)) },
            singleLine = true,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { add() }),
            trailingIcon = {
                IconButton(onClick = add, enabled = canAdd) {
                    Icon(Icons.Outlined.Add, contentDescription = stringResource(R.string.settings_add))
                }
            },
        )
        if (duplicate) Note(stringResource(R.string.settings_duplicate))
        if (keywords.isNotEmpty()) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                keywords.sortedWith(String.CASE_INSENSITIVE_ORDER).forEach { word ->
                    InputChip(
                        selected = false,
                        onClick = { onRemove(word) },
                        label = { Text(word, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                        trailingIcon = {
                            Icon(
                                Icons.Outlined.Close,
                                contentDescription = stringResource(R.string.settings_remove, word),
                                modifier = Modifier.size(16.dp),
                            )
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun SystemLink(label: Int, onClick: () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(role = Role.Button, onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(label), modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
        Icon(Icons.AutoMirrored.Outlined.OpenInNew, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
    }
}

private fun launchPicker(context: Context, launch: () -> Unit) {
    try {
        launch()
    } catch (_: ActivityNotFoundException) {
        Toast.makeText(context, R.string.settings_picker_failed, Toast.LENGTH_SHORT).show()
    }
}

private fun openSettings(context: Context, target: Intent) {
    val app = Intent(SystemSettings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null))
    for (intent in listOf(target, app)) {
        try {
            context.startActivity(intent)
            return
        } catch (_: ActivityNotFoundException) {
            // Some vendors only expose the application details panel.
        } catch (_: SecurityException) {
            // Device policy may block individual settings panels.
        }
    }
    Toast.makeText(context, R.string.settings_unavailable, Toast.LENGTH_SHORT).show()
}
