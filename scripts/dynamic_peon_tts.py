#!/usr/bin/env python3
"""
Dynamic Peon TTS — generates unique voice lines in real-time.

Called by peon.sh when dynamic mode is enabled. Takes a category and
optional transcript summary, generates a contextual Peon-style one-liner,
then synthesizes it with Voxtral using the Peon's cloned voice.

Usage:
    python3 dynamic_peon_tts.py <category> [transcript_summary]

Output: prints the path to the generated audio file on stdout.
"""

import sys
import os
import time
import hashlib
import random
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
REFERENCE_AUDIO = PROJECT_ROOT / "reference_audio" / "peon_reference.wav"
CACHE_DIR = Path.home() / ".claude/hooks/peon-ping/packs/peon/cache"

# Peon-style line templates organized by category
# Each entry: (text, keywords) — keywords matched against transcript_summary for context-aware selection
PEON_TEMPLATES = {
    "session.start": [
        ("Ready to work!", ["ready", "start", "begin", "new", "fresh"]),
        ("Something need doing?", ["task", "request", "help", "what"]),
        ("New task? Zug zug.", ["new", "task", "project", "another"]),
        ("Me here. What now?", ["here", "waiting", "what", "hello"]),
        ("Another day, another task.", ["again", "another", "more", "back"]),
        ("Me back. What you want?", ["resume", "continue", "back", "return"]),
    ],
    "task.acknowledge": [
        ("Zug zug.", []),  # fallback
        ("Dabu.", ["fix", "update", "change", "modify"]),
        ("Work, work.", ["build", "write", "create", "implement", "code"]),
        ("Okie dokie.", ["add", "simple", "small", "quick"]),
        ("On it, boss.", ["urgent", "asap", "now", "fast"]),
        ("Me get right on that.", ["refactor", "rewrite", "redo", "rework"]),
        ("Swobu.", ["deploy", "release", "ship", "publish"]),
        ("Me working now.", ["run", "execute", "test", "check"]),
    ],
    "task.complete": [
        ("Work complete.", ["complete", "done", "finish", "fixed", "resolved"]),
        ("Job's done!", ["success", "pass", "passing", "works", "working"]),
        ("All done. Me rest now?", ["all", "everything", "fully", "completely"]),
        ("Finished!", []),  # fallback
        ("Done! Was easy.", ["simple", "trivial", "small", "typo", "minor"]),
        ("Lok'tar! Work complete.", ["deploy", "release", "ship", "merge", "pr"]),
        ("All fixed up!", ["fix", "fixed", "bug", "error", "issue"]),
        ("Built and done!", ["build", "compile", "bundle", "webpack"]),
        ("Tests pass! Job done.", ["test", "tests", "spec", "passing", "green"]),
    ],
    "task.error": [
        ("Something broken...", ["error", "fail", "broken", "crash", "exception"]),
        ("Uh oh. That not good.", ["fatal", "critical", "panic", "severe"]),
        ("Me try again?", ["retry", "timeout", "flaky", "intermittent"]),
        ("Work is da poop!", []),  # fallback
        ("Need more something.", ["missing", "not found", "undefined", "null"]),
        ("Not me fault!", ["permission", "denied", "access", "forbidden"]),
        ("Thing went boom.", ["crash", "killed", "segfault", "abort"]),
        ("Me not that kind of orc!", ["permission", "sudo", "admin", "root"]),
    ],
    "input.required": [
        ("Boss? You there?", ["idle", "waiting", "stuck", "paused"]),
        ("Me need orders!", ["approve", "confirm", "permission", "allow"]),
        ("Me waiting...", ["input", "answer", "respond", "type"]),
        ("Can't do without boss say.", ["dangerous", "delete", "destructive", "remove"]),
        ("Hmm?", []),  # fallback
        ("What you want me do?", ["choose", "pick", "select", "option", "which"]),
    ],
    "resource.limit": [
        ("We need more gold!", ["context", "memory", "window", "tokens"]),
        ("Not enough resources!", ["limit", "full", "overflow", "exceeded"]),
        ("Running low, boss.", ["compact", "compress", "truncate", "low"]),
        ("Why not?", []),  # fallback
    ],
    "user.spam": [
        ("Whaaat?", []),
        ("Stop poking me!", []),
        ("Me busy, leave me alone!", []),
        ("No time for play.", []),
        ("Me only have two hands!", []),
        ("Me NOT that kind of orc!", []),
    ],
}


