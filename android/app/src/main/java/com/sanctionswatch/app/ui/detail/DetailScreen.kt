package com.sanctionswatch.app.ui.detail

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.widget.Toast
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.AttachFile
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.BookmarkBorder
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.sanctionswatch.app.R
import com.sanctionswatch.app.data.local.ArticleEntity
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.repository.SanctionsRepository
import com.sanctionswatch.app.ui.feed.ArticleBadges
import com.sanctionswatch.app.ui.formatPublication
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DetailScreen(
    articleId: String,
    repository: SanctionsRepository,
    settings: SettingsRepository,
    onBack: () -> Unit,
) {
    val context = LocalContext.current
    val factory = remember(articleId, repository, settings) {
        viewModelFactory {
            initializer { DetailViewModel(articleId, repository, settings) }
        }
    }
    val model: DetailViewModel = viewModel(key = articleId, factory = factory)
    val current by model.article.collectAsStateWithLifecycle(initialValue = null)
    val prefs by model.preferences.collectAsStateWithLifecycle(initialValue = null)
    val load by model.loadState.collectAsStateWithLifecycle()
    val article = current
    LaunchedEffect(model, context) {
        model.saveFailures.collect { context.message(R.string.detail_save_error) }
    }

    Column(Modifier.fillMaxSize()) {
        TopAppBar(
            title = { Text(stringResource(R.string.detail_title)) },
            navigationIcon = {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.detail_back))
                }
            },
            actions = {
                if (article != null) {
                    IconButton(onClick = model::toggleBookmark) {
                        if (article.isBookmarked) {
                            Icon(Icons.Default.Bookmark, stringResource(R.string.detail_unbookmark))
                        } else {
                            Icon(Icons.Default.BookmarkBorder, stringResource(R.string.detail_bookmark))
                        }
                    }
                    IconButton(onClick = { context.shareArticle(article) }) {
                        Icon(Icons.Default.Share, stringResource(R.string.detail_share))
                    }
                }
            },
        )
        if (article == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                LoadingOrRetry(load == DetailLoad.ERROR, model::retry)
            }
        } else {
            key(article.id) {
                ArticleReader(
                    article = article,
                    load = load,
                    keywords = prefs?.highlightKeywords.orEmpty(),
                    fontSize = prefs?.readerFontSizeSp ?: 16,
                    setFontSize = model::setFontSize,
                    retry = model::retry,
                )
            }
        }
    }
}

