"""Reads the lists of chats and projects that the Claude app keeps on this Mac.

The app stores what claude.ai has loaded in its IndexedDB: V8's serialized objects, compressed with Snappy.
None of this is documented and all of it may change. Anything unexpected raises ValueError, IndexError or struct.error.
"""

import struct
from pathlib import Path

BLOBS_DIR = Path.home() / "Library" / "Application Support" / "Claude" / "IndexedDB" / "https_claude.ai_0.indexeddb.blob"
NANOSECONDS = 1_000_000_000
SNAPPY_MARK = b"\xff\x11\x02"
CHAT_LIST_KEY = "chat_conversation_list"
MAX_VARINT_BITS = 64
# Far more than the app stores today. It keeps a damaged file from filling the memory.
MAX_BYTES = 64 * 1024 * 1024
MAX_DEPTH = 50
# Where to find extra data after the object, which the chat list does not have.
TRAILER_TAG = b"\xfe"
TRAILER_BYTES = 12
# Every chat has these, and messages and projects do not.
# A project in which Claude coordinates the work. The app calls these channels.
PROJECT_FIELDS = {"id", "name", "has_unread", "last_message_at", "overview_session_id"}
CHAT_FIELDS = {"uuid", "name", "updated_at", "is_starred", "current_leaf_message_uuid"}


def read_varint(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, at
        shift += 7
        if shift >= MAX_VARINT_BITS:
            raise ValueError("number too long")


def decompress(data, at=0):
    size, at = read_varint(data, at)
    if size > MAX_BYTES:
        raise ValueError("too large")
    out = bytearray()
    while len(out) < size:
        tag = data[at]
        at += 1
        kind = tag & 3
        if kind == 0:
            length = tag >> 2
            if length >= 60:
                extra = length - 59
                length = int.from_bytes(data[at:at + extra], "little")
                at += extra
            out += data[at:at + length + 1]
            at += length + 1
            continue
        if kind == 1:
            length, offset = (tag >> 2 & 7) + 4, (tag >> 5) << 8 | data[at]
            at += 1
        else:
            extra = 2 if kind == 2 else 4
            length, offset = (tag >> 2) + 1, int.from_bytes(data[at:at + extra], "little")
            at += extra
        start = len(out) - offset
        if offset == 0 or start < 0:
            raise ValueError("bad copy")
        piece = bytes(out[start:start + length])
        # A copy can reach into what it is writing, which repeats the piece.
        out += (piece * (length // len(piece) + 1))[:length]
    return bytes(out)


def read_value(data, at, depth=0):
    """Returns (value, position after it). References to earlier objects come back as None."""
    tag = data[at:at + 1]
    at += 1
    if tag == b"\0":  # Padding.
        return read_value(data, at, depth)
    if tag in SIMPLE:
        return SIMPLE[tag], at
    if tag in (b'"', b"c"):
        length, at = read_varint(data, at)
        raw = data[at:at + length]
        return raw.decode("latin-1" if tag == b'"' else "utf-16-le", "replace"), at + length
    if tag in (b"U", b"^"):
        value, at = read_varint(data, at)
        return value if tag == b"U" else None, at
    if tag == b"I":
        value, at = read_varint(data, at)
        return value >> 1 ^ -(value & 1), at
    if tag in (b"N", b"D"):
        return struct.unpack_from("<d", data, at)[0], at + 8
    if depth >= MAX_DEPTH:
        raise ValueError("too deep")
    if tag == b"o":
        return read_pairs(data, at, b"{", depth)
    if tag == b"a":  # A list stored like an object, with the positions as keys.
        _, at = read_varint(data, at)
        pairs, at = read_pairs(data, at, b"@", depth)
        return list(pairs.values()), read_varint(data, at)[1]
    if tag == b"A":
        length, at = read_varint(data, at)
        items = []
        for _ in range(length):
            item, at = read_value(data, at, depth + 1)
            items.append(item)
        _, at = read_pairs(data, at, b"$", depth)
        return items, read_varint(data, at)[1]
    raise ValueError(f"unknown tag {tag!r}")


# The last one is a gap in a list.
SIMPLE = {b"T": True, b"F": False, b"0": None, b"_": None, b"-": None}


def read_pairs(data, at, end, depth):
    pairs = {}
    while data[at:at + 1] != end:
        key, at = read_value(data, at, depth + 1)
        if not isinstance(key, (str, int, float)):
            raise ValueError("unexpected key")
        pairs[key], at = read_value(data, at, depth + 1)
    return pairs, read_varint(data, at + 1)[1]


def read_document(content):
    """Reads the whole file. It starts with the versions of Chrome's format and of V8's inside it."""
    at = 0
    while content[at:at + 1] == b"\xff":
        _, at = read_varint(content, at + 1)
        if content[at:at + 1] == TRAILER_TAG:
            at += 1 + TRAILER_BYTES
    return read_value(content, at)[0]


def find_records(value):
    """Returns every copy of every chat and project, however deep the app has put it.

    Returns None when there is no chat list, because then this is another file.
    """
    chats, projects, todo, has_list = [], [], [value], False
    while todo:
        value = todo.pop()
        if isinstance(value, dict):
            if CHAT_FIELDS <= value.keys():
                chats.append(value)
            elif PROJECT_FIELDS <= value.keys():
                projects.append(value)
            query = value.get("queryKey")
            has_list = has_list or isinstance(query, list) and CHAT_LIST_KEY in query
            todo.extend(value.values())
        elif isinstance(value, list):
            todo.extend(value)
    return (chats, projects) if has_list else None


def records_in(data):
    """Returns the chats and projects in one of the app's files, or None when it holds something else."""
    start = data.find(SNAPPY_MARK, 0, 16)
    if start < 0:
        return None
    try:
        content = decompress(data, start + len(SNAPPY_MARK))
    except (ValueError, IndexError):
        return None
    # A quick look first, because the other files are large. A chat can mention this name too.
    return find_records(read_document(content)) if CHAT_LIST_KEY.encode() in content else None


class ChatFile:
    """Finds the newest chat list. Files that did not change are not read again."""

    def __init__(self, blobs_dir=BLOBS_DIR):
        self._blobs_dir = blobs_dir
        self._last = None
        self._records = None
        self._without_list = set()

    def read(self):
        """Returns (chats, projects) and when the app wrote them. Raises ValueError when there is no chat list."""
        files = []
        for path in self._blobs_dir.glob("*/*/*"):
            try:
                status = path.stat()
            except FileNotFoundError:
                continue  # The app replaces these files all the time.
            files.append((status.st_mtime_ns, status.st_size, path))
        self._without_list.intersection_update(files)
        for version in sorted(files, reverse=True):
            if version in self._without_list:
                continue
            if version == self._last:
                return self._records, version[0] / NANOSECONDS
            try:
                data = version[2].read_bytes()
            except FileNotFoundError:
                continue
            records = records_in(data)
            if records is not None:
                self._last, self._records = version, records
                return self._records, version[0] / NANOSECONDS
            self._without_list.add(version)
        raise ValueError("no chat list")