CLAUDE_BIN = "/Users/alexandertran/.npm-global/bin/claude"
# Local API proxy for Haiku calls (background TTS generation)
API_PROXY_URL = "http://localhost:3456/v1/messages"
# Ollama for fast caption generation (~0.4s warm)
OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_MODEL = "gemma3:4b"

# Per-agent voice profiles — same reference audio, different character feel.
# exaggeration: emotional range (0=flat, 1=very expressive)
# cfg_weight:   reference adherence (0=free, 1=very close to reference)
AGENT_VOICE_PROFILES = [
    {"exaggeration": 0.5, "cfg_weight": 0.5},  # 0 red:    balanced — the standard peon
    {"exaggeration": 0.3, "cfg_weight": 0.8},  # 1 blue:   gruff and measured
    {"exaggeration": 0.8, "cfg_weight": 0.3},  # 2 green:  energetic, expressive
    {"exaggeration": 0.2, "cfg_weight": 0.7},  # 3 purple: quiet and restrained
    {"exaggeration": 0.6, "cfg_weight": 0.2},  # 4 teal:   unpredictable, wandering
    {"exaggeration": 0.9, "cfg_weight": 0.6},  # 5 orange: dramatic, booming
]

CATEGORY_TONE = {
    "session.start":    "resigned/weary — another day of work",
    "task.acknowledge": "flat compliance — just accepting orders",
    "task.complete":    "proud but tired — job done, finally",
    "task.error":       "nervous/worried — something went wrong",
    "input.required":   "confused/impatient — waiting on boss",
    "resource.limit":   "panicked — running out of space/memory",
    "user.spam":        "annoyed — user won't stop poking",
}


ANIMATION_DESCRIPTIONS = {
    1: "mouth opens wide, surprised/alert — good for first reactions",
    2: "head turn, talking calmly — good for acknowledgments",
    3: "neutral to talking — good for starting work",
    4: "big mouth open, energetic — good for excitement or errors",
    5: "teeth showing, talking — good for complaints or effort",
    6: "subtle movement, restrained — good for waiting or thinking",
    7: "wide mouth, very animated — good for celebrations or panic",
    8: "talking with head shift — good for finishing up or explaining",
}


