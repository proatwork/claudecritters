#!/usr/bin/env python3
"""Claude Code PermissionRequest hook: offers the prompt to the phone and waits for its answer.

Claude Code shows its own prompt meanwhile and stops this script when that is answered first.
Whatever goes wrong here, it prints nothing, which leaves the decision to the prompt on the Mac.
"""

import argparse
import http.client
import json
import sys
import time
import urllib.request
from pathlib import Path

from permissions import ALLOW, DENY, HOOK_KEY, HOOK_POLL_SECONDS, derive_key
from server import ACCESS_CODE_FILE_NAME, DATA_DIR, DEFAULT_PORT, HOOK_KEY_HEADER, PERMISSIONS_PATH

REQUEST_TIMEOUT_SECONDS = 3
DENIED_MESSAGE = "The user denied this from their phone."
# The Mac's proxy settings must not apply to a request to the Mac itself.
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(url, key, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=body, headers={HOOK_KEY_HEADER: key})
    with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return json.loads(response.read())


def wait_for_decision(base_url, key, hook_input):
    request = {name: hook_input[name] for name in ("session_id", "cwd", "tool_name", "tool_input")}
    request_id = call(base_url, key, request)["id"]
    while True:
        decision = call(f"{base_url}/{request_id}", key)["decision"]
        if decision:
            return decision
        time.sleep(HOOK_POLL_SECONDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    try:
        args = parser.parse_args()
    except SystemExit:  # Its exit status could count as an answer.
        return
    try:
        key = derive_key((args.data_dir / ACCESS_CODE_FILE_NAME).read_text().strip(), HOOK_KEY)
        decision = wait_for_decision(f"http://127.0.0.1:{args.port}{PERMISSIONS_PATH}", key, json.load(sys.stdin))
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return
    if decision == ALLOW:
        answer = {"behavior": ALLOW}
    elif decision == DENY:
        answer = {"behavior": DENY, "message": DENIED_MESSAGE}
    else:
        return
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": answer}}))


if __name__ == "__main__":
    main()
