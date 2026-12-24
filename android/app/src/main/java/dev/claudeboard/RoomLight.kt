package dev.claudeboard

import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.view.Window
import kotlin.math.abs
import kotlin.math.log10
import kotlinx.coroutines.delay

/** At or below this the room counts as dark, and the screen goes down to about [DARK_BRIGHTNESS]. */
private const val DARK_LUX = 1f
/** At or above this the room counts as bright, and the screen goes up to about [BRIGHT_BRIGHTNESS]. */
private const val BRIGHT_LUX = 1_000f
// Still readable from across a dark room.
private const val DARK_BRIGHTNESS = 0.08f
private const val BRIGHT_BRIGHTNESS = 1f
/** What is left of the brightness while nothing needs the user. */
private const val CALM_SHARE = 0.4f

private const val LIGHT_TICK_MS = 500L
/** How much of the way to the latest reading each tick goes. A passing shadow should not dim the screen. */
private const val LIGHT_SMOOTHING = 0.15f
/** As a share of the current brightness, because small steps show more on a dim screen. Smaller changes are sensor noise. */
private const val MIN_BRIGHTNESS_CHANGE = 0.1f

/**
 * Brightens this window in a bright room and dims it in a dark one, until cancelled.
 * [adjustment] moves that from -1 (always dark) through 0 (only the room counts) to 1 (always bright).
 * While [isCalm], the screen is dimmer than that in any room.
 * Does nothing on a phone without a light sensor.
 */
suspend fun Window.followRoomLight(adjustment: () -> Float, isCalm: () -> Boolean) {
    val sensors = context.getSystemService(SensorManager::class.java)
    val sensor = sensors.getDefaultSensor(Sensor.TYPE_LIGHT) ?: return
    // The sensor is silent while the light is steady, so it only stores the reading and the loop does the smoothing.
    var latest: Float? = null
    val listener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            latest = roomLight(event.values[0])
        }

        override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) = Unit
    }
    sensors.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_NORMAL)
    try {
        var smoothed: Float? = null
        var lastAdjustment: Float? = null
        var wasCalm = false
        while (true) {
            latest?.let { reading ->
                val light = smoothed?.let { it + (reading - it) * LIGHT_SMOOTHING } ?: reading
                smoothed = light
                val adjusted = adjustment()
                val calm = isCalm()
                val brightness = brightnessFor((light + adjusted).coerceIn(0f, 1f)) * if (calm) CALM_SHARE else 1f
                // The user's own change shows at once and in full, however small. So does something needing the user.
                showAt(brightness, isExact = adjusted != lastAdjustment || calm != wasCalm)
                lastAdjustment = adjusted
                wasCalm = calm
            }
            delay(LIGHT_TICK_MS)
        }
    } finally {
        sensors.unregisterListener(listener)
    }
}

/** From 0 (dark) to 1 (bright). Logarithmic, as eyes are. */
private fun roomLight(lux: Float): Float =
    log10(lux.coerceIn(DARK_LUX, BRIGHT_LUX) / DARK_LUX) / log10(BRIGHT_LUX / DARK_LUX)

private fun brightnessFor(light: Float): Float = DARK_BRIGHTNESS + (BRIGHT_BRIGHTNESS - DARK_BRIGHTNESS) * light

private fun Window.showAt(brightness: Float, isExact: Boolean) {
    val current = attributes.screenBrightness
    if (!isExact && abs(brightness - current) < current * MIN_BRIGHTNESS_CHANGE) return
    attributes = attributes.apply { screenBrightness = brightness }
}
