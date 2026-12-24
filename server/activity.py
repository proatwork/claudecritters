"""Finds what a conversation is doing, in the transcript Claude Code keeps of it.

The transcript format is not documented and may change. Anything unexpected means there is nothing to show.
"""

import glob
import json
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from chats import seconds
from permissions import visible

PROJECTS_DIR = Path.home() / ".claude" / "projects"
# Transcripts grow to many megabytes, and the current step is at the end.
TAIL_BYTES = 256 * 1024
# What Claude last wrote can be before a lot of output of its tools, so it is looked for further and further back.
EXCERPT_TAIL_BYTES = (TAIL_BYTES, 4 * TAIL_BYTES, 16 * TAIL_BYTES)
# Claude Code tells Claude that a background task ended with a message that looks like one from the user.
TASK_NOTIFICATION = "task-notification"
MAX_ACTIVITY_LENGTH = 120
MAX_EXCERPT_LENGTH = 240
# A subagent that was cut off is never marked as finished, so a silent one stops counting after this long.
# One long command can keep a subagent silent for ten minutes.
SILENT_SUBAGENT_SECONDS = 15 * 60
SUBAGENT_NOTES_SUFFIX = ".meta.json"
SUBAGENT_PREFIX = "agent-"
# Those of a workflow are kept apart, with a journal of their results.
SUBAGENT_FOLDERS = ("subagents", "subagents/workflows/*")
WORKFLOW_JOURNAL = "journal.jsonl"

CODE_BLOCK = re.compile(r"^[ \t]*(`{3,}|~{3,})[^`\n]*$.*?(?:^[ \t]*\1|\Z)", re.DOTALL | re.MULTILINE)
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
# Headings, table rows and rulers say little on their own.
NOT_PROSE = re.compile(r"\s*(?:#+\s|\||[-*_]{3,}\s*$)")
LINE_MARKERS = re.compile(r"^\s*(?:(?:[-*+>]|\d+[.)])\s+)+(?:\[[ xX]\]\s+)?")
CODE_SPAN = re.compile(r"(?<!`)(`+)([^`]+)\1(?!`)")
# The address can have one level of parentheses in it.
LINK = re.compile(r"!?\[([^\[\]]+)\]\((?:[^()]|\([^()]*\))*\)")
EMPHASIS = re.compile(r"(?<![\w*])(\*{1,3})(?=[^\s*])([^*]*[^\s*])\1(?![\w*])")
# Stands for a piece of code while the text around it is cleaned. The text itself never has this character.
CODE_PLACEHOLDER = "\0"
CODE_NUMBER = re.compile(r"\0(\d+)\0")
# Control, formatting and surrogate characters. Emoji need the joiner.
UNSEEN_CATEGORIES = ("Cc", "Cf", "Cs")
EMOJI_JOINER = "\u200d"


def current_activity(session_id, projects_dir=PROJECTS_DIR):
    """Returns the latest step since the user's last message, or None."""
    return search_transcript(session_id, projects_dir, latest_step)


def current_excerpt(session_id, projects_dir=PROJECTS_DIR):
    """Returns the start of what Claude last wrote since the user's last message, or None."""
    return search_file(session_id, projects_dir, latest_excerpt)


def current_excerpt_time(session_id, projects_dir=PROJECTS_DIR):
    """Returns the Unix time at which Claude wrote the current excerpt, or None when it is not known."""
    return search_file(session_id, projects_dir, latest_excerpt_time)


def last_message_time(session_id, projects_dir=PROJECTS_DIR):
    """Returns the Unix time of the last message, or None when it is not known.

    The file's own time will not do, because Claude Code also writes notes to it when nobody says anything.
    """
    return search_transcript(session_id, projects_dir, latest_message_time)


def finished_step(session_id, tool, details, projects_dir=PROJECTS_DIR):
    """Returns the id of the latest step that did exactly this, or None while one like it has no result yet.

    Steps of subagents are not found, because those have transcripts of their own.
    """
    return search_transcript(session_id, projects_dir, lambda lines: finished_step_id(lines, tool, details))


def running_subagents(session_id, projects_dir=PROJECTS_DIR, clock=time.time):
    """Returns the ids of the subagents at work for this conversation, always in the same order."""
    try:
        notes = sorted(path for folder in SUBAGENT_FOLDERS for path in projects_dir.glob(
            f"*/{glob.escape(session_id)}/{folder}/*{SUBAGENT_NOTES_SUFFIX}"))
    except (OSError, ValueError):
        return []
    return [path.name[:-len(SUBAGENT_NOTES_SUFFIX)] for path in notes if is_running(path, clock())]


def is_running(notes, now):
    transcript = notes.with_name(notes.name[:-len(SUBAGENT_NOTES_SUFFIX)] + ".jsonl")
    try:
        # Most subagents are long done, and their age is quicker to check than their notes.
        latest = max(path.stat().st_mtime for path in (notes, transcript) if path.exists())
        if now - latest >= SILENT_SUBAGENT_SECONDS:
            return False
        details = json.loads(notes.read_bytes())
        return not (details.get("finished") or details.get("stoppedByUser") or has_workflow_result(notes))
    except (OSError, ValueError, AttributeError, RecursionError):
        return False


def has_workflow_result(notes):
    """The notes of a workflow's subagents never say that they are finished, but its journal does."""
    agent_id = notes.name[len(SUBAGENT_PREFIX):-len(SUBAGENT_NOTES_SUFFIX)]
    try:
        lines = notes.with_name(WORKFLOW_JOURNAL).read_bytes().splitlines()
    except FileNotFoundError:
        return False
    for line in lines:
        if agent_id.encode() in line:
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # The last line may still be being written.
            if entry.get("type") == "result" and entry.get("agentId") == agent_id:
                return True
    return False


