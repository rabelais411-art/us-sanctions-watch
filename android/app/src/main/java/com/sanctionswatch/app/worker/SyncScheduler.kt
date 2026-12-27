package com.sanctionswatch.app.worker

import android.content.Context
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import java.util.concurrent.TimeUnit

object SyncScheduler {
    private val connected = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    fun periodic(context: Context, minutes: Int) {
        require(minutes == 15 || minutes == 30 || minutes == 60)
        val request = PeriodicWorkRequestBuilder<SyncWorker>(minutes.toLong(), TimeUnit.MINUTES)
            .addTag(PERIODIC)
            .setConstraints(connected)
            .setInitialDelay(minutes.toLong(), TimeUnit.MINUTES)
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            PERIODIC, ExistingPeriodicWorkPolicy.UPDATE, request
        )
    }

    fun now(context: Context) {
        // Manual requests must report an offline error instead of waiting in the queue indefinitely.
        WorkManager.getInstance(context).enqueueUniqueWork(
            "feed.refresh", ExistingWorkPolicy.KEEP, OneTimeWorkRequestBuilder<SyncWorker>().build()
        )
    }

    fun prefetch(context: Context) {
        val request = OneTimeWorkRequestBuilder<PrefetchWorker>().setConstraints(connected).build()
        WorkManager.getInstance(context).enqueueUniqueWork(
            "feed.prefetch", ExistingWorkPolicy.APPEND_OR_REPLACE, request
        )
    }

    internal const val PERIODIC = "feed.periodic"
}
