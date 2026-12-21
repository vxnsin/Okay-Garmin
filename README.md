<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/wordmark-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/wordmark-light.svg">
  <img src="assets/wordmark-dark.svg" alt="Okay-Garmin" width="460">
</picture>

<br><br>

**Say "Okay Garmin", then tell your PC what to do.**
<br>
Voice control for Windows that runs on your own machine and needs no account or API key.

[![Release](https://img.shields.io/github/v/release/vxnsin/Okay-Garmin?style=flat-square&color=2f7bff&labelColor=000000)](https://github.com/vxnsin/Okay-Garmin/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/vxnsin/Okay-Garmin/total?style=flat-square&color=2f7bff&labelColor=000000)](https://github.com/vxnsin/Okay-Garmin/releases)
![Windows](https://img.shields.io/badge/windows-10%20%2F%2011-ffffff?style=flat-square&labelColor=000000)
![Offline](https://img.shields.io/badge/speech-offline-ffffff?style=flat-square&labelColor=000000)

</div>

```
"Okay Garmin, nächster Song"        →  skips the track, in any player
"Okay Garmin, timer 10 Minuten"     →  rings and says so when it's done
"Okay Garmin, öffne Discord"        →  finds it in the Start menu and opens it
"Okay Garmin, google Wetter Berlin" →  opens the search in your browser
"Okay Garmin, wie spät ist es"      →  answers out loud
```

You can say it in one breath or pause after the wake word and then give the command.

## Install

Download **`Okay-Garmin-Setup-x.y.z.exe`** from the [latest release](https://github.com/vxnsin/Okay-Garmin/releases/latest) and run it.

The setup is the project's own. It installs per user, so it never asks for administrator rights, and it lets you choose German or English, autostart and a desktop shortcut. Updates come from inside the app: it downloads the new setup, checks its SHA-256 against the release, and installs it in place. Uninstall from Windows' *Apps* list or from *System* in the app, with the option to keep your settings.

> **The first start downloads about 190 MB of speech models**, once, into `%APPDATA%\Okay-Garmin\models`: `vosk-model-small` (~45 MB) and `faster-whisper base` (~145 MB). After that nothing needs the internet.

## What it understands

A fresh install comes with 37 commands in German or English. Each one is just a phrase plus an action, so you can rename, delete or add your own in the *Commands* tab.

| Kind | Examples |
|---|---|
| Answers | time, date |
| Timers | „timer 5 Minuten“, „timer eine halbe Stunde“, „timer stoppen“ |
| Programs | „öffne {}“ searches the Start menu and installed Store apps |
| Web | „google {}“, „youtube {}“, or any URL with a `{}` in it |
| Typing | „schreib {}“ types the text into the focused window |
| Volume & media | louder, quieter, „lautstärke 30“, mute, play/pause, next, previous |
| Windows | lock, screenshot, snipping tool, show desktop, task manager, minimise, maximise, snap left/right, switch window, close window (off by default) |
| System | shutdown with a 60 s grace period (off until you enable it), cancel shutdown; sleep, restart, log off and emptying the recycle bin as actions |
| Spotify | play a song, album or playlist by name, queue, like, shuffle, repeat, what's playing |
| Your own | hotkeys, files, folders, programs, shell commands |

`{}` in a phrase leaves a gap for free text: „spiel {}“ turns „spiel Tocotronic“ into a Spotify search for Tocotronic.

To check a sentence before saying it, type it into *Try a command* on the overview page. It shows which command would run and with what score.

The wake word is fixed. The project is built around saying "Okay Garmin", so there is no setting for it.

## How it works

```
microphone ─┬─→ Vosk listens for "okay"                   always on, very cheap
            │        └─ candidate
            └─→ keep recording, 2 s of audio from before it included
                     └─→ faster-whisper base, int8, on the CPU
                              ├─ was it really "Okay Garmin"?  fuzzy check, else drop it
                              └─→ match the rest against your commands
                                       └─→ run it, show it in the HUD, answer if asked to
```

Vosk's small models don't know the word "garmin", so Vosk only waits for "okay". Whisper knows the word but is too heavy to run all day, so it only runs after Vosk hears a candidate and makes the final decision. A plain "okay, dann..." in conversation gets transcribed and dropped.

## Spotify

Media keys work with any player and need nothing. Playing a specific song by name needs a Spotify connection:

1. Create an app in the [Spotify developer dashboard](https://developer.spotify.com/dashboard).
2. Add `http://127.0.0.1:8888/callback` as a redirect URI.
3. Paste the client ID under **Music** and press **Connect**.

Authorisation uses PKCE, so no client secret is stored. Tokens live in `%APPDATA%\Okay-Garmin\spotify.json`, apart from `config.json`, which keeps the settings file safe to attach to a bug report. Starting playback through the API requires **Spotify Premium** and a running Spotify client.

## Where things live

| | |
|---|---|
| Program | `%LOCALAPPDATA%\Programs\Okay-Garmin` |
| Settings | `%APPDATA%\Okay-Garmin\config.json` |
| Logs | `%APPDATA%\Okay-Garmin\logs` |
| Models | `%APPDATA%\Okay-Garmin\models` |

## Troubleshooting

**It doesn't react.** Check the microphone under *Voice* and watch the level meter on the overview while you talk. `uv run python scripts/try_stt.py` shows the same on the console.

**It hears something else.** The overview keeps the last recognitions with their scores. Add what it actually heard as an alternative wording, or lower the match threshold.

**It fires on its own.** Raise the match threshold or the pause between activations, or switch the wake word off and use push-to-talk.

**Spotify says `premium-required` or `no-active-device`.** The playback API needs Premium and an open Spotify client. The media-key commands don't.

## Building from source

Needs [uv](https://docs.astral.sh/uv/). No system Python required.

```powershell
git clone https://github.com/vxnsin/Okay-Garmin.git
cd Okay-Garmin
uv sync --extra build

uv run python -m okay_garmin --settings   # run it
uv run python scripts/try_stt.py          # recognition only, on the console
uv run python scripts/check_i18n.py       # check translations
uv run python scripts/make_brand.py       # redraw icon and wordmark

.\build.ps1                               # app, uninstaller, setup and latest.json
```

`build.ps1` builds the app as a folder, puts `uninstall.exe` next to it, packs the folder into the setup and writes `latest.json` with the setup's SHA-256. On a `v*` tag, [`release.yml`](.github/workflows/release.yml) runs the same script and attaches both files to the release.

## Author

A project by **Vensin** · [vensin.dev](https://vensin.dev)

Based on the idea from [this video](https://www.youtube.com/embed/QeX0wYlnUt0).
