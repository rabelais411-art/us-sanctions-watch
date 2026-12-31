package com.sanctionswatch.app.ui.feed

import android.widget.Toast
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.BookmarkBorder
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.CloudOff
import androidx.compose.material.icons.filled.DoneAll
import androidx.compose.material.icons.filled.Inbox
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.SearchOff
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.contentColorFor
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.createSavedStateHandle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.sanctionswatch.app.R
import com.sanctionswatch.app.data.AGENCIES
import com.sanctionswatch.app.data.TRACKS
import com.sanctionswatch.app.data.local.ArticleEntity
import com.sanctionswatch.app.data.repository.SanctionsRepository
import com.sanctionswatch.app.ui.agencyName
import com.sanctionswatch.app.ui.formatDate
import com.sanctionswatch.app.ui.legislativeStageName
import com.sanctionswatch.app.ui.sourceDisplay
import com.sanctionswatch.app.ui.trackColor
import com.sanctionswatch.app.ui.trackName
import kotlinx.coroutines.flow.collect

@Composable
fun FeedScreen(repository: SanctionsRepository, onOpenArticle: (String) -> Unit) {
    ArticleBrowser(repository, bookmarkedOnly = false, onOpenArticle = onOpenArticle)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ArticleBrowser(
    repository: SanctionsRepository,
    bookmarkedOnly: Boolean,
    onOpenArticle: (String) -> Unit,
) {
    val model = viewModel<FeedViewModel>(key = if (bookmarkedOnly) "bookmarks" else "feed") {
        FeedViewModel(repository, bookmarkedOnly, createSavedStateHandle())
    }
    val articles by model.articles.collectAsStateWithLifecycle()
    val query by model.query.collectAsStateWithLifecycle()
    val agency by model.agency.collectAsStateWithLifecycle()
    val track by model.track.collectAsStateWithLifecycle()
    val unreadOnly by model.unreadOnly.collectAsStateWithLifecycle()
    val sync by model.syncState.collectAsStateWithLifecycle()
    val filtered = query.isNotBlank() || agency != null || track != null || unreadOnly
    val unread = remember(articles) { articles.orEmpty().count { !it.isRead } }
    val focusManager = LocalFocusManager.current
    val error = if (bookmarkedOnly) null else sync.error
    val context = LocalContext.current
    LaunchedEffect(model, context) {
        model.saveFailures.collect {
            Toast.makeText(context, R.string.detail_save_error, Toast.LENGTH_SHORT).show()
        }
    }

    Column(Modifier.fillMaxSize().imePadding()) {
        TopAppBar(
            title = {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        stringResource(if (bookmarkedOnly) R.string.feed_bookmarks else R.string.feed_title),
                        fontWeight = FontWeight.Bold,
                    )
                    if (unread > 0) {
                        BadgeText(
                            stringResource(R.string.feed_unread_count, unread),
                            MaterialTheme.colorScheme.errorContainer,
                            MaterialTheme.colorScheme.onErrorContainer,
                        )
                    }
                }
            },
            actions = {
                if (unread > 0) {
                    IconButton(onClick = model::markAllRead) {
                        Icon(Icons.Filled.DoneAll, stringResource(R.string.feed_mark_all_read))
                    }
                }
                if (!bookmarkedOnly) {
                    IconButton(onClick = model::refresh, enabled = !sync.running) {
                        Icon(Icons.Filled.Refresh, stringResource(R.string.feed_refresh))
                    }
                }
            },
        )

        val list: @Composable () -> Unit = {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(top = 8.dp, bottom = 24.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                item(key = "controls") {
                    Column(Modifier.fillMaxWidth()) {
                        SearchField(query, model::search, bookmarkedOnly)
                        AgencyFilters(agency, model::selectAgency)
                        TrackFilters(track, model::toggleTrack, unreadOnly, model::toggleUnreadOnly)
                    }
                }
                if (error != null) {
                    item(key = "sync-error") {
                        SyncError(error, sync.running, model::refresh)
                    }
                }
                val rows = articles
                when {
                    rows == null || (rows.isEmpty() && !bookmarkedOnly && sync.running) -> {
                        item(key = "loading") {
                            Box(Modifier.fillMaxWidth().padding(40.dp), contentAlignment = Alignment.Center) {
                                if (rows == null) {
                                    CircularProgressIndicator(Modifier.size(28.dp))
                                } else {
                                    Text(stringResource(R.string.feed_syncing))
                                }
                            }
                        }
                    }
                    rows.isEmpty() && (error == null || filtered) -> {
                        item(key = "empty") {
                            EmptyList(bookmarkedOnly, filtered) {
                                focusManager.clearFocus()
                                if (filtered) model.clearFilters() else model.refresh()
                            }
                        }
                    }
                    else -> items(rows, key = { "article/" + it.id }) { article ->
                        ArticleCard(
                            article = article,
                            onOpen = {
                                focusManager.clearFocus()
                                onOpenArticle(article.id)
                            },
                            onBookmark = { model.toggleBookmark(article.id) },
                        )
                    }
                }
            }
        }
        if (bookmarkedOnly) {
            list()
        } else {
            PullToRefreshBox(
                isRefreshing = sync.running,
                onRefresh = model::refresh,
                modifier = Modifier.fillMaxSize(),
            ) {
                list()
            }
        }
    }
}

