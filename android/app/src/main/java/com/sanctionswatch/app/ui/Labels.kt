package com.sanctionswatch.app.ui

import android.content.Context
import androidx.annotation.StringRes
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import com.sanctionswatch.app.R
import com.sanctionswatch.app.data.MEDIA_AGENCIES
import com.sanctionswatch.app.data.OSINT_AGENCIES
import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.time.format.FormatStyle
import java.util.Locale

@StringRes
fun agencyLabel(code: String, short: Boolean = false): Int = when (code) {
    "CONGRESS" -> if (short) R.string.short_congress else R.string.congress
    "WHITEHOUSE" -> if (short) R.string.short_whitehouse else R.string.whitehouse
    "OFAC" -> if (short) R.string.short_ofac else R.string.ofac
    "FINCEN" -> if (short) R.string.short_fincen else R.string.fincen
    "STATE" -> if (short) R.string.short_state else R.string.state
    "DOD" -> if (short) R.string.short_dod else R.string.dod
    "COMMERCE" -> if (short) R.string.short_commerce else R.string.commerce
    "DOJ" -> if (short) R.string.short_doj else R.string.doj
    "DHS" -> if (short) R.string.short_dhs else R.string.dhs
    "OCC" -> if (short) R.string.short_occ else R.string.occ
    "FED" -> if (short) R.string.short_fed else R.string.fed
    "WIKIRAN" -> if (short) R.string.short_wikiran else R.string.wikiran
    "KHARON" -> if (short) R.string.short_kharon else R.string.kharon
    "IRANWATCH" -> if (short) R.string.short_iranwatch else R.string.iranwatch
    "C4ADS" -> if (short) R.string.short_c4ads else R.string.c4ads
    "OCCRP" -> if (short) R.string.short_occrp else R.string.occrp
    "ICIJ" -> if (short) R.string.short_icij else R.string.icij
    "THEINSIDER" -> if (short) R.string.short_theinsider else R.string.theinsider
    "TRMLABS" -> if (short) R.string.short_trmlabs else R.string.trmlabs
    "CHAINALYSIS" -> if (short) R.string.short_chainalysis else R.string.chainalysis
    "SAYARI" -> if (short) R.string.short_sayari else R.string.sayari
    "FT" -> if (short) R.string.short_ft else R.string.ft
    "NYT" -> if (short) R.string.short_nyt else R.string.nyt
    "BLOOMBERG" -> if (short) R.string.short_bloomberg else R.string.bloomberg
    "SCMP" -> if (short) R.string.short_scmp else R.string.scmp
    else -> R.string.agency_other
}

@StringRes
internal fun sourceLabel(agency: String, share: Boolean = false): Int = when (agency) {
    "WIKIRAN" -> if (share) R.string.detail_share_wikiran else R.string.detail_wikiran
    "KHARON" -> if (share) R.string.detail_share_kharon else R.string.detail_kharon
    "IRANWATCH" -> if (share) R.string.detail_share_iranwatch else R.string.detail_iranwatch
    "C4ADS" -> if (share) R.string.detail_share_c4ads else R.string.detail_c4ads
    "OCCRP" -> if (share) R.string.detail_share_occrp else R.string.detail_occrp
    "ICIJ" -> if (share) R.string.detail_share_icij else R.string.detail_icij
    "THEINSIDER" -> if (share) R.string.detail_share_theinsider else R.string.detail_theinsider
    "OCC" -> if (share) R.string.detail_share_occ else R.string.detail_occ
    "FED" -> if (share) R.string.detail_share_fed else R.string.detail_fed
    "TRMLABS" -> if (share) R.string.detail_share_trmlabs else R.string.detail_trmlabs
    "CHAINALYSIS" -> if (share) R.string.detail_share_chainalysis else R.string.detail_chainalysis
    "SAYARI" -> if (share) R.string.detail_share_sayari else R.string.detail_sayari
    "BLOOMBERG" -> if (share) R.string.detail_share_bloomberg else R.string.detail_bloomberg
    "SCMP" -> if (share) R.string.detail_share_scmp else R.string.detail_scmp
    in MEDIA_AGENCIES -> if (share) R.string.detail_share_media else R.string.detail_media
    else -> if (share) R.string.detail_share_source else R.string.detail_official
}

internal fun showsMediaLead(agency: String) = agency in MEDIA_AGENCIES

@StringRes
internal fun chinaPrefixRes(agency: String): Int = when (agency) {
    in OSINT_AGENCIES -> R.string.notification_china_osint
    in MEDIA_AGENCIES -> R.string.notification_china_media
    else -> R.string.notification_china
}

internal fun isPublicInspection(category: String) = "提前公示" in category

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

fun formatPublication(iso: String): String {
    if (iso.length == 10 || iso.endsWith("T00:00:00Z")) return formatDate(iso)
    val value = try {
        OffsetDateTime.parse(iso)
    } catch (_: DateTimeParseException) {
        return formatDate(iso)
    }
    if (value.offset == ZoneOffset.UTC && value.toLocalTime() == LocalTime.MIDNIGHT) return formatDate(iso)
    val formatter = DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT)
        .withLocale(Locale.getDefault())
    return value.atZoneSameInstant(ZoneId.systemDefault()).format(formatter)
}
