package com.sanctionswatch.app.ui

import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Feed
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.sanctionswatch.app.R
import com.sanctionswatch.app.data.prefs.SettingsRepository
import com.sanctionswatch.app.data.repository.SanctionsRepository
import com.sanctionswatch.app.ui.bookmarks.BookmarksScreen
import com.sanctionswatch.app.ui.detail.DetailScreen
import com.sanctionswatch.app.ui.feed.FeedScreen
import com.sanctionswatch.app.ui.settings.SettingsScreen
import kotlinx.coroutines.launch

private const val FEED = "feed"
private const val SAVED = "bookmarks"
private const val SETTINGS = "settings"
private const val DETAIL = "article/{articleId}"
private data class Tab(val route: String, val label: Int, val icon: ImageVector)
private val tabs = listOf(
    Tab(FEED, R.string.tab_feed, Icons.AutoMirrored.Filled.Feed),
    Tab(SAVED, R.string.tab_saved, Icons.Filled.Bookmark),
    Tab(SETTINGS, R.string.tab_settings, Icons.Filled.Settings),
)

@Composable
fun AppNavGraph(
    repository: SanctionsRepository,
    settings: SettingsRepository,
    pendingId: String?,
    onHandled: () -> Unit,
    needsPermission: () -> Boolean,
    requestNotifications: () -> Unit,
) {
    val controller = rememberNavController()
    val current by controller.currentBackStackEntryAsState()
    val route = current?.destination?.route
    val open: (String) -> Unit = { id ->
        controller.navigate("article/$id") { launchSingleTop = true }
    }

    Scaffold(
        bottomBar = {
            if (route != DETAIL) {
                NavigationBar {
                    tabs.forEach { tab ->
                        NavigationBarItem(
                            selected = route == tab.route,
                            onClick = {
                                if (route != tab.route) {
                                    controller.navigate(tab.route) {
                                        popUpTo(controller.graph.findStartDestination().id) { saveState = true }
                                        launchSingleTop = true
                                        restoreState = true
                                    }
                                }
                            },
                            icon = { Icon(tab.icon, contentDescription = null) },
                            label = { Text(stringResource(tab.label)) },
                        )
                    }
                }
            }
        }
    ) { insets ->
        NavHost(
            navController = controller,
            startDestination = FEED,
            modifier = Modifier.fillMaxSize().padding(insets).consumeWindowInsets(insets),
        ) {
            composable(FEED) { FeedScreen(repository, open) }
            composable(SAVED) { BookmarksScreen(repository, open) }
            composable(SETTINGS) { SettingsScreen(repository, settings, requestNotifications) }
            composable(
                DETAIL, arguments = listOf(navArgument("articleId") { type = NavType.StringType })
            ) { entry ->
                val id = requireNotNull(entry.arguments?.getString("articleId"))
                key(id) {
                    DetailScreen(id, repository, settings, onBack = { controller.popBackStack() })
                }
            }
        }
    }

    LaunchedEffect(pendingId) {
        if (pendingId != null) {
            open(pendingId)
            onHandled()
        }
    }
    val preferences by settings.settings.collectAsStateWithLifecycle(initialValue = null)
    val scope = rememberCoroutineScope()
    if (route == FEED && pendingId == null && preferences?.notificationsEnabled == true &&
        preferences?.notificationPromptSeen == false && needsPermission()
    ) {
        val dismiss: () -> Unit = { scope.launch { settings.markPromptSeen() } }
        AlertDialog(
            onDismissRequest = dismiss,
            icon = { Icon(Icons.Filled.Notifications, contentDescription = null) },
            title = { Text(stringResource(R.string.notification_prompt)) },
            text = { Text(stringResource(R.string.notification_note)) },
            confirmButton = {
                TextButton(onClick = { dismiss(); requestNotifications() }) {
                    Text(stringResource(R.string.notification_allow))
                }
            },
            dismissButton = {
                TextButton(onClick = dismiss) { Text(stringResource(R.string.notification_later)) }
            },
        )
    }
}
