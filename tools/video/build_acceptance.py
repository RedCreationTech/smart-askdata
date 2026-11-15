#!/usr/bin/env python3
"""为 record_acceptance.cjs 的 2K 录像混入中文 TTS、字幕、章节与低音量原创配乐。"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
from pathlib import Path


FONT = "PingFang SC"
W, H = 2560, 1440


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def probe_duration(path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], text=True)
    return float(out.strip())


def ass_time(sec: float) -> str:
    sec = max(0, sec)
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def ass_escape(text: str) -> str:
    marker = "__ASS_LINE_BREAK__"
    return (text.replace("\\N", marker)
            .replace("\\", "＼").replace("{", "｛").replace("}", "｝")
            .replace("\n", "\\N").replace(marker, "\\N"))


def split_subtitle(text: str, limit: int = 28) -> str:
    if len(text) <= limit:
        return text
    cuts = [i + 1 for i, ch in enumerate(text) if ch in "，。；：、" and 12 <= i + 1 <= len(text) - 10]
    cut = min(cuts, key=lambda x: abs(x - len(text) / 2)) if cuts else min(limit, len(text))
    return text[:cut].rstrip("，。；：、") + r"\N" + text[cut:].lstrip()


def build_ass(cues: list[dict], duration: float, path: Path,
              watermark: str = "智治引擎｜最新代码实测",
              chapter_overlay: bool = True) -> None:
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{FONT},52,&H00FFFFFF,&H000000FF,&H00101B2A,&HA5000712,0,0,0,0,100,100,1,0,3,2,0,2,160,160,58,1
Style: Chapter,{FONT},31,&H00FFF0A0,&H000000FF,&H00101B2A,&H99000712,1,0,0,0,100,100,1,0,3,1,0,7,54,54,48,1
Style: Watermark,{FONT},24,&H00D8F7FF,&H000000FF,&H00101B2A,&H66000712,0,0,0,0,100,100,1,0,3,1,0,9,44,44,38,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    for cue in cues:
        text = ass_escape(split_subtitle(cue["text"]))
        events.append(f"Dialogue: 2,{ass_time(cue['start'])},{ass_time(cue['end'])},Sub,,0,0,0,,{text}")
    chapters: list[tuple[str, float]] = []
    for cue in cues:
        if not chapters or chapters[-1][0] != cue["chapter"]:
            chapters.append((cue["chapter"], cue["start"]))
    if chapter_overlay:
        for i, (name, start) in enumerate(chapters):
            end = chapters[i + 1][1] if i + 1 < len(chapters) else duration
            events.append(f"Dialogue: 1,{ass_time(start)},{ass_time(end)},Chapter,,0,0,0,,{ass_escape(name)}")
    if watermark:
        events.append(f"Dialogue: 0,{ass_time(0)},{ass_time(duration)},Watermark,,0,0,0,,{ass_escape(watermark)}")
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def build_voice(cues: list[dict], duration: float, work: Path) -> Path:
    voice = work / "voice.wav"
    if voice.exists() and abs(probe_duration(voice) - duration) < 0.2:
        return voice
    inputs: list[str] = []
    filters: list[str] = []
    labels: list[str] = []
    for i, cue in enumerate(cues):
        inputs += ["-i", cue["audio"]]
        delay = max(0, int(round(cue["start"] * 1000)))
        filters.append(f"[{i}:a]aresample=48000,adelay={delay}:all=1[v{i}]")
        labels.append(f"[v{i}]")
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0,apad,atrim=0:{duration:.3f},alimiter=limit=0.94[voice]")
    script = work / "voice-filter.txt"
    script.write_text(";".join(filters), encoding="utf-8")
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", script.read_text(encoding="utf-8"),
         "-map", "[voice]", "-ac", "2", "-ar", "48000", str(voice)])
    return voice


def build_chapters(cues: list[dict], duration: float, path: Path,
                   title: str = "智治引擎需求闭环与实测验收") -> None:
    chapters: list[tuple[str, float]] = []
    for cue in cues:
        if not chapters or chapters[-1][0] != cue["chapter"]:
            chapters.append((cue["chapter"], cue["start"]))
    out = [";FFMETADATA1", f"title={title}", "artist=智治引擎"]
    for i, (name, start) in enumerate(chapters):
        end = chapters[i + 1][1] if i + 1 < len(chapters) else duration
        out += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(start * 1000)}", f"END={round(end * 1000)}", f"title={name}"]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dir")
    parser.add_argument("--out", required=True)
    parser.add_argument("--preset", default="medium")
    parser.add_argument("--crf", default="19")
    parser.add_argument("--title", default="智治引擎需求闭环与实测验收")
    parser.add_argument("--watermark", default="智治引擎｜最新代码实测")
    parser.add_argument("--no-chapter-overlay", action="store_true",
                        help="不叠加左上角章节名；适用于原录屏已自带顶部章节进度条")
    parser.add_argument("--duration", type=float, default=None,
                        help="只取原始录像前 N 秒；用于拆分成片时保持旁白时间轴 1:1")
    args = parser.parse_args()
    root = Path(args.dir).resolve()
    raw = root / "raw.webm"
    data = json.loads((root / "timeline.json").read_text(encoding="utf-8"))
    raw_duration = probe_duration(raw)
    wall_duration = float(data["duration"])
    # Playwright 的视频编码时钟在高分辨率软件录制时可能略短于墙钟。
    # 旁白时间轴来自墙钟，因此按整段实测比例映射到视频时钟，避免尾部被截断和逐步漂移。
    clock_scale = 1.0 if args.duration is not None else (raw_duration / wall_duration if wall_duration > 0 else 1.0)
    cues = [dict(c, start=c["start"] * clock_scale, end=c["end"] * clock_scale) for c in data["cues"]]
    duration = min(raw_duration, args.duration) if args.duration is not None else raw_duration
    print(f"时钟校准：墙钟 {wall_duration:.3f}s → 视频 {raw_duration:.3f}s，比例 {clock_scale:.6f}")
    work = root / "build"
    work.mkdir(parents=True, exist_ok=True)
    ass = work / "subtitles.ass"
    build_ass(cues, duration, ass, args.watermark, not args.no_chapter_overlay)
    voice = build_voice(cues, duration, work)
    music = work / "music.wav"
    if not music.exists() or abs(probe_duration(music) - (duration + 1)) > 1.0:
        try:
            run([os.sys.executable, str(Path(__file__).with_name("make_ambient_music.py")), "--seconds", f"{duration + 1:.2f}", "--out", str(music)])
        except subprocess.CalledProcessError:
            # 极简原创氛围底乐：本机没有 scipy 时用 FFmpeg 合成，不含任何外部采样。
            tone = "aevalsrc=0.018*sin(2*PI*110*t)+0.012*sin(2*PI*164.81*t)+0.009*sin(2*PI*220*t):s=48000"
            run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", tone,
                 "-t", f"{duration + 1:.3f}", "-af", "lowpass=f=900,afade=t=in:st=0:d=3",
                 "-ac", "2", "-ar", "48000", str(music)])
    graph = work / "final-filter.txt"
    graph.write_text(
        f"[0:v]fps=30,scale={W}:{H}:flags=lanczos,subtitles=filename='{ass}',format=yuv420p[v];"
        f"[1:a]volume=1.15,highpass=f=70,lowpass=f=15000[voice];"
        f"[2:a]volume=0.09,afade=t=in:st=0:d=3,afade=t=out:st={max(duration-5,0):.3f}:d=5[music];"
        f"[music][voice]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95[a]",
        encoding="utf-8"
    )
    temp = work / "video-nochapters.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-i", str(voice), "-i", str(music),
         "-filter_complex", graph.read_text(encoding="utf-8"), "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", args.preset, "-crf", args.crf, "-r", "30",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{duration:.3f}", str(temp)])
    meta = work / "chapters.ffmeta"
    build_chapters(cues, duration, meta, args.title)
    output = Path(args.out).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-v", "error", "-y", "-i", str(temp), "-i", str(meta),
         "-map", "0", "-map_metadata", "1", "-c", "copy", "-movflags", "+faststart", str(output)])
    print(f"成片：{output} · {duration / 60:.1f} 分钟 · {output.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
