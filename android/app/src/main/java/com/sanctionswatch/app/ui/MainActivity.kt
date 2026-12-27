package com.sanctionswatch.app.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import com.sanctionswatch.app.R
import com.sanctionswatch.app.SanctionsApplication
import com.sanctionswatch.app.data.remote.isArticleId
import com.sanctionswatch.app.ui.theme.SanctionsTheme

class MainActivity : ComponentActivity() {
    companion object {
        const val EXTRA_ARTICLE_ID = "EXTRA_ARTICLE_ID"
    }

    private var pendingArticle by mutableStateOf<String?>(null)
    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { allowed ->
        if (!allowed) Toast.makeText(this, R.string.notification_denied, Toast.LENGTH_LONG).show()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val app = application as SanctionsApplication
        consumeIntent(intent)
        if (savedInstanceState == null) app.repository.refresh()
        setContent {
            SanctionsTheme {
                AppNavGraph(
                    repository = app.repository,
                    settings = app.settings,
                    pendingId = pendingArticle,
                    onHandled = { pendingArticle = null },
                    needsPermission = ::needsPermission,
                    requestNotifications = ::requestNotifications,
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        consumeIntent(intent)
    }

    private fun consumeIntent(intent: Intent) {
        val id = intent.getStringExtra(EXTRA_ARTICLE_ID)
        intent.removeExtra(EXTRA_ARTICLE_ID)
        if (id != null && isArticleId(id)) pendingArticle = id
    }

    private fun needsPermission(): Boolean = Build.VERSION.SDK_INT >= 33 &&
        ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) !=
        PackageManager.PERMISSION_GRANTED

    private fun requestNotifications() {
        if (Build.VERSION.SDK_INT >= 33 && needsPermission()) {
            permission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
}
