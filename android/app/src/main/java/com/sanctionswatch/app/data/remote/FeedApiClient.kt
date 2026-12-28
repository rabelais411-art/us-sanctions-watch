package com.sanctionswatch.app.data.remote

import java.io.IOException
import java.net.InetAddress
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.SerializationException
import kotlinx.serialization.decodeFromString
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

const val DEFAULT_FEED_BASE_URL = "https://rabelais411-art.github.io/us-sanctions-watch/"
private val articleIdPattern = Regex("[a-z0-9]+(?:-[a-z0-9]+)*")

fun isArticleId(value: String): Boolean = articleIdPattern.matches(value)

private fun normalizeDirectory(value: String): String {
    val input = value.trim()
    require(input.isNotEmpty() && input.none { it.isWhitespace() })
    val url = (if ("://" in input) input else "https://$input").toHttpUrl()
    require(
        url.isHttps || url.host in setOf("localhost", "127.0.0.1", "::1") ||
            try {
                InetAddress.getByName(url.host).isLoopbackAddress
            } catch (_: Exception) {
                false
            }
    )
    require(url.username.isEmpty() && url.password.isEmpty())
    require(url.query == null && url.fragment == null)
    return url.toString().trimEnd('/') + "/"
}

fun normalizeBaseUrl(value: String): String {
    val directory = normalizeDirectory(value.ifBlank { DEFAULT_FEED_BASE_URL })
    return if (directory.toHttpUrl().encodedPath.endsWith("/index.json/")) {
        directory.removeSuffix("index.json/")
    } else directory
}

fun normalizeMirrorPrefix(value: String): String =
    if (value.isBlank()) "" else normalizeDirectory(value)

private val sharedClient by lazy {
    OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(25, TimeUnit.SECONDS)
        .callTimeout(45, TimeUnit.SECONDS)
        .build()
}

sealed interface IndexFetchResult {
    data object NotModified : IndexFetchResult
    data class Modified(
        val feed: FeedIndexDto,
        val etag: String?,
        val lastModified: String?,
    ) : IndexFetchResult
}

/** A token, if supplied by the caller, belongs to this specific endpoint only. */
class FeedApiClient(
    baseUrl: String = DEFAULT_FEED_BASE_URL,
    mirrorPrefix: String = "",
    bearerToken: String? = null,
    private val client: OkHttpClient = sharedClient,
) {
    private val root = normalizeMirrorPrefix(mirrorPrefix) + normalizeBaseUrl(baseUrl)
    private val token = bearerToken?.trim()?.takeIf { it.isNotEmpty() }

    suspend fun fetchIndex(): FeedIndexDto = parseIndex(get("index.json"))

    suspend fun fetchIndexConditional(
        etag: String? = null,
        lastModified: String? = null,
    ): IndexFetchResult {
        val request = requestBuilder("index.json").apply {
            if (!etag.isNullOrBlank()) header("If-None-Match", etag)
            if (!lastModified.isNullOrBlank()) header("If-Modified-Since", lastModified)
        }
        return execute(request.build()) { response ->
            when (response.code) {
                304 -> IndexFetchResult.NotModified
                200 -> IndexFetchResult.Modified(
                    parseIndex(response.payload()),
                    response.header("ETag"),
                    response.header("Last-Modified"),
                )
                else -> throw IOException("HTTP ${response.code}")
            }
        }
    }

    private fun parseIndex(payload: String): FeedIndexDto {
        val feed = decode<FeedIndexDto>(payload)
        if (feed.schemaVersion != 1) throw IOException("Unsupported schema: ${feed.schemaVersion}")
        if (feed.items.any { !isArticleId(it.id) || it.articlePath != "articles/${it.id}.json" }) {
            throw IOException("Invalid article ID or path")
        }
        return feed
    }

    suspend fun testConnection(): Int = fetchIndex().items.size

    suspend fun fetchArticle(id: String, articlePath: String = "articles/$id.json"): ArticleDetailDto {
        require(isArticleId(id) && articlePath == "articles/$id.json")
        val detail = decode<ArticleDetailDto>(get(articlePath))
        if (detail.id != id || detail.articlePath != articlePath) {
            throw IOException("Article identity mismatch")
        }
        if (detail.contentLength > 0 && detail.contentText.isBlank()) {
            throw IOException("Missing article body")
        }
        return detail
    }

    private inline fun <reified T> decode(payload: String): T = try {
        FeedJson.decodeFromString<T>(payload)
    } catch (e: SerializationException) {
        throw IOException("Invalid feed JSON", e)
    }

    private fun requestBuilder(path: String) =
        Request.Builder()
            .url(root + path)
            .header("Accept", "application/json")
            .apply { token?.let { header("Authorization", "Bearer $it") } }

    private fun Response.payload(): String {
        if (!isSuccessful) throw IOException("HTTP $code")
        return body?.string()?.takeIf(String::isNotBlank) ?: throw IOException("Empty response")
    }

    private suspend fun get(path: String): String =
        execute(requestBuilder(path).build()) { it.payload() }

    private suspend fun <T> execute(request: Request, read: (Response) -> T): T =
        suspendCancellableCoroutine { continuation ->
            val call = client.newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) {
                    continuation.resumeWith(Result.failure(e))
                }

                override fun onResponse(call: Call, response: Response) {
                    continuation.resumeWith(runCatching { response.use(read) })
                }
            })
        }
}
