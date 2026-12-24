package dev.claudeboard

import org.json.JSONArray
import org.json.JSONObject

enum class Mood { Waiting, Finished, Working, Idle }

val Mood.needsUser get() = this == Mood.Waiting || this == Mood.Finished

/** What a conversation needs from the user. The [status] follows the name of its folder. */
enum class Need(val status: String) {
    Approval("needs approval"),
    Answer("needs an answer"),
    Look("is done"),
}

/** A permission prompt that can be answered here. [folder] and [text] are signed exactly as the server sent them. */
data class PermissionRequest(val id: String, val folder: String, val text: String)

data class Conversation(
    val id: String,
    val name: String,
    val folder: String,
    val mood: Mood,
    /** Why Claude is waiting, in Claude Code's own words. Only set when waiting. */
    val reason: String?,
    val since: Long,
    val permission: PermissionRequest? = null,
    /** What Claude is doing right now. Only set when working, and not always known. */
    val activity: String? = null,
    /** The start of what Claude last wrote. Only set when working, and not always known. */
    val excerpt: String? = null,
    /** When Claude wrote the excerpt. Not always known. */
    val excerptAt: Long? = null,
    /** The ids of the subagents at work for this conversation. */
    val subagents: List<String> = emptyList(),
    /** A regular Claude chat, not a Claude Code session. */
    val isChat: Boolean = false,
) {
    val needsUser get() = mood.needsUser
}

/** Most urgent first: waiting, finished, working, idle, and the longest in that state first. */
fun List<Conversation>.byUrgency() = sortedWith(compareBy({ it.mood }, { it.since }))

/** The conversation to show large while nothing needs the user: the one in which Claude last said something, if any. */
fun List<Conversation>.ongoing(): Conversation? {
    val working = filter { it.mood == Mood.Working }
    return working.filter { it.excerpt != null }.maxByOrNull { it.excerptAt ?: 0 } ?: working.firstOrNull()
}

fun parseConversations(array: JSONArray): List<Conversation> =
    (0 until array.length()).map { index ->
        val item = array.getJSONObject(index)
        Conversation(
            id = item.getString("id"),
            name = item.getString("name"),
            folder = item.getString("folder"),
            mood = when (item.getString("state")) {
                "waiting" -> Mood.Waiting
                "finished" -> Mood.Finished
                "working" -> Mood.Working
                else -> Mood.Idle
            },
            reason = if (item.isNull("reason")) null else item.getString("reason"),
            since = item.getLong("since"),
            permission = item.optJSONObject("permission")?.let(::parsePermission),
            activity = if (item.isNull("activity")) null else item.getString("activity"),
            excerpt = if (item.isNull("excerpt")) null else item.getString("excerpt"),
            excerptAt = if (item.isNull("excerpt_at")) null else item.getLong("excerpt_at"),
            subagents = item.optJSONArray("subagents")?.let { ids -> List(ids.length(), ids::getString) }.orEmpty(),
            isChat = item.optString("kind") == "chat",
        )
    }.byUrgency()

private fun parsePermission(item: JSONObject) =
    PermissionRequest(item.getString("id"), item.getString("folder"), item.getString("text"))
        .takeIf { canBeSigned(it.folder) && canBeSigned(it.text) }

private val PERMISSION_REASONS = setOf("permission prompt", "sandbox request")

/** Null when Claude can do without the user. */
val Conversation.need: Need? get() = when {
    mood == Mood.Finished -> Need.Look
    mood != Mood.Waiting -> null
    reason in PERMISSION_REASONS -> Need.Approval
    else -> Need.Answer
}
