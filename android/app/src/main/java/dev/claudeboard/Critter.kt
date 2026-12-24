package dev.claudeboard

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LongState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.RoundRect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp

// The drawing's own units. The margins leave room for waving arms, and for ears and horns.
private const val BODY_WIDTH = 104f
private const val ARM_MARGIN = 14f
private const val TOPPER_MARGIN = 14f
private const val WIDTH = BODY_WIDTH + 2 * ARM_MARGIN
private const val HEIGHT = 112f + TOPPER_MARGIN
const val CRITTER_ASPECT_RATIO = WIDTH / HEIGHT

private const val CENTER = BODY_WIDTH / 2
private const val BASE_Y = 102f
private const val FEET_Y = 106f
private const val SHOULDER_Y = 64f
private const val LIMB = 11f
private const val MIN_LEG_SPACING = 12f

private const val BREATH_STRETCH = 0.035f
private const val WAVE_DEGREES = 9f
private const val IDLE_FADE = 0.45f

// A chat's critter is a floating speech bubble. The bubble itself is the same for all of them.
private const val BUBBLE_LEFT = 6f
private const val BUBBLE_TOP = 16f
private const val BUBBLE_RIGHT = 98f
private const val BUBBLE_BOTTOM = 86f
private const val BUBBLE_CORNER = 24f
/** As wide as the widest critter, so waving arms stay within the drawing. */
private const val BUBBLE_ARM_WIDTH = 42f
private const val BUBBLE_FLOAT = 2.5f
private const val SHADOW_Y = 107f

@Composable
fun Critter(conversation: Conversation, clock: LongState, width: Dp, modifier: Modifier = Modifier) =
    Critter(conversation.id, conversation.mood, clock, width, modifier, conversation.isChat, if (conversation.isChat) "Chat" else null)

/** The [id] decides what it looks like. The [kind] is only for screen readers. */
@Composable
fun Critter(
    id: String,
    mood: Mood,
    clock: LongState,
    width: Dp,
    modifier: Modifier = Modifier,
    isChat: Boolean = false,
    kind: String? = null,
) {
    val look = remember(id, isChat) { critterLook(id).let { if (isChat) it.asBubble() else it } }
    val description = when (mood) {
        Mood.Waiting -> "Waiting for you"
        Mood.Finished -> "Finished"
        Mood.Working -> "Working"
        Mood.Idle -> "Idle"
    }
    val color = when (mood) {
        Mood.Waiting, Mood.Finished, Mood.Working -> look.color
        Mood.Idle -> lerp(look.color, Sky, IDLE_FADE)
    }
    // Changes only during a wave, glance or blink, so the critter is not redrawn for every breath.
    val pose by remember(mood, look) { derivedStateOf { critterPose(mood, look.phase, clock.longValue) } }
    Canvas(
        modifier
            .width(width)
            .aspectRatio(CRITTER_ASPECT_RATIO)
            .semantics { contentDescription = if (kind != null) "$kind, $description" else description }
            // Outside the moving layer, so the shadow stays on the ground.
            .drawBehind { if (isChat) drawShadow() }
            .graphicsLayer {
                compositingStrategy = CompositingStrategy.Offscreen
                // Code critters stand still while they wave, but a bubble always floats.
                val breath = critterBreath(if (isChat && mood != Mood.Idle) Mood.Working else mood, look.phase, clock.longValue)
                if (isChat) {
                    translationY = -breath * BUBBLE_FLOAT * size.width / WIDTH
                } else {
                    // Breathing stretches the finished drawing upwards while the feet stay put.
                    transformOrigin = TransformOrigin(0.5f, (TOPPER_MARGIN + FEET_Y) / HEIGHT)
                    scaleY = 1f + breath * BREATH_STRETCH
                }
            },
    ) {
        scale(size.width / WIDTH, pivot = Offset.Zero) {
            translate(left = ARM_MARGIN, top = TOPPER_MARGIN) {
                if (mood.needsUser) drawArms(look, color, pose.wave)
                drawTopper(look, color)
                if (isChat) drawPath(bubblePath, color) else drawBody(look, color)
                drawFace(look, mood, pose.glance, pose.blink, isTyping = isChat && mood == Mood.Working)
            }
        }
    }
}

