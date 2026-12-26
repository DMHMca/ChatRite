"""ChatRite Dictate: switch it on once and it keeps listening, typing what you say into whichever window has focus.

Runs on your own PC (Whisper on the graphics card). Nothing is sent anywhere except the one-off model download
and a check for updates on GitHub Pages. Hotkey (default Ctrl+Alt+M) switches listening on and off.
"""
VERSION = 12

import os
import json
import re
import sys
import time
import queue
import base64
import socket
import ssl
import struct
import threading
import csv
import io
import shutil
import configparser
import subprocess
import urllib.request
import urllib.error
from collections import deque

APP = "ChatRite"
DATA = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP)
INSTALL = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP, "dictate")
UPDATE_URL = "https://dmhmca.github.io/ChatRite/dictate/"
INI = os.path.join(DATA, "dictate.ini")
VOCAB = os.path.join(DATA, "vocabulary.txt")
DICT_LOCAL = os.path.join(DATA, "dictionary.csv")        # this PC's copy of the shared dictionary
DICT_BASE = os.path.join(DATA, "dictionary.synced")      # what the two copies agreed on last time
LOG = os.path.join(DATA, "dictate-log.txt")
RATE = 16000
BLOCK = 320  # 20 ms

DEFAULTS = {
    "hotkey": "ctrl+alt+m",
    "model": "large-v3-turbo",
    "silence_ms": "600",       # a pause this long ends a phrase
    "min_speech_ms": "300",    # a sound with less speech than this is ignored (lower it if short words go missing)
    "idle_timeout_s": "90",    # switch off after this long without speech (0 = never)
    "threshold": "0",          # 0 = work it out from the room noise
    "microphone": "",          # part of a device name; empty = Windows default
    "beeps": "yes",
    "auto_stops": "no",        # yes = let Whisper put a full stop or comma at every pause
    "polish_wait_s": "5",      # after you say "polish", wait this long before typing again
    "smart_stops": "no",      # yes =the local model decides, from the grammar, where a sentence ends
    "stops_model": "",         # empty = the model ChatRite uses (settings.ini), else qwen2.5:7b
    "device": "auto",          # auto = graphics card if it works, else processor; cpu = processor only
    "cpu_model": "base.en",    # the model used on the processor (small.en is more accurate but about 5x slower)
    "model_folder": "",        # where speech models are stored; empty = the Windows default (on C)
    "boost_quiet": "no",       # yes = raise quiet speech to a good level before recognising it
    "floating_button": "no",   # yes = a round on-screen button that starts and stops listening (for tablet mode)
    "button_size": "96",       # size of that button in pixels
    "typing": "auto",          # auto = key presses, but paste into the remote windows named below; keys = always key presses; paste = always paste
    "remote_typing": "scan",   # in the remote windows named below: scan = real key presses (default), paste = through the clipboard
    "paste_windows": "chrome remote desktop,remote desktop connection,anydesk,teamviewer,vnc viewer,parsec",   # window titles (or part of a title, such as a host name) that need pasting
    "paste_keys": "ctrl+v",    # the paste keys the remote machine understands (a Mac may need another combination)
    "paste_before_ms": "350",  # wait after filling the clipboard, so a remote tool can carry it across
    "paste_after_ms": "450",   # wait after pasting, before the clipboard is put back as it was
    "engine": "default",      # default = graphics card or processor; npu = the Snapdragon NPU (Surface Pro; needs npu_folder); cloud = Groq, soniox = Soniox (both send each phrase's audio over the internet; each needs its own key)
    "cloud_model": "whisper-large-v3-turbo",
    "soniox_model": "stt-rt-v6",   # the Soniox real-time model (engine = soniox)
    "soniox_streaming": "yes",   # yes = send the sound to Soniox while you speak (fast); no = send each phrase when it ends
    "local_fallback": "yes",   # yes = when the cloud engine fails (limit reached, no internet), that phrase is recognised on this PC instead
    "select_all": "page",     # what the spoken "select all" does: page = Ctrl+A (works on web pages too); field = only inside the text box
    "screenshot": "snip",    # what the spoken "screenshot" does: snip = open the Snipping Tool; printscreen = press the Print Screen key
    "npu_model": "",           # base or small: which NPU model in that folder to use (small is slower, more accurate)
    "kvm_usb": "",           # opt in: USB hardware ID of the switched mic, also set microphone by name
    "npu_folder": "",        # the folder holding the NPU helper's own Python, the helper and its model (see surface/)
    "shared_dictionary": "",   # full path of dictionary.csv in a synced folder (Google Drive); empty = look for a ChatRite folder in My Drive
}


def log(msg):
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def load_settings():
    cp = configparser.ConfigParser()
    cp.read_dict({"dictate": DEFAULTS})
    try:
        cp.read(INI, encoding="utf-8")
    except Exception:
        pass
    if not os.path.exists(INI):
        try:
            os.makedirs(DATA, exist_ok=True)
            with open(INI, "w", encoding="utf-8") as f:
                f.write("[dictate]\n" + "".join("%s = %s\n" % kv for kv in DEFAULTS.items()))
        except Exception:
            pass
    return cp["dictate"]


# ---------------------------------------------------------------- pure logic (tested without a PC)
def load_vocab(path=VOCAB):
    """Names, one per line, and 'heard => meant' pairs (we keep the 'meant' word)."""
    names = []
    try:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line[0] in ";#":
                    continue
                if "=>" in line:
                    line = line.split("=>")[-1].strip()
                if line and line not in names:
                    names.append(line)
    except Exception:
        pass
    return names


# --- the personal dictionary: "heard,meant" lines (the same file format Voice In exports), shared between PCs
def parse_dictionary(text):
    """All entries as {heard (lower case): meant}. Entries like <enter> are kept so they survive a sync."""
    d = {}
    try:
        for row in csv.reader(io.StringIO(text.lstrip("﻿"))):
            if len(row) < 2:
                continue
            heard = re.sub(r"\s+", " ", row[0].strip().lower()).strip(" .,")
            meant = ",".join(row[1:]).strip() if len(row) > 2 else row[1].strip()
            if heard and meant:
                d[heard] = meant
    except Exception:
        pass
    return d


def write_dictionary_text(d):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for k in sorted(d):
        w.writerow([k, d[k]])
    return buf.getvalue()


def read_dictionary(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return parse_dictionary(f.read())
    except Exception:
        return {}


def write_dictionary(path, d):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(write_dictionary_text(d))


def merge_three(base, local, shared, shared_newer=True):
    """Merge two copies of the dictionary that both started from base. A change on one side wins over no change
    on the other (so a deletion travels too); if both changed the same word, the newer copy wins."""
    out = {}
    for k in set(base) | set(local) | set(shared):
        b, l, s = base.get(k), local.get(k), shared.get(k)
        if l == s:
            r = l
        elif l == b:
            r = s
        elif s == b:
            r = l
        elif l is None or s is None:
            r = l if s is None else s
        else:
            r = s if shared_newer else l
        if r is not None:
            out[k] = r
    return out


def find_shared_dictionary(setting):
    setting = (setting or "").strip()
    if setting:
        return setting
    cands = []
    for letter in "GHIJKLMNOPQRSTUVWXYZ":
        cands.append(letter + ":\\My Drive\\ChatRite")
    home = os.path.expanduser("~")
    cands += [os.path.join(home, "My Drive", "ChatRite"), os.path.join(home, "Google Drive", "My Drive", "ChatRite"),
              os.path.join(home, "Google Drive", "ChatRite")]
    for c in cands:
        if os.path.isdir(c):
            return os.path.join(c, "dictionary.csv")
    return ""


def sync_dictionary(local, shared, base_path):
    """Brings this PC's copy and the shared copy together. Returns 'local only', 'unavailable' or 'synced'."""
    if not shared:
        return "local only"
    if not os.path.isdir(os.path.dirname(shared)):
        return "unavailable"
    l, s, b = read_dictionary(local), read_dictionary(shared), read_dictionary(base_path)
    try:
        newer = os.path.getmtime(shared) >= os.path.getmtime(local) if os.path.exists(shared) and os.path.exists(local) else True
    except Exception:
        newer = True
    m = merge_three(b, l, s, newer)
    if m != l or not os.path.exists(local):
        write_dictionary(local, m)
    if m != s or not os.path.exists(shared):
        write_dictionary(shared, m)
    if m != b:
        write_dictionary(base_path, m)
    return "synced"


def active_entries(d):
    """The entries that can be applied by this program (not the <enter>, <capitalize>, <case:...> commands)."""
    return {k: v for k, v in d.items() if not re.fullmatch(r"<[^<>]*>", v.strip()) and k != v.strip()}


def command_entries(d):
    """The Voice In style commands in the dictionary: {spoken phrase: (kind, value)}.
    <capitalize> capitalises the next word, <case:upper|default|sentence> sets the letter case. <enter> entries are
    deliberately NOT turned into a plain Enter press (it sends chat messages): say "press enter" for that."""
    out = {}
    for k, v in d.items():
        v = v.strip().lower()
        key = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", k.lower())).strip()
        if not key:
            continue
        if v == "<capitalize>":
            out[key] = ("caps", 0)
        elif v in ("<case:upper>", "<case:default>", "<case:sentence>"):
            out[key] = ("case", v[6:-1])
    return out


def compile_dictionary(d):
    """One pass over the text, longest spoken phrase first, so a replacement is never replaced again."""
    entries = active_entries(d)
    if not entries:
        return None
    keys = sorted(entries, key=len, reverse=True)
    def spoken(k):
        # a short abbreviation may come out as "P.E.", "P E" or "p-e" as well as "PE"
        if re.fullmatch(r"[a-z]{2,3}", k):
            return r"(?:[.-]\s*|\s+)?".join(re.escape(c) for c in k)
        return r"\s+".join(re.escape(w) for w in k.split())
    alt = "|".join(spoken(k) for k in keys)
    rx = re.compile(r"(?P<pre>\s*)(?<![A-Za-z0-9'])(?P<num>\d{1,2})?(?P<w>" + alt + r")(?![A-Za-z0-9'])(?P<post>[.,]?)(?P<sp>\s*)", re.I)
    return rx, entries


def apply_dictionary(compiled, text):
    if not compiled or not text:
        return text
    rx, entries = compiled

    def fix(m):
        meant = entries.get(re.sub(r"\s+", " ", m.group("w").lower()))
        if meant is None:
            meant = entries.get(re.sub(r"[^a-z]", "", m.group("w").lower()))   # "P.E." is the entry "pe"
        if meant is None:
            return m.group(0)
        pre, post, sp = m.group("pre"), m.group("post"), m.group("sp")
        if m.group("num"):   # "3PE" is "3" and then "PE" run together
            if not re.fullmatch(r"[a-z]{2,3}", re.sub(r"[^a-z]", "", m.group("w").lower())) or not meant[0].isalnum():
                return m.group(0)
            pre = pre + m.group("num") + " "
        if post and meant.rstrip()[-1:] in ".,!?":
            post = ""   # the entry already ends with its own stop
        if not re.search(r"[A-Za-z0-9]", meant):   # a spoken mark such as comma, colon, dash or slash
            if meant in ("-", "/"):
                return meant                          # joins the words either side
            return meant + sp                         # sits against the word before it and takes Whisper's own stop or comma
        if not meant[0].isalnum():                    # such as .com: sits against the word before it
            return meant + post + sp
        return pre + meant + post + sp
    return rx.sub(fix, text)


def dictionary_names(d, limit=80):
    """Short targets worth telling Whisper about and keeping their capitals (not snippets or marks)."""
    out = []
    for v in active_entries(d).values():
        v = v.strip()
        if 1 < len(v) <= 30 and len(v.split()) <= 3 and re.search(r"[A-Za-z]", v) and not re.search(r"[<>]", v) and v not in out:
            out.append(v)
    return out[:limit]


def all_names():
    names = load_vocab()
    for n in dictionary_names(read_dictionary(DICT_LOCAL)):
        if n not in names:
            names.append(n)
    return names


def build_prompt(names, previous):
    parts = ["British English spelling."]
    if names:
        parts.append("Names and terms: " + ", ".join(names[:60]) + ".")
    # Keep earlier transcription out of the prompt to avoid duplicated text.
    return " ".join(parts)


HALLUCINATIONS = {"thank you", "thanks for watching", "thank you for watching", "you", "bye", "bye bye"}  # "so" and "okay" are real words you may dictate alone, so they are kept
# Whisper invents these from silence or breathing (they come from the video subtitles it learned from).
# They are dropped even when said twice in a row, or one after another.
HALLUCINATED_PHRASES = [
    "im going to show you how to do this", "in this video im going to show you how to do this",
    "im going to show you how to do it", "i will show you how to do this", "lets get started",
    "thank you so much for watching", "thank you for watching", "thanks for watching", "thanks for listening",
    "please subscribe", "dont forget to subscribe", "subscribe to my channel", "see you in the next video",
    "see you next time", "bye for now", "thank you very much",
]


def is_hallucination(text):
    n = " " + normalise(text) + " "
    for p in sorted(HALLUCINATED_PHRASES, key=len, reverse=True):
        n = re.sub(r"(?<![a-z])" + p + r"(?![a-z])", " ", n)
    return not n.split() and bool(normalise(text))


STARTERS = set("and but so because which that the a an to of in on for with as if or then than my your our their his her its it this these those we you they he she there when while although though".split())


def normalise(text):
    return re.sub(r"[^a-z ]", "", text.lower()).strip()


NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
NUMBER_WORDS["a"] = 1


def parse_delete(text):
    """Spoken editing, worded like the Voice In extension so there is one set of commands to remember:
    'delete word', 'delete last word', 'delete last 3 words', 'delete 3' (1 to 10), 'delete that' (the last phrase,
    or the selection), 'select all', 'undo', and 'delete everything'. Returns None for anything else."""
    t = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", text.lower())).strip()
    if t in ("delete that", "erase that", "scratch that", "ignore that"):
        return ("delete_that", 0)
    if t in ("select all", "select everything"):
        return ("select_all", 0)
    if t in ("undo", "undo that"):
        return ("undo", 0)
    if re.fullmatch(r"(?:delete|deleted|erase|remove|clear) (?:everything|all|all text|all of it|it all|all the text|the text|the lot|the whole thing)", t):
        return ("delete_all", 0)
    m = re.fullmatch(r"(?:delete|erase|remove) (?:the )?(?:(?:last|lost|lust|least|past|previous|final) )?(?:(\w+) )?words?", t)
    if m:
        w = m.group(1)
        if w is None:
            return ("delete_words", 1)
        n = int(w) if w.isdigit() else NUMBER_WORDS.get(w)
        if n and 1 <= n <= 50:
            return ("delete_words", n)
    m = re.fullmatch(r"(?:delete|erase|remove) (\w+)", t)
    if m:
        w = m.group(1)
        n = int(w) if w.isdigit() else (NUMBER_WORDS.get(w) if w != "a" else None)
        if n and 1 <= n <= 10:
            return ("delete_words", n)
    return None


def _sim(a, b):
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


# how the small speech models write a number that is spoken in a command ("delete last free words")
NUMBER_HEARD = dict(NUMBER_WORDS, to=2, too=2, tu=2, tree=3, free=3, thee=3, fore=4, won=1, ate=8, fife=5)
NUMBER_HEARD["for"] = 4


def fuzzy_command(text):
    """Commands that are misheard because the words are an unusual combination: 'delete last three words' heard as
    'deleted lost free word', 'paste that' as 'pace that', 'press enter' as 'pres center'. Only a short phrase made
    up of nothing but the command's own words (or near-misses of them) counts, so ordinary dictation is not caught."""
    toks = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).split()
    if not toks or len(toks) > 7:
        return None
    if toks[-1] == "please":
        toks = toks[:-1]
    if not toks:
        return None
    # delete [the] [last] [number] word(s)
    i = 0
    if _sim(toks[0], "delete") >= 0.7 or toks[0] in ("erase", "remove"):
        i = 1
    elif len(toks) > 1 and _sim(toks[0] + toks[1], "delete") >= 0.8:   # "de lete", "the leet"
        i = 2
    if i:
        rest = toks[i:]
        if rest and rest[0] == "the":
            rest = rest[1:]
        if rest and (_sim(rest[0], "last") >= 0.75 or rest[0] in ("previous", "final", "past", "least")):
            rest = rest[1:]
        n = None
        num_word = None
        if rest and (rest[0].isdigit() or rest[0] in NUMBER_HEARD):
            num_word = rest[0]
            n = int(num_word) if num_word.isdigit() else NUMBER_HEARD[num_word]
            rest = rest[1:]
        if len(rest) == 1 and _sim(rest[0], "words") >= 0.66:
            n = 1 if n is None else n
            return ("delete_words", n) if 1 <= n <= 50 else None
        if not rest and n is not None:
            if len(toks) - i >= 2:     # "delete last three" with the last word lost
                return ("delete_words", n) if 1 <= n <= 50 else None
            if num_word != "a" and 1 <= n <= 10:   # short form: "delete 3", "delete free", "deleted 4"
                return ("delete_words", n)
    # paste that
    if len(toks) == 2 and toks[1] in ("that", "it", "this", "please") and (
            toks[0] in ("paste", "pasted", "past", "paced", "pace", "pays", "taste", "pasta", "based", "faced") or _sim(toks[0], "paste") >= 0.8):
        return ("paste", 0)
    # press enter
    if len(toks) == 2 and (toks[0] in ("press", "pres", "dress", "prez", "bless", "pressed") or _sim(toks[0], "press") >= 0.8) and (
            toks[1] in ("enter", "inter", "center", "centre", "enters", "ender", "anter", "return") or _sim(toks[1], "enter") >= 0.8):
        return ("enter", 0)
    return None