@Composable
private fun SearchField(query: String, onQuery: (String) -> Unit, bookmarkedOnly: Boolean) {
    val focusManager = LocalFocusManager.current
    OutlinedTextField(
        value = query,
        onValueChange = onQuery,
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
        placeholder = {
            Text(
                stringResource(if (bookmarkedOnly) R.string.feed_search_saved else R.string.feed_search),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        },
        leadingIcon = { Icon(Icons.Filled.Search, contentDescription = null) },
        trailingIcon = {
            if (query.isNotEmpty()) {
                IconButton(onClick = { onQuery("") }) {
                    Icon(Icons.Filled.Close, stringResource(R.string.feed_clear_query))
                }
            }
        },
        singleLine = true,
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        keyboardActions = KeyboardActions(onSearch = { focusManager.clearFocus() }),
        shape = RoundedCornerShape(18.dp),
    )
}

@Composable
private fun AgencyFilters(agency: String?, onAgency: (String?) -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(top = 6.dp).horizontalScroll(rememberScrollState())
            .padding(horizontal = 16.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        FilterChip(
            selected = agency == null,
            onClick = { onAgency(null) },
            label = { Text(stringResource(R.string.feed_all)) },
        )
        AGENCIES.forEach { code ->
            FilterChip(
                selected = agency == code,
                onClick = { onAgency(code) },
                label = { Text(agencyName(code, short = true)) },
            )
        }
    }
}

@Composable
private fun TrackFilters(
    track: String?,
    onTrack: (String) -> Unit,
    unreadOnly: Boolean,
    onUnreadOnly: () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        FilterChip(
            selected = unreadOnly,
            onClick = onUnreadOnly,
            label = { Text(stringResource(R.string.feed_unread_only)) },
        )
        TRACKS.forEach { code ->
            val selected = code == track
            val accent = trackColor(code)
            val onAccent = contentColorFor(accent)
            FilterChip(
                selected = selected,
                onClick = { onTrack(code) },
                label = { Text(trackName(code)) },
                colors = FilterChipDefaults.filterChipColors(
                    labelColor = accent,
                    selectedContainerColor = accent,
                    selectedLabelColor = onAccent,
                    selectedLeadingIconColor = onAccent,
                ),
                leadingIcon = if (selected) {
                    { Icon(Icons.Filled.Check, contentDescription = null, modifier = Modifier.size(18.dp)) }
                } else null,
            )
        }
    }
}

