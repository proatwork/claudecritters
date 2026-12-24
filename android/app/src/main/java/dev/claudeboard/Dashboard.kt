package dev.claudeboard

import android.os.SystemClock
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.collectIsDraggedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.LongState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.referentialEqualityPolicy
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import kotlin.math.roundToInt
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

const val POLL_INTERVAL_MS = 3_000L
private const val CLOCK_INTERVAL_MS = 1_000L
/** One lost request on Wi-Fi is normal, so it takes a few to call the Mac unreachable. */
private const val FAILURES_BEFORE_OFFLINE = 3
/** Without a reply for this long, the phone may turn its screen off. */
private const val MAC_AWAY_MS = 30_000L
private const val CRITICAL_PERCENT = 90
private const val MAX_NAME_LINES = 2
/** Nobody may be near the phone, so the list goes back to the most urgent conversations by itself. */
private const val BACK_TO_TOP_MS = 15_000L
/** How long a tapped conversation says what happened. */
private const val OPENING_MESSAGE_MS = 3_000L
private val NAME_SIZES = listOf(32, 28, 25, 22)
private val NAME_HEIGHT = 66.dp
private val HERO_CRITTER_WIDTH = 108.dp
private const val MAX_EXCERPT_LINES = 4
/** Few enough that the critter below stays big on a phone on its side. */
private const val MAX_WIDE_EXCERPT_LINES = 3
private const val MAX_STEP_LINES = 3
private val STEP_GAP = 16.dp
/** Left free beside the big critter, also without a step, so that the critter does not change size with it. */
private val MIN_STEP_WIDTH = 120.dp
private val SUBAGENT_WIDTH = 52.dp
/** More than this many are counted instead of drawn. */
private const val MAX_SUBAGENTS = 3
private val BUBBLE_CORNER = 26.dp
/** How far the bumps of a thought bubble stick out, and about how long each one is. */
private val CLOUD_BUMP = 6.dp
private val CLOUD_BUMP_LENGTH = 40.dp
/** The bubble's tail hangs below it by this much. */
private val TAIL_HEIGHT = 18.dp
/** The time since something happened sits on the bubble's top edge, half above it. */
private val PILL_HEIGHT = 26.dp
private val PILL_OUTLINE = 3.dp
/** Less than what hangs below a bubble, because a critter's drawing has some empty room above its head. */
private val CRITTER_GAP = 20.dp
private val HERO_CRITTER_GAP = 10.dp
private val ROW_HEIGHT = 46.dp
private val FADE_HEIGHT = 36.dp
private val DOT_RADIUS = 1.6.dp
private val DOT_SPACING = 5.5.dp
/** The mark of a conversation in the list that needs the user. */
private val NEED_DOT_SIZE = 12.dp
/** In a narrower list, what Claude is doing would leave too little of the names. */
private val MIN_WIDTH_FOR_ACTIVITY = 240.dp
private val DETAIL_HEIGHT = 91.dp

private enum class Link { Connecting, Online, WrongAccessCode, Offline }

private fun nowSeconds() = System.currentTimeMillis() / 1_000

fun display(size: Int) = TextStyle(
    fontFamily = Grandstander,
    fontWeight = FontWeight.ExtraBold,
    fontSize = size.sp,
    lineHeight = (size * 0.97f).sp,
)

private fun label(size: Int) =
    TextStyle(fontFamily = Grandstander, fontWeight = FontWeight.SemiBold, fontSize = size.sp)

private val BubbleStatus = label(19).copy(fontWeight = FontWeight.Medium, lineHeight = 23.sp)

private val RowName = label(17).copy(lineHeight = 19.sp)

private val Excerpt = label(17).copy(lineHeight = 20.sp)

private val Detail = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 10.sp, lineHeight = 13.sp)

/**
 * After every request, calls [onMacReply], or [onMacAway] once the Mac has been silent for a while.
 * Calls [onCalmChange] with whether there is nothing to look at: nothing needs the user and Claude is not working.
 */
