package com.sanctionswatch.app.data.repository

import com.sanctionswatch.app.data.local.ArticleEntity
import kotlinx.serialization.Required
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

internal val backupJson = Json { encodeDefaults = true }

@Serializable
data class BackupPayloadDto(
    @Required val schemaVersion: Int = 1,
    val exportedAt: Long,
    val highlightKeywords: List<String>,
    val bookmarkedArticles: List<BackupArticleDto>,
)

@Serializable
data class BackupArticleDto(
    val id: String,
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
    val aiTitleZh: String = "",
    val aiSummaryZh: String = "",
    val aiReasonZh: String = "",
    val contentExcerpt: String = "",
    val contentLength: Int = 0,
    val contentTruncated: Boolean = false,
    val updatedAt: Long,
    val isRead: Boolean = false,
    val isBookmarked: Boolean = false,
    val contentText: String? = null,
    val aiTranslationZh: String = "",
    val attachmentsJson: String = "[]",
    val isChinaRelated: Boolean = false,
    val chinaFocusZh: String = "",
    val legislativeStage: String = "",
    val legislativeStageLabel: String = "",
    val isStageUpdate: Boolean = false,
) {
    internal fun toEntity() = ArticleEntity(
        id = id,
        source = source,
        agencyGroup = agencyGroup,
        agencyLabel = agencyLabel,
        title = title,
        publishedAt = publishedAt,
        fetchedAt = fetchedAt,
        url = url,
        articlePath = articlePath,
        webArchivePath = webArchivePath,
        matchTracks = matchTracks,
        matchedRules = matchedRules,
        rawCategory = rawCategory,
        aiTitleZh = aiTitleZh,
        aiSummaryZh = aiSummaryZh,
        aiReasonZh = aiReasonZh,
        contentExcerpt = contentExcerpt,
        contentLength = contentLength,
        contentTruncated = contentTruncated,
        updatedAt = updatedAt,
        isRead = isRead,
        isBookmarked = isBookmarked,
        contentText = contentText,
        aiTranslationZh = aiTranslationZh,
        attachmentsJson = attachmentsJson,
        isChinaRelated = isChinaRelated,
        chinaFocusZh = chinaFocusZh,
        legislativeStage = legislativeStage,
        legislativeStageLabel = legislativeStageLabel,
        isStageUpdate = isStageUpdate,
    )
}

internal fun ArticleEntity.toBackup() = BackupArticleDto(
    id = id,
    source = source,
    agencyGroup = agencyGroup,
    agencyLabel = agencyLabel,
    title = title,
    publishedAt = publishedAt,
    fetchedAt = fetchedAt,
    url = url,
    articlePath = articlePath,
    webArchivePath = webArchivePath,
    matchTracks = matchTracks,
    matchedRules = matchedRules,
    rawCategory = rawCategory,
    aiTitleZh = aiTitleZh,
    aiSummaryZh = aiSummaryZh,
    aiReasonZh = aiReasonZh,
    contentExcerpt = contentExcerpt,
    contentLength = contentLength,
    contentTruncated = contentTruncated,
    updatedAt = updatedAt,
    isRead = isRead,
    isBookmarked = isBookmarked,
    contentText = contentText,
    aiTranslationZh = aiTranslationZh,
    attachmentsJson = attachmentsJson,
    isChinaRelated = isChinaRelated,
    chinaFocusZh = chinaFocusZh,
    legislativeStage = legislativeStage,
    legislativeStageLabel = legislativeStageLabel,
    isStageUpdate = isStageUpdate,
)

// Keep the current index and reading state. A shorter or truncated backup
// must never replace a more complete local body.
internal fun ArticleEntity.restoreOver(local: ArticleEntity?): ArticleEntity {
    if (local == null) return copy(isBookmarked = true)
    val savedText = contentText.orEmpty()
    val localText = local.contentText.orEmpty()
    val useBackup = when {
        savedText.isBlank() -> false
        localText.isBlank() -> true
        contentTruncated && !local.contentTruncated -> false
        savedText.length != localText.length -> savedText.length > localText.length
        else -> local.contentTruncated && !contentTruncated
    }
    val body = if (useBackup) this else local
    return local.copy(
        isBookmarked = true,
        contentText = body.contentText,
        contentLength = body.contentLength,
        contentTruncated = body.contentTruncated,
        aiTitleZh = local.aiTitleZh.ifBlank { aiTitleZh },
        aiTranslationZh = if (useBackup && aiTranslationZh.isNotBlank()) {
            aiTranslationZh
        } else {
            local.aiTranslationZh.ifBlank { aiTranslationZh }
        },
        attachmentsJson = if (local.attachments.isEmpty()) attachmentsJson else local.attachmentsJson,
    )
}
