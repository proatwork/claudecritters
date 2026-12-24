package dev.claudeboard

import org.json.JSONObject

/** One plan limit. Times are Unix epoch seconds. */
data class LimitWindow(val usedPercentage: Double, val resetsAt: Long, val capturedAt: Long)

data class Limits(val fiveHour: LimitWindow?, val sevenDay: LimitWindow?)

fun parseLimits(windows: JSONObject) =
    Limits(windows.limitWindow("five_hour"), windows.limitWindow("seven_day"))

private fun JSONObject.limitWindow(name: String): LimitWindow? = optJSONObject(name)?.let {
    LimitWindow(it.getDouble("used_percentage"), it.getLong("resets_at"), it.getLong("captured_at"))
}

private const val MINUTE = 60L
private const val HOUR = 60 * MINUTE
private const val DAY = 24 * HOUR

/** Only the largest unit, because it is only meant as a rough idea. */
fun formatAge(seconds: Long): String = when {
    seconds >= DAY -> "~${seconds / DAY}d ago"
    seconds >= HOUR -> "~${seconds / HOUR}h ago"
    else -> "~${(seconds / MINUTE).coerceAtLeast(1)}m ago"
}

fun formatDuration(seconds: Long): String = when {
    seconds >= DAY -> "${seconds / DAY}d ${seconds % DAY / HOUR}h"
    seconds >= HOUR -> "${seconds / HOUR}h ${seconds % HOUR / MINUTE}m"
    seconds >= MINUTE -> "${seconds / MINUTE}m"
    else -> "under 1m"
}
