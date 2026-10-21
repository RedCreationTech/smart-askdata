"""原创配乐合成: 轻快科技感的电子乐, 长度与视频一致。只用 numpy / scipy, 所有声音都由程序生成 (无采样、无版权问题)。

    python3 tools/video/make_music.py --seconds 600 --out music.wav

结构 (112 BPM, C 大调 vi-IV-I-V 与 IV-V-iii-vi 交替): 前奏 (铺底 + 琶音) → 主歌 (加鼓、贝斯) → 副歌 (加拍手、钟声旋律)
→ 间奏 (去掉底鼓) → 循环并逐段变化 → 结尾淡出。
"""
import argparse
import wave

import numpy as np
from scipy import signal

SR = 44100
BPM = 112
BEAT = 60.0 / BPM
BAR = 4 * BEAT
rng = np.random.default_rng(20260924)


def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


# 和弦 (MIDI 音高): 根音、和弦音
PROG_A = [("Am", 57, [57, 60, 64, 67]), ("F", 53, [53, 57, 60, 64]), ("C", 48, [55, 60, 64, 67]), ("G", 55, [55, 59, 62, 67])]
PROG_B = [("F", 53, [53, 57, 60, 65]), ("G", 55, [55, 59, 62, 67]), ("Em", 52, [52, 55, 59, 64]), ("Am", 57, [57, 60, 64, 69])]


def env_adsr(n, a, d, s, r, sr=SR):
    a, d, r = int(a * sr), int(d * sr), int(r * sr)
    a = max(a, 1)
    sus = max(n - a - d - r, 0)
    e = np.concatenate([np.linspace(0, 1, a, endpoint=False), np.linspace(1, s, d, endpoint=False),
                        np.full(sus, s), np.linspace(s, 0, r)])
    return e[:n] if len(e) >= n else np.pad(e, (0, n - len(e)))


def saw(freq, n, harmonics=12, detune=0.0):
    t = np.arange(n) / SR
    out = np.zeros(n)
    f = freq * (1 + detune)
    for k in range(1, harmonics + 1):
        if f * k > SR / 2.2:
            break
        out += np.sin(2 * np.pi * f * k * t) / k
    return out * 0.55


def tri(freq, n):
    t = np.arange(n) / SR
    return 2 / np.pi * np.arcsin(np.sin(2 * np.pi * freq * t))


def add(buf, start, x, gain=1.0, pan=0.0):
    i = int(start * SR)
    if i >= len(buf):
        return
    x = x[: len(buf) - i]
    l, r = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
    buf[i:i + len(x), 0] += x * gain * l * 1.414
    buf[i:i + len(x), 1] += x * gain * r * 1.414


def kick():
    n = int(0.42 * SR)
    t = np.arange(n) / SR
    f = 48 + 110 * np.exp(-t * 32)
    ph = 2 * np.pi * np.cumsum(f) / SR
    x = np.sin(ph) * np.exp(-t * 7.5)
    click = rng.standard_normal(n) * np.exp(-t * 900) * 0.25
    return np.tanh((x + click) * 1.6) * 0.9