@Composable
private fun ArticleCard(article: ArticleEntity, onOpen: () -> Unit, onBookmark: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    Card(
        onClick = onOpen,
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
        shape = MaterialTheme.shapes.large,
        colors = CardDefaults.cardColors(containerColor = colors.surfaceContainerLowest),
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Row(
            Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp, top = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(Modifier.weight(1f)) { ArticleBadges(article) }
            IconButton(onClick = onBookmark) {
                if (article.isBookmarked) {
                    Icon(Icons.Filled.Bookmark, stringResource(R.string.feed_remove), tint = colors.primary)
                } else {
                    Icon(Icons.Filled.BookmarkBorder, stringResource(R.string.feed_save), tint = colors.onSurfaceVariant)
                }
            }
        }
        Column(
            Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                text = article.aiTitleZh.ifBlank { article.title },
                style = MaterialTheme.typography.titleMedium,
                fontWeight = if (article.isRead) FontWeight.Medium else FontWeight.Bold,
                color = if (article.isRead) colors.onSurfaceVariant else colors.onSurface,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
            if (article.aiTitleZh.isNotBlank()) {
                Text(
                    text = article.title,
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            val focus = article.chinaFocusZh.trim()
            if (focus.isNotEmpty()) {
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = MaterialTheme.shapes.small,
                    color = colors.errorContainer,
                    contentColor = colors.onErrorContainer,
                ) {
                    Text(
                        text = stringResource(R.string.feed_china_focus, focus),
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp),
                        style = MaterialTheme.typography.bodySmall,
                        fontWeight = FontWeight.Bold,
                        maxLines = 3,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            val preview = article.aiSummaryZh.ifBlank { article.contentExcerpt }.trim()
            if (preview.isNotEmpty() && preview != focus) {
                Text(
                    text = preview,
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (!article.isRead) {
                    val unread = stringResource(R.string.feed_unread)
                    Box(
                        Modifier.size(8.dp).background(colors.error, CircleShape)
                            .semantics { contentDescription = unread },
                    )
                }
                Text(
                    text = formatDate(article.publishedAt),
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.onSurfaceVariant,
                )
                Text(
                    text = stringResource(
                        R.string.detail_source_line,
                        sourceDisplay(LocalContext.current, article.source, article.url),
                    ),
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ArticleBadges(article: ArticleEntity, inDetail: Boolean = false) {
    val colors = MaterialTheme.colorScheme
    val stage = LocalContext.current.legislativeStageName(
        article.agencyGroup, article.legislativeStage, article.legislativeStageLabel,
    )
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        if (article.isChinaRelated) {
            BadgeText(stringResource(R.string.badge_china), colors.error, colors.onError)
        }
        if (stage != null) {
            val label = when {
                !article.isStageUpdate -> R.string.badge_stage
                inDetail -> R.string.detail_stage_update
                else -> R.string.feed_stage_update
            }
            BadgeText(
                text = stringResource(label, stage),
                background = if (article.isStageUpdate) colors.tertiary else colors.primary,
                foreground = if (article.isStageUpdate) colors.onTertiary else colors.onPrimary,
                pill = true,
            )
        }
        BadgeText(agencyName(article.agencyGroup), colors.secondaryContainer, colors.onSecondaryContainer)
        for (code in article.matchTracks.distinct()) {
            if (code == "CHINA_SANCTIONS" && article.isChinaRelated) continue
            val accent = trackColor(code)
            BadgeText(trackName(code), accent.copy(alpha = 0.10f), accent)
        }
    }
}

@Composable
private fun BadgeText(text: String, background: Color, foreground: Color, pill: Boolean = false) {
    Surface(
        shape = if (pill) CircleShape else RoundedCornerShape(7.dp),
        color = background,
        contentColor = foreground,
    ) {
        Text(
            text = text,
            modifier = Modifier.padding(horizontal = if (pill) 12.dp else 8.dp, vertical = 4.dp),
            style = MaterialTheme.typography.labelMedium,
            fontWeight = FontWeight.SemiBold,
        )
    }
}

@Composable
private fun SyncError(message: String, running: Boolean, onRetry: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    Surface(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
        shape = MaterialTheme.shapes.medium,
        color = colors.errorContainer,
        contentColor = colors.onErrorContainer,
    ) {
        Row(
            Modifier.padding(start = 12.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(Icons.Filled.CloudOff, contentDescription = null)
            Column(Modifier.weight(1f)) {
                Text(stringResource(R.string.feed_sync_error), style = MaterialTheme.typography.titleSmall)
                if (message.isNotBlank()) {
                    Text(message, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                }
            }
            TextButton(onClick = onRetry, enabled = !running) {
                Text(stringResource(R.string.feed_retry))
            }
        }
    }
}

@Composable
private fun EmptyList(bookmarkedOnly: Boolean, filtered: Boolean, onAction: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 40.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Icon(
            imageVector = when {
                filtered -> Icons.Filled.SearchOff
                bookmarkedOnly -> Icons.Filled.BookmarkBorder
                else -> Icons.Filled.Inbox
            },
            contentDescription = null,
            modifier = Modifier.size(40.dp),
            tint = colors.primary,
        )
        Text(
            text = stringResource(
                when {
                    filtered -> R.string.feed_no_matches
                    bookmarkedOnly -> R.string.feed_no_bookmarks
                    else -> R.string.feed_no_items
                },
            ),
            style = MaterialTheme.typography.bodyLarge,
            textAlign = TextAlign.Center,
            color = colors.onSurfaceVariant,
        )
        if (filtered || !bookmarkedOnly) {
            TextButton(onClick = onAction) {
                Text(stringResource(if (filtered) R.string.feed_clear_filters else R.string.feed_refresh))
            }
        }
    }
}
