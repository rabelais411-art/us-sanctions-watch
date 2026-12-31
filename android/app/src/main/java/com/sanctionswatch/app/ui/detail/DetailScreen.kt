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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.AttachFile
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.BookmarkBorder
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.MarkEmailRead
import androidx.compose.material.icons.filled.MarkEmailUnread
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material.icons.filled.Search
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
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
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
import com.sanctionswatch.app.data.CHINA_SANCTIONS
import com.sanctionswatch.app.data.local.ArticleEntity
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.repository.SanctionsRepository
import com.sanctionswatch.app.ui.agencyLabel
import com.sanctionswatch.app.ui.chinaPrefixRes
import com.sanctionswatch.app.ui.feed.ArticleBadges
import com.sanctionswatch.app.ui.formatPublication
import com.sanctionswatch.app.ui.isPublicInspection
import com.sanctionswatch.app.ui.legislativeStageName
import com.sanctionswatch.app.ui.showsMediaLead
import com.sanctionswatch.app.ui.sourceDisplay
import com.sanctionswatch.app.ui.sourceLabel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.flow.first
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
    val prefs by model.preferences.collectAsStateWithLifecycle()
    val load by model.loadState.collectAsStateWithLifecycle()
    val article = current
    val feedBaseUrl = prefs?.feedBaseUrl
    var searching by rememberSaveable(articleId) { mutableStateOf(false) }
    LaunchedEffect(model, context) {
        model.saveFailures.collect { context.message(R.string.detail_save_error) }
    }

    Column(Modifier.fillMaxSize().imePadding()) {
        TopAppBar(
            title = { Text(stringResource(R.string.detail_title)) },
            navigationIcon = {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.detail_back))
                }
            },
            actions = {
                if (article != null) {
                    IconButton(onClick = { searching = !searching }) {
                        Icon(Icons.Default.Search, stringResource(R.string.detail_find))
                    }
                    IconButton(onClick = { model.toggleRead(article.isRead) }) {
                        if (article.isRead) {
                            Icon(Icons.Default.MarkEmailUnread, stringResource(R.string.detail_mark_unread))
                        } else {
                            Icon(Icons.Default.MarkEmailRead, stringResource(R.string.detail_mark_read))
                        }
                    }
                    IconButton(onClick = model::toggleBookmark) {
                        if (article.isBookmarked) {
                            Icon(Icons.Default.Bookmark, stringResource(R.string.detail_unbookmark))
                        } else {
                            Icon(Icons.Default.BookmarkBorder, stringResource(R.string.detail_bookmark))
                        }
                    }
                    IconButton(
                        enabled = feedBaseUrl != null,
                        onClick = { if (feedBaseUrl != null) context.shareArticle(article, feedBaseUrl) },
                    ) {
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
                    searching = searching,
                    closeSearch = { searching = false },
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
    searching: Boolean,
    closeSearch: () -> Unit,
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
    var query by rememberSaveable(searching) { mutableStateOf("") }
    var selectedHit by rememberSaveable(mode, query) { mutableIntStateOf(0) }
    val document = readingText(text, keywords, if (searching) query else "")
    val blocks = document?.blocks
    val matches = document?.takeIf { searching && it.query == query }?.matches.orEmpty()
    val hitIndex = selectedHit.coerceIn(0, matches.lastIndex.coerceAtLeast(0))
    val focused = matches.getOrNull(hitIndex)
    val focusStyle = SpanStyle(color = MaterialTheme.colorScheme.onPrimary, background = MaterialTheme.colorScheme.primary)
    val attachments = remember(article) { article.attachments }
    val listState = rememberLazyListState()
    val layouts = remember(text, fontSize) { mutableStateMapOf<Int, TextLayoutResult>() }
    val showTranslationNote = mode != ReadingMode.ORIGINAL
    // Intro and reader controls are always present. The search bar is outside the list.
    val headerCount = 2 + (if (showTranslationNote) 1 else 0) + (if (article.contentTruncated) 1 else 0)
    LaunchedEffect(document, focused, headerCount, fontSize, article.contentText) {
        if (focused == null || document == null || article.contentText == null) return@LaunchedEffect
        val index = focused.blockIndex
        val item = headerCount + index
        if (layouts[index] == null) listState.animateScrollToItem(item)
        val layout = snapshotFlow { layouts[index] }.filterNotNull().first()
        val offset = focused.range.first - document.blocks[index].start
        val line = layout.getLineForOffset(offset)
        listState.animateScrollToItem(item, layout.getLineTop(line).toInt())
    }
    if (searching) {
        SearchBar(
            query = query,
            change = { query = it },
            index = hitIndex,
            count = matches.size,
            move = { delta -> if (matches.isNotEmpty()) selectedHit = (hitIndex + delta + matches.size) % matches.size },
            close = closeSearch,
        )
    }
    LazyColumn(
        state = listState,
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
                    listOf(
                        formatPublication(article.publishedAt),
                        article.rawCategory,
                        stringResource(R.string.detail_source_line, sourceDisplay(context, article.source, article.url)),
                    ).filter { it.isNotBlank() }.joinToString("  ·  "),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                )
                if (isPublicInspection(article.rawCategory)) {
                    Surface(
                        modifier = Modifier.fillMaxWidth(),
                        shape = MaterialTheme.shapes.small,
                        color = MaterialTheme.colorScheme.secondaryContainer,
                    ) {
                        Text(
                            stringResource(R.string.detail_inspection),
                            modifier = Modifier.padding(12.dp),
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
                if (showsMediaLead(article.agencyGroup)) {
                    Text(
                        stringResource(R.string.detail_media_lead),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                SourceLink(article)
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
        if (showTranslationNote) {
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
            else -> itemsIndexed(blocks, key = { i, _ -> "text-$mode-$i" }) { index, block ->
                val display = remember(block, focused, focusStyle) {
                    val range = focused?.range
                    val end = block.start + block.text.length
                    if (range == null || range.last < block.start || range.first >= end) block.text
                    else buildAnnotatedString {
                        append(block.text)
                        addStyle(
                            focusStyle,
                            maxOf(range.first, block.start) - block.start,
                            minOf(range.last + 1, end) - block.start,
                        )
                    }
                }
                DisposableEffect(layouts, index) {
                    onDispose { layouts.remove(index) }
                }
                SelectionContainer {
                    Text(
                        text = display,
                        onTextLayout = { layouts[index] = it },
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
            SourceLink(article)
        }
    }
}

@Composable
private fun SearchBar(
    query: String,
    change: (String) -> Unit,
    index: Int,
    count: Int,
    move: (Int) -> Unit,
    close: () -> Unit,
) {
    val focus = remember { FocusRequester() }
    LaunchedEffect(focus) { focus.requestFocus() }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        OutlinedTextField(
            value = query,
            onValueChange = change,
            modifier = Modifier.weight(1f).focusRequester(focus),
            label = { Text(stringResource(R.string.detail_find), maxLines = 1) },
            singleLine = true,
        )
        Text(
            stringResource(R.string.detail_find_count, if (count == 0) 0 else index + 1, count),
            modifier = Modifier.padding(start = 8.dp),
            style = MaterialTheme.typography.labelMedium,
        )
        IconButton(onClick = { move(-1) }, enabled = count > 0) {
            Icon(Icons.Default.KeyboardArrowUp, stringResource(R.string.detail_previous))
        }
        IconButton(onClick = { move(1) }, enabled = count > 0) {
            Icon(Icons.Default.KeyboardArrowDown, stringResource(R.string.detail_next))
        }
        IconButton(onClick = close) {
            Icon(Icons.Default.Close, stringResource(R.string.detail_close_find))
        }
    }
}

private data class TextBlock(val start: Int, val text: AnnotatedString)
private data class ReadingDocument(
    val query: String,
    val blocks: List<TextBlock>,
    val matches: List<SearchMatch>,
)

@Composable
private fun readingText(text: String, keywords: Set<String>, query: String): ReadingDocument? {
    val colors = MaterialTheme.colorScheme
    val style = SpanStyle(
        color = colors.onTertiaryContainer,
        background = colors.tertiaryContainer,
        fontWeight = FontWeight.SemiBold,
    )
    val searchStyle = SpanStyle(color = colors.onSecondaryContainer, background = colors.secondaryContainer)
    return key(text, keywords, style, searchStyle) {
        val result by produceState<ReadingDocument?>(null, query) {
            value = withContext(Dispatchers.Default) {
                val ranges = readingBlocks(text)
                val hits = findMatchesInBlocks(text, ranges, query)
                val highlights = highlightRanges(text, keywords)
                // Clip both layers at block edges without rescanning all matches for each block.
                var keywordIndex = 0
                var hitIndex = 0
                val blocks = ranges.map { range ->
                    val annotated = buildAnnotatedString {
                        append(text.substring(range))
                        while (keywordIndex < highlights.size) {
                            val term = highlights[keywordIndex]
                            if (term.first > range.last) break
                            addStyle(style, maxOf(term.first - range.first, 0), minOf(term.last, range.last) - range.first + 1)
                            if (term.last > range.last) break
                            keywordIndex++
                        }
                        while (hitIndex < hits.size) {
                            val hit = hits[hitIndex].range
                            if (hit.first > range.last) break
                            addStyle(searchStyle, maxOf(hit.first - range.first, 0), minOf(hit.last, range.last) - range.first + 1)
                            if (hit.last > range.last) break
                            hitIndex++
                        }
                    }
                    TextBlock(range.first, annotated)
                }
                ReadingDocument(query, blocks, hits)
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
private fun SourceLink(article: ArticleEntity) {
    val context = LocalContext.current
    Button(onClick = { context.openLink(article.url) }, modifier = Modifier.fillMaxWidth()) {
        Icon(Icons.AutoMirrored.Filled.OpenInNew, null)
        Spacer(Modifier.width(10.dp))
        Text(stringResource(sourceLabel(article.agencyGroup)))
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

private fun Context.shareArticle(article: ArticleEntity, baseUrl: String) {
    val url = webUrl(article.url) ?: return message(R.string.detail_link_error)
    val title = article.aiTitleZh.ifBlank { article.title }
    val headline = if (article.isChinaRelated || CHINA_SANCTIONS in article.matchTracks) {
        getString(chinaPrefixRes(article.agencyGroup), title)
    } else title
    val stage = legislativeStageName(article.agencyGroup, article.legislativeStage, article.legislativeStageLabel)
        ?: article.legislativeStageLabel.ifBlank { article.legislativeStage }
    val archive = article.webArchivePath.takeIf { it.isNotBlank() }?.let {
        webUrl(baseUrl.trimEnd('/') + "/" + it.trimStart('/'))
    }
    val brief = buildString {
        appendLine(headline)
        if (title != article.title) appendLine(article.title)
        appendLine(
            listOf(getString(agencyLabel(article.agencyGroup)), stage, formatPublication(article.publishedAt))
                .filter { it.isNotBlank() }.joinToString(" · ")
        )
        appendLine(getString(R.string.detail_source_line, sourceDisplay(this@shareArticle, article.source, url)))
        fun section(label: Int, value: String) {
            if (value.isBlank()) return
            appendLine()
            appendLine(getString(label))
            appendLine(value.trim())
        }
        section(R.string.detail_china_focus, article.chinaFocusZh)
        section(R.string.detail_share_summary, article.aiSummaryZh)
        section(R.string.detail_share_archive, archive.orEmpty())
        section(sourceLabel(article.agencyGroup, share = true), url)
    }.trimEnd()
    val share = Intent(Intent.ACTION_SEND).apply {
        type = "text/plain"
        putExtra(Intent.EXTRA_SUBJECT, headline)
        putExtra(Intent.EXTRA_TEXT, brief)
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
