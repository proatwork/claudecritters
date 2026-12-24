# ClaudeCritters

[![A row of small round creatures, one for each Claude Code session. One is waving and asks: Can I run the tests?](art/banner.svg)](https://www.youtube.com/watch?v=YiHOrqmGc98)

[▶ Watch the demo](https://www.youtube.com/watch?v=YiHOrqmGc98)

Turns an Android phone into a small dashboard for Claude Code on your Mac. It shows your conversations and plan limits, and lets you answer Claude's permission prompts from the phone.

**Unofficial.** This project is not made or endorsed by Anthropic. It relies on parts of Claude Code and the Claude app that are not documented, so an update of those can break it.

![Three screens of the phone app: a session that needs approval, one that needs an answer, and one that is done](art/screens.png)

## What you need

- A Mac with macOS 15 or later, Apple's command line tools and Claude Code
- A phone with Android 9 or later, on the same Wi-Fi

## Install

Follow [MANUAL.md](MANUAL.md), or tell your coding agent: "Set up ClaudeCritters by following MANUAL.md". You can download the apps from this repository's Releases page or build them yourself, which needs Xcode and the Android SDK.

The Mac app is not notarized by Apple, so macOS blocks the first start of a downloaded copy until you allow it.

## What it can access

- **It reads** your Claude Code sessions and transcripts, the Claude app's local data and logs, and your plan limits. It also checks which app is in front and how long the keyboard and mouse have been idle, to tell whether you have seen a finished reply.
- **It sends** this to the paired phone: the names of conversations, chats, projects and folders, what Claude is doing (such as file names and searches), short excerpts, your limits, and everything a permission prompt asks for, including file contents. It goes over your local network, encrypted. The project has no server of its own.
- **The phone can** approve or deny Claude's permission prompts, once you add the optional hook, and open a conversation on the Mac. Whoever holds the unlocked phone can do that too.

The phone pairs with a PIN, and from then on trusts only your Mac's certificate.

## License

[MIT](LICENSE). The Grandstander font has [its own license](android/app/src/main/assets/licenses/grandstander-OFL.txt).
