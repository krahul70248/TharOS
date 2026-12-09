#!/usr/bin/env python
"""Transcribe a voice note (e.g. inbox/<date>/voice_*.ogg sent from Telegram) to text, offline.

Uses faster-whisper on the CPU with a model already in the Hugging Face cache (no download):
medium.en by default, falling back to small.en / small. Prints the text only, one segment per line.

Examples:
  python tharos_transcribe.py inbox/2026-12-09/voice_140.ogg
  python tharos_transcribe.py --model small inbox/2026-12-09/voice_141.ogg   (multilingual)
  python tharos_transcribe.py --times voice.ogg                               (with segment times)
"""
from __future__ import annotations

import argparse
import os
import sys

FALLBACK = ["medium.en", "small.en", "small"]


def main() -> int:
    ap = argparse.ArgumentParser(description="Transcribe a voice note offline with faster-whisper")
    ap.add_argument("file")
    ap.add_argument("--model", help="model name; default: the first cached of " + ", ".join(FALLBACK))
    ap.add_argument("--times", action="store_true", help="prefix each line with its start-end seconds")
    a = ap.parse_args()
    if not os.path.exists(a.file):
        print(f"no such file: {a.file}", file=sys.stderr)
        return 2
    os.environ.setdefault("HF_HUB_OFFLINE", "1")          # cached models only: never a surprise download
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("faster-whisper is not installed (pip install faster-whisper)", file=sys.stderr)
        return 2
    model, err = None, None
    for name in ([a.model] if a.model else FALLBACK):
        try:
            model = WhisperModel(name, device="cpu", compute_type="int8")
            break
        except Exception as e:                             # not cached / bad name: try the next one
            err = e
    if model is None:
        print(f"no Whisper model available: {err}", file=sys.stderr)
        return 1
    segments, _info = model.transcribe(a.file, beam_size=5, vad_filter=True)
    for s in segments:
        line = s.text.strip()
        print(f"[{s.start:.1f}-{s.end:.1f}] {line}" if a.times else line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
