package com.sanctionswatch.app.data

import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import java.util.Locale
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

val AGENCIES = listOf("CONGRESS", "OFAC", "FINCEN", "STATE", "DOD", "COMMERCE", "DHS", "WIKIRAN", "FT", "NYT")
val EXTERNAL_AGENCIES = setOf("WIKIRAN", "FT", "NYT")
const val CHINA_SANCTIONS = "CHINA_SANCTIONS"
val TRACKS = listOf(CHINA_SANCTIONS, "GLOBAL_SANCTIONS_CONTROL", "GLOBAL_SANCTIONS_GUIDANCE")

fun matchesTrack(tracks: List<String>, filter: String?, isChinaRelated: Boolean = false): Boolean =
    filter == null || filter in tracks || (filter == "CHINA_SANCTIONS" && isChinaRelated)

private val spaces = Regex("\\s+")
private val trackingKeys = setOf("fbclid", "gclid", "msclkid", "mc_cid", "mc_eid")

private fun canonicalUrl(value: String): String {
    val url = value.toHttpUrlOrNull() ?: return value.trimEnd('/')
    val builder = url.newBuilder().fragment(null).encodedPath(url.encodedPath.trimEnd('/').ifEmpty { "/" })
    url.queryParameterNames.forEach { key ->
        if (key.startsWith("utm_", ignoreCase = true) || key.lowercase(Locale.ROOT) in trackingKeys) {
            builder.removeAllQueryParameters(key)
        }
    }
    return builder.build().toString()
}

private fun FeedIndexItemDto.titleKey(): String =
    publishedAt.take(10) + "|" + agencyGroup + "|" + title.trim().lowercase(Locale.ROOT).replace(spaces, " ")

/** Include each identity once, even when several collectors report it in a single batch. */
@JvmOverloads
fun notificationCandidates(
    previous: Collection<FeedIndexItemDto>,
    incoming: List<FeedIndexItemDto>,
    notificationsEnabled: Boolean,
    mutedAgencies: Set<String>,
    mutedTracks: Set<String> = emptySet(),
): List<FeedIndexItemDto> {
    if (!notificationsEnabled) return emptyList()
    val ids = HashSet<String>()
    val urls = HashSet<Pair<String, String>>()
    val titles = HashSet<Pair<String, String>>()
    fun remember(item: FeedIndexItemDto): Boolean {
        // Congress can reuse a bill URL and title across milestones. IDs remain globally unique.
        val stage = if (item.agencyGroup == "CONGRESS") item.legislativeStage else ""
        val newId = ids.add(item.id)
        val newUrl = urls.add(canonicalUrl(item.url) to stage)
        val newTitle = titles.add(item.titleKey() to stage)
        return newId && newUrl && newTitle
    }
    previous.forEach { remember(it) }
    return incoming.filter { item ->
        val effectiveTracks = (item.matchTracks + if (item.isChinaRelated) listOf(CHINA_SANCTIONS) else emptyList())
            .filter { it in TRACKS }.toSet()
        item.agencyGroup !in mutedAgencies && effectiveTracks.isNotEmpty() &&
            effectiveTracks.any { it !in mutedTracks } && remember(item)
    }
}
