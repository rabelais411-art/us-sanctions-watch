package com.sanctionswatch.app.worker

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.sanctionswatch.app.R
import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import com.sanctionswatch.app.ui.MainActivity
import com.sanctionswatch.app.ui.agencyLabel
import com.sanctionswatch.app.ui.trackLabel

object NotificationHelper {
    private const val CHANNEL = "new_matches"
    private const val ITEM_ID = 1
    private const val SUMMARY_ID = 2

    fun createChannel(context: Context) {
        val channel = NotificationChannel(
            CHANNEL, context.getString(R.string.channel_name), NotificationManager.IMPORTANCE_HIGH
        ).apply { description = context.getString(R.string.channel_description) }
        context.getSystemService(NotificationManager::class.java)?.createNotificationChannel(channel)
    }

    private fun open(context: Context, id: String): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
            data = Uri.Builder().scheme("sanctionswatch").authority("article").appendPath(id).build()
            putExtra(MainActivity.EXTRA_ARTICLE_ID, id)
        }
        return PendingIntent.getActivity(
            context, 0, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    private fun builder(context: Context, item: FeedIndexItemDto) =
        NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentIntent(open(context, item.id))
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_EVENT)

    private fun label(context: Context, item: FeedIndexItemDto): String {
        val agency = context.getString(agencyLabel(item.agencyGroup))
        val tracks = item.matchTracks.distinct().joinToString(" / ") { context.getString(trackLabel(it)) }
        return "$agency · $tracks"
    }

    fun post(context: Context, items: List<FeedIndexItemDto>) {
        if (items.isEmpty()) return
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(
                context, Manifest.permission.POST_NOTIFICATIONS
            ) != PackageManager.PERMISSION_GRANTED
        ) return
        val manager = NotificationManagerCompat.from(context)
        if (!manager.areNotificationsEnabled()) return
        val sorted = items.sortedByDescending { it.publishedAt }
        val group = "com.sanctionswatch.app.MATCHES.${sorted.first().id}"
        try {
            // Keep the summary and most recent matches visible on large initial imports.
            // Each batch has its own group, so a later single item never gets an old summary.
            if (sorted.size > 1) {
                val title = context.getString(R.string.notification_count, sorted.size)
                val inbox = NotificationCompat.InboxStyle().setBigContentTitle(title)
                sorted.take(6).forEach { item ->
                    inbox.addLine(label(context, item) + " · " + item.aiTitleZh.ifBlank { item.title })
                }
                val summary = builder(context, sorted.first())
                    .setContentTitle(title)
                    .setContentText(sorted.first().aiTitleZh.ifBlank { label(context, sorted.first()) })
                    .setGroup(group)
                    .setGroupSummary(true)
                    .setNumber(sorted.size)
                    .setStyle(inbox)
                    .build()
                manager.notify(group, SUMMARY_ID, summary)
            }
            for (item in sorted) {
                val source = label(context, item)
                val notice = builder(context, item)
                    .setContentTitle(item.aiTitleZh.ifBlank { source })
                    .setContentText(item.title)
                    .setStyle(NotificationCompat.BigTextStyle().bigText(item.title))
                if (item.aiTitleZh.isNotBlank()) notice.setSubText(source)
                if (sorted.size > 1) {
                    notice.setGroup(group).setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_SUMMARY)
                }
                manager.notify(item.id, ITEM_ID, notice.build())
            }
        } catch (_: SecurityException) {
            // Runtime permission can change while a batch is being posted.
        }
    }
}
