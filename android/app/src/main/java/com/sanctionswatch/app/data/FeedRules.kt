package com.sanctionswatch.app.data

import com.sanctionswatch.app.data.remote.FeedIndexItemDto
import java.net.URLEncoder
import java.util.Locale
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

val AGENCIES = listOf(
    "CONGRESS", "WHITEHOUSE", "OFAC", "FINCEN", "STATE", "DOD", "COMMERCE",
    "DOJ", "DHS", "OCC", "FED", "WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER",
    "TRMLABS", "CHAINALYSIS", "SAYARI",
    "FT", "NYT", "BLOOMBERG", "SCMP",
)
val OSINT_AGENCIES = setOf("WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER",
    "TRMLABS", "CHAINALYSIS", "SAYARI")
val MEDIA_AGENCIES = setOf("FT", "NYT", "BLOOMBERG", "SCMP")
val EXTERNAL_AGENCIES = OSINT_AGENCIES + MEDIA_AGENCIES
const val CHINA_SANCTIONS = "CHINA_SANCTIONS"
val TRACKS = listOf(CHINA_SANCTIONS, "GLOBAL_SANCTIONS_CONTROL", "GLOBAL_SANCTIONS_GUIDANCE")

fun matchesTrack(tracks: List<String>, filter: String?, isChinaRelated: Boolean = false): Boolean =
    filter == null || filter in tracks || (filter == "CHINA_SANCTIONS" && isChinaRelated)

private val spaces = Regex("\\s+")
private val trackingKeys = setOf("fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "_ga")

// Match urllib.parse.urlencode, including spaces, asterisks and tildes.
private fun encodeQueryPart(value: String): String =
    URLEncoder.encode(value, "UTF-8").replace("*", "%2A").replace("%7E", "~")

internal fun canonicalUrl(value: String): String {
    val url = value.toHttpUrlOrNull() ?: return value.trimEnd('/')
    val ft = url.host == "ft.com" || url.host.endsWith(".ft.com")
    val builder = url.newBuilder().fragment(null).query(null)
        .encodedPath(url.encodedPath.trimEnd('/').ifEmpty { "/" })
    val params = (0 until url.querySize).mapNotNull { index ->
        val key = url.queryParameterName(index)
        val lower = key.lowercase(Locale.ROOT)
        val parameter = url.queryParameterValue(index)
        if (lower in trackingKeys || lower.startsWith("utm_") || (ft && lower.startsWith("syn-")) ||
            (key.isEmpty() && parameter == null)
        ) null else key to parameter.orEmpty()
    }
    for ((key, parameter) in params.sortedWith(compareBy({ it.first }, { it.second }))) {
        builder.addEncodedQueryParameter(encodeQueryPart(key), encodeQueryPart(parameter))
    }
    // HttpUrl always inserts a slash for an empty path. Python strips it from the comparison key.
    return builder.build().toString().removeSuffix("/").replaceFirst("/?", "?")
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
