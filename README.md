# peon-ping

**Warcraft III Peon voice notifications for Claude Code agents.**

Your Claude Code agents speak to you in Orc. Every hook event — task complete, error, waiting for input — plays a contextual Peon voice line, cloned from the original WC3 audio, and pops up an animated Peon portrait in the top-left corner of your screen. Multiple agents running in parallel each get a distinct voice character and colored border so you know at a glance which one pinged you.

---

## How It Works

```
Claude Code Hook Event
        │
        ▼ (stdin JSON: category, session_id, transcript_summary)
┌───────────────────┐
│    peon.sh        │  ~50ms  ← Python block runs inline
│  decision engine  │         ← reads config, manifest, state
│                   │         ← selects sound + animation + color
└────────┬──────────┘
         │
    ┌────┴──────────────────────────────────────────┐
    │                                               │
    ▼  (if dynamic cache has clips)                 ▼  (background)
┌──────────────────┐                   ┌────────────────────────┐
│  cached WAV clip │                   │  dynamic_peon_tts.py   │  ~8-15s
│  peon_aX_*.wav   │                   │  Claude Haiku → line   │
│  ffprobe → dur   │                   │  Chatterbox TTS → WAV  │
└────────┬─────────┘                   │  writes .wav + .txt    │
         │                             └────────────────────────┘
         │ play_sound (afplay/paplay)
         │
         ▼  (parallel, non-blocking)
┌──────────────────────┐
│   peon_overlay       │  Swift binary
│   WKWebView popup    │  top-left corner, above all windows
│   action GIF → idle  │  duration = audio_length + 1.5s
│   colored border     │  agent color from session_id hash
│   subtitle text      │  spoken line from .txt sidecar
└──────────────────────┘
```

1. Claude Code fires a `PostToolUse` / `Stop` / `Notification` hook, passing JSON on stdin
2. The embedded Python block classifies the event into one of 7 categories, resolves the correct WAV and GIF from `openpeon.json`, and emits shell variables
3. `play_sound` plays the WAV via `afplay` (macOS) or `paplay` (Linux)
4. `peon_overlay` is launched in parallel — invisible until WebKit renders frame 0, then fades in
5. The overlay shows the action GIF while TTS audio plays, then JS-swaps to the idle loop; fades out when audio ends
6. In the background, `dynamic_peon_tts.py` generates a new contextual clip for the *next* notification via Claude Haiku + Chatterbox TTS and writes it to the cache

**All audio is pre-measured with `ffprobe`; overlay duration = audio clip length + 1.5s exactly.**

---

## Architecture

```
peon/
├── peon.sh                      # Main hook — 3629 lines
│   ├── detect_platform()        # mac / linux / wsl / devcontainer / ssh
│   ├── detect_headphones()      # system_profiler / wpctl / pactl
│   ├── play_sound()             # afplay (mac), paplay (linux), mpg123 fallback
│   ├── [Python block]           # ~400 lines inline; reads config + manifest,
│   │                            #   selects sound/animation, resolves dynamic cache,
│   │                            #   computes agent color from session_id hash
│   └── _run_sound_and_notify()  # plays audio + launches overlay in parallel
│
├── peon_overlay.swift           # macOS floating window — 142 lines
│   ├── NavReady delegate        # delays fade-in until WKWebView didFinishNavigation
│   ├── WKWebView HTML           # base64 action GIF + idle GIF embedded inline
│   └── JS setTimeout swap       # action → idle at (duration - 1.5s)
│
├── scripts/
│   └── dynamic_peon_tts.py      # Background TTS generator — 252 lines
│       ├── get_peon_line_llm()  # Claude Haiku via `claude --print` subprocess
│       ├── get_peon_line()      # keyword-scored fallback from PEON_TEMPLATES
│       └── generate_audio()    # Chatterbox TTS, MPS device, ffmpeg normalize
│
├── packs/
│   └── peon/
│       ├── openpeon.json        # CESP v1.0 manifest — 7 categories, 46 clips
│       ├── sounds/              # 46 WAV clips (WC3 Peon lines, 22050 Hz mono)
│       └── animations/         # 50 GIF animations (300×300px, WC3 sprite renders)
│
└── reference_audio/
    └── peon_reference.wav       # Voice clone reference for Chatterbox TTS
```

---

## Key Engineering Decisions

### Why inline Python inside a bash script?

The hook must be a single executable file — Claude Code's `settings.json` hooks point to one script. Embedding Python as a heredoc in bash lets the decision engine (manifest parsing, category matching, state tracking, dynamic cache resolution) stay in Python while the audio/process management stays in bash. The Python block runs once per hook event via `python3 <<< "$INPUT"` and emits shell variables that the rest of the script reads.

### Why WKWebView instead of NSImageView for GIF display?

`NSImageView` renders animated GIFs by compositing each frame against the GIF's *own* background color (black from gifsicle optimization), not against any NSView/CALayer behind it. Every approach to set a background color (NSBox, CALayer, NSColor) failed because AppKit's GIF animation path bypasses the view hierarchy entirely. `WKWebView` handles GIF transparency correctly via CSS `background`. The GIF is embedded as a base64 data URL because `WKWebView` blocks `file://` URLs when `baseURL` is nil.

### Why delay the fade-in until `didFinishNavigation`?

Without the navigation delegate, `window.alphaValue` starts animating to 1.0 immediately at launch while WebKit is still decoding the base64 GIF. The user sees 1-2 seconds of colored background before the orc appears, making the visible overlay window very brief. `didFinishNavigation` fires only once WebKit has painted frame 0, so the orc is visible from the first pixel the user sees.