@Composable
fun Dashboard(
    repository: DashboardRepository,
    onMacReply: () -> Unit,
    onMacAway: () -> Unit,
    onCalmChange: (Boolean) -> Unit,
) {
    var settings by remember { mutableStateOf(repository.settings) }
    var limits by remember { mutableStateOf(repository.lastLimits()) }
    var conversations by remember { mutableStateOf<List<Conversation>?>(null) }
    var link by remember { mutableStateOf(Link.Connecting) }
    var now by remember { mutableLongStateOf(nowSeconds()) }
    var editingSettings by rememberSaveable { mutableStateOf(false) }
    var answer by remember { mutableStateOf<Answer?>(null) }
    // A conversation that finishes again has a new time, so it asks for attention again.
    var dismissed by remember { mutableStateOf(emptySet<Pair<String, Long>>()) }
    // Compared by identity, so that tapping the same conversation again counts as a new tap.
    var opening by remember { mutableStateOf<Opening?>(null, referentialEqualityPolicy()) }
    val scope = rememberCoroutineScope()
    val lifecycle = LocalLifecycleOwner.current.lifecycle

    LaunchedEffect(settings, lifecycle) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            launch {
                while (true) {
                    now = nowSeconds()
                    delay(CLOCK_INTERVAL_MS)
                }
            }
            // Conversations from before the app was in the background may be out of date.
            link = Link.Connecting
            var failures = 0
            // Counted from here, so that a phone that was just turned on stays on for a while.
            var lastReply = SystemClock.elapsedRealtime()
            while (true) {
                val result = repository.fetch(settings)
                if (result != FetchResult.Unreachable) {
                    lastReply = SystemClock.elapsedRealtime()
                    onMacReply()
                } else if (SystemClock.elapsedRealtime() - lastReply >= MAC_AWAY_MS) {
                    onMacAway()
                }
                when (result) {
                    is FetchResult.Success -> {
                        failures = 0
                        limits = result.limits
                        conversations = result.conversations
                        link = Link.Online
                    }
                    FetchResult.WrongAccessCode -> link = Link.WrongAccessCode
                    FetchResult.Unreachable -> if (++failures >= FAILURES_BEFORE_OFFLINE) link = Link.Offline
                }
                delay(POLL_INTERVAL_MS)
            }
        }
    }

    // Old conversations would mislead, so they are shown only while connected.
    val current = conversations.takeIf { link == Link.Online }.orEmpty().map {
        if (it.mood == Mood.Finished && it.id to it.since in dismissed) it.copy(mood = Mood.Idle) else it
    }.byUrgency()
    val hero = current.firstOrNull { it.needsUser }
    val ongoing = current.ongoing().takeIf { hero == null }
    val headline = headline(link, conversations, settings.address)
    // A problem with the connection is something to look at too, and so are the settings.
    val isCalm = link == Link.Online && conversations != null && hero == null && ongoing == null && !editingSettings
    LaunchedEffect(isCalm) { onCalmChange(isCalm) }

    val opener = Opener(opening) { conversation ->
        val tap = Opening(conversation.id, "Opening on your Mac")
        opening = tap
        scope.launch {
            val shown = if (repository.openOnMac(settings, conversation.id)) tap else tap.copy(message = "Couldn’t open it")
            // Another conversation can have been tapped meanwhile.
            if (opening === tap) opening = shown
            delay(OPENING_MESSAGE_MS)
            if (opening === shown) opening = null
        }
    }
    val clock = rememberCritterClock(waving = hero != null)
    val editSettings = { editingSettings = true }
    // A new request starts at the top, unread.
    val detailScroll = remember(hero?.permission) { ScrollState(0) }
    var hasReadDetail by remember(hero?.permission) { mutableStateOf(false) }
    LaunchedEffect(detailScroll) {
        snapshotFlow { !detailScroll.canScrollForward && detailScroll.maxValue != Int.MAX_VALUE }.first { it }
        // Scrolling back up does not make it unread again.
        hasReadDetail = true
    }
    val heroState = HeroState(
        opener = opener,
        answer = answer?.takeIf { it.requestId == hero?.permission?.id },
        detailScroll = detailScroll,
        hasReadDetail = hasReadDetail,
        onAnswer = { request, allow ->
            answer = Answer(request.id, allow, AnswerStatus.Sending)
            scope.launch {
                val taken = repository.answer(settings, request, allow)
                if (answer?.requestId == request.id) {
                    answer = Answer(request.id, allow, if (taken) AnswerStatus.Taken else AnswerStatus.Unconfirmed)
                }
            }
        },
        onDismiss = { dismissed = dismissed + (it.id to it.since) },
    )

    BoxWithConstraints(Modifier.fillMaxSize().background(Sky)) {
        val wide = maxWidth > maxHeight
        Column {
            if (wide) {
                WideScene(hero, ongoing, heroState, current, headline, now, clock, editSettings, Modifier.weight(1f))
            } else {
                TallScene(hero, ongoing, heroState, current, headline, now, clock, editSettings, Modifier.weight(1f))
            }
            Usage(limits, now, wide, editSettings)
        }
    }

    if (editingSettings) {
        ConnectionDialog(
            current = settings,
            pair = repository::pair,
            onDismiss = { editingSettings = false },
            onSave = {
                repository.settings = it
                settings = it
                link = Link.Connecting
                editingSettings = false
            },
        )
    }
}

