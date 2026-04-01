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


def get_peon_line_llm(category: str, summary: str) -> str | None:
    """Generate a contextual Peon line via Claude CLI. Returns None on failure."""
    try:
        import subprocess

        tone = CATEGORY_TONE.get(category, "flat")
        prompt = f"""You are a Warcraft 3 Peon — a tired orc laborer who also happens to be a coding assistant. React to what your Claude Code agent just did.

Tone: {tone}
What the agent just did: {summary}

Rules:
- MAX 6 words. Shorter is better.
- Use "Me" not "I" ("Me fixed it", not "I fixed it")
- Reference ACTIONS and OUTCOMES from the agent's work (what was fixed, how many tests, what errored) — NOT package names, library names, or npm modules
- OK: "Auth fixed, forty tests pass", "Build fail, log bad"
- NOT OK: "Me fixed mistralai SSL cert" or any specific package/tool name
- Orcish words OK: Zug zug, Dabu, Lok'tar, Swobu
- Deadpan delivery — say positive things flatly, like you're exhausted
- Output ONLY the voice line. No quotes, no punctuation at end unless it's ! or ?"""

        result = subprocess.run(
            [CLAUDE_BIN, "--print", "--model", "claude-haiku-4-5-20251001"],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=30,
        )
        line = result.stdout.strip().strip('"').strip("'").rstrip('.')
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


def generate_audio(text: str, output_path: Path, agent_idx: int = 0) -> bool:
    """Generate audio using Chatterbox TTS with per-agent voice variation."""
    try:
        import torch
        import torchaudio
        from chatterbox.tts import ChatterboxTTS
        import subprocess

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

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output_path.with_suffix('.tmp.wav')
        torchaudio.save(str(tmp_path), wav, model.sr)

        # Normalize + trim silence to match static pack files
        subprocess.run([
            "ffmpeg", "-y", "-i", str(tmp_path),
            "-af", "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-40dB,"
                   "areverse,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-40dB,"
                   "areverse,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ac", "1", "-ar", "22050", str(output_path)
        ], capture_output=True, timeout=30)
        tmp_path.unlink(missing_ok=True)
        return output_path.exists()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
    return False


def main():
    if len(sys.argv) < 2:
        print("Usage: dynamic_peon_tts.py <category> [transcript_summary]", file=sys.stderr)
        sys.exit(1)

    category  = sys.argv[1]
    summary   = sys.argv[2] if len(sys.argv) > 2 else ""
    agent_idx = int(sys.argv[3]) if len(sys.argv) > 3 else 0

    # Generate a contextual Peon line
    line = get_peon_line(category, summary)

    # Cache key includes agent index — same line spoken by different agents
    # produces different audio because of different voice profiles.
    cache_key = hashlib.md5(line.encode()).hexdigest()[:12]
    cache_file = CACHE_DIR / f"peon_a{agent_idx}_{cache_key}.wav"
    txt_file   = cache_file.with_suffix('.txt')

    if cache_file.exists():
        if not txt_file.exists():
            txt_file.write_text(line)
        print(str(cache_file))
        sys.exit(0)

    # Generate new audio with this agent's voice profile
    start = time.time()
    if generate_audio(line, cache_file, agent_idx):
        elapsed = time.time() - start
        txt_file.write_text(line)
        print(str(cache_file))
        print(f"Agent {agent_idx}: \"{line}\" in {elapsed:.1f}s", file=sys.stderr)
    else:
        print("")
        sys.exit(1)


if __name__ == "__main__":
    main()
