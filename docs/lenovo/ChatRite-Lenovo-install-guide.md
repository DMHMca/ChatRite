# ChatRite on the Lenovo: full description and how to repeat it on the second Lenovo

Written 5 December 2026 from the working setup. No keys, logs or dictated text are in this file.

## What is installed

Two programs, both set to use cloud services, both running with no window:

| Part | What it does | Runs with | Cloud service |
|---|---|---|---|
| ChatRite Dictate (`dictate.py`) | Voice typing into any window. Hotkey Ctrl+Alt+M, plus a round floating button. | Python 3.12 in its own venv, started hidden by a watchdog | Groq (speech to text). Key kept in Windows Credential Manager, target `ChatRite Groq`. |
| ChatRite (`cleanup.ahk`) | Fix wrong words (Ctrl+Shift+Space) and polish (Ctrl+Shift+Alt+Space, or say "polish", or tap the sparkle button). | AutoHotkey v2 | OpenRouter, model `anthropic/claude-haiku-5.5`. Key kept in Credential Manager, target `ChatRite OpenRouter`. |

The two find each other through the shared folder `%APPDATA%\ChatRite`. When you say "polish", Dictate drops a small file (`polish.now`) there and ChatRite picks it up.

Source: https://github.com/DMHMca/ChatRite, branch **surface** (not main). Cloned to `C:\ChatRite-src`. Nothing is pushed back to GitHub.

## Files on the machine

- `C:\ChatRiteLenovo\venv` : Python 3.12 virtual environment (sounddevice, numpy, pystray, pillow, keyboard, faster-whisper only; no NVIDIA packages).
- `C:\ChatRiteLenovo\app\dictate.py` : Dictate, with two local changes (below).
- `C:\ChatRiteLenovo\app\cleanup.ahk` : ChatRite, with one local change (below). This is only the source copy.
- `C:\ChatRiteLenovo\watchdog.ps1`, `start-dictate.vbs` : keep Dictate running, hidden.
- `C:\ChatRiteLenovo\dictate.ini`, `install-ini.bat`, `install-chatrite.bat` : set-up helpers.
- `%LOCALAPPDATA%\ChatRite\cleanup.ahk` : the copy of ChatRite that actually runs (it insists on running from there).
- `%APPDATA%\ChatRite\dictate.ini` and `settings.ini` : the two settings files.
- Startup folder: `ChatRite Dictate.lnk` (points at `start-dictate.vbs`) and `ChatRite.lnk` (made by ChatRite itself on first run).

## The local changes to the source (important)

1. `dictate.py`: `VERSION = 12` changed to `VERSION = 99`. Stops self-update replacing the file. The last line `# CHATRITE-DICTATE-END` must stay.
2. `cleanup.ahk`: `VERSION := 12` changed to `VERSION := 99`. Same reason. The last line `; CHATRITE-END` must stay.
3. `dictate.py`, function `build_prompt`: the two lines that add the previous words (`if previous:` / `parts.append(previous[-120:])`) were removed, with a comment. The small local model was echoing the previous words and duplicating text. With cloud speech this may be unnecessary, but it is in the working copy, so copy that file as it is.

## Settings

`%APPDATA%\ChatRite\dictate.ini`:

```
[dictate]
engine = cloud
hotkey = ctrl+alt+m
device = cpu
cpu_model = base.en
floating_button = yes
idle_timeout_s = 300
boost_quiet = yes
min_speech_ms = 120
```

`%APPDATA%\ChatRite\settings.ini`:

```
[Tidy]
Engine=cloud
Installed=1
```

(`Installed=1` is written by ChatRite itself the first time it runs. On a fresh machine, write only the first two lines.) `microphone` is not set: it uses the Windows default mic, which on this Lenovo is the USB microphone.

## Repeating it on the second Lenovo

The easiest route is to copy files from this machine, then run the steps below there. Copy these to the same place on the other machine, leaving the `venv` folder behind (a venv is tied to its own machine and must be rebuilt):

- `C:\ChatRiteLenovo\app\dictate.py`, `cleanup.ahk`
- `C:\ChatRiteLenovo\watchdog.ps1`, `start-dictate.vbs`, `dictate.ini`, `install-ini.bat`, `install-chatrite.bat`

Do not copy any key, log file or `dictionary.csv`.