private data class Opening(val conversationId: String, val message: String)

/** Opens a tapped conversation on the Mac, and tells what came of it. */
private class Opener(private val opening: Opening?, val open: (Conversation) -> Unit) {
    fun message(conversation: Conversation) = opening?.takeIf { it.conversationId == conversation.id }?.message
}

private fun Modifier.opensOnTap(conversation: Conversation, opener: Opener) =
    clickable(onClickLabel = "Open on your Mac", role = Role.Button) { opener.open(conversation) }

/** What the bubble and its buttons share. */
private class HeroState(
    val opener: Opener,
    val answer: Answer?,
    val detailScroll: ScrollState,
    val hasReadDetail: Boolean,
    val onAnswer: (PermissionRequest, Boolean) -> Unit,
    val onDismiss: (Conversation) -> Unit,
)

/** The critter that speaks, with what the user can do about it. */
@Composable
private fun HeroCritter(hero: Conversation, need: Need, state: HeroState, clock: LongState) {
    Row(Modifier.padding(top = HERO_CRITTER_GAP), verticalAlignment = Alignment.CenterVertically) {
        Critter(hero, clock, HERO_CRITTER_WIDTH)
        Spacer(Modifier.width(12.dp))
        Actions(hero, state.answer, state.hasReadDetail, need.color, state.onAnswer, state.onDismiss, state.opener.open, Modifier.weight(1f))
    }
}

private data class Headline(val title: String, val detail: String? = null, val opensSettings: Boolean = false)

private fun headline(link: Link, conversations: List<Conversation>?, address: String) = when {
    link == Link.Connecting -> Headline("Looking for your Mac")
    link == Link.Offline ->
        Headline("Can’t reach your Mac", "Check that it’s awake and the server is running at $address. Tap here to change the address", true)
    link == Link.WrongAccessCode ->
        Headline("Enter your PIN", "Tap here to enter it and the address. Both are in the ClaudeCritters menu on your Mac", true)
    conversations == null ->
        Headline("Can’t see conversations", "The Mac is connected, but Claude Code didn’t answer")
    conversations.isEmpty() -> Headline("No recent conversations")
    else -> Headline("Nothing needs you")
}

