package com.sanctionswatch.app.data.prefs

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.sanctionswatch.app.data.AGENCIES
import com.sanctionswatch.app.data.remote.DEFAULT_FEED_BASE_URL
import com.sanctionswatch.app.data.remote.normalizeBaseUrl
import com.sanctionswatch.app.data.remote.normalizeMirrorPrefix
import java.io.IOException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.map

private val Context.watchSettings by preferencesDataStore(name = "watch_settings")
private val intervals = setOf(15, 30, 60)
private val defaultKeywords = setOf(
    "China", "PRC", "Entity List", "1260H", "SDN", "OFAC", "BIS", "Alert", "Guidance"
)

data class UserSettings(
    val feedBaseUrl: String = DEFAULT_FEED_BASE_URL,
    val mirrorPrefix: String = "",
    val syncIntervalMinutes: Int = 30,
    val notificationsEnabled: Boolean = true,
    val notificationPromptSeen: Boolean = false,
    val mutedAgencies: Set<String> = emptySet(),
    val highlightKeywords: Set<String> = defaultKeywords,
    val readerFontSizeSp: Int = 16,
)

class SettingsRepository(context: Context) {
    private val store = context.applicationContext.watchSettings

    private object Keys {
        val base = stringPreferencesKey("feedBaseUrl")
        val mirror = stringPreferencesKey("mirrorPrefix")
        val interval = intPreferencesKey("syncIntervalMinutes")
        val notify = booleanPreferencesKey("notificationsEnabled")
        val promptSeen = booleanPreferencesKey("notificationPromptSeen")
        val muted = stringSetPreferencesKey("mutedAgencies")
        val keywords = stringSetPreferencesKey("highlightKeywords")
        val font = intPreferencesKey("readerFontSizeSp")
    }

    val settings: Flow<UserSettings> = store.data.catch { error ->
        if (error is IOException) emit(emptyPreferences()) else throw error
    }.map { prefs ->
        UserSettings(
            feedBaseUrl = prefs[Keys.base] ?: DEFAULT_FEED_BASE_URL,
            mirrorPrefix = prefs[Keys.mirror].orEmpty(),
            syncIntervalMinutes = prefs[Keys.interval]?.takeIf { it in intervals } ?: 30,
            notificationsEnabled = prefs[Keys.notify] ?: true,
            notificationPromptSeen = prefs[Keys.promptSeen] ?: false,
            mutedAgencies = prefs[Keys.muted].orEmpty(),
            highlightKeywords = prefs[Keys.keywords] ?: defaultKeywords,
            readerFontSizeSp = (prefs[Keys.font] ?: 16).coerceIn(14, 22),
        )
    }

    suspend fun setEndpoint(baseUrl: String, mirrorPrefix: String) {
        val base = normalizeBaseUrl(baseUrl)
        val mirror = normalizeMirrorPrefix(mirrorPrefix)
        store.edit {
            it[Keys.base] = base
            it[Keys.mirror] = mirror
        }
    }

    suspend fun setSyncInterval(minutes: Int) {
        require(minutes in intervals)
        store.edit { it[Keys.interval] = minutes }
    }

    suspend fun setNotificationsEnabled(enabled: Boolean) {
        store.edit { it[Keys.notify] = enabled }
    }

    suspend fun markPromptSeen() {
        store.edit { it[Keys.promptSeen] = true }
    }

    suspend fun setAgencyMuted(agency: String, muted: Boolean) {
        require(agency in AGENCIES)
        store.edit {
            val current = it[Keys.muted].orEmpty()
            it[Keys.muted] = if (muted) current + agency else current - agency
        }
    }

    suspend fun setReaderFontSize(value: Int) {
        store.edit { it[Keys.font] = value.coerceIn(14, 22) }
    }

    suspend fun addKeyword(keyword: String) {
        val word = keyword.trim()
        if (word.isEmpty()) return
        store.edit {
            val current = it[Keys.keywords] ?: defaultKeywords
            if (current.none { existing -> existing.equals(word, ignoreCase = true) }) {
                it[Keys.keywords] = current + word
            }
        }
    }

    suspend fun removeKeyword(keyword: String) {
        store.edit { it[Keys.keywords] = (it[Keys.keywords] ?: defaultKeywords) - keyword }
    }
}
