package dev.claudeboard

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import kotlinx.coroutines.Job
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private const val CHANNEL_ID = "mac_wait"
private const val NOTIFICATION_ID = 1
private const val WAIT_LOCK_TAG = "claudeboard:mac-wait"
private const val WAKE_LOCK_TAG = "claudeboard:mac-back"
/** A sleeping Mac answers for a few seconds now and then. That should not light up the phone at night. */
private const val MAC_BACK_MS = 10_000L
/** Long enough for the dashboard to show up and keep the screen on by itself. */
private const val WAKE_MS = 5_000L

/**
 * Waits for the Mac while the screen may be off, then turns the screen on.
 * It is a service because Android 9 lets the processor sleep on an app that only waits in the background.
 */
class MacWaitService : Service() {
    private val scope = MainScope()
    private var waiting: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(NOTIFICATION_ID, notification())
        if (waiting == null) {
            waiting = scope.launch {
                wakeWhenMacIsBack()
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    private suspend fun wakeWhenMacIsBack() {
        val power = getSystemService(PowerManager::class.java)
        val processor = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, WAIT_LOCK_TAG)
        processor.acquire()
        try {
            waitForMac()
            power.turnScreenOn()
        } finally {
            processor.release()
        }
    }

    private suspend fun waitForMac() {
        val repository = DashboardRepository(applicationContext)
        var backSince: Long? = null
        while (true) {
            // A wrong access code is a reply too, and the user has to see it.
            val isReachable = repository.fetch(repository.settings) != FetchResult.Unreachable
            val now = SystemClock.elapsedRealtime()
            val since = if (isReachable) backSince ?: now else null
            if (since != null && now - since >= MAC_BACK_MS) return
            backSince = since
            delay(POLL_INTERVAL_MS)
        }
    }

    @Suppress("DEPRECATION") // The replacement only works for an activity that is being started.
    private fun PowerManager.turnScreenOn() {
        val levelAndFlags = PowerManager.SCREEN_BRIGHT_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP
        newWakeLock(levelAndFlags, WAKE_LOCK_TAG).acquire(WAKE_MS)
    }

    private fun notification(): Notification {
        val channel = NotificationChannel(CHANNEL_ID, "Waiting for your Mac", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_waiting)
            .setContentTitle("Waiting for your Mac")
            .setContentText("The screen turns on when it’s back")
            .build()
    }
}