/** What needs the user, or else what Claude is working on, is at the top. The rest is below it. */
@Composable
private fun TallScene(
    hero: Conversation?,
    ongoing: Conversation?,
    state: HeroState,
    conversations: List<Conversation>,
    headline: Headline,
    now: Long,
    clock: LongState,
    onEditSettings: () -> Unit,
    modifier: Modifier,
) {
    Column(modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 24.dp, bottom = 4.dp)) {
        val need = hero?.need
        if (hero != null && need != null) {
            SpeechBubble(hero, need, state, now, MAX_NAME_LINES, scrollsWhole = false)
            HeroCritter(hero, need, state, clock)
            Spacer(Modifier.height(8.dp))
        } else if (ongoing != null) {
            val critterHeight = HERO_CRITTER_WIDTH / CRITTER_ASPECT_RATIO
            Ongoing(ongoing, state.opener, now, clock, MAX_NAME_LINES, MAX_EXCERPT_LINES, Modifier.height(critterHeight))
            Spacer(Modifier.height(8.dp))
        } else {
            HeadlineText(headline, onEditSettings)
            Spacer(Modifier.height(26.dp))
        }
        ConversationList(
            conversations.filter { it != hero && it != ongoing },
            clock,
            state.opener,
            if (hero != null || ongoing != null) Arrangement.Top else Arrangement.Bottom,
            Modifier.weight(1f),
        )
    }
}

/** The left half is for what needs the user, or else what Claude is working on. The right half is for the rest. */
@Composable
private fun WideScene(
    hero: Conversation?,
    ongoing: Conversation?,
    state: HeroState,
    conversations: List<Conversation>,
    headline: Headline,
    now: Long,
    clock: LongState,
    onEditSettings: () -> Unit,
    modifier: Modifier,
) {
    Row(modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 4.dp)) {
        Column(Modifier.weight(1f).fillMaxHeight()) {
            val need = hero?.need
            if (hero != null && need != null) {
                Spacer(Modifier.height(6.dp))
                // The buttons always fit. The bubble gets the rest, so with a long folder all of its text has to scroll.
                val asksPermission = hero.permission != null
                val nameLines = if (asksPermission) 1 else MAX_NAME_LINES
                SpeechBubble(hero, need, state, now, nameLines, asksPermission, Modifier.weight(1f, fill = false))
                HeroCritter(hero, need, state, clock)
            } else if (ongoing != null) {
                Spacer(Modifier.height(6.dp))
                Ongoing(ongoing, state.opener, now, clock, 1, MAX_WIDE_EXCERPT_LINES, Modifier.weight(1f))
            } else {
                HeadlineText(headline, onEditSettings)
            }
        }
        if (conversations.isEmpty()) return@Row
        Spacer(Modifier.width(28.dp))
        ConversationList(
            conversations.filter { it != hero && it != ongoing },
            clock,
            state.opener,
            Arrangement.Center,
            Modifier.weight(1f),
        )
    }
}

/** A conversation Claude is working on: what it last wrote, as a thought, a big critter, and the current step. */
@Composable
private fun Ongoing(
    conversation: Conversation,
    opener: Opener,
    now: Long,
    clock: LongState,
    maxNameLines: Int,
    maxExcerptLines: Int,
    critterModifier: Modifier,
) {
    Box {
        Column(
            Modifier
                .fillMaxWidth()
                .thoughtBubble(Foam)
                .opensOnTap(conversation, opener)
                .padding(start = 22.dp, end = 18.dp, top = 18.dp, bottom = 14.dp),
        ) {
            BubbleTitle(conversation, opener.message(conversation)?.let { "· $it" } ?: "is working")
            Spacer(Modifier.height(4.dp))
            FittedText(conversation.name, NAME_SIZES, ::display, NAME_HEIGHT, maxNameLines)
            Spacer(Modifier.height(4.dp))
            Text(
                conversation.excerpt ?: conversation.activity ?: "Working on it",
                style = Excerpt,
                color = Ink,
                maxLines = maxExcerptLines,
                overflow = TextOverflow.Ellipsis,
            )
        }
        // The time is about the text in the bubble, when it is known.
        AgePill(formatAge(now - (conversation.excerptAt ?: conversation.since)), Foam, Modifier.align(Alignment.TopEnd))
    }
    Spacer(Modifier.height(CRITTER_GAP))
    BoxWithConstraints(critterModifier) {
        val critterWidth = minOf(maxHeight * CRITTER_ASPECT_RATIO, maxWidth - STEP_GAP - MIN_STEP_WIDTH)
        Row(Modifier.fillMaxSize(), verticalAlignment = Alignment.CenterVertically) {
            Critter(conversation, clock, critterWidth)
            Spacer(Modifier.width(STEP_GAP))
            // As tall as the big critter, so that the small ones stand on the same ground.
            Column(Modifier.weight(1f).height(critterWidth / CRITTER_ASPECT_RATIO)) {
                Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                    // Without an excerpt, the step is in the bubble already.
                    conversation.activity?.takeIf { conversation.excerpt != null }?.let {
                        Text(it, style = RowName, color = Mint, maxLines = MAX_STEP_LINES, overflow = TextOverflow.Ellipsis)
                    }
                }
                if (conversation.subagents.isNotEmpty()) Subagents(conversation.subagents, clock)
            }
        }
    }
}

