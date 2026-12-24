package dev.claudeboard

import android.content.Intent
import android.os.Bundle
import android.os.PowerManager
import android.view.View
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private var maySleep = false
    private var isWaiting = false
    private var isCalm = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        hideSystemBars()
        keepSystemBarsHidden()
        val repository = DashboardRepository(applicationContext)
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) { window.followRoomLight({ repository.brightness }, { isCalm }) }
        }
        setContent {
            ClaudeboardTheme {
                Dashboard(repository, ::onMacReply, ::onMacAway, onCalmChange = { isCalm = it })
                WakePermissionCheck()
            }
        }
    }

    override fun onStart() {
        super.onStart()
        // Also while the Mac is away, so that a phone that was just turned on stays on for a while.
        keepScreenOn()
    }

    override fun onStop() {
        super.onStop()
        // The user went to another app, so the Mac coming back must not interrupt that.
        if (getSystemService(PowerManager::class.java).isInteractive) stopWaiting()
    }

    /** Lets the phone turn its screen off while the Mac is away. [MacWaitService] turns it on again. */
    private fun onMacAway() {
        if (maySleep) return
        maySleep = true
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        isWaiting = true
        startService(Intent(this, MacWaitService::class.java))
    }

    /** Only a reply ends the waiting. Turning the phone on and off again meanwhile does not. */
    private fun onMacReply() {
        if (!isWaiting) return
        keepScreenOn()
        stopWaiting()
    }

    private fun keepScreenOn() {
        maySleep = false
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    private fun stopWaiting() {
        isWaiting = false
        stopService(Intent(this, MacWaitService::class.java))
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        // Dialogs and the keyboard bring the system bars back, so hide them on every return.
        if (hasFocus) hideSystemBars()
    }

    /** Android can also bring the bars back while the app keeps focus, for example around the lock screen. */
    @Suppress("DEPRECATION") // The replacement needs Android 11.
    private fun keepSystemBarsHidden() {
        window.decorView.setOnSystemUiVisibilityChangeListener { visibility ->
            val navigationShown = visibility and View.SYSTEM_UI_FLAG_HIDE_NAVIGATION == 0
            if (navigationShown && hasWindowFocus()) hideSystemBars()
        }
    }

    private fun hideSystemBars() {
        WindowCompat.getInsetsController(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
    }
}
