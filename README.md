# Captain

**Edit Resolve timelines like a document.**

Captain turns a clip into a word-level transcript, lets you delete, reorder, and
auto-trim like you’re editing text, then applies those cuts back into DaVinci
Resolve — replace in place, ripple, or a new timeline. Create styled Text+ captions
from the transcript, with editable breaks, word-by-word mode, and optional write-on
animation. Transcription runs locally with Whisper. Works on **Resolve Free and Studio**.

<img width="1800" height="1093" alt="Screenshot 2026-07-18 at 8 50 33 AM" src="https://github.com/user-attachments/assets/737f202e-ee13-4982-839d-5ebb9ad557f9" />


## Why Us?

Video editing still forces you to scrub waveforms and guess where words start.
Captain flips that: speak once, read the transcript, cut with the keyboard.
Silence markers and retake detection handle manual cleanup that would've taken hours
in seconds. Powered by local, offline Whisper AI, so you know your data never leaves your
machine. 

## Install (macOS)

**Requirements:** DaVinci Resolve Free or Studio (not the Mac App Store build),
Python 3.11–3.13, FFmpeg on your PATH (`brew install ffmpeg`), 1.6 GB for the
default Whisper model on first use (up to 3.1 GB; see [Whisper models](#whisper-models)).

Latest release (recommended):

```bash
curl -fsSL https://github.com/Flapjackpants/Captain/archive/refs/tags/v1.1.0.tar.gz | tar xz && bash Captain-1.1.0/setupfiles/install-mac.sh
```

Latest development version (`main` branch; newest fixes, may be unstable):

```bash
curl -fsSL https://github.com/Flapjackpants/Captain/archive/refs/heads/main.tar.gz | tar xz && bash Captain-main/setupfiles/install-mac.sh
```

Fully quit and reopen Resolve, open a project, then:

**Workspace → Scripts → Captain**

Leave the script running until you quit Captain.

From a local clone (development):

```bash
bash setupfiles/install-mac.sh
```

### Whisper models

Pick a model in Captain's Settings; it downloads once on first use.

| Model | Download | Notes |
| --- | --- | --- |
| `small` | 0.5 GB | Fastest, least accurate. |
| `medium` | 1.5 GB | Faster than large models, less accurate. |
| `large-v3-turbo` (default) | 1.6 GB | Near large-v3 accuracy at a fraction of the time. |
| `large-v3` | 3.1 GB | Most accurate standard model; slowest. |
| `crisperwhisper` | 3.1 GB | Verbatim: keeps fillers (`[UM]`, `[UH]`), repeats and false starts. About as slow as large-v3. CC BY-NC 4.0 (non-commercial use only). |

## Usage

1. **Workspace → Scripts → Captain**
2. Pick a clip (or **Use Playhead Clip**) → **Transcribe** → edit → **Apply**
3. Optional: **Import Script…** (`.txt` / `.fountain` / `.srt` / `.vtt`) to
   color-compare against what was said

**Edit:** Delete removes selected words and trims silences, or restores them
if all are already removed · Cmd+X / Cmd+V
cut-paste · Cmd+Z / Cmd+Shift+Z undo/redo · click jumps the playhead ·
**Trim Silence** / **Remove Repeats** for auto-trims · silence markers (`…`)
show long gaps; struck = will be trimmed.
**Remove Repeats** strikes false starts that the next phrase re-says, even with
slightly different words. Settings switches between Smart and Exact detection and
sets sensitivity; Cmd+Z reverts a pass.

**Captions:** Select a video clip or place the playhead over one, then click
**Create Captions**. Captions are Text+ title clips appended from a template in the
Media Pool's `Captain` bin. The installer copies `scripts/caption-template.drb` (a
Resolve bin export containing one Text+ title) and Captain imports it on first use;
without it, Captain creates the template itself on first use and saves the `.drb` for
later projects.
Return splits a line at the caret; Backspace at a line start (or Delete) merges it
into the previous line; right-click a line for merge/split. Undo/redo is supported.
Style and preview Text+ titles, with auto-fit, word-by-word, hold-through-silence,
linked scale controls, and optional write-on. Fusion and compound timeline clips
can be transcribed using audio rendered from their selected timeline range. To
transcribe a compound clip's children separately and merge the results at their
timeline positions, open the compound clip in its own timeline in Resolve,
refresh Captain, then use **Transcribe Timeline…**. Select only clips that
contain the dialogue you want. Merged timeline transcripts can be captioned on
that open timeline; clip-level Apply is disabled because the transcript spans
multiple source clips.

**Script colors:** white = match · blue = in script only · magenta = in video
only · red = mismatch · gray strikethrough = removed.

## Technical breakdown

```
Workspace → Scripts → Captain.lua   (Resolve Lua, live resolve handle)
        │
        ├─ JSON-RPC over files in
        │  ~/Library/Application Support/Captain/bridge/
        │
        └─ spawns Captain UI (venv + PySide6 + faster-whisper)
```

| Layer | Role |
| --- | --- |
| **Captain.lua** | Resolve Scripts entry; owns the live `resolve` API and the bridge loop |
| **Bridge** | File-based JSON-RPC between Lua and the Python UI |
| **faster-whisper** | Offline transcription with word-level timestamps |
| **Transcript model** | Ordered words, removed set, silence cuts, saved caption breaks; `keep_ranges()` drives assembly |
| **GUI** | PySide6 transcript editor: lines, silence markers, caption breaks, search, script compare, Text+ caption preview/settings |
| **Assemble / captions** | Maps keep ranges to Resolve timeline ops; creates frame-ranged Text+ titles on an available video track |

Apply modes: **replace in place** (default, non-ripple), **replace with ripple**,
or **new timeline** (`{clip} [Captain] {n}`).

Config lives at `~/Library/Application Support/Captain/config.json`
(Whisper model/device, language, silence thresholds, repeat detection mode and
sensitivity, repeat n-gram size, and last-used caption settings).

## Development

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt -e ".[dev]"
.venv/bin/python -m pytest
```

*Not affiliated with Blackmagic Design.*
