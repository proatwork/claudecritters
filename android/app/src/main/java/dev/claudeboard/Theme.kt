package dev.claudeboard

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.ExperimentalTextApi
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight

val Sky = Color(0xFF0C5957)
val Ground = Color(0xFF083F40)
val Lime = Color(0xFFD9F25A)
val Mint = Color(0xFF7FCDB6)
val Ink = Color(0xFF0A3233)
val Foam = Color(0xFFF2FBEF)
val Coral = Color(0xFFFF9B85)
val Pink = Color(0xFFFFB3D6)
val Yellow = Color(0xFFFFDE59)
val Green = Color(0xFF6FE58A)

val Need.color get() = when (this) {
    Need.Approval -> Pink
    Need.Answer -> Yellow
    Need.Look -> Green
}

@OptIn(ExperimentalTextApi::class)
private fun grandstander(weight: FontWeight) = Font(
    R.font.grandstander,
    weight,
    variationSettings = FontVariation.Settings(FontVariation.weight(weight.weight)),
)

val Grandstander = FontFamily(
    grandstander(FontWeight.Medium),
    grandstander(FontWeight.SemiBold),
    grandstander(FontWeight.ExtraBold),
)

private val typography = Typography().run {
    copy(
        headlineSmall = headlineSmall.copy(fontFamily = Grandstander, fontWeight = FontWeight.ExtraBold),
        bodyLarge = bodyLarge.copy(fontFamily = Grandstander, fontWeight = FontWeight.SemiBold),
        bodyMedium = bodyMedium.copy(fontFamily = Grandstander, fontWeight = FontWeight.SemiBold),
        bodySmall = bodySmall.copy(fontFamily = Grandstander, fontWeight = FontWeight.Medium),
        labelLarge = labelLarge.copy(fontFamily = Grandstander, fontWeight = FontWeight.SemiBold),
    )
}

private val colors = darkColorScheme(
    primary = Lime,
    onPrimary = Ink,
    background = Sky,
    onBackground = Foam,
    surface = Ground,
    onSurface = Foam,
    onSurfaceVariant = Mint,
    surfaceContainerHigh = Ground,
    outline = Mint,
)

@Composable
fun ClaudeboardTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = colors, typography = typography, content = content)
}