### Why two-phase TTS (cache + background generation)?

Chatterbox TTS on Apple MPS takes 8-15 seconds to generate a 2-second clip. Blocking the hook on TTS generation would add unacceptable latency to every agent event. Instead, the hook plays a previously-cached clip immediately and fires TTS generation in a `disown`ed background subprocess. The cache grows over time; cold-start notifications use static pack clips as fallback.

### Agent color and voice selection

Agent identity is derived from `session_id[-3:]` parsed as hex, then `% 6` to index into 6 color/voice profiles. This is deterministic — the same agent always gets the same color and voice, with no stored state. The 6 voice profiles vary Chatterbox's `exaggeration` (0.2–0.9) and `cfg_weight` (0.2–0.8) to produce distinct characters from a single reference recording.

**Why Not X?**

| Alternative | Rejected because |
|-------------|-----------------|
| Voxtral TTS | Generic TTS with weak voice conditioning — output sounds human, not orc |
| NSImageView for GIF | Composites against GIF background (black), not AppKit view hierarchy — unfixable |
| Synchronous TTS generation | 8-15s latency per hook event is unacceptable |
| Separate process for Python | Adds process spawn overhead; inline heredoc is ~0ms |
| GIF transparency via gifsicle `-O3` | Creates inter-frame transparent pixels that expose the black GIF background |
| `NSScreen.main` for display targeting | Returns screen with focused window, not primary display — wrong monitor |

---

## Tech Stack

| Layer | Technology | Detail |
|-------|-----------|--------|
| Hook runtime | Bash + inline Python 3 | Single-file hook; Python for logic, bash for process control |
| TTS voice clone | Chatterbox TTS | `ChatterboxTTS.from_pretrained(device="mps")`, Apple Silicon MPS |
| LLM line generation | Claude Haiku 4.5 | `claude --print` subprocess, Claude Max OAuth (no API key needed) |
| Audio playback | afplay (macOS) / paplay (Linux) | Native OS audio, no dependencies |
| Overlay window | Swift + AppKit + WKWebView | Compiled binary, `.accessory` activation policy, no dock icon |
| GIF animations | WC3 sprite renders | 300×300px, exported from Warcraft III model viewer |
| Audio normalization | ffmpeg | `loudnorm=I=-16:TP=-1.5:LRA=11`, silence trimming, 22050 Hz mono |
| Audio duration | ffprobe | Overlay timing derived from actual clip length |
| Pack format | CESP v1.0 (openpeon.json) | Category → sounds array with keyword matching and animation references |

---

## Prerequisites

- **macOS** (primary) or Linux with PulseAudio
- **Swift** — `swiftc` for compiling `peon_overlay.swift` (ships with Xcode Command Line Tools)
- **Python 3.11+** — for `dynamic_peon_tts.py`
- **ffmpeg + ffprobe** — `brew install ffmpeg`
- **Claude Code CLI** — authenticated with Claude Max plan (for LLM line generation)
- **Chatterbox TTS** — `pip install chatterbox-tts` in a venv; requires PyTorch with MPS support
- **gifsicle** (optional) — `brew install gifsicle`, for pack optimization

---

## Getting Started

```bash
# 1. Clone the repo
git clone https://github.com/a36tran/peon-ping ~/peon

# 2. Compile the overlay binary
cd ~/peon
swiftc peon_overlay.swift -o peon_overlay -O

# 3. Create the venv and install TTS dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install chatterbox-tts torch torchaudio

# 4. Install the hook — copy peon.sh to Claude Code hooks directory
mkdir -p ~/.claude/hooks/peon-ping
cp peon.sh ~/.claude/hooks/peon-ping/
cp peon_overlay ~/.claude/hooks/peon-ping/
cp -r packs ~/.claude/hooks/peon-ping/
cp -r reference_audio ~/peon/  # already there if cloned to ~/peon

# 5. Register the hook in ~/.claude/settings.json
# Add to "hooks" > "PostToolUse" and "Stop":
# {
#   "matcher": "",
#   "hooks": [{ "type": "command", "command": "~/.claude/hooks/peon-ping/peon.sh" }]
# }

# 6. Update config.json with your paths
# Set dynamic_tts.venv_path and dynamic_tts.script_path to point to this repo

# 7. Test with a manual fire
PEON_TEST=1 ~/.claude/hooks/peon-ping/peon.sh <<< '{"event":"Stop","session_id":"abc123","transcript_summary":"Fixed the auth bug, all tests pass"}'
```

---

## Project Stats

| Metric | Value |
|--------|-------|
| Source files | 3 (peon.sh, peon_overlay.swift, dynamic_peon_tts.py) |
| Total source lines | ~4,023 |
| Static voice clips | 46 WAV files across 7 categories |
| Animations | 50 GIF files (300×300px) |
| Agent voice profiles | 6 distinct Chatterbox parameter sets |
| Event categories | 7 (session.start, task.acknowledge, task.complete, task.error, input.required, resource.limit, user.spam) |
| TTS generation time | 8–15s on Apple M4 Pro (MPS) |
| Overlay display time | audio duration + 1.5s (measured by ffprobe) |
| Supported platforms | macOS (full), Linux (audio only, no overlay) |

---

## License

Pack assets (`packs/peon/`) are CC-BY-NC-4.0 by tonyyont. Hook code is MIT.
