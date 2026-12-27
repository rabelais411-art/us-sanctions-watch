package com.sanctionswatch.app.data.remote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

val FeedJson = Json {
    ignoreUnknownKeys = true
    coerceInputValues = true
}

@Serializable
data class FeedIndexDto(
    @SerialName("schema_version") val schemaVersion: Int,
    @SerialName("generated_at") val generatedAt: String,
    @SerialName("feed_title") val feedTitle: String,
    @SerialName("base_web_url") val baseWebUrl: String = "",
    @SerialName("total_count") val totalCount: Int,
    val items: List<FeedIndexItemDto>,
)

@Serializable
data class FeedIndexItemDto(
    val id: String,
    val source: String,
    @SerialName("agency_group") val agencyGroup: String,
    @SerialName("agency_label") val agencyLabel: String = "",
    val title: String,
    @SerialName("published_at") val publishedAt: String,
    @SerialName("fetched_at") val fetchedAt: String,
    val url: String,
    @SerialName("article_path") val articlePath: String,
    @SerialName("web_archive_path") val webArchivePath: String = "",
    @SerialName("match_tracks") val matchTracks: List<String>,
    @SerialName("matched_rules") val matchedRules: List<String> = emptyList(),
    @SerialName("raw_category") val rawCategory: String = "",
    @SerialName("ai_title_zh") val aiTitleZh: String = "",
    @SerialName("ai_summary_zh") val aiSummaryZh: String = "",
    @SerialName("ai_reason_zh") val aiReasonZh: String = "",
    @SerialName("content_excerpt") val contentExcerpt: String = "",
    @SerialName("content_length") val contentLength: Int = 0,
    @SerialName("content_truncated") val contentTruncated: Boolean = false,
    @SerialName("is_china_related") val isChinaRelated: Boolean = false,
    @SerialName("china_focus_zh") val chinaFocusZh: String = "",
    @SerialName("legislative_stage") val legislativeStage: String = "",
    @SerialName("legislative_stage_label") val legislativeStageLabel: String = "",
    @SerialName("is_stage_update") val isStageUpdate: Boolean = false,
)

// Article fields are flat on the wire. No wrapper object surrounds the index fields.
@Serializable
data class ArticleDetailDto(
    val id: String,
    val source: String,
    @SerialName("agency_group") val agencyGroup: String,
    @SerialName("agency_label") val agencyLabel: String = "",
    val title: String,
    @SerialName("published_at") val publishedAt: String,
    @SerialName("fetched_at") val fetchedAt: String,
    val url: String,
    @SerialName("article_path") val articlePath: String,
    @SerialName("web_archive_path") val webArchivePath: String = "",
    @SerialName("match_tracks") val matchTracks: List<String>,
    @SerialName("matched_rules") val matchedRules: List<String> = emptyList(),
    @SerialName("raw_category") val rawCategory: String = "",
    @SerialName("ai_title_zh") val aiTitleZh: String = "",
    @SerialName("ai_summary_zh") val aiSummaryZh: String = "",
    @SerialName("ai_reason_zh") val aiReasonZh: String = "",
    @SerialName("content_excerpt") val contentExcerpt: String = "",
    @SerialName("content_length") val contentLength: Int = 0,
    @SerialName("content_truncated") val contentTruncated: Boolean = false,
    @SerialName("content_text") val contentText: String,
    @SerialName("ai_translation_zh") val aiTranslationZh: String = "",
    val attachments: List<AttachmentDto> = emptyList(),
    @SerialName("source_metadata") val sourceMetadata: JsonObject = JsonObject(emptyMap()),
    @SerialName("is_china_related") val isChinaRelated: Boolean = false,
    @SerialName("china_focus_zh") val chinaFocusZh: String = "",
    @SerialName("legislative_stage") val legislativeStage: String = "",
    @SerialName("legislative_stage_label") val legislativeStageLabel: String = "",
    @SerialName("is_stage_update") val isStageUpdate: Boolean = false,
)

@Serializable
data class AttachmentDto(
    val label: String,
    val url: String,
)