/** A small critter for each subagent that is helping. */
@Composable
private fun Subagents(ids: List<String>, clock: LongState) {
    val shown = ids.take(MAX_SUBAGENTS)
    val more = ids.size - shown.size
    BoxWithConstraints {
        val places = shown.size + if (more > 0) 1 else 0
        val width = minOf(SUBAGENT_WIDTH, maxWidth / places)
        Row(verticalAlignment = Alignment.CenterVertically) {
            shown.forEach { Critter(it, Mood.Working, clock, width, kind = "Subagent") }
            if (more > 0) Text("+$more", Modifier.padding(start = 4.dp), style = label(17), color = Mint, maxLines = 1)
        }
    }
}

/** A speech bubble's shape. Its tail points down at the critter that speaks. */
private fun Modifier.speechBubble(color: Color) = drawBehind {
    val tail = Path().apply {
        moveTo(54.dp.toPx(), size.height - 1f)
        lineTo(60.dp.toPx(), size.height + TAIL_HEIGHT.toPx())
        lineTo(80.dp.toPx(), size.height - 1f)
        close()
    }
    drawPath(tail, color)
}.clip(RoundedCornerShape(BUBBLE_CORNER)).background(color)

/** Divides an edge into bumps of about the same length, however long the edge is. */
private fun DrawScope.forEachBump(edge: Float, draw: (along: Float, length: Float) -> Unit) {
    val count = (edge / CLOUD_BUMP_LENGTH.toPx()).roundToInt().coerceAtLeast(1)
    repeat(count) { draw(edge / count * it, edge / count) }
}

/** A thought bubble's shape: a cloud, with a trail of puffs down to the critter that thinks. */
private fun Modifier.thoughtBubble(color: Color) = drawBehind {
    val corner = BUBBLE_CORNER.toPx()
    val bump = CLOUD_BUMP.toPx()
    for (x in listOf(corner, size.width - corner)) {
        for (y in listOf(corner, size.height - corner)) drawCircle(color, corner + bump / 2, Offset(x, y))
    }
    forEachBump(size.width - 2 * corner) { along, length ->
        for (y in listOf(0f, size.height)) drawOval(color, Offset(corner + along, y - bump), Size(length, 2 * bump))
    }
    forEachBump(size.height - 2 * corner) { along, length ->
        for (x in listOf(0f, size.width)) drawOval(color, Offset(x - bump, corner + along), Size(2 * bump, length))
    }
    drawCircle(color, 5.5.dp.toPx(), Offset(76.dp.toPx(), size.height + 13.dp.toPx()))
    drawCircle(color, 3.dp.toPx(), Offset(66.dp.toPx(), size.height + 22.dp.toPx()))
}.clip(RoundedCornerShape(BUBBLE_CORNER)).background(color)

@Composable
private fun HeadlineText(headline: Headline, onEditSettings: () -> Unit) {
    val tap = if (headline.opensSettings) Modifier.clickable(role = Role.Button, onClick = onEditSettings) else Modifier
    Column(tap.padding(4.dp)) {
        Text(headline.title, style = display(56), color = Foam)
        headline.detail?.let {
            Spacer(Modifier.height(14.dp))
            Text(it, style = label(20), color = Mint)
        }
    }
}