/** Keeps what makes each critter different, and places it on the bubble. */
private fun CritterLook.asBubble() = copy(top = BUBBLE_TOP, middle = BUBBLE_ARM_WIDTH)

private val bubblePath = Path().apply {
    addRoundRect(RoundRect(BUBBLE_LEFT, BUBBLE_TOP, BUBBLE_RIGHT, BUBBLE_BOTTOM, CornerRadius(BUBBLE_CORNER)))
    // The tail starts well inside the bubble, so the two never come apart.
    moveTo(33f, BUBBLE_BOTTOM - 8f)
    lineTo(28.5f, 101f)
    quadraticTo(28.5f, 104f, 31.5f, 102.5f)
    lineTo(56f, BUBBLE_BOTTOM - 4f)
    close()
}

private fun DrawScope.drawShadow() = scale(size.width / WIDTH, pivot = Offset.Zero) {
    translate(left = ARM_MARGIN, top = TOPPER_MARGIN) {
        drawOval(Ground, Offset(CENTER - 25f, SHADOW_Y - 4f), Size(50f, 8f))
    }
}

private fun shade(color: Color) = lerp(color, Ink, 0.22f)

private fun DrawScope.drawArms(look: CritterLook, color: Color, wave: Float) {
    for (side in listOf(-1f, 1f)) {
        val shoulder = CENTER + side * (look.middle - 4f)
        val arm = Path().apply {
            moveTo(shoulder, SHOULDER_Y)
            quadraticTo(shoulder + side * 18f, 44f, shoulder + side * 14f, 22f)
        }
        rotate(wave * WAVE_DEGREES, pivot = Offset(shoulder, SHOULDER_Y)) {
            drawPath(arm, color, style = Stroke(LIMB, cap = StrokeCap.Round))
        }
    }
}

private fun DrawScope.drawBody(look: CritterLook, color: Color) {
    // Wide enough that neighbouring legs never merge.
    val stance = maxOf(look.base * 0.6f, (look.legs - 1) * MIN_LEG_SPACING / 2)
    repeat(look.legs) { leg ->
        val x = CENTER - stance + 2 * stance * leg / (look.legs - 1)
        drawLine(color, Offset(x, 94f), Offset(x, FEET_Y), if (look.legs == 2) LIMB else 8f, StrokeCap.Round)
    }
    val body = bodyPath(look)
    drawPath(body, color)
    clipPath(body) {
        when (look.marking) {
            Marking.None -> Unit
            Marking.Belly -> drawOval(lerp(color, Color.White, 0.35f), Offset(CENTER - 20f, 80f), Size(40f, 34f))
            Marking.Spots -> {
                drawCircle(shade(color), 7f, Offset(CENTER - look.middle + 9f, 80f))
                drawCircle(shade(color), 5f, Offset(CENTER + look.middle - 8f, 72f))
                drawCircle(shade(color), 6f, Offset(CENTER + 12f, 95f))
            }
            Marking.Stripes -> for (y in listOf(86f, 96f)) {
                drawLine(shade(color), Offset(0f, y), Offset(BODY_WIDTH, y), 4.5f)
            }
        }
    }
}

private fun bodyPath(look: CritterLook) = Path().apply {
    val shoulderY = look.top + 28f
    moveTo(CENTER, look.top)
    cubicTo(CENTER + look.head, look.top, CENTER + look.middle + 2f, shoulderY, CENTER + look.middle, 70f)
    cubicTo(CENTER + look.middle, 94f, CENTER + look.base, BASE_Y, CENTER, BASE_Y)
    cubicTo(CENTER - look.base, BASE_Y, CENTER - look.middle, 94f, CENTER - look.middle, 70f)
    cubicTo(CENTER - look.middle - 2f, shoulderY, CENTER - look.head, look.top, CENTER, look.top)
    close()
}

/** Drawn behind the body, so each shape starts well inside the head. */
private fun DrawScope.drawTopper(look: CritterLook, color: Color) {
    val top = look.top
    when (look.topper) {
        Topper.None -> Unit
        Topper.Tuft -> for (lean in listOf(-9f, 0f, 9f)) {
            drawLine(color, Offset(CENTER, top + 6f), Offset(CENTER + lean, top - 10f), 6f, StrokeCap.Round)
        }
        Topper.Leaf -> {
            drawLine(color, Offset(CENTER, top + 4f), Offset(CENTER, top - 7f), 4f, StrokeCap.Round)
            drawOval(lerp(color, Color.White, 0.35f), Offset(CENTER, top - 15f), Size(20f, 11f))
        }
        Topper.RoundEars, Topper.PointyEars, Topper.Horns, Topper.Antennae -> for (side in listOf(-1f, 1f)) {
            drawSideTopper(look.topper, color, CENTER + side * 20f, side, top)
        }
    }
}

