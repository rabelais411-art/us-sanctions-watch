package com.sanctionswatch.app.worker

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.sanctionswatch.app.SanctionsApplication
import com.sanctionswatch.app.data.notificationCandidates
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first

class SyncWorker(context: Context, parameters: WorkerParameters) : CoroutineWorker(context, parameters) {
    override suspend fun doWork(): Result {
        val app = applicationContext as SanctionsApplication
        return try {
            val newItems = app.repository.sync()
            SyncScheduler.prefetch(app)
            if (newItems.isNotEmpty()) {
                val settings = app.settings.settings.first()
                val notices = notificationCandidates(
                    emptyList(), newItems, settings.notificationsEnabled, settings.mutedAgencies, settings.mutedTracks,
                )
                if (notices.isNotEmpty()) NotificationHelper.post(app, notices)
            }
            Result.success()
        } catch (e: CancellationException) {
            throw e
        } catch (_: IOException) {
            if (SyncScheduler.PERIODIC in tags && runAttemptCount < 2) Result.retry() else Result.failure()
        } catch (_: Exception) {
            Result.failure()
        }
    }
}

// A reader may refresh while the previous batch of full articles is still downloading.
class PrefetchWorker(context: Context, parameters: WorkerParameters) : CoroutineWorker(context, parameters) {
    override suspend fun doWork(): Result {
        val app = applicationContext as SanctionsApplication
        return try {
            app.repository.prefetchUnread()
            Result.success()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            Result.failure()
        }
    }
}
