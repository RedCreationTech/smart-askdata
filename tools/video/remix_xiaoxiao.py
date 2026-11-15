#!/usr/bin/env python3
"""保留已验证的 2K 画面与烧录字幕，只替换为微软晓晓旁白并重新混音。"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def probe_duration(path: Path) -> float:
    return float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], text=True).strip())


def build_voice(timeline: Path, out: Path, duration: float) -> None:
    data = json.loads(timeline.read_text(encoding="utf-8"))
    cues = data["cues"]
    inputs: list[str] = []
    filters: list[str] = []
    labels: list[str] = []
    for i, cue in enumerate(cues):
        inputs += ["-i", cue["audio"]]
        delay = max(0, int(round(float(cue["start"]) * 1000)))
        filters.append(f"[{i}:a]aresample=48000,adelay={delay}:all=1[v{i}]")
        labels.append(f"[v{i}]")
    filters.append(
        "".join(labels) +
        f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
        f"apad,atrim=0:{duration:.6f},loudnorm=I=-18:TP=-3:LRA=7[voice]"
    )
    filter_file = out.with_suffix(".filter.txt")
    filter_file.write_text(";".join(filters), encoding="utf-8")
    run([
        "ffmpeg", "-v", "error", "-y", *inputs,
        "-filter_complex", filter_file.read_text(encoding="utf-8"), "-map", "[voice]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out)
    ])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", required=True)
    parser.add_argument("--timeline", required=True)
    parser.add_argument("--music", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    video = Path(args.video).resolve()
    timeline = Path(args.timeline).resolve()
    music = Path(args.music).resolve()
    output = Path(args.out).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    duration = probe_duration(video)
    voice = output.parent / "build" / "voice-xiaoxiao.wav"
    voice.parent.mkdir(parents=True, exist_ok=True)
    if not voice.exists() or abs(probe_duration(voice) - duration) > 0.05:
        build_voice(timeline, voice, duration)
    fade_out = max(duration - 5.0, 0.0)
    mix = (
        f"[1:a]highpass=f=70,lowpass=f=15000[voice];"
        f"[2:a]volume=0.09,afade=t=in:st=0:d=3,afade=t=out:st={fade_out:.3f}:d=5[music];"
        f"[music][voice]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95[a]"
    )
    run([
        "ffmpeg", "-v", "error", "-y", "-i", str(video), "-i", str(voice), "-i", str(music),
        "-filter_complex", mix, "-map", "0:v:0", "-map", "[a]",
        "-map_metadata", "0", "-map_chapters", "0", "-c:v", "copy", "-c:a", "aac",
        "-b:a", "192k", "-movflags", "+faststart", "-t", f"{duration:.6f}", str(output)
    ])
    print(f"微软晓晓女声版：{output} · {output.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