def parse_command(text, extra=None):
    dl = parse_delete(text)
    if dl:
        return dl
    if extra:   # the owner's own phrases from the dictionary (send message, caps on...): the whole phrase must match
        key = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", text.lower())).strip()
        if key in extra:
            return extra[key]
    t0 = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", text.lower())).strip()
    if re.fullmatch(r"(?:delete|erase|remove|clear) (?:this |the |that )?line", t0):
        return ("delete_line", 0)
    if re.fullmatch(r"(?:delete|erase|remove|clear) (?:the |this |that )?(?:last |previous )?sentence", t0):
        return ("delete_sentence", 0)
    if t0 in ("redo", "redo that"):
        return ("redo", 0)
    if t0 in ("all caps", "allcaps", "all cap", "all cats", "all cabs", "all cops", "all kaps"):
        return ("allcaps", 0)
    if t0 in ("cut", "cut that", "cut it", "cut this", "cut the selection", "cut selection", "cut text", "cut the text"):
        return ("cut", 0)
    if t0 in ("copy", "copy that", "copy it", "copy this", "copy the selection", "copy selection", "copy text", "copy the text"):
        return ("copy", 0)
    # "backspace", "backspace 5", "backspace twenty characters": a number of characters (1 to 100)
    m = re.fullmatch(r"(?:press )?back ?space(?: (\w+))?(?: (?:characters?|chars?|letters?|times?))?", t0)
    if m:
        w = m.group(1)
        n = 1 if w is None else (int(w) if w.isdigit() else NUMBER_WORDS.get(w))
        if n and 1 <= n <= 100:
            return ("backspace", n)
    if t0 in ("screenshot", "take a screenshot", "take screenshot", "screen shot", "take a screen shot", "snip", "snip it",
              "screen snip", "snipping tool", "open snipping tool", "open the snipping tool", "start snipping tool",
              "print screen", "press print screen", "screen capture", "capture the screen", "capture screen"):
        return ("screenshot", 0)
    t = normalise(text)
    if t in ("new line", "newline"):
        return ("newline", 1)
    if t in ("new paragraph", "next paragraph"):
        return ("newline", 2)
    if t in ("stop dictation", "stop listening", "chatrite off", "chat right off"):
        return ("stop", 0)
    if t in ("press enter", "press return", "hit enter", "carriage return", "cr", "c r", "press cr", "press c r"):
        return ("enter", 0)
    if t in ("paste that", "paste it", "paste this", "paste", "press paste", "paste the clipboard"):
        return ("paste", 0)
    if t in ("polish", "polish that", "polish it", "polish this", "polish the text", "chatrite polish", "chat right polish",
             "polished", "polish up", "polish it up", "i turn"):  # "i turn" is how the small model often hears "polish"
        return ("polish", 0)
    return fuzzy_command(text)


NOISES = set("ahem hmm hm mm mmm mhm um uh er erm ah huh cough coughs coughing sniff sniffs sigh sighs laughs laughter music applause".split())
KEEP_CAPITAL = set("monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november december".split())
# "full stop" is often heard as "full stuff", "full stock", "full step", "fullstop"...: "full" and then any short word that
# starts with "st" counts (but not real words that follow "full", such as stack or steam). "question mark" is often
# heard as "question mart", "question mock", "question marc"...
SPOKEN = [(r"(?:full|fool|ful|foul|fall)[\s,.-]*(?!(?:stack|staff|stage|stand|start|stars?|state|stats?|stay|steam|steel|still|story)\b)st[a-z]{1,4}", "."),
          (r"comma", ","), (r"semi[\s-]?colon", ";"), (r"colon", ":"),
          # the first word is misheard too: costume, christian, cushion, quest, kwestion...
          (r"(?:questions?|questioned|questing|quest|kwestion|costumes?|christian|cushion|cushing)[\s,.-]*(?:marks?|marc|mart|mock|mak|mac|mach|march|mar)", "?"),
          (r"exclamation[\s,.-]*(?:marks?|point|marc|mart|mock|mach)", "!")]


OLLAMA = "http://127.0.0.1:11434"
BOUNDARY_PROMPT = """Text was dictated and has no punctuation. A pause came between PART A and PART B.
Decide from the grammar and meaning, not from the pause: does a NEW SENTENCE begin at the start of PART B?
Answer with one word: YES (a new sentence begins, and PART A was a statement), QUESTION (a new sentence begins, and PART A was a question), or NO (PART B continues the same sentence).

PART A: the meeting went well
PART B: we agreed to start in March
Answer: YES

PART A: I think the best way to do this is
PART B: to use a local model
Answer: NO

PART A: because I stop often
PART B: when I am thinking
Answer: NO

PART A: can you check the figures
PART B: I will send the invoice tomorrow
Answer: QUESTION

PART A: it looks fine I think except that now punctuation is not working
PART B: I would have expected a full stop after the word app
Answer: YES

PART A: and the second thing is that
PART B: the file is too large
Answer: NO

PART A: to see whether the
PART B: extraneous question marks have been reduced
Answer: NO

PART A: I wonder if this has actually fixed the problem
PART B: I think that it is missing some full stops
Answer: YES

PART A: it is putting in
PART B: full stops for every pause
Answer: NO

Remember that the start of PART B may have a capital letter only because it was typed first in a phrase; ignore capitals.

PART A: %s
PART B: %s
Answer:"""


def lower_start(text):
    """Whisper capitalises the start of every phrase, which would tempt the model to see a sentence start."""
    first = text.split()[0] if text.split() else ""
    if first and first[0].isupper() and first != "I" and not first.startswith("I'") and not (len(first) > 1 and first.isupper()):
        return text[0].lower() + text[1:]
    return text


def make_boundary(settings):
    """Returns a function that asks the local model whether a new sentence starts at a join, or None if switched off."""
    if settings.get("smart_stops", "no") != "yes":
        return None
    model = settings.get("stops_model", "").strip()
    if not model:
        try:
            cp = configparser.ConfigParser()
            cp.read(os.path.join(DATA, "settings.ini"), encoding="utf-8")
            model = cp.get("Tidy", "Model", fallback="")
        except Exception:
            model = ""
    model = model or "qwen2.5:7b"
    state = {"down_until": 0.0, "warned": False}

    def boundary(prev, new):
        if time.time() < state["down_until"]:
            return None
        body = json.dumps({"model": model, "stream": False, "keep_alive": "24h",
                           "options": {"temperature": 0, "num_predict": 4, "num_ctx": 8192},
                           "prompt": BOUNDARY_PROMPT % (prev[-200:], lower_start(new[:200]))}).encode("utf-8")
        try:
            req = urllib.request.Request(OLLAMA + "/api/generate", data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=4) as r:
                answer = json.loads(r.read().decode("utf-8")).get("response", "").strip().upper()
        except Exception as e:
            state["down_until"] = time.time() + 30
            if not state["warned"]:
                state["warned"] = True
                log("sentence check unavailable (is Ollama running?): %r" % (e,))
            return None
        if answer.startswith(("YES", "QUESTION")):  # a question mark is left to "question mark" or Polish
            return "."
        return None

    return boundary


