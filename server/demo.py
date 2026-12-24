"""Plays made-up conversations and limits, so every state of the phone app can be seen without Claude Code."""

import json
import os
import time

from permissions import HOOK_POLL_SECONDS

SCENE_SECONDS = 10
# Long enough to look at the buttons and try them. An answer ends the scene.
PERMISSION_SCENE_SECONDS = 60
# How long one conversation has the latest excerpt, before the next one writes something.
EXCERPT_TURN_SECONDS = 5
MINUTE = 60
HOUR = 60 * MINUTE
DAY = 24 * HOUR

FIVE_HOUR_LIMIT = {"used_percentage": 34, "resets_in": HOUR + 12 * MINUTE}
# High enough to show the app's critical color.
SEVEN_DAY_LIMIT = {"used_percentage": 92, "resets_in": 4 * DAY + 6 * HOUR}

BUSY = {"status": "busy"}
IDLE = {"status": "idle"}
NEEDS_PERMISSION = {"status": "waiting", "waitingFor": "permission prompt"}
# Too many lines for the phone's bubble, so it has to be scrolled before it can be allowed.
DEMO_COMMAND = """\
for browser in chromium firefox webkit; do
  for session in fresh expired; do
    echo "Login with a $session session in $browser"
    npm run test:login -- \\
      --browser=$browser \\
      --session=$session \\
      --reporter=dot \\
      --retries=1
  done
done"""
NEEDS_ANSWER = {"status": "waiting", "waitingFor": "input needed"}

ACTIVITIES = {
    "demo-login": "Checking where the login page sends people",
    "demo-export": "Editing export.py",
    "demo-tests": "Running the test suite to find the slowest tests",
    "demo-search": "Reading the search index settings",
    "demo-images": "Compressing the product photos",
    "demo-invoices": "Editing invoice_template.html",
}

# Not every conversation has one, because Claude can start working without a word.
EXCERPTS = {
    "demo-login": "Found it: the login page drops the return address when the session has expired. "
                  "I’ll keep it in the form and add a test for both cases.",
    "demo-export": "The export works. Now I’m making it handle names with commas.",
}

# More than the phone draws, so it also shows how many others there are.
SUBAGENTS = {"demo-login": ["demo-review", "demo-research", "demo-tests-writer", "demo-docs", "demo-security"]}


def demo_activity(session_id):
    return ACTIVITIES.get(session_id)


def demo_excerpt(session_id):
    return EXCERPTS.get(session_id)


def demo_excerpt_time(session_id):
    """The conversations with an excerpt take turns to be the last that wrote something."""
    if session_id not in EXCERPTS:
        return None
    turn = int(time.time()) // EXCERPT_TURN_SECONDS
    turns_ago = (turn - list(EXCERPTS).index(session_id)) % len(EXCERPTS)
    return (turn - turns_ago) * EXCERPT_TURN_SECONDS


def demo_subagents(session_id):
    return SUBAGENTS.get(session_id, [])


def demo_open(*conversation):
    """There is nothing to open, but the phone shows what a tap looks like."""
    return True


# The same in every scene, so that the phone's list is long enough to scroll.
OTHER_SESSIONS = [
    {"sessionId": "demo-search", "name": "Improve search results", "cwd": "/demo/web-shop", **BUSY},
    {"sessionId": "demo-images", "name": "Shrink product images", "cwd": "/demo/web-shop", **BUSY},
    {"sessionId": "demo-invoices", "name": "Redesign invoices", "cwd": "/demo/reports", **BUSY},
    {"sessionId": "demo-darkmode", "name": "Add dark mode", "cwd": "/demo/web-shop", **IDLE},
    {"sessionId": "demo-backup", "name": "Nightly database backup", "cwd": "/demo/api", **IDLE},
    {"sessionId": "demo-emails", "name": "Welcome email wording", "cwd": "/demo/docs", **IDLE},
    {"sessionId": "demo-upgrade", "name": "Upgrade to Python 3.14", "cwd": "/demo/api", **IDLE},
    {"sessionId": "demo-onboarding", "name": "Onboarding checklist", "cwd": "/demo/docs", **IDLE},
]


