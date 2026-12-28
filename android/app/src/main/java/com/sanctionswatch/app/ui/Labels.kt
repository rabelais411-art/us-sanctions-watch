package com.sanctionswatch.app.ui

import android.content.Context
import androidx.annotation.StringRes
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import com.sanctionswatch.app.R
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.time.format.FormatStyle
import java.util.Locale

@StringRes
fun agencyLabel(code: String, short: Boolean = false): Int = when (code) {
    "CONGRESS" -> if (short) R.string.short_congress else R.string.congress
    "OFAC" -> if (short) R.string.short_ofac else R.string.ofac
    "FINCEN" -> if (short) R.string.short_fincen else R.string.fincen
    "DOD" -> if (short) R.string.short_dod else R.string.dod
    "COMMERCE" -> if (short) R.string.short_commerce else R.string.commerce
    "WIKIRAN" -> if (short) R.string.short_wikiran else R.string.wikiran
    "FT" -> if (short) R.string.short_ft else R.string.ft
    "NYT" -> if (short) R.string.short_nyt else R.string.nyt
    else -> R.string.agency_other
}

@StringRes
fun trackLabel(code: String): Int = when (code) {
    "CHINA_SANCTIONS" -> R.string.track_china
    "GLOBAL_SANCTIONS_CONTROL" -> R.string.track_control
    "GLOBAL_SANCTIONS_GUIDANCE" -> R.string.track_guidance
    else -> R.string.track_other
}

@Composable
internal fun trackColor(code: String): Color {
    val colors = MaterialTheme.colorScheme
    return when (code) {
        "CHINA_SANCTIONS" -> colors.error
        "GLOBAL_SANCTIONS_CONTROL" -> colors.primary
        "GLOBAL_SANCTIONS_GUIDANCE" -> colors.tertiary
        else -> colors.onSurfaceVariant
    }
}

// Only display milestones actually labelled by the feed. Preserve future labels verbatim.
internal fun Context.legislativeStageName(agency: String, stage: String, label: String): String? {
    if (agency != "CONGRESS" || label.isBlank()) return null
    return when (stage) {
        "COMMITTEE_REPORTED" -> getString(R.string.stage_committee_reported)
        "PASSED_HOUSE" -> getString(R.string.stage_passed_house)
        "PASSED_SENATE" -> getString(R.string.stage_passed_senate)
        "ENROLLED" -> getString(R.string.stage_enrolled)
        "SIGNED_INTO_LAW" -> getString(R.string.stage_signed_into_law)
        else -> label
    }
}

@Composable
fun agencyName(code: String, short: Boolean = false) = stringResource(agencyLabel(code, short))

@Composable
fun trackName(code: String) = stringResource(trackLabel(code))

// Preserve the date printed by the publisher, including midnight UTC dates.
fun formatDate(iso: String): String = try {
    val formatter = DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM).withLocale(Locale.getDefault())
    LocalDate.parse(iso.take(10)).format(formatter)
} catch (_: DateTimeParseException) {
    iso
}

fun formatPublication(iso: String): String = try {
    val value = OffsetDateTime.parse(iso)
    val formatter = DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT)
        .withLocale(Locale.getDefault())
    val zone = if (value.offset == ZoneOffset.UTC) "UTC" else "UTC${value.offset.id}"
    "${value.format(formatter)} $zone"
} catch (_: DateTimeParseException) {
    formatDate(iso)
}