def search_transcript(session_id, projects_dir, search):
    return search_file(session_id, projects_dir, lambda path: search(read_tail(path)))


def search_file(session_id, projects_dir, search):
    try:
        for path in projects_dir.glob(f"*/{glob.escape(session_id)}.jsonl"):
            return search(path)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    return None


def read_tail(path, max_bytes=TAIL_BYTES):
    with open(path, "rb") as file:
        start = max(0, path.stat().st_size - max_bytes)
        file.seek(start)
        lines = file.read().splitlines()
    return lines[1:] if start else lines  # The first line is probably cut off.


def messages_from_the_end(lines):
    """Yields who each message is from, and its content."""
    for entry in message_entries_from_the_end(lines):
        yield entry["type"], entry["message"]["content"]


def message_entries_from_the_end(lines):
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # The last line may still be being written.
        if entry.get("type") in ("user", "assistant") and not entry.get("isSidechain") and not entry.get("isMeta"):
            yield entry


def latest_message_time(lines):
    for entry in message_entries_from_the_end(lines):
        return seconds(entry.get("timestamp")) or None
    return None


def finished_step_id(lines, tool, details):
    finished = set()
    latest = None
    for sender, content in messages_from_the_end(lines):
        if sender == "user":
            if not is_prompt(content):
                finished.update(block.get("tool_use_id") for block in content)
            elif latest:
                break
            continue
        for block in reversed(content):
            if block.get("type") == "tool_use" and block["name"] == tool and block["input"] == details:
                if block["id"] not in finished:
                    return None
                latest = latest or block["id"]
    return latest


def latest_step(lines):
    """Prefers the first step without a result, because Claude can line up several at once."""
    finished = set()
    latest = running = None
    for sender, content in messages_from_the_end(lines):
        if sender == "user":
            if is_prompt(content):
                break
            finished.update(block.get("tool_use_id") for block in content)
            continue
        for block in reversed(content):
            text = describe_step(block["name"], block["input"]) if block.get("type") == "tool_use" else None
            if text:
                latest = latest or text
                if block.get("id") not in finished:
                    running = text
    text = running or latest
    return shorten(visible(one_line(text)), MAX_ACTIVITY_LENGTH) if text else None


def latest_excerpt(path):
    text, _ = latest_prose(path)
    return shorten(text, MAX_EXCERPT_LENGTH) if text else None


def latest_excerpt_time(path):
    _, entry = latest_prose(path)
    return seconds(entry.get("timestamp")) or None if entry else None


def latest_prose(path):
    """Returns what Claude last wrote since the user's last message and the entry it is in, or None for both."""
    for max_bytes in EXCERPT_TAIL_BYTES:
        for entry in message_entries_from_the_end(read_tail(path, max_bytes)):
            content = entry["message"]["content"]
            if entry["type"] == "user":
                if is_prompt(content) and not is_task_notification(entry):
                    return None, None
                continue
            for block in reversed(content):
                text = first_prose(block["text"]) if block.get("type") == "text" else None
                if text:
                    return text, entry
        if path.stat().st_size <= max_bytes:
            break
    return None, None


def is_task_notification(entry):
    origin = entry.get("origin")
    return isinstance(origin, dict) and origin.get("kind") == TASK_NOTIFICATION


def first_prose(markdown):
    """Returns the first paragraph as plain text, or None when there is only code, tables or headings."""
    for paragraph in PARAGRAPH_BREAK.split(CODE_BLOCK.sub("\n\n", markdown)):
        lines = [LINE_MARKERS.sub("", line) for line in paragraph.splitlines() if not NOT_PROSE.match(line)]
        text = without_marks(without_unseen(one_line("\n".join(lines)))).strip()
        if text:
            return text
    return None


def without_unseen(text):
    """Nothing is approved from this text, so unlike in a command, unseen characters can simply go."""
    return "".join(c for c in text if c == EMOJI_JOINER or unicodedata.category(c) not in UNSEEN_CATEGORIES)


def without_marks(text):
    """Removes the marks of links, emphasis and code. What is inside code stays as it is."""
    codes = []

    def set_aside(match):
        codes.append(match.group(2).strip())
        return f"{CODE_PLACEHOLDER}{len(codes) - 1}{CODE_PLACEHOLDER}"

    text = EMPHASIS.sub(r"\2", LINK.sub(r"\1", CODE_SPAN.sub(set_aside, text)))
    return CODE_NUMBER.sub(lambda match: codes[int(match.group(1))], text)


def is_prompt(content):
    """Tool results are saved as messages from the user too."""
    return isinstance(content, str) or not any(block.get("type") == "tool_result" for block in content)


def describe_step(tool, details):
    """Returns None for steps that say nothing useful, such as Claude updating its task list."""
    description = details.get("description")
    if isinstance(description, str) and description.strip():
        return description
    if tool == "Read":
        return f"Reading {Path(details['file_path']).name}"
    if tool in ("Edit", "Write"):
        return f"Editing {Path(details['file_path']).name}"
    if tool in ("Grep", "Glob"):
        return f"Searching for {details['pattern']}"
    if tool == "WebSearch":
        return f"Searching the web for {details['query']}"
    if tool == "WebFetch":
        host = urlsplit(details["url"]).hostname
        return f"Reading {host}" if host else None
    return None


def one_line(text):
    return " ".join(text.split())


def shorten(text, max_length):
    return text if len(text) <= max_length else text[:max_length - 1].rstrip() + "…"
