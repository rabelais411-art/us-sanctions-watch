package com.sanctionswatch.app.ui.bookmarks

import androidx.compose.runtime.Composable
import com.sanctionswatch.app.data.repository.SanctionsRepository
import com.sanctionswatch.app.ui.feed.ArticleBrowser

@Composable
fun BookmarksScreen(repository: SanctionsRepository, onOpenArticle: (String) -> Unit) {
    ArticleBrowser(repository, bookmarkedOnly = true, onOpenArticle = onOpenArticle)
}