def scene(login, export, tests):
    """Returns sessions as Claude Code reports them. The ids never change, so each keeps its critter."""
    return [
        {"sessionId": "demo-login", "name": "Fix login redirect", "cwd": "/demo/web-shop", **login},
        {"sessionId": "demo-export", "name": "Add CSV export", "cwd": "/demo/reports", **export},
        {"sessionId": "demo-tests", "name": "Speed up slow tests", "cwd": "/demo/api", **tests},
        {"sessionId": "demo-notes", "name": "Release notes", "cwd": "/demo/docs", **IDLE},
        *OTHER_SESSIONS,
    ]


def chat(sent=None, settled=None):
    """Returns a regular chat as the Claude app stores it. It is only listed while it matters."""
    return {
        "uuid": "00000000-0000-4000-8000-000000000000",
        "name": "Weekend trip ideas",
        "updated_at": sent or settled,
        "last_settled_at": settled,
        "last_read_at": None,
    }


def project(messaged):
    """Returns a project with an unread message as the Claude app stores it."""
    return {
        "id": "chan_demo",
        "name": "Plan the spring launch",
        "has_unread": True,
        "last_message_at": messaged,
    }


def timestamp(now):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now))


# A session that goes from busy to idle counts as finished, so the calm scene keeps them busy.
SCENES = [
    scene(login=NEEDS_PERMISSION, export=BUSY, tests=BUSY),
    scene(login=BUSY, export=NEEDS_ANSWER, tests=BUSY),
    scene(login=BUSY, export=NEEDS_ANSWER, tests=IDLE),
    scene(login=BUSY, export=BUSY, tests=IDLE),
    scene(login=BUSY, export=BUSY, tests=BUSY),
    scene(login=BUSY, export=BUSY, tests=BUSY),
    scene(login=BUSY, export=BUSY, tests=BUSY),
]
# What happens in the regular chat, for the scenes in which something does.
CHAT_EVENTS = {4: "sent", 5: "settled"}
# Apart from the finished chat, because the phone shows only one of them large.
PROJECT_SCENE = 6


def write_limits(path, now):
    windows = {
        name: {
            "used_percentage": limit["used_percentage"],
            "resets_at": now + limit["resets_in"],
            "captured_at": now,
        }
        for name, limit in (("five_hour", FIVE_HOUR_LIMIT), ("seven_day", SEVEN_DAY_LIMIT))
    }
    # Replaced in one step, so a request never reads a half-written file.
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps({"windows": windows}))
    os.replace(draft, path)


def show_scene(tracker, desk, chats, limits_file, index):
    """Returns the id of the scene's permission request, if it has one. Nothing is run when it is allowed."""
    now = int(time.time())
    position = index % len(SCENES)
    sessions = SCENES[position]
    event = CHAT_EVENTS.get(position)
    write_limits(limits_file, now)
    tracker.update(sessions)
    chats.update([chat(**{event: timestamp(now)})] if event else [],
                 [project(timestamp(now))] if position == PROJECT_SCENE else [])
    for session in sessions:
        if session.get("waitingFor") == NEEDS_PERMISSION["waitingFor"]:
            return desk.ask(session["sessionId"], session["cwd"], "Bash", {"command": DEMO_COMMAND})
    return None


def play_scene(desk, request_id):
    """Asks for the answer as the real hook does, and ends the scene early when there is one."""
    ends_at = time.monotonic() + (PERMISSION_SCENE_SECONDS if request_id else SCENE_SECONDS)
    while time.monotonic() < ends_at:
        if request_id and desk.poll(request_id)[1]:
            return
        time.sleep(HOOK_POLL_SECONDS)
    desk.withdraw(request_id)


def play_forever(tracker, desk, chats, limits_file):
    index = 0
    while True:
        play_scene(desk, show_scene(tracker, desk, chats, limits_file, index))
        index += 1
