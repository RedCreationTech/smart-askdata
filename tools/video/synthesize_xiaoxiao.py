#!/usr/bin/env python3
"""用微软 zh-CN-XiaoxiaoNeural 逐句重建验收视频旁白。

每句严格对齐 timeline.json 里的原字幕窗口，从而可以不重编码画面和已烧录字幕。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
from pathlib import Path

import edge_tts

VOICE = "zh-CN-XiaoxiaoNeural"


def probe_duration(path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], text=True)
    return float(out.strip())


async def synth_one(cue: dict, out_dir: Path, rate: str, semaphore: asyncio.Semaphore) -> dict:
    cue_id = cue["id"]
    mp3 = out_dir / f"{cue_id}.mp3"
    wav = out_dir / f"{cue_id}.wav"
    async with semaphore:
        last_error = None
        for attempt in range(1, 5):
            try:
                await edge_tts.Communicate(cue["text"], VOICE, rate=rate).save(str(mp3))
                last_error = None
                break
            except Exception as exc:  # 网络端点可能短暂限流
                last_error = exc
                await asyncio.sleep(attempt * 1.5)
        if last_error is not None:
            raise last_error

    raw_duration = probe_duration(mp3)
    target = float(cue["end"]) - float(cue["start"])
    tempo = raw_duration / target
    if not 0.5 <= tempo <= 2.0:
        raise RuntimeError(f"{cue_id}: 语速校准倍率异常 {tempo:.3f}")
    fade_out = max(0.0, target - 0.08)
    audio_filter = (
        f"atempo={tempo:.8f},apad,atrim=0:{target:.6f},"
        f"afade=t=in:st=0:d=0.025,afade=t=out:st={fade_out:.6f}:d=0.08"
    )
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-i", str(mp3), "-af", audio_filter,
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(wav)
    ], check=True)
    return {
        "id": cue_id,
        "raw_duration": raw_duration,
        "target_duration": target,
        "tempo": tempo,
        "audio": str(wav.resolve()),
    }


async def run_all(timeline: Path, out_dir: Path, rate: str, workers: int) -> None:
    data = json.loads(timeline.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    semaphore = asyncio.Semaphore(workers)
    results = await asyncio.gather(*[
        synth_one(cue, out_dir, rate, semaphore) for cue in data["cues"]
    ])
    by_id = {x["id"]: x for x in results}
    for cue in data["cues"]:
        cue["audio"] = by_id[cue["id"]]["audio"]
        cue["voice"] = VOICE
    data["voice"] = {"provider": "Microsoft", "name": VOICE, "rate": rate}
    new_timeline = timeline.with_name("timeline-xiaoxiao.json")
    new_timeline.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {
        "voice": VOICE,
        "rate": rate,
        "count": len(results),
        "max_tempo_adjustment": max(abs(x["tempo"] - 1.0) for x in results),
        "items": results,
    }
    (out_dir / "synthesis-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"晓晓旁白已生成：{len(results)} 句 · {new_timeline}")
    print(f"最大时长校准：{report['max_tempo_adjustment'] * 100:.1f}%")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("timeline")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--rate", default="+12%")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    asyncio.run(run_all(Path(args.timeline).resolve(), Path(args.out_dir).resolve(), args.rate, args.workers))


if __name__ == "__main__":
    main()