private enum class ReadingMode(val label: Int) {
    TRANSLATION(R.string.detail_translation),
    ORIGINAL(R.string.detail_body),
    BILINGUAL(R.string.detail_bilingual),
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ArticleReader(
    article: ArticleEntity,
    load: DetailLoad,
    keywords: Set<String>,
    fontSize: Int,
    setFontSize: (Int) -> Unit,
    retry: () -> Unit,
) {
    val context = LocalContext.current
    val original = article.contentText.orEmpty()
    val translation = article.aiTranslationZh
    var selected by rememberSaveable(article.id) { mutableStateOf(ReadingMode.TRANSLATION) }
    val mode = if (translation.isBlank()) ReadingMode.ORIGINAL else selected
    val text = when (mode) {
        ReadingMode.ORIGINAL -> original
        ReadingMode.TRANSLATION -> translation
        ReadingMode.BILINGUAL -> {
            val zhLabel = stringResource(R.string.detail_translation)
            val enLabel = stringResource(R.string.detail_body)
            remember(translation, original, zhLabel, enLabel) {
                bilingualText(translation, original, zhLabel, enLabel)
            }
        }
    }
    val blocks = readingText(text, keywords)
    val attachments = remember(article) { article.attachments }
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 28.dp),
    ) {
        item(key = "intro") {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                ArticleBadges(article, inDetail = true)
                SelectionContainer {
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(
                            article.aiTitleZh.ifBlank { article.title },
                            style = MaterialTheme.typography.headlineSmall,
                            fontWeight = FontWeight.Bold,
                        )
                        if (article.aiTitleZh.isNotBlank()) {
                            Text(
                                article.title,
                                style = MaterialTheme.typography.bodyMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
                Text(
                    listOf(formatPublication(article.publishedAt), article.rawCategory)
                        .filter { it.isNotBlank() }.joinToString("  ·  "),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                )
                OfficialLink(article.url)
                if (article.isChinaRelated && article.chinaFocusZh.isNotBlank()) {
                    ChinaFocusCard(article.chinaFocusZh.trim())
                }
                GuidanceCard(article)
                if (translation.isNotBlank()) {
                    FlowRow(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        for (option in ReadingMode.entries) {
                            FilterChip(
                                selected = mode == option,
                                onClick = { selected = option },
                                label = { Text(stringResource(option.label)) },
                            )
                        }
                    }
                }
                HorizontalDivider()
            }
        }
        item(key = "controls") {
            Row(
                modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    stringResource(mode.label),
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.titleMedium,
                )
                IconButton(
                    onClick = { context.copyText(article.aiTitleZh.ifBlank { article.title }, text) },
                    enabled = text.isNotBlank(),
                ) {
                    Icon(Icons.Default.ContentCopy, stringResource(R.string.detail_copy))
                }
                IconButton(onClick = { setFontSize(fontSize - 1) }, enabled = fontSize > 14) {
                    Icon(Icons.Default.Remove, stringResource(R.string.detail_smaller))
                }
                Text(stringResource(R.string.detail_size, fontSize))
                IconButton(onClick = { setFontSize(fontSize + 1) }, enabled = fontSize < 22) {
                    Icon(Icons.Default.Add, stringResource(R.string.detail_larger))
                }
            }
        }
        if (mode != ReadingMode.ORIGINAL) {
            item(key = "translation-note") {
                Text(
                    stringResource(R.string.detail_translation_note),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(bottom = 12.dp),
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
        if (article.contentTruncated) {
            item(key = "truncated") {
                Text(
                    stringResource(R.string.detail_truncated),
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(bottom = 16.dp),
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        when {
            article.contentText == null || blocks == null -> item(key = "loading") {
                LoadingOrRetry(load == DetailLoad.ERROR, retry)
            }
            text.isBlank() -> item(key = "empty") {
                Text(stringResource(R.string.detail_empty))
            }
            else -> itemsIndexed(blocks, key = { i, _ -> "text-$mode-$i" }) { _, block ->
                SelectionContainer {
                    Text(
                        text = block,
                        fontFamily = FontFamily.Serif,
                        fontSize = fontSize.sp,
                        lineHeight = (fontSize * 1.6f).sp,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                }
            }
        }
        if (text.isBlank() && load != DetailLoad.LOADING && article.contentExcerpt.isNotBlank()) {
            item(key = "excerpt") {
                Text(
                    stringResource(R.string.detail_excerpt),
                    modifier = Modifier.padding(vertical = 8.dp),
                    style = MaterialTheme.typography.titleSmall,
                )
                SelectionContainer { Text(article.contentExcerpt, fontSize = fontSize.sp) }
            }
        }
        if (attachments.isNotEmpty()) {
            item(key = "attachments") {
                Text(
                    stringResource(R.string.detail_attachments),
                    modifier = Modifier.padding(top = 24.dp, bottom = 8.dp),
                    style = MaterialTheme.typography.titleMedium,
                )
            }
            itemsIndexed(attachments, key = { i, _ -> "attachment-$i" }) { index, file ->
                Row(
                    modifier = Modifier.fillMaxWidth().clickable { context.openLink(file.url) }
                        .padding(vertical = 14.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Icon(Icons.Default.AttachFile, null, tint = MaterialTheme.colorScheme.primary)
                    val label = if (file.label.isBlank()) {
                        stringResource(R.string.detail_attachment, index + 1)
                    } else file.label
                    Text(
                        label,
                        modifier = Modifier.weight(1f),
                        color = MaterialTheme.colorScheme.primary,
                    )
                    Icon(Icons.AutoMirrored.Filled.OpenInNew, stringResource(R.string.detail_open_file))
                }
                HorizontalDivider()
            }
        }
        item(key = "footer") {
            Spacer(Modifier.height(24.dp))
            OfficialLink(article.url)
        }
    }
}

@Composable
private fun readingText(text: String, keywords: Set<String>): List<AnnotatedString>? {
    if (text.isBlank()) return emptyList()
    val style = SpanStyle(
        color = MaterialTheme.colorScheme.onTertiaryContainer,
        background = MaterialTheme.colorScheme.tertiaryContainer,
        fontWeight = FontWeight.SemiBold,
    )
    return key(text, keywords, style) {
        val result by produceState<List<AnnotatedString>?>(null) {
            value = withContext(Dispatchers.Default) {
                // Find matches before partitioning so a phrase spanning two blocks stays highlighted.
                val annotated = buildAnnotatedString {
                    append(text)
                    for (range in highlightRanges(text, keywords)) {
                        addStyle(style, range.first, range.last + 1)
                    }
                }
                readingBlocks(text).map { annotated.subSequence(it.first, it.last + 1) }
            }
        }
        result
    }
}

@Composable
private fun ChinaFocusCard(focus: String) {
    val colors = MaterialTheme.colorScheme
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.large,
        color = colors.errorContainer,
        contentColor = colors.onErrorContainer,
        border = BorderStroke(2.dp, colors.error),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                stringResource(R.string.detail_china_focus),
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.Bold,
                color = colors.error,
            )
            SelectionContainer {
                Text(focus, style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium)
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun GuidanceCard(article: ArticleEntity) {
    var expanded by rememberSaveable(article.id) { mutableStateOf(true) }
    Surface(
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.surfaceContainer,
    ) {
        Column(Modifier.fillMaxWidth()) {
            Row(
                modifier = Modifier.fillMaxWidth().clickable { expanded = !expanded }.padding(16.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    stringResource(R.string.detail_guidance),
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.primary,
                )
                if (expanded) {
                    Icon(Icons.Default.ExpandLess, stringResource(R.string.detail_collapse))
                } else {
                    Icon(Icons.Default.ExpandMore, stringResource(R.string.detail_expand))
                }
            }
            if (expanded) {
                Column(
                    modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    if (article.aiSummaryZh.isNotBlank()) {
                        SelectionContainer { Text(article.aiSummaryZh) }
                    }
                    if (article.aiReasonZh.isNotBlank()) {
                        Text(
                            stringResource(R.string.detail_reason),
                            style = MaterialTheme.typography.labelLarge,
                        )
                        SelectionContainer { Text(article.aiReasonZh) }
                    }
                    if (article.matchedRules.isNotEmpty()) {
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            for (rule in article.matchedRules) {
                                Surface(
                                    shape = MaterialTheme.shapes.small,
                                    color = MaterialTheme.colorScheme.secondaryContainer,
                                ) {
                                    Text(
                                        rule,
                                        modifier = Modifier.padding(horizontal = 9.dp, vertical = 5.dp),
                                        style = MaterialTheme.typography.labelMedium,
                                    )
                                }
                            }
                        }
                    } else if (article.aiSummaryZh.isBlank() && article.aiReasonZh.isBlank()) {
                        Text(stringResource(R.string.detail_no_guidance))
                    }
                }
            }
        }
    }
}

@Composable
private fun LoadingOrRetry(failed: Boolean, retry: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxWidth().padding(20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (failed) {
            Text(stringResource(R.string.detail_error), color = MaterialTheme.colorScheme.error)
            OutlinedButton(onClick = retry) { Text(stringResource(R.string.detail_retry)) }
        } else {
            CircularProgressIndicator()
        }
    }
}

@Composable
private fun OfficialLink(url: String) {
    val context = LocalContext.current
    Button(onClick = { context.openLink(url) }, modifier = Modifier.fillMaxWidth()) {
        Icon(Icons.AutoMirrored.Filled.OpenInNew, null)
        Spacer(Modifier.width(10.dp))
        Text(stringResource(R.string.detail_official))
    }
}

private fun webUrl(raw: String): String? =
    raw.toHttpUrlOrNull()?.takeIf { it.username.isEmpty() && it.password.isEmpty() }?.toString()

private fun Context.openLink(raw: String) {
    val url = webUrl(raw) ?: return message(R.string.detail_link_error)
    val uri = Uri.parse(url)
    try {
        CustomTabsIntent.Builder().setShowTitle(true).build().launchUrl(this, uri)
    } catch (_: Exception) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE))
        } catch (_: Exception) {
            message(R.string.detail_link_error)
        }
    }
}

private fun Context.shareArticle(article: ArticleEntity) {
    val url = webUrl(article.url) ?: return message(R.string.detail_link_error)
    val share = Intent(Intent.ACTION_SEND).apply {
        type = "text/plain"
        putExtra(Intent.EXTRA_SUBJECT, article.title)
        putExtra(Intent.EXTRA_TEXT, article.title + "\n" + url)
    }
    try {
        startActivity(Intent.createChooser(share, getString(R.string.detail_share)))
    } catch (_: Exception) {
        message(R.string.detail_share_error)
    }
}

private fun Context.copyText(title: String, text: String) {
    try {
        val clipboard = getSystemService(ClipboardManager::class.java)
            ?: return message(R.string.detail_copy_error)
        clipboard.setPrimaryClip(ClipData.newPlainText(title, text))
        if (Build.VERSION.SDK_INT < 33) message(R.string.detail_copied)
    } catch (_: Exception) {
        message(R.string.detail_copy_error)
    }
}

private fun Context.message(id: Int) {
    Toast.makeText(this, id, Toast.LENGTH_SHORT).show()
}
