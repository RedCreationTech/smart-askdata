#!/usr/bin/env python3
"""为软件演示视频合成轻柔、无鼓点的原创环境配乐。

使用慢速和声铺底、极轻的钟琴与立体声漂移，逐块写入 WAV，长视频也不会占用大量内存。
"""
from __future__ import annotations

import argparse
import math
import wave

import numpy as np

SR = 48000
BLOCK = 4096


def midi(n: float) -> float:
    return 440.0 * 2.0 ** ((n - 69.0) / 12.0)


# Am7 → Fmaj7 → Cadd9 → G6，每个和声 8 秒。
CHORDS = [
    [45, 52, 57, 60, 64],
    [41, 48, 53, 57, 60],
    [48, 55, 60, 62, 64],
    [43, 50, 55, 59, 64],
]
MELODY = [69, 72, 76, 74, 72, 69, 67, 64]


def synth(seconds: float, out: str) -> None:
    total = int(seconds * SR)
    rng = np.random.default_rng(20261029)
    with wave.open(out, "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        for start in range(0, total, BLOCK):
            n = min(BLOCK, total - start)
            t = (start + np.arange(n, dtype=np.float64)) / SR
            chord_index = (t // 8).astype(np.int64) % len(CHORDS)
            local = t % 8.0
            # 和声交界长淡入淡出，不突变。
            env = np.minimum(np.clip(local / 2.2, 0, 1), np.clip((8.0 - local) / 2.2, 0, 1))
            left = np.zeros(n, dtype=np.float64)
            right = np.zeros(n, dtype=np.float64)
            for ci, notes in enumerate(CHORDS):
                mask = (chord_index == ci).astype(np.float64) * env
                for j, note in enumerate(notes):
                    f = midi(note)
                    slow = 0.78 + 0.22 * np.sin(2 * np.pi * (0.031 + j * 0.004) * t + j)
                    left += mask * slow * np.sin(2 * np.pi * f * t + j * 0.31) * (0.018 / (1 + j * 0.16))
                    right += mask * slow * np.sin(2 * np.pi * f * t + j * 0.31 + 0.018) * (0.018 / (1 + j * 0.16))
                    # 高八度只保留极弱泛音，让铺底更通透。
                    left += mask * np.sin(2 * np.pi * f * 2 * t + j) * 0.0025
                    right += mask * np.sin(2 * np.pi * f * 2 * t + j + 0.07) * 0.0025

            # 每 4 秒一颗很轻的钟琴，尾音长、不抢人声。
            bell_slot = (t // 4).astype(np.int64)
            bell_local = t % 4.0
            bell_note = np.take(MELODY, bell_slot % len(MELODY))
            bell_f = 440.0 * np.power(2.0, (bell_note - 69.0) / 12.0)
            bell_env = np.exp(-bell_local * 1.15) * np.minimum(bell_local / 0.035, 1.0)
            bell = (np.sin(2 * np.pi * bell_f * t) +
                    0.22 * np.sin(2 * np.pi * bell_f * 2.01 * t) +
                    0.08 * np.sin(2 * np.pi * bell_f * 3.99 * t)) * bell_env * 0.018
            pan = np.sin(bell_slot * 1.7) * 0.35
            left += bell * np.sqrt((1.0 - pan) / 2.0)
            right += bell * np.sqrt((1.0 + pan) / 2.0)

            # 几乎不可察觉的粉色噪声感，避免纯正弦过于“实验室”。
            noise = rng.standard_normal(n) * 0.00045
            left += noise
            right += np.roll(noise, 31)

            fade_in = np.clip(t / 3.0, 0, 1)
            fade_out = np.clip((seconds - t) / 5.0, 0, 1)
            master = fade_in * fade_out
            stereo = np.stack([left * master, right * master], axis=1)
            stereo = np.tanh(stereo * 1.35) * 0.82
            pcm = (np.clip(stereo, -1, 1) * 32767).astype("<i2")
            wav.writeframes(pcm.tobytes())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    synth(args.seconds, args.out)
    print(f"已生成轻柔环境配乐：{args.out} · {args.seconds:.1f} 秒")


if __name__ == "__main__":
    main()