def _call_ollama_caption(category: str, summary: str) -> str | None:
    """Generate a peon caption via local Ollama (~0.4s warm). Returns line or None."""
    try:
        import urllib.request
        import json as _json

        short = summary[:80].rsplit(' ', 1)[0] if len(summary) > 80 else summary
        tone = CATEGORY_TONE.get(category, "flat")

        payload = _json.dumps({
            "model": OLLAMA_MODEL,
            "messages": [
                {"role": "system", "content": (
                    "You are a Warcraft 3 Peon orc who codes. "
                    "Speak in 3-5 broken-English words with orcish flavor (Zug zug, Dabu, Lok-tar). "
                    "Use Me not I. Reference the SPECIFIC action/outcome. Deadpan and tired."
                )},
                {"role": "user", "content": f"Tone: {tone}\nReact to: {short}"},
            ],
            "stream": False,
            "options": {"num_predict": 15, "temperature": 0.8},
        }).encode()

        req = urllib.request.Request(OLLAMA_URL, data=payload,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = _json.loads(resp.read())
            line = data.get("message", {}).get("content", "").strip()
            # Clean up: first line only, strip stage directions and quotes
            line = line.split('\n')[0].strip().strip('"').strip("'").rstrip('.')
            # Remove stage directions like "(nervously...)" or "*fidgets*"
            if line.startswith('(') or line.startswith('*'):
                return None
            if line and 1 <= len(line.split()) <= 8:
                return line
    except Exception as e:
        print(f"Ollama caption error: {e}", file=sys.stderr)
    return None


def _call_haiku(prompt: str) -> str | None:
    """Call Haiku via local API proxy (fast) or Claude CLI (fallback)."""
    import subprocess, json as _json

    # Fast path: local API proxy (~1-2s vs ~5s for CLI)
    try:
        import urllib.request
        payload = _json.dumps({
            "model": "claude-haiku-4-5-20251001",
            "max_tokens": 60,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        req = urllib.request.Request(
            API_PROXY_URL,
            data=payload,
            headers={"Content-Type": "application/json", "anthropic-version": "2023-06-01"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = _json.loads(resp.read())
            for block in data.get("content", []):
                if block.get("type") == "text":
                    return block["text"].strip()
    except Exception as e:
        print(f"API proxy failed ({e}), falling back to CLI", file=sys.stderr)

    # Fallback: Claude CLI
    try:
        result = subprocess.run(
            [CLAUDE_BIN, "--print", "--model", "claude-haiku-4-5-20251001"],
            input=prompt, capture_output=True, text=True, timeout=60,
        )
        return result.stdout.strip()
    except Exception as e:
        print(f"CLI failed: {e}", file=sys.stderr)
    return None


def get_peon_line_llm(category: str, summary: str, with_animation: bool = False) -> str | tuple[str, int] | None:
    """Generate a contextual Peon line via Haiku.

    If with_animation=True, also returns animation number (1-8).
    Returns None on failure.
    """
    try:
        tone = CATEGORY_TONE.get(category, "flat")

        anim_block = ""
        if with_animation:
            anim_lines = "\n".join(f"  {k}: {v}" for k, v in ANIMATION_DESCRIPTIONS.items())
            anim_block = f"""

Also pick which animation (1-8) best fits the mood:
{anim_lines}

Output format — TWO lines, nothing else:
Line 1: the voice line
Line 2: just the animation number (1-8)"""
        else:
            anim_block = "\n\nOutput ONLY the voice line. No quotes, no punctuation at end unless it's ! or ?"

        short_summary = summary[:80].rsplit(' ', 1)[0] if len(summary) > 80 else summary

        prompt = f"""You are a Warcraft 3 Peon — a tired orc laborer who codes. React to what your Claude Code agent just did.

Tone: {tone}
Agent's recent activity: {short_summary}

Rules:
- 2-4 words ideal. MAX 5 words.
- Use "Me" not "I" ("Me fixed it", not "I fixed it")
- Your line MUST reference something SPECIFIC from the agent's activity above — what action it took, what outcome happened, what file it touched, what error occurred. Be concrete, not generic.
- OK: "Auth tests all pass now", "Build broke, me fix", "Wrote six new files dabu"
- NOT OK: Generic lines like "Work complete" or "Zug zug" with no context. Also NOT OK: raw package/library names the user wouldn't recognize.
- Orcish flavor OK: Zug zug, Dabu, Lok'tar, Swobu — but always combined with specific context
- Deadpan delivery — state facts flatly, like you're exhausted from the work{anim_block}"""

        output = _call_haiku(prompt)
        if not output:
            return None

        if with_animation:
            lines = output.strip().split('\n')
            line = lines[0].strip().strip('"').strip("'").rstrip('.')
            anim_num = 1
            if len(lines) >= 2:
                try:
                    anim_num = int(lines[-1].strip())
                    anim_num = max(1, min(8, anim_num))
                except ValueError:
                    anim_num = random.randint(1, 8)
            if line and 1 <= len(line.split()) <= 10:
                return line, anim_num
        else:
            line = output.strip('"').strip("'").rstrip('.')
            if line and 1 <= len(line.split()) <= 10:
                return line
    except Exception as e:
        print(f"LLM error: {e}", file=sys.stderr)
    return None


def get_peon_line(category: str, summary: str = "") -> str:
    """Generate a contextual Peon line — LLM first, keyword fallback."""
    if summary:
        line = get_peon_line_llm(category, summary)
        if line:
            return line

    # Keyword fallback
    entries = PEON_TEMPLATES.get(category, PEON_TEMPLATES["task.acknowledge"])
    if not summary:
        return random.choice(entries)[0]

    summary_lower = summary.lower()
    scored = [(sum(1 for kw in kws if kw in summary_lower), text) for text, kws in entries]
    max_score = max(s for s, _ in scored)
    best = [text for score, text in scored if score == max_score]
    return random.choice(best)


FFMPEG_BIN = "/opt/homebrew/bin/ffmpeg"


def generate_audio(text: str, output_path: Path, agent_idx: int = 0) -> bool:
    """Generate audio using Chatterbox TTS with per-agent voice variation."""
    try:
        import torch
        import torchaudio
        import subprocess

        # Redirect stdout during model import/load — Chatterbox prints status
        # messages that pollute stdout which we use for IPC with peon.sh.
        _real_stdout = sys.stdout
        sys.stdout = sys.stderr

        from chatterbox.tts import ChatterboxTTS

        device = "mps" if torch.backends.mps.is_available() else "cpu"

        # Load model once, cache on function object
        if not hasattr(generate_audio, '_model'):
            generate_audio._model = ChatterboxTTS.from_pretrained(device=device)
        model = generate_audio._model

        profile = AGENT_VOICE_PROFILES[agent_idx % len(AGENT_VOICE_PROFILES)]
        wav = model.generate(
            text,
            audio_prompt_path=str(REFERENCE_AUDIO),
            exaggeration=profile["exaggeration"],
            cfg_weight=profile["cfg_weight"],
        )

        # Restore stdout for our print() calls
        sys.stdout = _real_stdout

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output_path.with_suffix('.tmp.wav')
        torchaudio.save(str(tmp_path), wav, model.sr)

        # Normalize + trim silence to match static pack files
        ffmpeg = FFMPEG_BIN if os.path.isfile(FFMPEG_BIN) else "ffmpeg"
        subprocess.run([
            ffmpeg, "-y", "-i", str(tmp_path),
            "-af", "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-40dB,"
                   "areverse,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-40dB,"
                   "areverse,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ac", "1", "-ar", "22050", str(output_path)
        ], capture_output=True, timeout=60)
        tmp_path.unlink(missing_ok=True)
        return output_path.exists()
    except Exception as e:
        sys.stdout = sys.__stdout__  # safety restore
        print(f"ERROR: {e}", file=sys.stderr)
    return False


def main():
    args = sys.argv[1:]
    if not args:
        print("Usage: dynamic_peon_tts.py [--live|--caption] <category> [summary] [agent_idx]", file=sys.stderr)
        sys.exit(1)

    live_mode = False
    caption_mode = False
    if args[0] == "--live":
        live_mode = True
        args = args[1:]
    elif args[0] == "--caption":
        caption_mode = True
        args = args[1:]

    category  = args[0] if args else "task.acknowledge"
    summary   = args[1] if len(args) > 1 else ""
    agent_idx = int(args[2]) if len(args) > 2 else 0

    if caption_mode:
        # --- CAPTION MODE: Ollama (local, ~0.4s) for instant contextual captions ---
        anim_num = random.randint(1, 8)
        line = None
        if summary:
            line = _call_ollama_caption(category, summary)
        if not line:
            line = get_peon_line(category, summary)
        print(line)
        print(anim_num)
        sys.exit(0)

    elif live_mode:
        # --- LIVE MODE (80% path) ---
        # Synchronous: Haiku generates line + picks animation, Chatterbox synthesizes.
        # Output: 3 lines → audio_path, peon_line, animation_number
        anim_num = random.randint(1, 8)
        line = None

        if summary:
            result = get_peon_line_llm(category, summary, with_animation=True)
            if result:
                line, anim_num = result

        if not line:
            line = get_peon_line(category, summary)

        cache_key = hashlib.md5(line.encode()).hexdigest()[:12]
        cache_file = CACHE_DIR / f"peon_a{agent_idx}_{cache_key}.wav"
        txt_file   = cache_file.with_suffix('.txt')

        if not cache_file.exists():
            start = time.time()
            if not generate_audio(line, cache_file, agent_idx):
                sys.exit(1)
            print(f"Live: \"{line}\" anim={anim_num} in {time.time()-start:.1f}s", file=sys.stderr)
        txt_file.write_text(line)

        # 3-line output: audio path, spoken line, animation number
        print(str(cache_file))
        print(line)
        print(anim_num)
    else:
        # --- CACHE MODE (20% path / background warmer) ---
        line = get_peon_line(category, summary)

        cache_key = hashlib.md5(line.encode()).hexdigest()[:12]
        cache_file = CACHE_DIR / f"peon_a{agent_idx}_{cache_key}.wav"
        txt_file   = cache_file.with_suffix('.txt')

        if cache_file.exists():
            if not txt_file.exists():
                txt_file.write_text(line)
            print(str(cache_file))
            sys.exit(0)

        start = time.time()
        if generate_audio(line, cache_file, agent_idx):
            elapsed = time.time() - start
            txt_file.write_text(line)
            print(str(cache_file))
            print(f"Cache: \"{line}\" in {elapsed:.1f}s", file=sys.stderr)
        else:
            print("")
            sys.exit(1)


if __name__ == "__main__":
    main()
