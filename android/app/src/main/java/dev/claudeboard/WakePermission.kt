package dev.claudeboard

import android.app.AppOpsManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Process
import android.provider.Settings
import androidx.annotation.RequiresApi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleResumeEffect

// Android has both of these, but does not offer them as constants.
private const val TURN_SCREEN_ON_OP = "android:turn_screen_on"
private const val TURN_SCREEN_ON_SETTINGS = "android.settings.TURN_SCREEN_ON_SETTINGS"

/** Asks for the permission that [MacWaitService] needs from Android 15 on. Without it, the screen just stays off. */
@Composable
fun WakePermissionCheck() {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.VANILLA_ICE_CREAM) return
    val context = LocalContext.current
    var isAllowed by remember { mutableStateOf(context.mayTurnScreenOn()) }
    var isSkipped by rememberSaveable { mutableStateOf(false) }
    // The user comes back from the settings, where it may have changed.
    LifecycleResumeEffect(context) {
        isAllowed = context.mayTurnScreenOn()
        onPauseOrDispose {}
    }
    if (isAllowed || isSkipped) return
    AlertDialog(
        onDismissRequest = { isSkipped = true },
        title = { Text("Let the app wake your screen") },
        text = { Text("Your phone needs your OK before the app can turn the screen on when your Mac is back. Turn on “Turn screen on” in the settings") },
        confirmButton = { TextButton(onClick = context::openWakeSettings) { Text("Open settings") } },
        dismissButton = { TextButton(onClick = { isSkipped = true }) { Text("Not now") } },
    )
}

/** The usual permission check does not see what the user chose in the settings for this one. */
@RequiresApi(Build.VERSION_CODES.VANILLA_ICE_CREAM)
private fun Context.mayTurnScreenOn(): Boolean {
    val mode = getSystemService(AppOpsManager::class.java)
        .unsafeCheckOpNoThrow(TURN_SCREEN_ON_OP, Process.myUid(), packageName)
    return mode == AppOpsManager.MODE_ALLOWED
}

/** Not every phone has the page for this permission, so its list of apps and the app's own page are fallbacks. */
private fun Context.openWakeSettings() {
    val app = Uri.fromParts("package", packageName, null)
    val pages = listOf(
        Intent(TURN_SCREEN_ON_SETTINGS, app),
        Intent(TURN_SCREEN_ON_SETTINGS),
        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, app),
    )
    for (page in pages) {
        try {
            return startActivity(page)
        } catch (_: ActivityNotFoundException) {
            // On to the next one.
        }
    }
}
