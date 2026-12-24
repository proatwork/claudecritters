package dev.claudeboard

import android.os.SystemClock
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.LongState
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import kotlin.math.PI
import kotlin.math.sin
import kotlinx.coroutines.delay

// The dashboard is on all day, so it draws only as often as the movement needs.
private const val CALM_FRAME_MS = 66L
private const val WAVING_FRAME_MS = 33L

private const val WAVE_MS = 900L
private const val WORKING_BREATH_MS = 2_600L
private const val IDLE_BREATH_MS = 5_200L
private const val GLANCE_MS = 7_000L
private const val BLINK_EVERY_MS = 4_300L
private const val BLINK_LENGTH_MS = 270f
private const val DOT_MS = 450L
const val MAX_DOTS = 3

/** One clock for all critters. Read it only while drawing, so a tick does not rebuild the screen. */
@Composable
fun rememberCritterClock(waving: Boolean): LongState {
    val clock = remember { mutableLongStateOf(SystemClock.uptimeMillis()) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(waving, lifecycle) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                clock.longValue = SystemClock.uptimeMillis()
                delay(if (waving) WAVING_FRAME_MS else CALM_FRAME_MS)
            }
        }
    }
    return clock
}

/** A critter's face and arms at one moment. [wave] and [glance] go from -1 to 1, [blink] from 0 (open) to 1 (closed). */
data class CritterPose(val wave: Float = 0f, val glance: Float = 0f, val blink: Float = 0f)

fun critterPose(mood: Mood, phase: Float, timeMs: Long): CritterPose = when (mood) {
    Mood.Waiting, Mood.Finished -> CritterPose(wave = swing(timeMs, WAVE_MS, phase), blink = blink(timeMs, phase))
    Mood.Working -> CritterPose(glance = glance(progress(timeMs, GLANCE_MS, phase)), blink = blink(timeMs, phase))
    Mood.Idle -> CritterPose()
}

/** From -1 (breathed out) to 1 (breathed in). Slower when asleep. */
fun critterBreath(mood: Mood, phase: Float, timeMs: Long): Float = when (mood) {
    Mood.Waiting, Mood.Finished -> 0f
    Mood.Working -> swing(timeMs, WORKING_BREATH_MS, phase)
    Mood.Idle -> swing(timeMs, IDLE_BREATH_MS, phase)
}

/** One, two, three, and again. */
fun workingDots(timeMs: Long): Int = (timeMs / DOT_MS % MAX_DOTS).toInt() + 1

/** How far through a repeating movement a critter is, from 0 to 1. */
private fun progress(timeMs: Long, periodMs: Long, phase: Float): Float =
    ((timeMs + (phase * periodMs).toLong()) % periodMs) / periodMs.toFloat()

private fun swing(timeMs: Long, periodMs: Long, phase: Float) =
    sin(2 * PI.toFloat() * progress(timeMs, periodMs, phase))

/** Mostly looks ahead, with a look to one side and later to the other. */
private fun glance(progress: Float): Float = plateau(progress, 0.65f, 0.9f) - plateau(progress, 0.2f, 0.45f)

/** Goes from 0 to 1 just after [from] and back to 0 just before [to]. */
private fun plateau(progress: Float, from: Float, to: Float): Float {
    val ramp = 0.04f
    return minOf((progress - from) / ramp, (to - progress) / ramp).coerceIn(0f, 1f)
}

private fun blink(timeMs: Long, phase: Float): Float {
    // A slightly different rhythm for each critter, so they never fall into step.
    val periodMs = BLINK_EVERY_MS + (phase * BLINK_EVERY_MS / 2).toLong()
    val sinceBlinkMs = progress(timeMs, periodMs, phase) * periodMs
    return if (sinceBlinkMs < BLINK_LENGTH_MS) sin(PI.toFloat() * sinceBlinkMs / BLINK_LENGTH_MS) else 0f
}