class Output:
    """Decides what exactly to type for each phrase.

    A pause is not a full stop, so by default nothing is added at the end of a phrase; you say "full stop",
    "comma", "question mark" or "exclamation mark" where you want one. Coughs and other noises are dropped,
    and a phrase that continues a sentence starts with a small letter."""

    def __init__(self, names=None, auto_stops=False, boundary=None):
        self.boundary = boundary
        self.last = ""
        self.names = set(n.lower() for n in (names or []))
        self.auto_stops = auto_stops
        self.typed = []   # what was typed, phrase by phrase, so a spoken "delete" knows how many characters to remove
        self.tail = ""    # the same text joined up (recent part only)
        self.dictionary = None   # the compiled personal dictionary
        self.cmd_phrases = {}    # the dictionary's spoken commands (<enter>, <capitalize>, <case:...>)
        self.cap_next = False    # "caps": the next word typed starts with a capital letter
        self.upper_next = False  # "all caps": the next word typed is in capitals
        self.case_mode = "default"   # "caps on" makes it "upper"; "caps off" and "sentence case" put it back

    def set_dictionary(self, d, names=None):
        self.dictionary = compile_dictionary(d)
        self.cmd_phrases = command_entries(d)
        if names is not None:
            self.names = set(n.lower() for n in names)

    def reset(self):
        self.last = ""
        self.cap_next = False
        self.upper_next = False
        self.case_mode = "default"
        self.clear_tail()

    def newline(self, n):
        self.last = "\n"
        self.remember("\n" * n)

    # --- spoken deleting: counted from what Dictate itself typed, never from the editor's idea of a word
    def remember(self, s):
        if s:
            self.typed = (self.typed + [s])[-200:]
            self.tail = (self.tail + s)[-4000:]

    def clear_tail(self):
        self.typed = []
        self.tail = ""

    def pop_phrase(self):
        """Forget the last typed phrase; returns how many characters it was."""
        if not self.typed:
            return 0
        s = self.typed.pop()
        self.tail = self.tail[:len(self.tail) - len(s)] if len(s) <= len(self.tail) else ""
        return len(s)

    def pop_sentence(self):
        """Forget the last sentence typed (up to the stop before it, or the last new line); returns how many characters."""
        s = self.tail.rstrip()
        core = s.rstrip(".?!\"')]")
        start = 0
        for m in re.finditer(r"([.?!][\"')\]]*)\s+|\n", core):
            start = m.end(1) if (m.group(1) and "\n" not in m.group(0)) else m.end()   # keep a line break, drop a plain space
        count = len(self.tail) - start
        self.tail = self.tail[:start]
        self.typed = []
        return count

    def pop_words(self, n):
        """Forget the last n words (and the space before each); returns how many characters that was."""
        s = self.tail
        for _ in range(n):
            m = re.search(r"[ \t]*\S+\s*$", s)
            if not m:
                break
            s = s[:m.start()]
        count = len(self.tail) - len(s)
        self.tail = s
        self.typed = []   # phrase boundaries no longer match, so "delete that" must not remove the rest
        return count

    def prepare(self, text):
        # a spoken "caps" in front of the words ("caps hello") capitalises the first of them
        # "caps london" capitalises the next word (anywhere in the phrase); "all caps london" makes the whole word capitals
        caps = sorted((k for k, v in self.cmd_phrases.items() if v[0] == "caps"), key=len, reverse=True)
        # "all caps" is often heard as "all cats", "all cabs", "all cap", "all cops": those count in a short phrase only,
        # so that a real sentence such as "all cats like fish" is not taken as the command
        alt = "|".join([r"all[\s-]?(?:caps?|cabs|cats|cops|kaps)"] + [r"\s+".join(map(re.escape, k.split())) for k in caps])
        rx = re.compile(r"\s*\b(" + alt + r")\b[\s,.]*(\w+)?", re.I)
        nwords = len(text.split())

        def mark(m):
            upper = re.match(r"all[\s-]?(?:caps?|cabs|cats|cops|kaps)$", m.group(1), re.I) is not None
            if upper and nwords > 4 and not re.search(r"caps$", m.group(1), re.I):
                return m.group(0)         # a long sentence: leave "all cats" as it is
            w = m.group(2)
            if not w:                      # nothing follows in this phrase: it applies to the next phrase
                later.append("upper" if upper else "cap")
                return ""
            if m.start() == 0:             # at the start of the phrase: applied once the phrase is prepared
                if upper:
                    self.upper_next = True
                else:
                    self.cap_next = True
                return " " + w
            return " " + (w.upper() if upper else w[0].upper() + w[1:])
        later = []
        text = rx.sub(mark, text)
        out = self._prepare(text)
        if out and self.upper_next:
            self.upper_next = False
            out = re.sub(r"[A-Za-z]+", lambda m: m.group(0).upper(), out, count=1)
            self.last = out.strip()
        if out and self.cap_next:
            self.cap_next = False
            out = re.sub(r"[A-Za-z]", lambda m: m.group(0).upper(), out, count=1)
            self.last = out.strip()
        if "upper" in later:
            self.upper_next = True
        if "cap" in later:
            self.cap_next = True
        if out and self.case_mode == "upper":
            out = out.upper()
            self.last = out.strip()
        return out

    def _prepare(self, text):
        text = " ".join(text.split())
        # sounds in brackets or asterisks, such as [coughs] or (laughs)
        text = " ".join(re.sub(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*", " ", text).split())
        # Drop known subtitle credits and leading mouth-click transcriptions.
        if re.fullmatch(r"closed[\s-]+caption(?:ing|s)?\s+by\s+kris\s+brandhagen(?:[.\s]+com)?[.!?]?", text, re.I):
            return ""
        text = re.sub(r"^(?:tch(?:[,.;:!?]+\s*|\s+|$))+", "", text, flags=re.I).lstrip()
        # Remove inferred pauses before expanding deliberately dictated marks.
        text = re.sub(r"\s*\u2014+\s*", " ", text).strip()
        text = " ".join(apply_dictionary(self.dictionary, text).split())   # the personal dictionary
        text = re.sub(r"\bem dash\b", "\u2014", text, flags=re.I)
        # Whisper marks a phrase that starts or stops mid-thought with "..."; a pause is not an ellipsis.
        text = re.sub(r"^(?:\.{2,}|…)\s*", "", text)
        text = re.sub(r"\s*(?:\.{2,}|…)$", "", text)
        text = re.sub(r"\s*(?:\.{2,}|…)\s*", ", ", text)
        if not self.auto_stops:
            text = re.sub(r"[\s.,;:?]+$", "", text)
        for words, mark in SPOKEN:
            text = re.sub(r"[\s,.?!]*\b" + words + r"\b[.,?!]?", mark, text, flags=re.I)
        # "period" is a common word, so it only counts as punctuation when it ends the phrase
        text = re.sub(r"[\s,.]*\bperiod\s*[.,]?$", ".", text, flags=re.I)
        text = re.sub(r"([.,?!;:])(?=[A-Za-z])", r"\1 ", text)
        text = re.sub(r"([.?!]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
        text = text.strip()
        if not text:
            return ""
        if normalise(text) in HALLUCINATIONS | {"okay", "what is the name", "what is the name of the game", "so lets go what is the name of the game"} or is_hallucination(text):
            return ""
        words = normalise(text).split()
        if words and all(w in NOISES for w in words):
            return ""
        sentence_start = bool(self.last) and (self.last.endswith("\n") or bool(re.search(r"[.?!][\"')\]]*$", self.last)))
        if self.last and not self.last.endswith("\n"):
            ended = re.search(r"[.?!][\"')\]]*$", self.last)
            if not ended and not re.search(r"[,;:]$", self.last) and self.boundary and not self.auto_stops:
                mark = self.boundary(self.last[-200:], text)  # None, "." or "?"
                if mark:
                    text = mark + " " + text[0].upper() + text[1:]
                    self.last = text.strip()
                    return text
            if not ended:
                first = text.split()[0].strip(",.;:!?\"')")
                low = first.lower()
                if (text[0].isupper() and low != "i" and not low.startswith("i'")
                        and not (len(first) > 1 and first.isupper())
                        and low not in self.names and low not in KEEP_CAPITAL):
                    text = text[0].lower() + text[1:]
            if text[0] not in ".,?!;:":
                text = " " + text
        # a new sentence or a new line starts with a capital, whatever the speech engine gave us
        if sentence_start:
            text = re.sub(r"[A-Za-z]", lambda m: m.group(0).upper(), text, count=1) if re.match(r"\s*[A-Za-z]", text) else text
        self.last = text.strip()
        return text


class Endpointer:
    """Cuts a stream of 20 ms blocks into spoken phrases, using a pause as the end of a phrase."""

    def __init__(self, silence_s=0.6, min_speech_s=0.3, max_utt_s=25.0, preroll_s=0.35, threshold=0.0):
        import numpy as np
        self.np = np
        bs = BLOCK / RATE
        self.silence_n = max(1, int(silence_s / bs))
        self.min_speech_n = max(1, int(min_speech_s / bs))
        self.max_n = int(max_utt_s / bs)
        self.keep_tail_n = int(0.25 / bs)
        self.fixed = threshold
        self.noise = 0.003
        self.pre = deque(maxlen=max(1, int(preroll_s / bs)))
        self.in_speech = False
        self.run = 0
        self.buf = []
        self.silence = 0
        self.speech = 0
        self.last_speech_time = time.time()

    @property
    def thr(self):
        return self.fixed if self.fixed > 0 else max(0.006, self.noise * 3.5)

    def feed(self, blk):
        np = self.np
        rms = float(np.sqrt(np.mean(blk * blk)) + 1e-9)
        is_sp = rms > self.thr
        if is_sp:
            self.last_speech_time = time.time()
        out = []
        if not self.in_speech:
            if is_sp:
                self.noise += 0.0005 * (rms - self.noise)
            else:
                self.noise += 0.02 * (rms - self.noise)
            self.pre.append(blk)
            self.run = self.run + 1 if is_sp else 0
            if self.run >= 3:
                self.in_speech = True
                self.buf = list(self.pre)
                self.silence = 0
                self.speech = self.run
        else:
            self.buf.append(blk)
            if is_sp:
                self.silence = 0
                self.speech += 1
            else:
                self.silence += 1
            if self.silence >= self.silence_n or len(self.buf) >= self.max_n:
                extra = max(0, self.silence - self.keep_tail_n)
                blocks = self.buf[:len(self.buf) - extra] if extra else self.buf
                if self.speech >= self.min_speech_n:
                    out.append(np.concatenate(blocks))
                else:
                    # a short, quiet word can fall under the minimum; say so (numbers only) so it is not lost silently
                    log("ignored a very short sound: %d ms of speech, the minimum is %d ms" % (
                        self.speech * BLOCK * 1000 // RATE, self.min_speech_n * BLOCK * 1000 // RATE))
                self.in_speech = False
                self.buf = []
                self.run = 0
                self.pre.clear()
        return out


# ---------------------------------------------------------------- Windows plumbing (typing, sound, single instance)
def add_cuda_dlls():
    """The pip packages nvidia-cublas-cu12 and nvidia-cudnn-cu12 carry the DLLs Whisper needs on the graphics card."""
    for p in list(sys.path):
        d = os.path.join(p, "nvidia")
        if os.path.isdir(d):
            for sub in os.listdir(d):
                b = os.path.join(d, sub, "bin")
                if os.path.isdir(b):
                    try:
                        os.add_dll_directory(b)
                    except Exception:
                        pass
                    os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")


def _win():
    import ctypes
    from ctypes import wintypes

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    return ctypes, INPUT, KEYBDINPUT


# --- typing by pasting, for remote windows (Chrome Remote Desktop and similar do not pass on Unicode key presses,
# but they do carry the clipboard across)
VK_NAMES = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "cmd": 0x5B,
            "rctrl": 0x11D, "rightctrl": 0x11D, "ralt": 0x138, "rightalt": 0x138}   # 0x1xx = the right-hand key, sent by scan code


def parse_keys(spec, default=(0x11, 0x56)):
    """'ctrl+v' -> [0x11, 0x56]; letters and digits and the names ctrl, shift, alt, win."""
    out = []
    for part in (spec or "").lower().replace(" ", "").split("+"):
        if part in VK_NAMES:
            out.append(VK_NAMES[part])
        elif len(part) == 1 and part.isalnum():
            out.append(ord(part.upper()))
        else:
            return list(default)
    return out or list(default)


def wants_paste(title, patterns):
    """True when the window title mentions one of the comma-separated words in patterns."""
    t = (title or "").lower()
    return any(p.strip().lower() and p.strip().lower() in t for p in (patterns or "").split(","))


def foreground_title():
    import ctypes
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    h = u.GetForegroundWindow()
    if not h:
        return ""
    n = u.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, buf, n + 1)
    return buf.value


def _clip_api():
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.OpenClipboard.argtypes = [wintypes.HWND]
    u.OpenClipboard.restype = wintypes.BOOL
    u.CloseClipboard.restype = wintypes.BOOL
    u.EmptyClipboard.restype = wintypes.BOOL
    u.EnumClipboardFormats.argtypes = [wintypes.UINT]
    u.EnumClipboardFormats.restype = wintypes.UINT
    u.GetClipboardData.argtypes = [wintypes.UINT]
    u.GetClipboardData.restype = ctypes.c_void_p
    u.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    u.SetClipboardData.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    return ctypes, u, k


def _clip_open():
    ctypes, u, k = _clip_api()
    for _ in range(25):
        if u.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def clip_read():
    """(formats, text): which formats the clipboard holds, and its text if it has any."""
    ctypes, u, k = _clip_api()
    if not _clip_open():
        return None, None
    try:
        fmts, f = [], 0
        while True:
            f = u.EnumClipboardFormats(f)
            if not f:
                break
            fmts.append(f)
        text = None
        if 13 in fmts:
            h = u.GetClipboardData(13)
            if h:
                p = k.GlobalLock(h)
                if p:
                    text = ctypes.wstring_at(p)
                    k.GlobalUnlock(h)
        return fmts, text
    finally:
        u.CloseClipboard()


def clip_write(text):
    """Replace the clipboard with this text (or empty it when text is None)."""
    ctypes, u, k = _clip_api()
    if not _clip_open():
        return False
    try:
        u.EmptyClipboard()
        if text is None:
            return True
        data = (text + "\0").encode("utf-16-le")
        h = k.GlobalAlloc(0x0002, len(data))
        p = k.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k.GlobalUnlock(h)
        return bool(u.SetClipboardData(13, h))
    finally:
        u.CloseClipboard()


def clip_has_picture_or_files(fmts):
    """True when the clipboard holds a picture, files or similar that cannot be put back from text alone.
    Hidden extra formats that browsers add next to copied text (web data, HTML) do not count."""
    ctypes, u, k = _clip_api()
    for f in fmts or []:
        if f in (2, 3, 8, 9, 14, 15, 17):          # bitmap, picture, DIB, palette, enhanced metafile, files, DIBV5
            return True
        if f >= 0xC000:                            # a format an application registered: look at its name
            buf = ctypes.create_unicode_buffer(128)
            u.GetClipboardFormatNameW(f, buf, 128)
            n = buf.value.lower()
            if any(w in n for w in ("png", "jpeg", "jpg", "gif", "bitmap", "image", "filegroup", "filecontents", "hdrop", "shell idlist")):
                return True
    return False


def paste_text(s, keys=(0x11, 0x56), before=0.35, after=0.45):
    """Put the text on the clipboard, press the paste keys, and put back what the clipboard held before (if it was
    plain text), so cutting and pasting between machines is not spoilt. The pauses give a remote tool time to carry
    the clipboard across."""
    fmts, old = clip_read()
    only_text = fmts is not None and not clip_has_picture_or_files(fmts)
    if not clip_write(s):
        raise RuntimeError("the clipboard was busy")
    time.sleep(before)
    press_keys(list(keys))
    time.sleep(after)
    if only_text:
        clip_write(old)          # old is None when it was empty
        return True
    return False                 # it held something other than text (a picture, files): that is now replaced


def type_scan(s):
    """Type text as real key presses (a key code and a scan code for each letter, with Shift where needed), the way
    a keyboard does. A remote window (Chrome Remote Desktop) forwards these, where it ignores Unicode key presses.
    Works for what the keyboard layout can type; anything else (accents on a layout without them) is typed the
    ordinary Unicode way, which a remote window may ignore."""
    ctypes, INPUT, KEYBDINPUT = _win()
    u = ctypes.windll.user32
    u.VkKeyScanW.argtypes = [ctypes.c_wchar]
    u.VkKeyScanW.restype = ctypes.c_short
    u.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
    u.MapVirtualKeyW.restype = ctypes.c_uint
    s = s.replace("\r", " ").replace("\n", " ")
    shift_sc = u.MapVirtualKeyW(0x10, 0)
    for ch in s:
        r = u.VkKeyScanW(ch)
        vk, state = r & 0xFF, (r >> 8) & 0xFF
        if r == -1 or state & ~1:                  # not on this layout, or needs Ctrl/Alt (AltGr): not a plain key
            type_text(ch)
            continue
        seq = []
        if state & 1:
            seq.append((0x10, shift_sc, 0))
        sc = u.MapVirtualKeyW(vk, 0)
        seq.append((vk, sc, 0))
        seq.append((vk, sc, 0x0002))
        if state & 1:
            seq.append((0x10, shift_sc, 0x0002))
        arr = (INPUT * len(seq))()
        for i, (v, c, fl) in enumerate(seq):
            arr[i].type = 1
            arr[i].u.ki = KEYBDINPUT(v, c, fl, 0, 0)
        u.SendInput(len(arr), arr, ctypes.sizeof(INPUT))
        time.sleep(0.004)


def type_text(s):
    """Type text into the focused window as if from the keyboard (Unicode, so accents and symbols work)."""
    import struct
    ctypes, INPUT, KEYBDINPUT = _win()
    s = s.replace("\r", " ").replace("\n", " ")
    data = s.encode("utf-16-le")
    units = struct.unpack("<%dH" % (len(data) // 2), data)
    for i in range(0, len(units), 40):
        chunk = units[i:i + 40]
        arr = (INPUT * (len(chunk) * 2))()
        for j, u in enumerate(chunk):
            for k, flags in ((0, 0x0004), (1, 0x0004 | 0x0002)):
                x = arr[j * 2 + k]
                x.type = 1
                x.u.ki = KEYBDINPUT(0, u, flags, 0, 0)
        sent = ctypes.windll.user32.SendInput(len(arr), arr, ctypes.sizeof(INPUT))
        if sent != len(arr):
            raise RuntimeError("Windows accepted %d of %d dictation key events" % (sent, len(arr)))
        time.sleep(0.003)


def press_shift_enter(times):
    """A soft line break. Never a plain Enter, because that would SEND a message in a chat box."""
    ctypes, INPUT, KEYBDINPUT = _win()
    for _ in range(times):
        seq = [(0x10, 0), (0x0D, 0), (0x0D, 0x0002), (0x10, 0x0002)]
        arr = (INPUT * len(seq))()
        for i, (vk, fl) in enumerate(seq):
            arr[i].type = 1
            arr[i].u.ki = KEYBDINPUT(vk, 0, fl, 0, 0)
        ctypes.windll.user32.SendInput(len(arr), arr, ctypes.sizeof(INPUT))
        time.sleep(0.02)


def select_field():
    """Select all the text in the text box being typed in: Ctrl+Home, then Ctrl+Shift+End.
    Unlike Ctrl+A this stays inside the edit field; with no edit field focused it selects nothing, not the whole page."""
    press_keys([0x11, 0x24])
    time.sleep(0.05)
    press_keys([0x11, 0x10, 0x23])
    time.sleep(0.05)


def press_backspace(n):
    """Press Backspace n times in the focused window."""
    ctypes, INPUT, KEYBDINPUT = _win()
    n = max(0, min(int(n), 4000))
    for i in range(0, n, 10):                 # small paced batches, so the program keeps up with every one
        k = min(10, n - i)
        arr = (INPUT * (k * 2))()
        for j in range(k):
            for q, fl in ((0, 0), (1, 0x0002)):
                x = arr[j * 2 + q]
                x.type = 1
                x.u.ki = KEYBDINPUT(0x08, 0, fl, 0, 0)
        ctypes.windll.user32.SendInput(len(arr), arr, ctypes.sizeof(INPUT))
        time.sleep(0.01)
    time.sleep(0.1)                           # let the last deletions land before anything else is typed


def press_keys(vks):
    """Press keys together (for example Ctrl+V) in the focused window, then release them."""
    ctypes, INPUT, KEYBDINPUT = _win()
    seq = [(vk, 0) for vk in vks] + [(vk, 0x0002) for vk in reversed(vks)]
    arr = (INPUT * len(seq))()
    for i, (vk, fl) in enumerate(seq):
        arr[i].type = 1
        if vk >= 0x100:   # a right-hand key (Right Ctrl, Right Alt): sent as an extended scan code, as a real keyboard would
            arr[i].u.ki = KEYBDINPUT(0, vk & 0xFF, fl | 0x0008 | 0x0001, 0, 0)
        else:
            arr[i].u.ki = KEYBDINPUT(vk, 0, fl, 0, 0)
    ctypes.windll.user32.SendInput(len(arr), arr, ctypes.sizeof(INPUT))
    time.sleep(0.05)


def beep(kind, on=True):
    if not on:
        return
    try:
        import winsound
        {"on": lambda: (winsound.Beep(1100, 70), winsound.Beep(1500, 70)),
         "off": lambda: (winsound.Beep(900, 70), winsound.Beep(600, 110)),
         "warn": lambda: winsound.Beep(500, 200)}[kind]()
    except Exception:
        pass


_mutex = None


def already_running():
    global _mutex
    try:
        import ctypes
        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\ChatRiteDictate")
        if ctypes.windll.kernel32.GetLastError() == 183:
            # let go of our own handle, or it would keep the marker alive after the old copy quits
            ctypes.windll.kernel32.CloseHandle(_mutex)
            _mutex = None
            return True
        return False
    except Exception:
        return False


# ---------------------------------------------------------------- the Groq key (kept in Windows Credential Manager, never in a file)
GROQ_TARGET = "ChatRite Groq"
SONIOX_TARGET = "ChatRite Soniox"


def get_groq_key(target=None):
    target = target or GROQ_TARGET
    import ctypes
    from ctypes import wintypes

    class CRED(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME), ("BlobSize", wintypes.DWORD),
                    ("Blob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD), ("AttrCount", wintypes.DWORD),
                    ("Attrs", ctypes.c_void_p), ("Alias", wintypes.LPWSTR), ("User", wintypes.LPWSTR)]
    try:
        p = ctypes.POINTER(CRED)()
        if not ctypes.windll.advapi32.CredReadW(target, 1, 0, ctypes.byref(p)):
            return ""
        c = p.contents
        key = bytes(c.Blob[:c.BlobSize]).decode("utf-16-le")
        ctypes.windll.advapi32.CredFree(p)
        return key.strip()
    except Exception:
        return ""


def set_groq_key(key, target=None):
    target = target or GROQ_TARGET
    import ctypes
    from ctypes import wintypes

    class CRED(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME), ("BlobSize", wintypes.DWORD),
                    ("Blob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD), ("AttrCount", wintypes.DWORD),
                    ("Attrs", ctypes.c_void_p), ("Alias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]
    blob = key.encode("utf-16-le")
    arr = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    c = CRED()
    c.Type = 1
    c.TargetName = target
    c.BlobSize = len(blob)
    c.Blob = ctypes.cast(arr, ctypes.POINTER(ctypes.c_ubyte))
    c.Persist = 2
    c.UserName = None
    return bool(ctypes.windll.advapi32.CredWriteW(ctypes.byref(c), 0))


KEY_DIALOG = r'''
import sys
import tkinter as tk
r = tk.Tk()
r.title("ChatRite Dictate: cloud speech")
r.attributes("-topmost", True)
tk.Label(r, justify="left", wraplength=420, text=sys.argv[1]).pack(padx=14, pady=10)
e = tk.Entry(r, show="*", width=50)
e.pack(padx=14)
e.focus_set()
out = []
def ok(*_):
    out.append(e.get()); r.destroy()
e.bind("<Return>", ok)
tk.Button(r, text="Save", command=ok).pack(pady=10)
r.mainloop()
print(out[0].strip() if out else "", end="")
'''


GROQ_DIALOG_TEXT = ("Paste your Groq key (it starts with gsk_). You can make one at console.groq.com/keys.\n\nIt is kept in Windows' own "
                    "protected storage on this PC, not in any file. While the cloud engine is on, the sound of each phrase you dictate is sent to Groq.")
SONIOX_DIALOG_TEXT = ("Paste your Soniox API key. You can find or make one in the Soniox console (console.soniox.com), under API keys.\n\n"
                      "It is kept in Windows' own protected storage on this PC, not in any file. While the Soniox engine is on, the sound of each "
                      "phrase you dictate is sent to Soniox.")


def ask_groq_key():
    ask_key(GROQ_TARGET, GROQ_DIALOG_TEXT, "Groq")


def ask_soniox_key():
    ask_key(SONIOX_TARGET, SONIOX_DIALOG_TEXT, "Soniox")


def ask_key(target, text, name):
    """Show a small password box; the key goes straight into Windows Credential Manager."""
    try:
        py = sys.executable
        if py.lower().endswith("pythonw.exe") and os.path.isfile(py[:-5] + ".exe"):
            py = py[:-5] + ".exe"   # the windowless Python has no output to send the key back through
        env = dict(os.environ)
        for var, sub, probe in (("TCL_LIBRARY", "tcl8.6", "init.tcl"), ("TK_LIBRARY", "tk8.6", "tk.tcl")):
            p = os.path.join(sys.base_prefix, "tcl", sub)
            if not env.get(var) and os.path.exists(os.path.join(p, probe)):
                env[var] = p
        res = subprocess.run([py, "-c", KEY_DIALOG, text], capture_output=True, text=True, timeout=600, env=env,
                             creationflags=0x08000000)
        out = res.stdout.strip()
        if not out and res.stderr.strip():
            log("key dialog problem: " + res.stderr.strip().splitlines()[-1][:150])
        if out:
            set_groq_key(out, target)
            log("a %s key was saved" % name)
    except Exception as e:
        log("key dialog failed: %r" % (e,))


# ---------------------------------------------------------------- Soniox: audio is sent while you speak
class SonioxStream:
    """One phrase on one short Soniox real-time connection. The connection is made in the background the moment it is
    created, audio is added with feed() while the person is still speaking, and finish() returns the words. Plain
    standard-library sockets, so no extra package is needed."""
    HOST = "stt-rt.soniox.com"

    def __init__(self, key, model, terms):
        self.key, self.model, self.terms = key, model, terms
        self.q = queue.Queue()
        self.words = []
        self.error = None
        self.done = threading.Event()
        self.sock = None
        self.buf = b""
        self.wlock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    # -- audio in (float32, 16 kHz, mono)
    def feed(self, audio):
        import numpy as np
        self.q.put((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())

    def finish(self, timeout=10.0):
        """Say the phrase is over and wait for the last words."""
        self.q.put(None)
        if not self.done.wait(timeout):
            self.abort()
            raise RuntimeError("Soniox took too long to answer")
        if self.error:
            raise RuntimeError(self.error)
        return "".join(self.words).strip()

    def abort(self):
        self.q.put("abort")
        self.done.set()
        self._close()

    def _close(self):
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass

    # -- the WebSocket itself (RFC 6455, client side)
    def _send(self, opcode, payload):
        n = len(payload)
        mask = os.urandom(4)
        hdr = bytes([0x80 | opcode])
        hdr += bytes([0x80 | n]) if n < 126 else (bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        if n:
            masked = (int.from_bytes(payload, "little") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "little")).to_bytes(n, "little")
        else:
            masked = b""
        with self.wlock:
            self.sock.sendall(hdr + mask + masked)

    def _need(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("Soniox closed the connection")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def _receive(self):
        message = b""
        while True:
            b1, b2 = self._need(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._need(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._need(8))[0]
            payload = self._need(n)
            if op == 0x9:
                self._send(0xA, payload)
                continue
            if op == 0x8:
                return None
            message += payload
            if b1 & 0x80:
                return message.decode("utf-8", "replace")

    def _read(self):
        try:
            while True:
                msg = self._receive()
                if msg is None:
                    break
                ans = json.loads(msg)
                if ans.get("error_code"):
                    self.error = "Soniox said %s (%s)" % (ans.get("error_code"), ans.get("error_type", "error"))
                    break
                for t in ans.get("tokens") or []:
                    if t.get("is_final", True):
                        self.words.append(t.get("text", ""))
                if ans.get("finished"):
                    break
        except Exception as e:
            if not self.done.is_set():
                self.error = str(e) or repr(e)
        self.done.set()

    def _run(self):
        try:
            sock = socket.create_connection((self.HOST, 443), timeout=15)
            self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.HOST)
            wskey = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall(("GET /transcribe-websocket HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer %s\r\n"
                               "User-Agent: ChatRite-Dictate\r\n\r\n" % (self.HOST, wskey, self.key)).encode("ascii"))
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise RuntimeError("Soniox closed the connection")
                head += chunk
            head, _, self.buf = head.partition(b"\r\n\r\n")
            status = head.split(b"\r\n", 1)[0].decode("latin-1")
            if " 101 " not in status:
                raise RuntimeError("Soniox said %s" % status.split(" ", 1)[-1][:60])
            config = {"model": self.model, "audio_format": "pcm_s16le", "sample_rate": RATE, "num_channels": 1,
                      "language_hints": ["en"]}
            if self.terms:
                config["context"] = {"general": [{"key": "language", "value": "British English"}], "terms": self.terms}
            self._send(0x1, json.dumps(config).encode("utf-8"))
            threading.Thread(target=self._read, daemon=True).start()
            while True:
                item = self.q.get()
                if item == "abort":
                    return
                if item is None:
                    self._send(0x1, b"")      # an empty text frame ends the stream
                    return
                for i in range(0, len(item), 65536):
                    self._send(0x2, item[i:i + 65536])
        except Exception as e:
            if not self.done.is_set():
                self.error = str(e) or repr(e)
                self.done.set()


# ---------------------------------------------------------------- the speech engine
class Engine:
    def __init__(self, settings):
        self.s = settings
        self.model = None
        self.device = "?"
        self.names = all_names()

    # --- the NPU, through a helper program running in its own native ARM64 Python (see surface/npu_helper.py)
    def start_npu(self, say):
        import glob
        import struct
        folder = self.s.get("npu_folder", "").strip()
        py = os.path.join(folder, "nenv", "Scripts", "python.exe")
        helper = os.path.join(folder, "npu_helper.py")
        size = self.s.get("npu_model", "").strip().lower()   # base or small; empty = whichever is there
        models = glob.glob(os.path.join(folder, "whisper_" + (size or "*"), "*", "encoder.onnx"))
        if not folder or not os.path.isfile(py) or not os.path.isfile(helper) or not models:
            log("NPU engine asked for, but the NPU folder is not set up (%s)" % ("empty" if not folder else "files missing"))
            return False
        env = dict(os.environ, HF_HOME=os.path.join(folder, "hf"), HF_HUB_OFFLINE="1", HF_HUB_DISABLE_SYMLINKS_WARNING="1")
        try:
            say("Loading the speech model on the NPU...")
            self.npu = subprocess.Popen([py, helper, os.path.dirname(models[0])], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=env, creationflags=0x08000000)
            self.npu_q = queue.Queue()

            def reader(p, q_):
                try:
                    for line in iter(p.stdout.readline, b""):
                        q_.put(line)
                except Exception:
                    pass
                q_.put(None)
            threading.Thread(target=reader, args=(self.npu, self.npu_q), daemon=True).start()
            first = self.npu_q.get(timeout=180)
            if not first or b"ready" not in first:
                raise RuntimeError("the NPU helper did not start")
            return True
        except Exception as e:
            log("NPU engine failed to start: %r" % (e,))
            self.stop_npu()
            return False

    def stop_npu(self):
        p = getattr(self, "npu", None)
        self.npu = None
        if p is not None:
            try:
                p.kill()
            except Exception:
                pass

    def npu_text(self, audio):
        import struct
        a = audio.astype("<f4").tobytes()
        self.npu.stdin.write(struct.pack("<I", len(a) // 4) + a)
        self.npu.stdin.flush()
        line = self.npu_q.get(timeout=30)
        if not line:
            raise RuntimeError("the NPU helper stopped")
        ans = json.loads(line.decode("utf-8"))
        if "error" in ans:
            raise RuntimeError(ans["error"])
        return ans["text"].strip(), float(ans.get("logprob", 0.0))

    # --- the cloud engine (Groq): each phrase's audio is sent over the internet and the words come back
    def cloud_text(self, audio, previous):
        import wave
        import uuid
        import numpy as np
        key = get_groq_key()
        if not key:
            raise RuntimeError("no Groq key")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        boundary = uuid.uuid4().hex
        fields = {"model": self.s.get("cloud_model", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo",
                  "language": "en", "temperature": "0", "response_format": "verbose_json",
                  "prompt": build_prompt(self.names, previous)[-800:]}
        body = b""
        for k, v in fields.items():
            body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, k, v)).encode("utf-8")
        body += ('--%s\r\nContent-Disposition: form-data; name="file"; filename="phrase.wav"\r\nContent-Type: audio/wav\r\n\r\n'
                 % boundary).encode("utf-8") + buf.getvalue() + ("\r\n--%s--\r\n" % boundary).encode("utf-8")
        req = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", data=body, headers={
            "Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + boundary,
            "User-Agent": "ChatRite-Dictate"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                ans = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError("Groq said HTTP %d" % e.code)
        parts = []
        for sg in ans.get("segments") or []:
            if sg.get("no_speech_prob", 0) > 0.6 and sg.get("avg_logprob", 0) < -0.8:
                continue
            if sg.get("avg_logprob", 0) < -1.5 or sg.get("no_speech_prob", 0) > 0.85 or sg.get("compression_ratio", 0) > 2.4:
                log("dropped a segment (cloud)")
                continue
            parts.append(sg.get("text", "").strip())
        if not ans.get("segments"):
            parts.append((ans.get("text") or "").strip())
        return " ".join(p for p in parts if p)

    # --- the Soniox engine (see SonioxStream): a phrase sent whole, used when streaming is off or has failed
    def soniox_text(self, audio, previous):
        import numpy as np
        st = self.soniox_stream()
        st.feed(audio)
        return st.finish()

    def soniox_stream(self):
        key = get_groq_key(SONIOX_TARGET)
        if not key:
            raise RuntimeError("no Soniox key")
        return SonioxStream(key, self.s.get("soniox_model", "stt-rt-v6").strip() or "stt-rt-v6", [n for n in self.names[:60] if n])

    def ready(self):
        return self.model is not None or getattr(self, "npu", None) is not None or getattr(self, "cloud", False)

    def load(self, say):
        self.npu = None
        self.cloud = False
        if self.s.get("engine", "default").strip().lower() == "soniox":
            if not get_groq_key(SONIOX_TARGET):
                ask_soniox_key()
            if get_groq_key(SONIOX_TARGET):
                self.cloud = True
                self.cloud_kind = "soniox"
                self.device = "cloud (Soniox)"
                log("model ready on the cloud engine (Soniox)")
                return
            say("No Soniox key was entered, so using the processor instead.")
        if self.s.get("engine", "default").strip().lower() == "cloud":
            if not get_groq_key():
                ask_groq_key()
            if get_groq_key():
                self.cloud = True
                self.cloud_kind = "groq"
                self.device = "cloud (Groq)"
                log("model ready on the cloud engine")
                return
            say("No Groq key was entered, so using the processor instead.")
        if self.s.get("engine", "default").strip().lower() == "npu":
            if self.start_npu(say):
                self.device = "NPU"
                log("model ready on NPU")
                return
            say("The NPU could not be used, so using the processor instead.")
        self.load_normal(say)

    def load_normal(self, say):
        add_cuda_dlls()
        from faster_whisper import WhisperModel
        import numpy as np
        name = self.s.get("model")
        folder = self.s.get("model_folder", "").strip() or None
        want_cpu = self.s.get("device", "auto").strip().lower() == "cpu"
        if not want_cpu:
            try:
                say("Loading the speech model (the very first start downloads it, about 1.6 GB)...")
                self.model = WhisperModel(name, device="cuda", compute_type="float16", download_root=folder)
                list(self.model.transcribe(np.zeros(RATE, dtype="float32"), language="en")[0])
                self.device = "graphics card"
            except Exception as e:
                log("GPU failed: %r" % (e,))
                say("The graphics card could not be used, so using the processor instead (slower).")
                self.model = None
        if self.model is None:
            cpu_name = self.s.get("cpu_model", "base.en").strip() or "base.en"
            say("Loading the speech model for the processor (%s)..." % cpu_name)
            self.model = WhisperModel(cpu_name, device="cpu", compute_type="int8",
                                      cpu_threads=min(8, os.cpu_count() or 4), download_root=folder)
            list(self.model.transcribe(np.zeros(RATE, dtype="float32"), language="en")[0])
            self.device = "processor"
        log("model ready on %s" % self.device)

    def transcribe(self, audio, previous):
        if getattr(self, "cloud", False):
            try:
                import numpy as np
                import webrtcvad
            except ImportError:
                webrtcvad = None
            if webrtcvad is not None:
                # Require sustained speech before boosting audio or sending it to Groq.
                # A fresh detector keeps the previous phrase from affecting this one.
                detector = webrtcvad.Vad(3)
                pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
                frame_bytes = (RATE // 50) * 2
                voiced = 0
                longest = 0
                first_voice = None
                last_voice = 0
                for offset in range(0, len(pcm) - frame_bytes + 1, frame_bytes):
                    frame = pcm[offset:offset + frame_bytes]
                    if detector.is_speech(frame, RATE):
                        voiced += 1
                        longest = max(longest, voiced)
                        if first_voice is None:
                            first_voice = offset // 2
                        last_voice = (offset + frame_bytes) // 2
                    else:
                        voiced = 0
                if longest < 8:
                    log("discarded audio with no sustained speech before cloud transcription")
                    return ""
                padding = RATE // 5
                audio = audio[max(0, first_voice - padding):last_voice + padding]
        if self.s.get("boost_quiet", "no") == "yes":
            # quiet microphone (some tablets): bring the loudest part of the phrase up to a good level
            peak = float(abs(audio).max()) if len(audio) else 0.0
            if 0.0 < peak < 0.3:
                audio = (audio * (0.3 / peak)).astype("float32")
        if getattr(self, "cloud", False):
            try:
                if getattr(self, "cloud_kind", "groq") == "soniox":
                    return self.soniox_text(audio, previous)
                return self.cloud_text(audio, previous)
            except Exception as e:
                reason = str(e)
                if "429" in reason:
                    reason += " (the allowance or rate limit is used up)"
                log("cloud engine failed: %s" % reason)
                if self.s.get("local_fallback", "yes").strip().lower() != "yes":
                    return ""
                if self.model is None:
                    try:
                        log("loading the local model so phrases still work while the cloud engine fails")
                        self.load_normal(lambda m: log(m))
                    except Exception as e2:
                        log("the local model could not be loaded: %r" % (e2,))
                        return ""
                log("recognising this phrase on this PC instead")
        if getattr(self, "npu", None) is not None:
            try:
                text, lp = self.npu_text(audio)
                if lp < -1.5:
                    log("dropped a segment: logprob %.2f" % lp)
                    return ""
                return text
            except Exception as e:
                log("NPU failed (%r), switching to the processor" % (e,))
                self.stop_npu()
                self.device = "processor"
                self.load_normal(lambda m: log(m))
        segs, info = self.model.transcribe(
            audio, language="en", beam_size=5, temperature=0.0,
            condition_on_previous_text=False, without_timestamps=True,
            initial_prompt=build_prompt(self.names, previous))
        parts = []
        for sg in segs:
            if sg.no_speech_prob > 0.6 and sg.avg_logprob < -0.8:
                log("dropped a segment: no_speech %.2f, logprob %.2f" % (sg.no_speech_prob, sg.avg_logprob))
                continue
            if sg.avg_logprob < -1.5:
                log("dropped a segment: logprob %.2f" % sg.avg_logprob)
                continue
            if sg.no_speech_prob > 0.85:  # almost certainly silence, however sure the words look
                continue
            if getattr(sg, "compression_ratio", 0) > 2.4:  # the same words over and over
                continue
            parts.append(sg.text.strip())
        return " ".join(p for p in parts if p)


class FloatButton:
    """A round button that stays on top of every window; a tap starts or stops listening.
    It never takes the focus, so the text box you are typing in keeps it. Drag it to move it."""

    def __init__(self, app):
        self.app = app
        self.size = max(48, int(app.s.get("button_size", "96") or 96))
        self.shown = True
        self.reset = False
        self.drawn = None

    def run(self):
        try:
            self._run()
        except Exception as e:
            log("floating button failed: %r" % (e,))

    def _run(self):
        # inside a virtual environment Tk may not find its support files, so point it at the base install
        for var, sub, probe in (("TCL_LIBRARY", "tcl8.6", "init.tcl"), ("TK_LIBRARY", "tk8.6", "tk.tcl")):
            p = os.path.join(sys.base_prefix, "tcl", sub)
            if not os.environ.get(var) and os.path.exists(os.path.join(p, probe)):
                os.environ[var] = p
        import tkinter as tk
        import ctypes
        app = self.app
        s = self.size
        pos_file = os.path.join(DATA, "button-position.txt")
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        key = "#010203"
        root.configure(bg=key)
        root.attributes("-transparentcolor", key)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        x, y = sw - s - 40, sh - s - 140
        try:
            a, b = open(pos_file).read().split(",")
            x, y = int(a), int(b)
        except Exception:
            pass
        x = min(max(0, x), sw - s)
        y = min(max(0, y), sh - s)
        root.geometry("%dx%d+%d+%d" % (s, s, x, y))
        cv = tk.Canvas(root, width=s, height=s, bg=key, highlightthickness=0, bd=0)
        cv.pack()
        root.update_idletasks()
        root.update()
        # never take the focus away from the window being typed into
        user32 = ctypes.windll.user32
        user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        ex = user32.GetWindowLongPtrW(hwnd, -20)
        user32.SetWindowLongPtrW(hwnd, -20, ex | 0x08000000 | 0x00000080)  # no-activate, tool window
        from ctypes import wintypes
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_uint]

        def on_screen():
            return bool(user32.MonitorFromWindow(hwnd, 0))   # 0 = none if it is on no display

        def back_to_corner():
            # a display was unplugged or the layout changed: bring the button home to the bottom right
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            w, h = r.right - r.left, r.bottom - r.top
            sw2, sh2 = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            user32.SetWindowPos(hwnd, -1, max(0, sw2 - w - 40), max(0, sh2 - h - 140), 0, 0, 0x0001 | 0x0010)
            log("floating button moved back to the corner")

        def draw(state):
            cv.delete("all")
            m = max(4, s // 12)
            if state == "listening":      # blue disc, white centre (same as the tray icon)
                cv.create_oval(m, m, s - m, s - m, fill="#1E64C8", outline="#FFFFFF", width=3)
                c, r = s // 2, s // 8
                cv.create_oval(c - r, c - r, c + r, c + r, fill="#FFFFFF", outline="")
            elif state == "working":      # amber square
                cv.create_rectangle(m, m, s - m, s - m, fill="#E6A000", outline="#FFFFFF", width=3)
            else:                         # grey ring
                cv.create_oval(m, m, s - m, s - m, fill="#F2F2F2", outline="#787878", width=max(6, s // 12))

        st = {"x": 0, "y": 0, "wx": 0, "wy": 0, "moved": False}

        def press(e):
            st.update(x=e.x_root, y=e.y_root, wx=root.winfo_x(), wy=root.winfo_y(), moved=False)

        def move(e):
            dx, dy = e.x_root - st["x"], e.y_root - st["y"]
            if abs(dx) + abs(dy) > 12:
                st["moved"] = True
            if st["moved"]:
                root.geometry("+%d+%d" % (st["wx"] + dx, st["wy"] + dy))
                place_polish(st["wx"] + dx, st["wy"] + dy)

        def release(e):
            if st["moved"]:
                try:
                    with open(pos_file, "w") as f:
                        f.write("%d,%d" % (root.winfo_x(), root.winfo_y()))
                except Exception:
                    pass
            elif app.engine.ready():      # a tap, once the speech model is loaded
                threading.Thread(target=app.toggle, daemon=True).start()

        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", move)
        cv.bind("<ButtonRelease-1>", release)

        # --- the sparkle button: a tap polishes the text in the box you are typing in
        # it is fastened to the start button: always just above it (below it when there is no room), and they move together
        gap = 6
        pw = tk.Toplevel(root)
        pw.overrideredirect(True)
        pw.attributes("-topmost", True)
        pw.configure(bg=key)
        pw.attributes("-transparentcolor", key)
        px, py = x, y - s - gap
        if py < 0:
            py = y + s + gap
        pw.geometry("%dx%d+%d+%d" % (s, s, px, py))

        def place_polish(nx, ny):
            ty = ny - s - gap
            if ty < 0:
                ty = ny + s + gap
            pw.geometry("+%d+%d" % (nx, ty))
        pcv = tk.Canvas(pw, width=s, height=s, bg=key, highlightthickness=0, bd=0)
        pcv.pack()
        pw.update_idletasks()
        pw.update()
        phwnd = user32.GetParent(pw.winfo_id()) or pw.winfo_id()
        pex = user32.GetWindowLongPtrW(phwnd, -20)
        user32.SetWindowLongPtrW(phwnd, -20, pex | 0x08000000 | 0x00000080)  # no-activate, tool window
        pst = {"x": 0, "y": 0, "wx": 0, "wy": 0, "moved": False, "until": 0.0, "drawn": None}

        def draw_polish(busy):
            pcv.delete("all")
            m = max(4, s // 12)
            if busy:                      # amber while it works
                pcv.create_oval(m, m, s - m, s - m, fill="#E6A000", outline="#FFFFFF", width=3)
                col = "#FFFFFF"
            else:                         # pale disc, blue sparkle
                pcv.create_oval(m, m, s - m, s - m, fill="#F2F2F2", outline="#1E64C8", width=max(4, s // 20))
                col = "#1E64C8"

            def star(cx, cy, big, small):
                pts = [cx, cy - big, cx + small, cy - small, cx + big, cy, cx + small, cy + small,
                       cx, cy + big, cx - small, cy + small, cx - big, cy, cx - small, cy - small]
                pcv.create_polygon(pts, fill=col, outline="")

            c = s / 2
            star(c - s * 0.05, c + s * 0.05, s * 0.27, s * 0.07)
            star(c + s * 0.19, c - s * 0.2, s * 0.12, s * 0.035)

        def polish_home():
            # put the sparkle button just above the start button
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            ny = r.top - s - gap
            if ny < 0:
                ny = r.bottom + gap
            user32.SetWindowPos(phwnd, -1, max(0, r.left), ny, 0, 0, 0x0001 | 0x0010)

        def ppress(e):
            pst.update(x=e.x_root, y=e.y_root, wx=root.winfo_x(), wy=root.winfo_y(), moved=False)

        def pmove(e):
            # dragging the sparkle moves the start button too, and the sparkle follows it
            dx, dy = e.x_root - pst["x"], e.y_root - pst["y"]
            if abs(dx) + abs(dy) > 12:
                pst["moved"] = True
            if pst["moved"]:
                root.geometry("+%d+%d" % (pst["wx"] + dx, pst["wy"] + dy))
                place_polish(pst["wx"] + dx, pst["wy"] + dy)

        def prelease(e):
            if pst["moved"]:
                try:
                    with open(pos_file, "w") as f:
                        f.write("%d,%d" % (root.winfo_x(), root.winfo_y()))
                except Exception:
                    pass
            else:
                # a double tap: one stray touch (a finger scrolling past, a palm) must not start a polish
                now = time.time()
                if now - pst.get("tap", 0.0) <= 0.8:
                    pst["tap"] = 0.0
                    pst["until"] = now + float(app.s.get("polish_wait_s", "5")) + 1
                    threading.Thread(target=app.polish_now, daemon=True).start()
                else:
                    pst["tap"] = now

        pcv.bind("<ButtonPress-1>", ppress)
        pcv.bind("<B1-Motion>", pmove)
        pcv.bind("<ButtonRelease-1>", prelease)

        errs = {"n": 0, "lost": 0, "beat": 0}

        def tick():
            try:
                errs["beat"] += 1
                if errs["beat"] % 17 == 0 and self.shown:   # about every five seconds: is the window really there?
                    if user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd):
                        errs["lost"] = 0
                    else:
                        errs["lost"] += 1
                        if errs["lost"] >= 3:
                            log("floating button window lost, building it again")
                            root.quit()
                            return
                if app.state != self.drawn:
                    draw(app.state)
                    self.drawn = app.state
                busy = time.time() < pst["until"]
                if busy != pst["drawn"]:
                    draw_polish(busy)
                    pst["drawn"] = busy
                hidden = root.state() == "withdrawn"
                if self.shown and hidden:
                    root.deiconify()
                    pw.deiconify()
                elif not self.shown and not hidden:
                    root.withdraw()
                    pw.withdraw()
                if self.shown:
                    root.attributes("-topmost", True)
                    pw.attributes("-topmost", True)
                    need = self.reset or not on_screen()
                    if need:
                        self.reset = False
                        back_to_corner()
                    if need or not user32.MonitorFromWindow(phwnd, 0):
                        polish_home()
                errs["n"] = 0
            except Exception as e:
                errs["n"] += 1
                if errs["n"] == 1:
                    log("floating button tick error: %r" % (e,))
                if errs["n"] >= 50:   # failing every time for 15 seconds: build the window again
                    log("floating button keeps failing, building it again")
                    try:
                        root.quit()
                    except Exception:
                        pass
                    return
            root.after(300, tick)

        draw("off")
        tick()
        log("floating button shown")
        try:
            root.mainloop()
        finally:
            try:
                root.destroy()
            except Exception:
                pass


def usb_present(hardware):
    """Read present USB interfaces independently of PortAudio's cached device list."""
    import ctypes
    cm = ctypes.windll.cfgmgr32
    size = ctypes.c_ulong()
    flags = 0x101  # CM_GETIDLIST_FILTER_ENUMERATOR | CM_GETIDLIST_FILTER_PRESENT
    if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "USB", flags):
        return None
    buf = ctypes.create_unicode_buffer(size.value)
    if cm.CM_Get_Device_ID_ListW("USB", buf, size.value, flags):
        return None
    return any(item.upper().startswith("USB\\" + hardware.upper() + "\\")
               for item in buf[:].split("\0"))


class App:
    def __init__(self):
        self.s = load_settings()
        self.state = "off"
        self.button = None
        self.engine = Engine(self.s)
        self.out = Output(all_names(), self.s.get("auto_stops", "no") == "yes", make_boundary(self.s))
        self.dict_seen = None   # (size, time) of this PC's copy when it was last loaded
        self.q = queue.Queue()
        self.listening = False
        self.busy = False
        self.stream = None
        self.worker = None
        self.icon = None
        self.selected = False   # true just after the spoken "select all"
        self.hold_until = 0.0   # nothing is typed or deleted before this time (a polish is pasting)
        self.session_lock = threading.RLock()
        self.kvm = self.s.get("kvm_usb", "").strip() if self.s.get("microphone", "").strip() else ""
        self.usb_seen = None
        self.retry_at = None
        self.sessions = []               # (stream, flag) of every listening session that is running
        self.last_active = time.time()   # when something was last typed or a command was understood (not just noise)
        self.beeps = self.s.get("beeps", "yes") == "yes"
        self.stop_flag = threading.Event()

    # --- tray
    def img(self, state):
        from PIL import Image, ImageDraw
        im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        if state == "listening":      # solid blue disc, white centre
            d.ellipse((6, 6, 58, 58), fill=(30, 100, 200, 255))
            d.ellipse((24, 24, 40, 40), fill=(255, 255, 255, 255))
        elif state == "working":      # amber square
            d.rectangle((8, 8, 56, 56), fill=(230, 160, 0, 255))
        else:                         # grey ring
            d.ellipse((6, 6, 58, 58), outline=(120, 120, 120, 255), width=8)
        return im

    def say(self, text):
        log(text)
        try:
            self.icon.notify(text, "ChatRite Dictate")
        except Exception:
            pass

    def set_state(self, state):
        self.state = state
        try:
            self.icon.icon = self.img(state)
            self.icon.title = {"listening": "ChatRite Dictate: listening", "working": "ChatRite Dictate: working",
                               "connecting": "ChatRite Dictate: waiting for microphone audio",
                               "off": "ChatRite Dictate: off (%s to start)" % self.s.get("hotkey")}[state]
        except Exception:
            pass

    def polish_now(self):
        # same signal as the spoken word "polish": ChatRite picks the file up and polishes the text box
        try:
            with open(os.path.join(DATA, "polish.now"), "w", encoding="utf-8") as f:
                f.write("now")
            log("polish asked for (button)")
            self.out.last = "."  # the polished text ends a sentence, and the next phrase follows a space
            self.out.clear_tail()  # the text was replaced
            # speech heard meanwhile waits in the queue until the paste has finished, as with the spoken "polish"
            self.hold_until = time.time() + float(self.s.get("polish_wait_s", "5"))
        except Exception as e:
            log("polish button failed: %r" % (e,))

    # --- listening
    def pick_device(self):
        import sounddevice as sd
        want = self.s.get("microphone", "").strip().lower()
        if not want:
            return None
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and want in d["name"].lower():
                return i
        return None

    def open_microphone(self, sd, callback):
        def open_stream():
            device = self.pick_device()
            if device is None:
                if self.kvm:
                    raise sd.PortAudioError("Waiting for the configured KVM microphone")
                device = sd.default.device[0]
                if device < 0:
                    raise sd.PortAudioError("Windows has no default microphone. Reconnect it, then try again.")
            stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                    device=device, callback=callback)
            try:
                stream.start()
            except sd.PortAudioError:
                try:
                    stream.close()
                except sd.PortAudioError:
                    pass
                raise
            return stream

        try:
            if not sd._initialized:
                sd._initialize()
            return open_stream()
        except sd.PortAudioError:
            # Windows device IDs can change after a USB audio device disconnects.
            # Refresh PortAudio only when this process has no active stream.
            if self.sessions:
                raise
            log("refreshing microphone list after an open failure")
            if sd._initialized:
                sd._terminate()
            sd._initialize()
            return open_stream()

    def check_kvm(self, present, now):
        if present is None:
            return
        with self.session_lock:
            if present != self.usb_seen:
                self.usb_seen = present
                if not present:
                    self.stop("KVM microphone disconnected")
                    return
                if not self.listening:
                    self.retry_at = now + 1
            if not present:
                return
            if self.listening:
                if self.worker.is_alive() and now - self.frame_clock[0] < 3:
                    if self.frame_clock[1] and self.state == "connecting":
                        self.set_state("listening")
                    return
                self.stop("microphone stream stalled")
                self.retry_at = now + 1
            if self.retry_at is None or now < self.retry_at:
                return
            if self.worker and self.worker.is_alive():
                return  # let the previous recognition finish before resetting Output
            self.retry_at = now + 5
            import sounddevice as sd
            if sd._initialized:
                sd._terminate()
            sd._initialize()
            self._start()

    def kvm_loop(self):
        while True:
            try:
                self.check_kvm(usb_present(self.kvm), time.monotonic())
            except Exception as e:
                log("KVM check failed: " + type(e).__name__)
                time.sleep(4)
            time.sleep(0.5)

    def start(self):
        with self.session_lock:   # a tap and the hotkey at nearly the same moment must not start two sessions
            self._start()

    def _start(self):
        if self.listening:
            return
        if self.kvm and self.usb_seen is False:
            return
        if not self.engine.ready():
            self.say("Still loading the speech model. Try again in a moment.")
            beep("warn", self.beeps)
            return
        import sounddevice as sd
        self.out.reset()
        # every listening session gets its own flag and queue, so a loop still finishing a phrase after "off" can
        # never share sound with the loop of the next "on" (two loops each hearing alternate scraps heard nothing)
        self.stop_flag = threading.Event()
        flag = self.stop_flag
        q = queue.Queue()
        self.q = q

        self.frame_clock = clock = [time.monotonic(), False]

        def cb(indata, frames, t, status):
            clock[0] = time.monotonic()
            clock[1] = True
            q.put(indata[:, 0].copy())

        try:
            self.stream = self.open_microphone(sd, cb)
            self.sessions.append((self.stream, flag))
            try:
                self.mic_name = sd.query_devices(self.stream.device)["name"]
            except Exception:
                self.mic_name = "?"
            log("microphone: %s" % self.mic_name)
        except Exception as e:
            log("microphone failed: %r" % (e,))
            if self.retry_at is None:
                self.say("Could not open the microphone: %s" % e)
                beep("warn", self.beeps)
            return
        self.listening = True
        self.retry_at = None
        self.last_active = time.time()
        self.worker = threading.Thread(target=self.loop, args=(q, flag), daemon=True)
        self.worker.start()
        self.set_state("connecting" if self.kvm and not clock[1] else "listening")
        beep("on", self.beeps)
        log("listening started")

    def stop(self, why="stopped"):
        with self.session_lock:
            self.retry_at = None
            if not self.listening and not self.sessions:
                return
            self.listening = False
            # stop every session that was ever started, so none can be left running and typing a second copy
            for stream, flag in self.sessions:
                flag.set()
                try:
                    if self.kvm:
                        stream.abort()
                    else:
                        stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            if len(self.sessions) > 1:
                log("stopped %d listening sessions (there should only be one)" % len(self.sessions))
            self.sessions = []
            self.stop_flag.set()
            self.set_state("off")
            beep("off", self.beeps)
            log("listening " + why)

    def toggle(self):
        if self.listening:
            self.stop("switched off")
        else:
            self.start()

    def loop(self, q, stop_flag):
        min_speech_ms = int(self.s.get("min_speech_ms", "300"))
        if self.engine.cloud:
            # Keep brief noises out of Groq even with the older 120 ms setting.
            min_speech_ms = max(300, min_speech_ms)
        ep = Endpointer(silence_s=int(self.s.get("silence_ms", "600")) / 1000.0,
                        min_speech_s=min_speech_ms / 1000.0,
                        threshold=float(self.s.get("threshold", "0")))
        idle = float(self.s.get("idle_timeout_s", "90"))
        t_on, heard, warned = time.time(), 0, False
        import numpy as np
        stream = None
        streaming = bool(self.engine.cloud and getattr(self.engine, "cloud_kind", "") == "soniox"
                         and self.s.get("soniox_streaming", "yes").strip().lower() == "yes")
        if streaming:
            log("streaming to Soniox while you speak")
        while not stop_flag.is_set():
            try:
                blk = q.get(timeout=0.2)
            except queue.Empty:
                blk = None
            if blk is not None:
                if float((blk * blk).mean()) > 4e-6:   # a block with any real sound in it (about 0.002 of full scale)
                    heard += 1
            if not warned and time.time() - t_on > 15 and heard < 5:
                # Windows can quietly switch the default microphone to something that is not plugged into anything
                warned = True
                log("no sound from the microphone in 15 seconds (%s)" % getattr(self, "mic_name", "?"))
                self.say("No sound from the microphone (%s). Check which microphone Windows is using." % getattr(self, "mic_name", "?"))
            if blk is not None:
                was_in = ep.in_speech
                utts = ep.feed(blk)
                if streaming:
                    try:
                        if not was_in and ep.in_speech:        # speech has just begun: open Soniox and send what we have so far
                            stream = self.engine.soniox_stream()
                            stream.feed(np.concatenate(ep.buf))
                        elif was_in and ep.in_speech and stream is not None:
                            stream.feed(blk)
                    except Exception as e:
                        log("streaming could not start: %s" % (e,))
                        stream = None
                    if was_in and not ep.in_speech and stream is not None and not utts:
                        stream.abort()                        # too short to be speech: nothing to recognise
                        stream = None
                for utt in utts:
                    if stop_flag.is_set():
                        break          # switched off while the phrase was being cut: do not type it
                    st, stream = stream, None
                    self.handle(utt, st, stop_flag)
            # "quiet" means nothing was understood: a fan, a television or a clatter must not keep it switched on
            if idle > 0 and not ep.in_speech and not self.busy and time.time() - self.last_active > idle and q.empty():
                self.say("Switched off after %d seconds of quiet." % idle)
                if not stop_flag.is_set():
                    self.stop("timed out")
                break
        if stream is not None:
            stream.abort()

    def screenshot(self):
        """Spoken "screenshot": opens the Snipping Tool's capture overlay (the screen dims; drag to choose, or tap a mode).
        With screenshot = printscreen in dictate.ini it presses the Print Screen key instead."""
        if self.s.get("screenshot", "snip").strip().lower() == "printscreen":
            press_keys([0x2C])
            log("screenshot: pressed Print Screen")
            return
        try:
            os.startfile("ms-screenclip:")    # Windows' own address for the Snipping Tool; no key presses involved
            log("screenshot: opened the Snipping Tool")
        except Exception as e:
            log("screenshot: could not open the Snipping Tool (%r), pressing Print Screen instead" % (e,))
            press_keys([0x2C])

    def do_delete(self, cmd):
        """Spoken deleting, counted from the text Dictate typed itself (see Output.pop_phrase and pop_words)."""
        kind, n = cmd
        o = self.out
        time.sleep(0.15)                      # let the text typed just before land in the box first
        selected = self.selected              # "select all" came just before
        self.selected = False
        if kind == "select_all":
            if self.s.get("select_all", "page").strip().lower() == "field":
                select_field()                # only inside the text box being typed in
            else:
                press_keys([0x11, 0x41])      # Ctrl+A: a text box, or all the text on a web page or document
                time.sleep(0.05)
            self.selected = True
            log("selected all")
            return
        if kind == "undo":
            press_keys([0x11, 0x5A])
            o.clear_tail()                    # what the editor undid is unknown
            o.last = ""
            log("undo")
            return
        if kind == "copy":
            press_keys([0x11, 0x43])          # Ctrl+C: nothing changes in the box, so a selection stays a selection
            self.selected = selected
            log("copy")
            return
        if kind == "cut":
            press_keys([0x11, 0x58])          # Ctrl+X
            o.clear_tail()                    # what was cut is unknown
            o.last = "\n" if selected else ""
            log("cut")
            return
        if kind == "redo":
            press_keys([0x11, 0x59])
            o.clear_tail()
            o.last = ""
            log("redo")
            return
        if kind == "delete_line":
            press_keys([0x10, 0x24])          # Shift+Home: select back to the start of the line
            press_backspace(1)
            o.clear_tail()
            o.last = "\n"                     # a line start: the next phrase begins with a capital
            log("deleted the line")
            return
        if kind == "delete_sentence":
            count = o.pop_sentence()
            if count:
                press_backspace(count)
                o.last = o.tail[-200:].strip()
                log("deleted the last sentence (%d characters)" % count)
            else:
                log("nothing to delete: Dictate has typed nothing since it started listening")
            return
        if kind == "backspace":
            press_backspace(n)
            o.tail = o.tail[:-n] if len(o.tail) > n else ""
            o.typed = []
            o.last = o.tail[-200:].strip()
            log("backspace x%d" % n)
            return
        if kind == "delete_that" and selected:
            press_backspace(1)                # removes the selection
            o.clear_tail()
            o.last = "\n"
            log("deleted the selection")
            return
        if kind == "delete_all":
            # select the whole text box, then Backspace (not Delete: in a file list Backspace only goes up a folder,
            # Delete would bin the files)
            select_field()
            press_backspace(1)
            o.clear_tail()
            o.last = "\n"  # an empty box: the next phrase starts with a capital letter
            log("deleted everything")
            return
        count = o.pop_phrase() if kind == "delete_that" else o.pop_words(n)
        if count:
            press_backspace(count)
            rest = o.tail[-200:].strip()
            o.last = rest
            log("deleted %d characters (%s)" % (count, "last phrase" if kind == "delete_that" else "%d word(s)" % n))
        elif kind == "delete_words":
            # nothing typed by Dictate is on record (typed by hand, pasted or polished): let the editor count the words
            for _ in range(n):
                press_keys([0x11, 0x08])
            o.last = ""
            log("deleted %d word(s) with Ctrl+Backspace" % n)
        else:
            log("nothing to delete: Dictate has typed nothing since it started listening")

    def handle(self, audio, stream=None, stop_flag=None):
        t0 = time.monotonic()
        typing_seconds = 0.0
        self.set_state("working")
        try:
            text = None
            if stream is not None:
                try:
                    text = stream.finish()
                except Exception as e:
                    log("streaming engine failed: %s (sending the phrase whole instead)" % (e,))
            if text is None:
                text = self.engine.transcribe(audio, self.out.last)
            secs = time.monotonic() - t0
            wait = self.hold_until - time.time()
            if wait > 0:
                time.sleep(wait)   # a polish is still pasting: do not type or delete on top of it
            if self.kvm and stop_flag is not None and stop_flag.is_set():
                return  # never deliver a late command into another session
            cmd = parse_command(text, self.out.cmd_phrases) if text else None
            if cmd:
                self.last_active = time.time()
            if self.selected and not (cmd and cmd[0] in ("delete_that", "select_all", "copy")):
                # typing or another command replaces the selection, so what was typed before is gone
                self.selected = False
                self.out.clear_tail()
            if cmd and cmd[0] == "newline":
                press_shift_enter(cmd[1])
                self.out.newline(cmd[1])
            elif cmd and cmd[0] == "enter":
                # only when asked for by voice: this is the one place a plain Enter is pressed (it sends chat messages)
                press_keys([0x0D])
                self.out.newline(1)
            elif cmd and cmd[0] == "paste":
                press_keys([0x11, 0x56])
                self.out.last = "."  # pasted text counts as a finished sentence; the next phrase starts a new one
                self.out.clear_tail()  # the pasted length is unknown
            elif cmd and cmd[0] in ("delete_that", "delete_words", "delete_all", "select_all", "undo",
                                    "delete_line", "delete_sentence", "backspace", "redo", "cut", "copy"):
                self.do_delete(cmd)
            elif cmd and cmd[0] == "screenshot":
                self.screenshot()
            elif cmd and cmd[0] == "allcaps":
                self.out.upper_next = True
                log("the next word will be in capitals")
            elif cmd and cmd[0] == "caps":
                self.out.cap_next = True
                log("the next word will start with a capital")
            elif cmd and cmd[0] == "case":
                self.out.case_mode = "upper" if cmd[1] == "upper" else "default"
                log("letter case: %s" % ("all capitals" if cmd[1] == "upper" else "normal"))
            elif cmd and cmd[0] == "stop":
                self.stop("stopped by voice")
                return
            elif cmd and cmd[0] == "polish":
                # ChatRite (the other program) does the polishing: it takes the selection, or the whole box
                # a small signal file, which ChatRite checks for; sending the hotkey as keystrokes was not reliable
                with open(os.path.join(DATA, "polish.now"), "w", encoding="utf-8") as f:
                    f.write("now")
                log("polish asked for")
                # speech heard meanwhile waits in the queue, so nothing is lost; give the paste time to finish
                time.sleep(float(self.s.get("polish_wait_s", "5")))
                self.out.last = "."  # the polished text ends a sentence, and the next phrase follows a space
                self.out.clear_tail()  # the text was replaced
            else:
                typed = self.out.prepare(text)
                if typed:
                    typing_started = time.monotonic()
                    self.type_out(typed)
                    typing_seconds = time.monotonic() - typing_started
                    self.out.remember(typed)
                    self.last_active = time.time()
            log("phrase %.1fs of speech, %.2fs to recognise, %d characters, %.2fs to send keys or paste, %.2fs total processing"
                % (len(audio) / RATE, secs, len(text), typing_seconds, time.monotonic() - t0))
        except Exception as e:
            log("phrase failed: %r" % (e,))
        finally:
            if self.listening:
                self.set_state("listening")

    # --- typing: by key presses, or by pasting for remote windows
    def typing_mode(self):
        return getattr(self, "typing_override", None) or self.s.get("typing", "auto").strip().lower()

    def type_out(self, s):
        mode = self.typing_mode()
        remote = mode in ("paste", "scan")
        if mode == "auto":
            try:
                remote = wants_paste(foreground_title(), self.s.get("paste_windows", ""))
            except Exception:
                remote = False
        # in a remote window: real key presses (default) or pasting; "paste" and "scan" force one of them everywhere
        how = mode if mode in ("paste", "scan") else self.s.get("remote_typing", "scan").strip().lower()
        paste = remote and how == "paste"
        kind = "pasting" if paste else ("real key presses" if remote else "Unicode key presses")
        if kind != getattr(self, "last_kind", None):   # say so in the log each time it changes (never the text or the window title)
            self.last_kind = kind
            log("typing by %s (mode %s)" % (kind, mode))
        if remote and not paste:
            try:
                type_scan(s)
                return
            except Exception as e:
                log("real key typing failed (%r), typing the ordinary way instead" % (e,))
                type_text(s)
                return
        if paste:
            try:
                kept = paste_text(s, parse_keys(self.s.get("paste_keys", "ctrl+v")),
                                  float(self.s.get("paste_before_ms", "350")) / 1000.0,
                                  float(self.s.get("paste_after_ms", "450")) / 1000.0)
                if not kept and not getattr(self, "warned_clip", False):
                    self.warned_clip = True
                    log("typed by pasting; the clipboard held something other than text, which is now replaced")
                return
            except Exception as e:
                log("paste typing failed (%r), typing the keys instead" % (e,))
        type_text(s)

    def cycle_typing(self):
        order = ["auto", "scan", "paste", "keys"]
        cur = self.typing_mode()
        nxt = order[(order.index(cur) + 1) % 4] if cur in order else "auto"
        self.typing_override = nxt
        self.say({"auto": "Typing: automatic (real key presses in remote windows).",
                  "scan": "Typing: always real key presses (for remote windows).",
                  "paste": "Typing: always by pasting.", "keys": "Typing: always ordinary key presses."}[nxt])

    # --- updates
    def fetch(self, name):
        req = urllib.request.Request(UPDATE_URL + name + "?t=" + str(int(time.time())))
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8")

    def check_update(self, manual=False):
        try:
            ver = int(re.sub(r"\D", "", self.fetch("version.txt")) or 0)
            if ver <= VERSION:
                if manual:
                    self.say("You have the newest version (%d)." % VERSION)
                return
            new = self.fetch("dictate.py")
            m = re.search(r"^VERSION = (\d+)\s*$", new, re.M)
            if not m or int(m.group(1)) != ver or "# CHATRITE-DICTATE-END" not in new:
                if manual:
                    self.say("The update did not download properly. Nothing was changed.")
                return
            me = os.path.abspath(__file__)
            try:
                import shutil
                shutil.copyfile(me, os.path.join(os.path.dirname(me), "dictate.previous.py"))
            except Exception:
                pass
            with open(me + ".new", "w", encoding="utf-8", newline="\n") as f:
                f.write(new)
            os.replace(me + ".new", me)
            self.say("Updated to version %d. Restarting..." % ver)
            time.sleep(1.5)
            self.stop("restarting for an update")
            subprocess.Popen([sys.executable, me])
            os._exit(0)
        except Exception as e:
            log("update check failed: %r" % (e,))
            if manual:
                self.say("Could not check for updates just now.")

    # --- personal dictionary, shared through a synced folder
    def refresh_dictionary(self):
        shared = find_shared_dictionary(self.s.get("shared_dictionary", ""))
        try:
            status = sync_dictionary(DICT_LOCAL, shared, DICT_BASE)
        except Exception as e:
            status = "sync failed"
            log("dictionary sync failed: %r" % (e,))
        try:
            st = os.stat(DICT_LOCAL)
            seen = (st.st_size, st.st_mtime)
        except Exception:
            seen = None
        if seen != self.dict_seen:
            d = read_dictionary(DICT_LOCAL)
            names = load_vocab()
            for n in dictionary_names(d):
                if n not in names:
                    names.append(n)
            self.out.set_dictionary(d, names)
            self.engine.names = names
            self.dict_seen = seen
            log("dictionary: %d entries, %d usable here, %d spoken commands (%s)" % (
                len(d), len(active_entries(d)), len(command_entries(d)), status))
        return status

    def dictionary_loop(self):
        while True:
            self.refresh_dictionary()
            time.sleep(60)

    def edit_dictionary(self):
        shared = find_shared_dictionary(self.s.get("shared_dictionary", ""))
        path = DICT_LOCAL
        if shared and os.path.exists(shared):
            path = shared
        elif not os.path.exists(DICT_LOCAL):
            try:
                write_dictionary(DICT_LOCAL, {})
            except Exception:
                return
        try:
            subprocess.Popen(["notepad.exe", path])
        except Exception:
            pass

    def update_loop(self):
        time.sleep(20)
        while True:
            self.check_update(False)
            time.sleep(6 * 3600)

    # --- start-up
    def heartbeat_loop(self):
        # a small file touched every 15 seconds, so an outside check can tell a working Dictate from a stuck one
        path = os.path.join(DATA, "dictate.alive")
        while True:
            try:
                with open(path, "w") as f:
                    f.write(str(int(time.time())))
            except Exception:
                pass
            time.sleep(15)

    def background(self, icon):
        threading.Thread(target=self.heartbeat_loop, daemon=True).start()
        icon.visible = True
        try:
            self.engine.load(self.say)
            self.say("Ready. Press %s to start listening, and again to stop. (Using the %s.)" % (self.s.get("hotkey"), self.engine.device))
        except Exception as e:
            log("model load failed: %r" % (e,))
            self.say("Could not load the speech model: %s" % e)
        try:
            import faulthandler
            faulthandler.cancel_dump_traceback_later()
        except Exception:
            pass
        try:
            import keyboard
            keyboard.add_hotkey(self.s.get("hotkey"), self.toggle)
        except Exception as e:
            log("hotkey failed: %r" % (e,))
            self.say("Could not set the hotkey: %s" % e)
        threading.Thread(target=self.update_loop, daemon=True).start()
        threading.Thread(target=self.dictionary_loop, daemon=True).start()
        if self.kvm:
            threading.Thread(target=self.kvm_loop, daemon=True).start()
        if self.s.get("floating_button", "no") == "yes":
            self.button = FloatButton(self)
            threading.Thread(target=self.button_loop, daemon=True).start()

    def button_loop(self):
        # if the button's window ever goes missing or its thread ends, build it again (it used to vanish for good)
        while True:
            self.button.run()
            log("floating button stopped, starting it again")
            time.sleep(3)
            shown = self.button.shown
            self.button = FloatButton(self)
            self.button.shown = shown

    def toggle_button(self):
        if self.button is not None:
            self.button.shown = not self.button.shown

    def home_button(self):
        if self.button is not None:
            self.button.shown = True
            self.button.reset = True

    def run(self):
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem("Start or stop listening (%s)" % self.s.get("hotkey"), lambda i, it: self.toggle(), default=True),
            pystray.MenuItem("Show or hide the floating button", lambda i, it: self.toggle_button()),
            pystray.MenuItem("Bring the floating button back to the corner", lambda i, it: self.home_button()),
            pystray.MenuItem(lambda item: "Typing: %s (click to change)" % self.typing_mode(), lambda i, it: self.cycle_typing()),
            pystray.MenuItem("Edit my words and names",lambda i, it: os.startfile(VOCAB) if os.path.exists(VOCAB) else None),
            pystray.MenuItem("Edit my dictionary (shared)", lambda i, it: self.edit_dictionary()),
            pystray.MenuItem("Cloud speech: enter or change my Groq key...", lambda i, it: threading.Thread(target=ask_groq_key, daemon=True).start()),
            pystray.MenuItem("Cloud speech: enter or change my Soniox key...", lambda i, it: threading.Thread(target=ask_soniox_key, daemon=True).start()),
            pystray.MenuItem("Settings file", lambda i, it: os.startfile(INI)),
            pystray.MenuItem("Open the log folder", lambda i, it: os.startfile(DATA)),
            pystray.MenuItem("Check for updates now", lambda i, it: threading.Thread(target=self.check_update, args=(True,), daemon=True).start()),
            pystray.MenuItem("Version %d" % VERSION, None, enabled=False),
            pystray.MenuItem("Quit", lambda i, it: (self.stop("quit"), i.stop())),
        )
        self.icon = pystray.Icon("chatrite-dictate", self.img("off"), "ChatRite Dictate: loading", menu)
        self.icon.run(setup=self.background)


def main():
    os.makedirs(DATA, exist_ok=True)
    try:  # if the program ever dies hard, leave a note of where (no text of yours is in it)
        import faulthandler
        global _crash_file
        _crash_file = open(os.path.join(DATA, "dictate-crash.txt"), "a")
        faulthandler.enable(file=_crash_file, all_threads=True)
        # if start-up has not finished in two minutes, note where every thread is stuck (cancelled once it is ready)
        faulthandler.dump_traceback_later(120, repeat=True, file=_crash_file)
    except Exception:
        pass
    try:  # sharp, correctly sized floating button on high-resolution screens
        import ctypes
        try:  # per-monitor aware, so the button keeps its size when displays come and go
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
    try:  # pythonw has no console; keep any library messages in the log
        sys.stdout = sys.stderr = open(os.path.join(DATA, "dictate-console.txt"), "a", buffering=1, encoding="utf-8")
    except Exception:
        pass
    # after an update the old copy is still shutting down for a moment, so wait for it before giving up
    for _ in range(20):
        if not already_running():
            break
        time.sleep(0.5)
    else:
        return
    App().run()


if __name__ == "__main__":
    main()
# CHATRITE-DICTATE-END
