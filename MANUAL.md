# ClaudeCritters

Shows your Claude Code conversations and plan limits on an Android phone, and lets you answer Claude's permission prompts from there. A menu bar app on the Mac serves the phone over Wi-Fi.

You can give this file to a coding agent: "Set up ClaudeCritters by following MANUAL.md".

## For agents

- Do the steps in order. A step is done when its **Done when** line holds. If it does not, look in [Problems](#problems).
- Steps marked **Person** need the user's own hands or eyes. Tell them exactly what to do, then wait for their answer.
- The macOS security approval in step 3 is the user's decision. Leave it to them, and leave the app's quarantine attribute in place.
- Ask before changing `~/.claude/settings.json` (step 6), and show the change.
- The PIN and everything in the data folder are secrets. Let the user read the PIN from the menu.

## Set up

There are two routes. Steps 2 and 4 differ between them, the rest is the same.

- **Download:** get `ClaudeCritters-mac.zip` and `ClaudeCritters-android.apk` from the project's Releases page on GitHub, or from the package somebody sent you. Run the commands from the folder that holds them.
- **Build:** get the source and run the commands from its top folder, the one with `mac` and `android` in it. This needs Xcode, and for the phone app also Java 17 and the Android SDK, see [Build from source](#build-from-source).

Agents: ask the user which route they want, unless they said so.

### 1. Check the Mac

```bash
sw_vers -productVersion
xcode-select -p
zsh -lic 'command -v claude'
```

- macOS 15 or later is required.
- If `xcode-select` prints an error, run `xcode-select --install`. **Person:** finish the installer that opens.
- The build route needs all of Xcode, not only the command line tools. If `xcode-select -p` prints `/Library/Developer/CommandLineTools`, install Xcode from the App Store and open it once. **Person:** then run `sudo xcode-select -s /Applications/Xcode.app`.
- If `claude` is not found, install Claude Code and sign in first.

**Done when** the version is 15 or later and the other two commands each print a path, on the build route one inside Xcode for `xcode-select`.

### 2. Install the Mac app

If `/Applications/ClaudeCritters.app` exists already, quit it from its menu and ask the user before replacing it.

Download route:

```bash
ditto -x -k ClaudeCritters-mac.zip /Applications
```

Build route:

```bash
mac/build.sh
ditto mac/build/ClaudeCritters.app /Applications/ClaudeCritters.app
```

Both:

```bash
codesign --verify --deep --strict /Applications/ClaudeCritters.app && echo valid
```

**Done when** the last command prints `valid`.

### 3. Open it

```bash
open /Applications/ClaudeCritters.app
```

**Person:** macOS blocks the first start of a downloaded app, because it is not notarized by Apple. One that you built yourself should just open. If you trust whoever sent it, go to System Settings → Privacy & Security, click Open Anyway, and confirm. If macOS asks whether it may accept incoming connections, allow it, or the phone cannot connect.

```bash
lsof -nP -iTCP:4870 -sTCP:LISTEN
```

**Done when** that lists a Python process and the critter is in the menu bar.

### 4. Install the phone app

Android 9 or later is required. On the build route, make the APK first:

```bash
(cd android && ./gradlew assembleRelease)
cp android/app/build/outputs/apk/release/app-release.apk ClaudeCritters-android.apk
```

Then either:

- **Person:** send `ClaudeCritters-android.apk` to the phone, open it there, and allow installing from that source.
- Or, with USB debugging on and the phone connected: `adb install -r ClaudeCritters-android.apk`

**Done when** the app opens on the phone and says "Enter your PIN".

### 5. Pair the phone

**Person:** put the phone on the same Wi-Fi as the Mac. Click the critter in the Mac's menu bar to see the address and PIN. On the phone, tap the text under "Enter your PIN", type both, and tap Save.

**Done when** the phone shows conversations, "Nothing needs you" or "No recent conversations".

### 6. Answer prompts from the phone (optional)

This adds a hook to Claude Code's settings. It keeps what is there, saves a backup, and changes nothing when the hook is there already.

```bash
settings="$HOME/.claude/settings.json"
hook='/usr/bin/python3 -B /Applications/ClaudeCritters.app/Contents/Resources/server/ask_phone.py --data-dir "$HOME/Library/Application Support/ClaudeCritters"'
mkdir -p "$HOME/.claude"
[ -s "$settings" ] || echo '{}' > "$settings"
[ -e "$settings.before-claudecritters" ] || cp "$settings" "$settings.before-claudecritters"
updated="$(jq --arg hook "$hook" '
  if any(.hooks.PermissionRequest[]?.hooks[]?; (.command // "") | contains("ask_phone.py")) then .
  else .hooks.PermissionRequest += [{hooks: [{type: "command", command: $hook, timeout: 3600}]}] end
' "$settings")" && printf '%s\n' "$updated" > "$settings"
jq .hooks.PermissionRequest "$settings"
```

Then, in a new Claude Code session, ask Claude for something it needs permission for.

**Done when** the prompt shows up on the phone, and **Person:** tapping Allow there lets Claude go on.

### 7. Let the phone sleep and wake with the Mac (optional)

While the app is open, the screen stays on as long as the Mac answers. When the Mac goes away, the phone turns its screen off, and turns it on again by itself when the Mac is back.

**Person:** in the phone's settings:

- Set the screen lock to None. With a lock screen, the phone may wake to that instead of the dashboard. Anybody who picks up the phone can then use it, so this suits a spare phone best.
- Set the screen timeout to 15 seconds, which works best. The phone turns off that long after the app notices that the Mac is gone.
- On Android 15 or later, allow "Turn screen on" when the app asks for it.

Auto-wake was tested on Android versions before 14. It may behave differently on newer ones.

**Done when** the phone's screen goes off within about a minute of the Mac going to sleep, and comes back on after the Mac wakes.

## Problems

The log is behind Show Log in the menu, or at `~/Library/Application Support/ClaudeCritters/server.log`.

| What you see | What to do |
|---|---|
| Menu: "Needs Apple's command line tools" | `xcode-select --install`. The app notices by itself afterwards. |
| Menu: "Port 4870 is used by another program" | Choose another port, see [Settings](#settings). |
| Phone: "Can't reach your Mac" | Check that the Mac is awake, that both are on the same Wi-Fi, and that the address still matches the menu. The Mac's address can change; tap the text on the phone to correct it. Guest Wi-Fi often keeps devices apart. |
| Phone: "Can't see conversations", or the log says "Cannot find Claude Code" | Set `claudePath`, see [Settings](#settings). |
| Phone: "Too many tries" | Restart Server in the menu, then try again. |
| Prompts do not reach the phone | Check that the hook's `--data-dir` and `--port` match the app's settings. Questions and plans from Claude, and very long prompts such as a large new file, can only be answered on the Mac. |

## Settings

Most are in the menu. These are not. Quit and reopen the app after a change.

```bash
defaults write dev.claudeboard.server claudePath "/path/to/claude"
defaults write dev.claudeboard.server port -int 4871
defaults write dev.claudeboard.server dataDir "/path/to/folder"
```

With another `port` or `dataDir`, also change the hook from step 6: add `--port 4871`, or change its `--data-dir`. With another port, change the address on the phone too. A new `dataDir` means pairing the phone again.

## Remove

Quit the app, delete `/Applications/ClaudeCritters.app` and `~/Library/Application Support/ClaudeCritters`, remove the `ask_phone.py` entry from `~/.claude/settings.json`, and uninstall the phone app.

## Build from source

Run these from the source folder: `source/` in the package you received, or the project itself.

| Command | What it does | Needs |
|---|---|---|
| `mac/build.sh` | Builds `mac/build/ClaudeCritters.app` and a zip of it | Xcode |
| `cd android && ./gradlew assembleRelease` | Builds `android/app/build/outputs/apk/release/app-release.apk` | Java 17, Android SDK 35, `ANDROID_HOME` set, usually to `~/Library/Android/sdk` |
| `cd server && /usr/bin/python3 -m unittest test_claudeboard` | Tests the server | macOS 15 |
| `./pack.sh` | Builds both apps and packs them with the source and this manual into `build/ClaudeCritters-share.zip`. Also leaves the two apps in `build/`, named as on the Releases page | All of the above |

An APK that you build is signed with your computer's own debug key, `~/.android/debug.keystore`. Android only updates an app with one signed by the same key. To switch between a downloaded APK and your own, or to one from another computer, uninstall the app first, then pair again.