private fun DrawScope.drawSideTopper(topper: Topper, color: Color, x: Float, side: Float, top: Float) {
    when (topper) {
        Topper.RoundEars -> {
            drawCircle(color, 12f, Offset(x + side * 4f, top + 6f))
            drawCircle(shade(color), 6f, Offset(x + side * 4f, top + 5f))
        }
        Topper.PointyEars -> drawPath(spike(x, side, base = 13f, tipX = x + side * 8f, tipY = top - 11f, top), color)
        Topper.Horns ->
            drawPath(spike(x, side, base = 6f, tipX = x + side * 9f, tipY = top - 9f, top), lerp(color, Color.White, 0.6f))
        Topper.Antennae -> {
            drawLine(color, Offset(x - side * 8f, top + 10f), Offset(x, top - 6f), 4f, StrokeCap.Round)
            drawCircle(color, 5.5f, Offset(x, top - 7f))
        }
        else -> Unit
    }
}

private fun spike(x: Float, side: Float, base: Float, tipX: Float, tipY: Float, top: Float) = Path().apply {
    moveTo(x - side * base, top + 14f)
    lineTo(tipX, tipY)
    lineTo(x + side * base, top + 24f)
    close()
}

private fun DrawScope.drawFace(look: CritterLook, mood: Mood, glance: Float, blink: Float, isTyping: Boolean) {
    val eyeY = look.top + 32f
    val (spacing, radius) = when (look.eyes) {
        1 -> 0f to 15f
        2 -> 14f to 10f
        else -> 19f to 8f
    }
    repeat(look.eyes) { eye ->
        val x = CENTER + (eye - (look.eyes - 1) / 2f) * if (look.eyes == 2) 2 * spacing else spacing
        when (mood) {
            Mood.Waiting, Mood.Finished -> drawEye(x, eyeY, radius, Offset(1f, -radius * 0.4f), blink)
            Mood.Working -> drawEye(x, eyeY, radius, Offset(glance * radius * 0.4f, radius * 0.2f), blink)
            Mood.Idle -> drawClosedEye(x, eyeY, radius)
        }
    }
    val mouthY = eyeY + if (look.eyes == 1) 24f else 20f
    if (isTyping) {
        for (x in listOf(-11f, 0f, 11f)) drawCircle(Ink, 3.6f, Offset(CENTER + x, mouthY + 3f))
        return
    }
    when (mood) {
        Mood.Waiting, Mood.Finished -> drawOval(Ink, Offset(CENTER - 8f, mouthY - 6f), Size(16f, 14f))
        Mood.Working -> drawLine(Ink, Offset(CENTER - 6f, mouthY), Offset(CENTER + 6f, mouthY), 4f, StrokeCap.Round)
        Mood.Idle -> return
    }
    if (look.fang) {
        val fangTop = if (mood == Mood.Working) mouthY else mouthY - 5f
        drawRect(Color.White, Offset(CENTER + 0.5f, fangTop), Size(5f, 6f))
    }
}

private fun DrawScope.drawEye(x: Float, y: Float, radius: Float, pupil: Offset, blink: Float) {
    if (blink > 0.9f) {
        drawClosedEye(x, y, radius)
        return
    }
    scale(1f, 1f - blink, pivot = Offset(x, y)) {
        drawCircle(Color.White, radius, Offset(x, y))
        drawCircle(Ink, radius / 2, Offset(x, y) + pupil)
    }
}

private fun DrawScope.drawClosedEye(x: Float, y: Float, radius: Float) {
    val lid = Path().apply {
        moveTo(x - radius * 0.8f, y)
        quadraticTo(x, y + radius * 0.7f, x + radius * 0.8f, y)
    }
    drawPath(lid, Ink, style = Stroke(4f, cap = StrokeCap.Round))
}
