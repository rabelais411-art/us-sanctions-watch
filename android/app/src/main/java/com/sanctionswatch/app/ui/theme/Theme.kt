package com.sanctionswatch.app.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val Day = lightColorScheme(
    primary = Color(0xFF07577B),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFD9EDFC),
    onPrimaryContainer = Color(0xFF073955),
    secondary = Color(0xFF365F76),
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFDAEAF4),
    onSecondaryContainer = Color(0xFF13384D),
    tertiary = Color(0xFF006B61),
    onTertiary = Color.White,
    tertiaryContainer = Color(0xFFBCF3E6),
    onTertiaryContainer = Color(0xFF005047),
    error = Color(0xFFB32630),
    onError = Color.White,
    errorContainer = Color(0xFFFFE1DE),
    onErrorContainer = Color(0xFF8C1522),
    background = Color(0xFFF4F8FC),
    onBackground = Color(0xFF102C41),
    surface = Color(0xFFF4F8FC),
    onSurface = Color(0xFF102C41),
    surfaceVariant = Color(0xFFE3EDF3),
    onSurfaceVariant = Color(0xFF466071),
    surfaceContainerLowest = Color.White,
    surfaceContainerLow = Color.White,
    surfaceContainer = Color(0xFFE6F0F7),
    surfaceContainerHigh = Color(0xFFDBEAF4),
    surfaceContainerHighest = Color(0xFFD2E4EE),
    outline = Color(0xFF6A8494),
    outlineVariant = Color(0xFFD5E2EB),
)

private val Night = darkColorScheme(
    primary = Color(0xFF8AD4F5),
    onPrimary = Color(0xFF002F45),
    primaryContainer = Color(0xFF184763),
    onPrimaryContainer = Color(0xFFCEEDFF),
    secondary = Color(0xFFA4CEDE),
    onSecondary = Color(0xFF052E41),
    secondaryContainer = Color(0xFF25465B),
    onSecondaryContainer = Color(0xFFD5EAF7),
    tertiary = Color(0xFF69D9C6),
    onTertiary = Color(0xFF00372F),
    tertiaryContainer = Color(0xFF005149),
    onTertiaryContainer = Color(0xFFAAF6E6),
    error = Color(0xFFFFABA3),
    onError = Color(0xFF610611),
    errorContainer = Color(0xFF6A222E),
    onErrorContainer = Color(0xFFFFDAD6),
    background = Color(0xFF091723),
    onBackground = Color(0xFFE1EFF9),
    surface = Color(0xFF091723),
    onSurface = Color(0xFFE1EFF9),
    surfaceVariant = Color(0xFF253C4C),
    onSurfaceVariant = Color(0xFFB4C8D7),
    surfaceContainerLowest = Color(0xFF102535),
    surfaceContainerLow = Color(0xFF112636),
    surfaceContainer = Color(0xFF172F40),
    surfaceContainerHigh = Color(0xFF20384A),
    surfaceContainerHighest = Color(0xFF263F52),
    outline = Color(0xFF859FB2),
    outlineVariant = Color(0xFF294457),
)

@Composable
fun SanctionsTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (isSystemInDarkTheme()) Night else Day, content = content)
}
