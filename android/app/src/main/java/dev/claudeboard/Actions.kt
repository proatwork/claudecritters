package dev.claudeboard

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

/** A request can appear just as a finger comes down for the one before it. */
private const val NEW_REQUEST_DELAY_MS = 1_000L
private const val DISABLED_ALPHA = 0.45f
private val BUTTON_HEIGHT = 48.dp
private val BUTTON_GAP = 8.dp

enum class AnswerStatus { Sending, Taken, Unconfirmed }

data class Answer(val requestId: String, val allow: Boolean, val status: AnswerStatus)

/** What the bubble says instead of the request once there is an answer. */
fun Answer.message() = when (status) {
    AnswerStatus.Sending -> "Sending"
    AnswerStatus.Taken -> if (allow) "Allowed" else "Denied"
    AnswerStatus.Unconfirmed -> "Not confirmed"
}

/** The buttons for the conversation in the bubble. Questions can only be answered on the Mac. */
@Composable
fun Actions(
    hero: Conversation,
    answer: Answer?,
    readToEnd: Boolean,
    color: Color,
    onAnswer: (PermissionRequest, Boolean) -> Unit,
    onDismiss: (Conversation) -> Unit,
    onOpen: (Conversation) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(BUTTON_GAP)) {
        val request = hero.permission
        if (request != null) {
            var settled by remember(request) { mutableStateOf(false) }
            LaunchedEffect(request) {
                delay(NEW_REQUEST_DELAY_MS)
                settled = true
            }
            // The Mac may have an unconfirmed answer already, so it can be repeated but not changed.
            val retry = answer?.takeIf { it.status == AnswerStatus.Unconfirmed }?.allow
            val open = settled && (answer == null || retry != null)
            // Nothing can be allowed before all of it has been on screen.
            val allowText = if (!readToEnd) "Scroll first" else if (retry == true) "Allow again" else "Allow"
            ActionButton(allowText, true, open && readToEnd && retry != false, color) { onAnswer(request, true) }
            ActionButton(if (retry == false) "Deny again" else "Deny", false, open && retry != true, color) {
                onAnswer(request, false)
            }
        } else {
            val isFinished = hero.mood == Mood.Finished
            if (isFinished) ActionButton("Got it", true, true, color) { onDismiss(hero) }
            ActionButton("Open on Mac", !isFinished, true, color) { onOpen(hero) }
        }
    }
}

@Composable
private fun ActionButton(text: String, filled: Boolean, enabled: Boolean, color: Color, onClick: () -> Unit) {
    val look = if (filled) Modifier.background(color) else Modifier.border(3.dp, color, CircleShape)
    Box(
        Modifier
            .fillMaxWidth()
            .height(BUTTON_HEIGHT)
            .alpha(if (enabled) 1f else DISABLED_ALPHA)
            .clip(CircleShape)
            .then(look)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = display(22), color = if (filled) Ink else color, maxLines = 1)
    }
}
