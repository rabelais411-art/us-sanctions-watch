package com.sanctionswatch.app.data.local

import androidx.room.ColumnInfo
import androidx.room.Embedded
import androidx.room.Entity
import androidx.room.Ignore
import androidx.room.Index
import androidx.room.PrimaryKey
import androidx.room.TypeConverter
import com.sanctionswatch.app.data.remote.AttachmentDto
import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import com.sanctionswatch.app.data.remote.FeedJson
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString

@Entity(
    tableName = "articles",
    indices = [Index("publishedAt"), Index("agencyGroup"), Index("isBookmarked"), Index("isRead")],
)
data class ArticleEntity(
    @PrimaryKey val id: String,
    val source: String,
    val agencyGroup: String,
    val agencyLabel: String = "",
    val title: String,
    val publishedAt: String,
    val fetchedAt: String,
    val url: String,
    val articlePath: String,
    val webArchivePath: String = "",
    val matchTracks: List<String>,
    val matchedRules: List<String> = emptyList(),
    val rawCategory: String = "",
    @ColumnInfo(defaultValue = "''") val aiTitleZh: String = "",
    val aiSummaryZh: String = "",
    val aiReasonZh: String = "",
    val contentExcerpt: String = "",
    val contentLength: Int = 0,
    val contentTruncated: Boolean = false,
    val updatedAt: Long,
    @ColumnInfo(defaultValue = "0") val isRead: Boolean = false,
    @ColumnInfo(defaultValue = "0") val isBookmarked: Boolean = false,
    val contentText: String? = null,
    @ColumnInfo(defaultValue = "''") val aiTranslationZh: String = "",
    @ColumnInfo(defaultValue = "'[]'") val attachmentsJson: String = "[]",
    @ColumnInfo(defaultValue = "0") val isChinaRelated: Boolean = false,
    @ColumnInfo(defaultValue = "''") val chinaFocusZh: String = "",
    @ColumnInfo(defaultValue = "''") val legislativeStage: String = "",
    @ColumnInfo(defaultValue = "''") val legislativeStageLabel: String = "",
    @ColumnInfo(defaultValue = "0") val isStageUpdate: Boolean = false,
) {
    @get:Ignore
    val attachments: List<AttachmentDto>
        get() = FeedJson.decodeFromString(attachmentsJson)
}

// Room generates an INSERT or UPDATE for these columns only. User state and
// the detail cache are never part of an index update, even during a refresh.
data class IndexUpdate(
    @Embedded val item: FeedIndexItemDto,
    val updatedAt: Long,
)

class ArticleConverters {
    @TypeConverter
    fun encodeList(values: List<String>): String = FeedJson.encodeToString(values)

    @TypeConverter
    fun decodeList(json: String): List<String> = FeedJson.decodeFromString(json)
}
