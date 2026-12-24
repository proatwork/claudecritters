package dev.claudeboard

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import kotlin.math.abs
import kotlin.random.Random

enum class Topper { None, RoundEars, PointyEars, Horns, Antennae, Tuft, Leaf }

enum class Marking { None, Belly, Spots, Stripes }

/** What makes one critter different from another. Distances are in the drawing's own units. */
data class CritterLook(
    val color: Color,
    /** How far down the head starts: small is tall, large is squat. */
    val top: Float,
    /** Half widths of the head, the middle and the base. */
    val head: Float,
    val middle: Float,
    val base: Float,
    val eyes: Int,
    val legs: Int,
    val topper: Topper,
    val marking: Marking,
    val fang: Boolean,
    /** From 0 to 1: where in its movements this critter starts, so they do not all move in step. */
    val phase: Float,
)

// None is close to the pink, yellow and green of the bubbles, or to the background.
private val CRITTER_COLORS = listOf(
    Color(0xFFFF7566), // tomato
    Color(0xFFFF9147), // orange
    Color(0xFFEBA550), // honey
    Color(0xFFEFDDBD), // cream
    Color(0xFFD29A6E), // caramel
    Color(0xFFC96A8B), // berry
    Color(0xFFEE6FB0), // magenta
    Color(0xFFA67BEA), // violet
    Color(0xFF7F8DF5), // periwinkle
    Color(0xFF5CB0F7), // blue
    Color(0xFF62D6EC), // aqua
    Color(0xFFBFCADB), // silver
)
/** How much lighter or darker a critter can be than its color in the list, so that two with the same one still differ. */
private const val MAX_TINT = 0.12f

/** The same id always gives the same look, so a conversation keeps its critter. */
fun critterLook(id: String): CritterLook {
    val random = Random(id.hashCode())
    fun between(from: Float, to: Float) = from + random.nextFloat() * (to - from)
    return CritterLook(
        color = tinted(CRITTER_COLORS[(random.nextFloat() * CRITTER_COLORS.size).toInt()], between(-MAX_TINT, MAX_TINT)),
        top = between(10f, 28f),
        head = between(16f, 40f),
        middle = between(33f, 42f),
        base = between(18f, 40f),
        eyes = listOf(1, 2, 2, 2, 3).random(random),
        legs = random.nextInt(2, 5),
        topper = Topper.entries.random(random),
        marking = Marking.entries.random(random),
        fang = random.nextInt(3) == 0,
        // New properties go last: each one uses up random numbers, so the order decides every look.
        phase = random.nextFloat(),
    )
}

/** Lighter for a positive [tint], darker for a negative one. */
private fun tinted(color: Color, tint: Float) = lerp(color, if (tint > 0) Color.White else Ink, abs(tint))