### Step 1. Python 3.12 and AutoHotkey v2

```powershell
winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
```

```powershell
winget install -e --id AutoHotkey.AutoHotkey --silent --accept-package-agreements --accept-source-agreements
```

AutoHotkey installs per user, to `%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe`.

### Step 2. The Dictate venv

```powershell
py -3.12 -m venv C:\ChatRiteLenovo\venv
```

```powershell
C:\ChatRiteLenovo\venv\Scripts\python.exe -m pip install sounddevice numpy pystray pillow keyboard faster-whisper
```

### Step 3. Settings and ChatRite

Run `C:\ChatRiteLenovo\install-ini.bat` and `C:\ChatRiteLenovo\install-chatrite.bat` by double-clicking them (or, if Claude Desktop is doing it, launch them through `explorer.exe`; see the note below). The first puts `dictate.ini` in the real `%APPDATA%\ChatRite`. The second copies `cleanup.ahk` to `%LOCALAPPDATA%\ChatRite`, writes `settings.ini` with `Engine=cloud`, and starts ChatRite, which adds its own Startup shortcut.

### Step 4. Start Dictate and make its Startup shortcut

Double-click `C:\ChatRiteLenovo\start-dictate.vbs`. Then, for start at login, create a shortcut to that same file in the folder opened by pressing Win+R and typing `shell:startup`, named `ChatRite Dictate`.

### Step 5. Keys (the owner types these in, never into chat)

1. Dictate shows a small grey box, "ChatRite Dictate: cloud speech". Paste the Groq key (starts `gsk_`) and press Save. Keys come from https://console.groq.com/keys. If the box closes without a key Dictate falls back to the slow local model, and the box returns at the next start.
2. Right-click the ChatRite tray icon (by the clock, maybe under the "^" arrow), choose "Cloud engine: enter or change my OpenRouter key...", paste the key (starts `sk-or-`) and press OK. Keys come from https://openrouter.ai/keys, and the account needs a little credit.

Use the same two keys or make new ones. Either is fine.

### Step 6. Check it

- Log: `%APPDATA%\ChatRite\dictate-log.txt` should show "a Groq key was saved", "model ready on the cloud engine", then "phrase ... to recognise" lines (about 0.45 s each here), and no "cloud engine failed" lines.
- Press Ctrl+Alt+M (two rising beeps), say a sentence, and it types.
- Polish log: `%APPDATA%\ChatRite\tidy-log.txt`.

## What works and what does not (honest status)

- **Dictation, cloud engine:** tested on this Lenovo, typing into local windows. About 0.45 seconds to recognise each phrase, no failures. Good accuracy.
- **Fix words and polish:** work on ordinary short and medium text (2 to 4 seconds each). But:
  - ChatRite refuses a polish if the model changes too many words ("polish refused: kept 17 of 23 words"). It then leaves your text alone. That is a safety check working, not a fault.
  - A very long text (about 800 words) failed: the model's answer was cut off at its length limit. Polish a paragraph or two at a time.
  - When the cloud fails, ChatRite tries the local model (Ollama), which is not installed here, so you see "could not reach Ollama". Harmless.
- **Typing into Chrome Remote Desktop windows from the Lenovo:** not tested. Dictate has an automatic mode for it, but it was never tried here.
- **Sparkle button and spoken "polish":** wired up, but only the polish behaviour itself appears in the logs.

## Gotchas

- **Claude Desktop is an MSIX app.** Commands it runs may see a private copy of `%APPDATA%` and `%LOCALAPPDATA%`. Files written from it may not land in the real folders. Launch the `.bat` files through `explorer.exe` (`Start-Process explorer.exe 'C:\ChatRiteLenovo\install-chatrite.bat'`) so they run normally.
- **Two floating buttons** (one from each machine) are easy to confuse if both screens share a remote session. Make one a different size with `button_size` in `dictate.ini`, or turn one off with `floating_button = no`.
- **Version 99 means no automatic updates** for either program. That is deliberate, so the surface branch changes are not overwritten.
- Never put keys, logs or dictated text into the GitHub repository (it is public).

## Not done on purpose

No push to GitHub, no change to main, no release, no Ollama, no NPU parts. This guide was not run end to end on a fresh machine, so expect to fix small things on the first install.