def clap():
    n = int(0.3 * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    b, a = signal.butter(2, [900 / (SR / 2), 4200 / (SR / 2)], btype="band")
    x = signal.lfilter(b, a, noise)
    e = np.exp(-t * 22)
    for d in (0.011, 0.022):             # 多次拍手的叠加感
        k = int(d * SR)
        e[k:] += np.exp(-t[:n - k] * 22) * 0.7
    return x * e * 0.45


def hat(open_=False):
    n = int((0.22 if open_ else 0.06) * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    b, a = signal.butter(2, 7000 / (SR / 2), btype="high")
    x = signal.lfilter(b, a, noise)
    return x * np.exp(-t * (14 if open_ else 70)) * 0.22


def pluck(freq, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    x = 0.6 * tri(freq, n) + 0.25 * np.sin(2 * np.pi * freq * 2 * t) + 0.15 * saw(freq, n, harmonics=6)
    return x * np.exp(-t * 9) * env_adsr(n, 0.003, 0.05, 0.8, 0.05)


def bell(freq, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    x = (np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(2 * np.pi * freq * 2.76 * t) * np.exp(-t * 3)
         + 0.2 * np.sin(2 * np.pi * freq * 5.4 * t) * np.exp(-t * 6))
    return x * np.exp(-t * 2.2) * env_adsr(n, 0.004, 0.1, 0.9, 0.2)


def pad_chord(notes, dur):
    n = int(dur * SR)
    x = np.zeros(n)
    for m in notes:
        f = midi(m + 12)
        x += saw(f, n, 10, -0.004) + saw(f, n, 10, 0.004)
    b, a = signal.butter(2, 1800 / (SR / 2))
    x = signal.lfilter(b, a, x)
    return x * env_adsr(n, 0.35, 0.3, 0.8, 0.5) / len(notes) * 0.5


def bass_note(freq, dur):
    n = int(dur * SR)
    x = saw(freq, n, 14) + 0.6 * np.sin(2 * np.pi * freq * np.arange(n) / SR)
    b, a = signal.butter(2, 900 / (SR / 2))
    return signal.lfilter(b, a, x) * env_adsr(n, 0.004, 0.08, 0.7, 0.04) * 0.6


MELODY = [0, None, 2, None, 4, 2, None, 7, None, 4, None, 2, 0, None, None, None]   # 十六分音符上的音级 (相对和弦根音)


def compose(seconds):
    bars = int(np.ceil(seconds / BAR)) + 1
    n = int(seconds * SR) + SR
    drums, bass, pads, arps, lead = (np.zeros((n, 2)) for _ in range(5))
    K, C, HC, HO = kick(), clap(), hat(), hat(True)
    kick_times = []
    total = bars
    for b in range(bars):
        t0 = b * BAR
        if t0 > seconds:
            break
        sec = (b // 8)                                  # 每 8 小节一个段落
        phase = sec % 6                                 # 0 前奏 1 主歌 2 副歌 3 主歌' 4 副歌' 5 间奏
        if b < 8:
            phase = 0
        if b >= total - 6:
            phase = 5                                   # 结尾: 只留铺底与琶音
        prog = PROG_B if phase in (2, 4) else PROG_A
        name, root, chord = prog[b % 4]
        # 铺底
        add(pads, t0, pad_chord(chord, BAR + 0.4), 0.55 if phase in (0, 5) else 0.42, 0)
        # 琶音: 十六分音符, 左右交替
        pattern = [0, 1, 2, 3, 2, 1, 2, 3] if phase in (0, 1, 3, 5) else [0, 2, 1, 3, 2, 3, 1, 2]
        for i in range(16):
            m = chord[pattern[i % 8]] + 12 + (12 if phase in (2, 4) and i % 8 == 3 else 0)
            add(arps, t0 + i * BEAT / 4, pluck(midi(m), BEAT * 0.6), 0.16 if phase != 0 else 0.12, -0.35 if i % 2 else 0.35)
        if phase in (1, 2, 3, 4):
            # 鼓
            for i in range(4):
                add(drums, t0 + i * BEAT, K, 0.95)
                kick_times.append(t0 + i * BEAT)
                add(drums, t0 + i * BEAT + BEAT / 2, HO if i % 2 else HC, 0.8, 0.25)
                add(drums, t0 + i * BEAT + BEAT / 4, HC, 0.35, -0.2)
                add(drums, t0 + i * BEAT + 3 * BEAT / 4, HC, 0.35, -0.2)
            if phase in (2, 3, 4):
                add(drums, t0 + BEAT, C, 0.8)
                add(drums, t0 + 3 * BEAT, C, 0.8)
            if b % 8 == 7:                              # 段落结尾加花
                for i in range(4):
                    add(drums, t0 + 3 * BEAT + i * BEAT / 4, C, 0.35 + 0.1 * i, 0.1)
            # 贝斯: 八分音符, 根音与高八度交替
            for i in range(8):
                f = midi(root - 12 + (12 if i % 4 == 3 else 0))
                add(bass, t0 + i * BEAT / 2, bass_note(f, BEAT / 2 * 0.9), 0.55)
        if phase in (2, 4):
            # 钟声旋律 (副歌)
            scale = [0, 2, 4, 5, 7, 9, 11, 12]
            for i, deg in enumerate(MELODY):
                if deg is None:
                    continue
                m = root + 24 + deg
                if (b % 2) and i >= 8:
                    m += 2
                add(lead, t0 + i * BEAT / 4, bell(midi(m), BEAT * 1.2), 0.13, 0.15)
    # 侧链: 底鼓处压低铺底与琶音
    duck = np.ones(n)
    dl = int(0.28 * SR)
    curve = 1 - 0.55 * np.exp(-np.arange(dl) / SR * 11)
    for t in kick_times:
        i = int(t * SR)
        seg = duck[i:i + dl]
        duck[i:i + dl] = np.minimum(seg, curve[:len(seg)])
    pads *= duck[:, None]
    arps *= duck[:, None] ** 0.6
    # 琶音与旋律加回声 (附点八分)
    delay = int(BEAT * 0.75 * SR)
    for buf, fb in ((arps, 0.32), (lead, 0.38)):
        echo = np.zeros_like(buf)
        echo[delay:] = buf[:-delay] * fb
        echo[2 * delay:] += buf[:-2 * delay] * fb * fb
        buf += echo[:, ::-1] * 0.8                         # 回声左右互换, 更宽
    # 混响 (铺底 + 琶音 + 旋律): 合成的指数衰减脉冲响应
    irn = int(1.6 * SR)
    ir = rng.standard_normal((irn, 2)) * np.exp(-np.arange(irn) / SR * 3.2)[:, None]
    ir /= np.abs(ir).sum(axis=0) ** 0.5 * 40
    wet_src = pads * 0.6 + arps + lead
    wet = np.stack([signal.oaconvolve(wet_src[:, c], ir[:, c])[:n] for c in range(2)], axis=1)
    mix = drums * 0.9 + bass * 0.85 + pads + arps + lead + wet * 0.35
    # 母带: 高通去直流、软削波、归一化、淡入淡出
    b, a = signal.butter(2, 30 / (SR / 2), btype="high")
    mix = signal.lfilter(b, a, mix, axis=0)
    mix = np.tanh(mix / np.max(np.abs(mix)) * 1.6) / np.tanh(1.6)
    mix = mix[: int(seconds * SR)]
    fi, fo = int(2.0 * SR), int(6.0 * SR)
    mix[:fi] *= np.linspace(0, 1, fi)[:, None]
    mix[-fo:] *= np.linspace(1, 0, fo)[:, None] ** 1.5
    return mix * 0.89


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    x = compose(a.seconds)
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(a.out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    print(f"已生成 {a.out}: {a.seconds:.1f} 秒")


if __name__ == "__main__":
    main()