/** Either only the command scrolls, or with [scrollsWhole] everything in the bubble. */
@Composable
private fun SpeechBubble(
    conversation: Conversation,
    need: Need,
    state: HeroState,
    now: Long,
    maxNameLines: Int,
    scrollsWhole: Boolean,
    modifier: Modifier = Modifier,
) {
    Box(modifier) {
        Column(
            Modifier
                .fillMaxWidth()
                .speechBubble(need.color)
                .opensOnTap(conversation, state.opener)
                .then(if (scrollsWhole) Modifier.verticalScroll(state.detailScroll) else Modifier)
                .padding(start = 22.dp, end = 18.dp, top = 18.dp, bottom = 14.dp),
        ) {
            val news = state.answer?.message() ?: state.opener.message(conversation)
            BubbleTitle(conversation, news?.let { "· $it" } ?: need.status)
            Spacer(Modifier.height(4.dp))
            FittedText(conversation.name, NAME_SIZES, ::display, NAME_HEIGHT, maxNameLines)
            conversation.permission?.let {
                Text(
                    it.text,
                    Modifier
                        .padding(top = 6.dp)
                        .fillMaxWidth()
                        .then(
                            if (scrollsWhole) Modifier
                            else Modifier.heightIn(max = DETAIL_HEIGHT).verticalScroll(state.detailScroll),
                        ),
                    style = Detail,
                    color = Ink,
                )
            }
        }
        AgePill(formatAge(now - conversation.since), need.color, Modifier.align(Alignment.TopEnd))
    }
}

/** The folder, and what is going on there. */
@Composable
private fun BubbleTitle(conversation: Conversation, status: String) {
    val folderStyle = SpanStyle(fontWeight = FontWeight.ExtraBold)
    val permission = conversation.permission
    if (permission != null) {
        // Where a command runs matters, so that is never cut short.
        val title = buildAnnotatedString {
            withStyle(folderStyle) { append(permission.folder) }
            append(" $status")
        }
        Text(title, style = BubbleStatus, color = Ink)
        return
    }
    Row {
        Text(
            conversation.folder,
            Modifier.weight(1f, fill = false),
            style = BubbleStatus.merge(folderStyle),
            color = Ink,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Text(" $status", style = BubbleStatus, color = Ink, maxLines = 1)
    }
}

@Composable
private fun AgePill(text: String, color: Color, modifier: Modifier) {
    Box(
        modifier
            .offset(x = (-13).dp, y = -PILL_HEIGHT / 2 - PILL_OUTLINE)
            .background(Sky, CircleShape)
            .padding(PILL_OUTLINE)
            .height(PILL_HEIGHT)
            .background(Ink, CircleShape)
            .padding(horizontal = 11.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = label(13), color = color, maxLines = 1)
    }
}

/** Shows the text in the largest of the sizes that fits without breaking a word. */
@Composable
private fun FittedText(text: String, sizes: List<Int>, styleOf: (Int) -> TextStyle, maxHeight: Dp, maxLines: Int) {
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val measurer = rememberTextMeasurer()
        val density = LocalDensity.current
        val width = with(density) { maxWidth.roundToPx() }
        val height = with(density) { maxHeight.roundToPx() }
        val style = remember(text, sizes, width, height, maxLines) {
            sizes.map(styleOf).firstOrNull { style ->
                val layout = measurer.measure(text, style, constraints = Constraints(maxWidth = width))
                layout.lineCount <= maxLines && layout.size.height <= height &&
                    text.split(' ').all { measurer.measure(it, style).size.width <= width }
            } ?: styleOf(sizes.last())
        }
        Text(text, style = style, color = Ink, maxLines = maxLines, overflow = TextOverflow.Ellipsis)
    }
}

/** One conversation per row. It scrolls when they do not all fit. */
@Composable
private fun ConversationList(
    conversations: List<Conversation>,
    clock: LongState,
    opener: Opener,
    arrangement: Arrangement.Vertical,
    modifier: Modifier,
) {
    val scroll = rememberLazyListState()
    val isDragged by scroll.interactionSource.collectIsDraggedAsState()
    LaunchedEffect(isDragged) {
        if (!isDragged) {
            delay(BACK_TO_TOP_MS)
            scroll.animateScrollToItem(0)
        }
    }
    BoxWithConstraints(modifier.fillMaxHeight()) {
        val showActivity = maxWidth >= MIN_WIDTH_FOR_ACTIVITY
        // Without keys, the list stays at the top when a more urgent conversation comes in there.
        LazyColumn(Modifier.fillMaxSize().fadeWhereMore(scroll), scroll, verticalArrangement = arrangement) {
            items(conversations) { ConversationRow(it, clock, opener, showActivity) }
        }
    }
}

