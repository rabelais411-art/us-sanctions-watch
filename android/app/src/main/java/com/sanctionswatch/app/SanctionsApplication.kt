package com.sanctionswatch.app

import android.app.Application
import com.sanctionswatch.app.data.local.SanctionsDatabase
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.repository.SanctionsRepository
import com.sanctionswatch.app.worker.NotificationHelper
import com.sanctionswatch.app.worker.SyncScheduler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

class SanctionsApplication : Application() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    val settings by lazy { SettingsRepository(this) }
    val repository by lazy { SanctionsRepository(this, SanctionsDatabase.create(this), settings) }

    override fun onCreate() {
        super.onCreate()
        NotificationHelper.createChannel(this)
        scope.launch {
            settings.settings.map { it.syncIntervalMinutes }.distinctUntilChanged().collect { minutes ->
                SyncScheduler.periodic(this@SanctionsApplication, minutes)
            }
        }
    }
}
