# ChatRite: project brief for Claude Code

`HANDOVER.md` holds the history, decisions, current state and next steps. Read the section you need rather than all of it.

## The owner and how to work with him

- Not a programmer, but technically and strategically expert. Explain code and tool terms; do not simplify the reasoning.
- British English. Be terse. When something is finished, say so in a line. Beyond that, say only what he needs to know, decide or do, including anything that failed, was not checked or carries a risk.
- Do the work yourself wherever your tools allow, including in the browser. Hand him only what you cannot or must not do.
- When he must act, give one simple step, then stop. He usually replies with a screenshot; check it, then give the next. Put anything to copy in its own block, and give web addresses as clickable links.
- Major work, or anything hard to undo: agree the goals, structure, pitfalls and plan with him first. Quick jobs: state the approach and main pitfall in a line or two, then get on with it.
- If an attempt fails, find out why before trying again.
- Use a tested script, not a model, for anything that must be repeatable.
- He dictates, so messages can be garbled. If a request is ambiguous, say what you understand and wait for a yes.
- Never remove or rename something he has not clearly asked you to.
- Never ask him to paste secrets into chat.
- API keys go in through the tool's own dialog or Windows Credential Manager.
- Get something operational and let real use be the test. No elaborate test suites.
- Tray icons use grey, blue and amber (no red or green), a deliberate design choice: keep it.
- The name is **ChatRite**.
- This repository is public. Never put personal details, keys, logs or dictated text in it.

## What this project is

Local dictation tools for Windows, running on his RTX 4080 laptop:

- `cleanup/cleanup.ahk`: ChatRite, AutoHotkey v2. Ctrl+Shift+Space fixes wrong words in selected text; Ctrl+Shift+Alt+Space polishes punctuation and capitals. Talks to Ollama at `http://127.0.0.1:11434`. Installs and starts Dictate. Self-updating.
- `dictate/dictate.py`: ChatRite Dictate, Python. Always-listening voice typing with Whisper `large-v3-turbo` on the GPU, typed into any window. Spoken commands: new line, new paragraph, stop dictation, polish, and spoken punctuation. Self-updating.
- Ollama runs `qwen2.5:7b` (upgrade: `qwen2.5:14b`).

A second machine, a Surface Pro 11 (ARM, no NVIDIA), is separate work: see `SURFACE.md`, and use the `surface` branch, never `main`.

## Files

See the file map in `HANDOVER.md` section 5. Pure logic is tested with `python tests/dict_test.py` (25 checks). Everything touching AutoHotkey, the microphone, the GPU, the clipboard, SendInput and the tray can only be run on Windows. If you are on Windows, run it; if not, say it is untested.

## Releasing (the programs update themselves from GitHub Pages)

- ChatRite: raise `VERSION := n` in `cleanup/cleanup.ahk` (keep it at the start of its line), keep the last line `; CHATRITE-END`, put the same number in `cleanup/version.txt`, update the `cleanup.ahk?v=n` link in `cleanup/index.html`.
- Dictate: raise `VERSION = n` in `dictate/dictate.py`, keep the last line `# CHATRITE-DICTATE-END`, put the same number in `dictate/version.txt`.
- Push to the main branch. GitHub Pages can take up to ten minutes; the `version.txt` address shows when it is live. Installed copies check at start and every six hours, or from the tray ("Check for updates now"): update ChatRite first, then Dictate.
- The updaters run whatever is published, so keep the repository's write access tight.
- Give the owner a clickable link for the update check and say what he should see.

## Rules for the code

- Keep the update markers and version lines intact, or self-update stops working.
- AutoHotkey v2 pitfalls: `" ;"` inside a string is a comment; wrap `cmd /c "..."` in an extra pair of quotes when the first token is quoted; do not use implicit concatenation like `var (expr)`; check for local variables shadowing global function names.
- Dictate must never press plain Enter for "new line" (use Shift+Enter) because that sends chat messages.
- Never log the user's text. Logs hold timings and events only.
- Nothing may leave the PC except Ollama on 127.0.0.1, GitHub Pages update checks, and one-off model downloads.
- Allow every hotkey to be changed in `dictate.ini`. Claude's desktop app owns Ctrl+Alt+Space.

## Current state

See `HANDOVER.md` sections 4 (state) and 11 (next steps). The version numbers are in `cleanup/version.txt` and `dictate/version.txt`.