/** Fades the list out at an edge that hides more of it. */
private fun Modifier.fadeWhereMore(scroll: LazyListState) = drawWithContent {
    drawContent()
    val fade = FADE_HEIGHT.toPx()
    val clear = Sky.copy(alpha = 0f)
    if (scroll.canScrollBackward) {
        drawRect(Brush.verticalGradient(listOf(Sky, clear), endY = fade), size = size.copy(height = fade))
    }
    if (scroll.canScrollForward) {
        val top = size.height - fade
        drawRect(Brush.verticalGradient(listOf(clear, Sky), startY = top), Offset(0f, top), size.copy(height = fade))
    }
}

@Composable
private fun ConversationRow(conversation: Conversation, clock: LongState, opener: Opener, showActivity: Boolean) {
    val step = conversation.activity ?: if (conversation.isChat) "Chat" else null
    val activity = opener.message(conversation) ?: step.takeIf { showActivity }
    Row(
        Modifier.fillMaxWidth().height(ROW_HEIGHT).clip(RoundedCornerShape(12.dp)).opensOnTap(conversation, opener),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Critter(conversation, clock, 46.dp, Modifier.offset(y = (-3).dp))
        Spacer(Modifier.width(10.dp))
        Column {
            val nameLines = if (activity == null) 2 else 1
            if (conversation.mood == Mood.Working) {
                WorkingName(conversation.name, clock, nameLines)
            } else {
                val need = conversation.need
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (need != null) {
                        Box(
                            Modifier
                                .size(NEED_DOT_SIZE)
                                .background(need.color, CircleShape)
                                .semantics { contentDescription = need.status },
                        )
                        Spacer(Modifier.width(8.dp))
                    }
                    Text(
                        conversation.name,
                        style = RowName,
                        color = if (need != null) Foam else Mint,
                        maxLines = nameLines,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            activity?.let {
                Text(
                    it,
                    style = label(13).copy(lineHeight = 16.sp),
                    color = Mint,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

/** The name with moving dots right after its last word. They also stand for whatever did not fit. */
@Composable
private fun WorkingName(name: String, clock: LongState, maxLines: Int) {
    var layout by remember { mutableStateOf<TextLayoutResult?>(null) }
    Text(
        name,
        Modifier
            .drawBehind {
                val text = layout ?: return@drawBehind
                val lastLine = text.lineCount - 1
                val radius = DOT_RADIUS.toPx()
                val y = text.getLineBaseline(lastLine) - radius
                repeat(workingDots(clock.longValue)) {
                    drawCircle(Foam, radius, Offset(text.getLineRight(lastLine) + DOT_SPACING.toPx() * (it + 1), y))
                }
            }
            .padding(end = DOT_SPACING * MAX_DOTS + DOT_RADIUS),
        style = RowName,
        color = Foam,
        maxLines = maxLines,
        overflow = TextOverflow.Clip,
        onTextLayout = { layout = it },
    )
}

@Composable
private fun Usage(limits: Limits?, now: Long, wide: Boolean, onEditSettings: () -> Unit) {
    val background = Modifier.fillMaxWidth().background(Ground)
    if (wide) {
        Row(
            background.padding(horizontal = 20.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(24.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            LimitRow("5-hour", limits?.fiveHour, now, Modifier.weight(1f))
            LimitRow("Weekly", limits?.sevenDay, now, Modifier.weight(1f))
            LimitsAge(limits, now, onEditSettings)
        }
    } else {
        Column(background.padding(start = 20.dp, end = 20.dp, top = 8.dp)) {
            LimitRow("5-hour", limits?.fiveHour, now, Modifier)
            Spacer(Modifier.height(5.dp))
            LimitRow("Weekly", limits?.sevenDay, now, Modifier)
            LimitsAge(limits, now, onEditSettings, Modifier.align(Alignment.End))
        }
    }
}

@Composable
private fun LimitsAge(limits: Limits?, now: Long, onEditSettings: () -> Unit, modifier: Modifier = Modifier) {
    // The oldest reading on screen, so the age is never understated.
    val windows = listOfNotNull(limits?.fiveHour, limits?.sevenDay)
    val updated = windows.filter { it.resetsAt > now }.ifEmpty { windows }.minOfOrNull { it.capturedAt }
    Text(
        updated?.let { formatAge(now - it) } ?: "No limits yet",
        // Only this text opens the settings, so brushing against the bar does not.
        modifier
            .clickable(onClickLabel = "Change connection", role = Role.Button, onClick = onEditSettings)
            .padding(vertical = 6.dp),
        style = label(13),
        color = Mint,
    )
}

@Composable
private fun LimitRow(name: String, window: LimitWindow?, now: Long, modifier: Modifier) {
    // After a reset the saved percentage no longer applies, so it is not shown.
    val current = window?.takeIf { it.resetsAt > now }
    val percent = current?.usedPercentage?.roundToInt()
    val status = when {
        window == null -> "no data"
        current == null -> "has reset"
        else -> "${formatDuration(current.resetsAt - now)} left"
    }
    Column(modifier) {
        Row {
            Text(percent?.let { "$it%" } ?: "–", Modifier.width(46.dp).alignByBaseline(), style = display(18), color = Foam)
            Text(name, Modifier.weight(1f).alignByBaseline(), style = label(14), color = Foam)
            Text(status, Modifier.alignByBaseline(), style = label(14), color = Foam)
        }
        Spacer(Modifier.height(3.dp))
        val color = if ((percent ?: 0) >= CRITICAL_PERCENT) Coral else Mint
        UsageBar((percent ?: 0) / 100f, color)
    }
}

@Composable
private fun UsageBar(fraction: Float, color: Color) {
    Box(Modifier.fillMaxWidth().height(6.dp).clip(CircleShape).background(Sky)) {
        Box(Modifier.fillMaxWidth(fraction.coerceIn(0f, 1f)).fillMaxHeight().background(color, CircleShape))
    }
}

/** The PIN is only needed once. After that the address can be changed without it. */
@Composable
private fun ConnectionDialog(
    current: ServerSettings,
    pair: suspend (address: String, pin: String) -> PairResult,
    onDismiss: () -> Unit,
    onSave: (ServerSettings) -> Unit,
) {
    var address by rememberSaveable { mutableStateOf(current.address) }
    var pin by rememberSaveable { mutableStateOf("") }
    var problem by rememberSaveable { mutableStateOf<String?>(null) }
    var pairing by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val save: () -> Unit = {
        val typed = address.trim()
        if (pin.isEmpty()) {
            onSave(current.copy(address = typed))
        } else {
            pairing = true
            problem = null
            scope.launch {
                when (val result = pair(typed, pin)) {
                    is PairResult.Paired -> onSave(ServerSettings(typed, result.accessCode, result.fingerprint))
                    PairResult.WrongPin -> problem = "Wrong PIN"
                    PairResult.NoTriesLeft -> problem = "Too many tries. Restart the server on your Mac"
                    PairResult.Unreachable -> problem = "Can’t reach your Mac at this address"
                }
                pairing = false
            }
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Connection") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(address, { address = it }, label = { Text("Mac address and port") }, singleLine = true)
                OutlinedTextField(
                    pin,
                    { typed -> pin = typed.filter { it in '0'..'9' }.take(PIN_LENGTH) },
                    label = { Text(if (!current.isPaired) "PIN" else "PIN, only to pair again") },
                    supportingText = problem?.let { { Text(it, color = Coral) } },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                )
            }
        },
        confirmButton = {
            TextButton(
                onClick = save,
                enabled = !pairing && address.isNotBlank() && (pin.isEmpty() || pin.length == PIN_LENGTH),
            ) { Text(if (pairing) "Connecting" else "Save") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}
