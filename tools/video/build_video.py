"""成片: 把 record_demo.py 的录像做成 1920x1080 MP4 (底部字幕条 + 原创配乐, 长时间等待自动快进)。

    python3 tools/video/build_video.py <录制目录> --out demo.mp4 [--speed 4] [--music music.wav]

录制目录里需要 raw.webm 与 cues.json。步骤:
1. 读画面左下角的同步标记 (record_demo.py 注入的 12 格黑白条), 得到每条字幕在录像里真正出现的时刻和可快进的等待段。
   录像时间轴与脚本时钟并不一致 (机器繁忙时录像会被拉长), 所以不能直接用 cues.json 里的时间。
2. 超过 --min-ff 秒的等待段按 --speed 倍速播放, 字幕条右侧显示 “快进”。
3. 长字幕按标点拆成不超过一行的短句, 按字数分配时长; 字幕条左侧显示当前章节。
4. 用 make_music.py 按成片长度生成配乐 (或 --music 指定), 淡入淡出后与画面合成。
需要: ffmpeg (带 libass、libx264)、numpy、scipy、字体 Noto Sans CJK SC。
"""
import argparse
import json
import os
import re
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1600, 820          # 录像尺寸 (与 record_demo.py 一致)
MARK_H = 8                # 同步标记高度, 成片时裁掉
OUT_W, OUT_H = 1920, 1080
VIDEO_H = 974             # 画面缩放到 1920 宽后的高度 (812 * 1.2)
BAR_Y = VIDEO_H           # 字幕条从这里开始
BAR_MID = (VIDEO_H + OUT_H) // 2
FONT = "Noto Sans CJK SC"
MAX_UNITS = 30            # 每行最多约 30 个汉字宽


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def probe_fps(path):
    out = run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=r_frame_rate",
               "-of", "csv=p=0", path], capture_output=True, text=True).stdout.strip()
    a, b = out.split("/")
    return float(a) / float(b)


# ------------------------------------------------------------------ 1. 同步标记
def read_marks(path):
    raw = run(["ffmpeg", "-v", "error", "-i", path, "-vf", f"crop=384:{MARK_H}:0:{H - MARK_H},format=gray",
               "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, MARK_H, 384).astype(np.float32)
    blocks = frames[:, 2:6, :].reshape(len(frames), 4, 12, 32)[:, :, :, 8:24].mean(axis=(1, 3))
    bits = blocks > 128
    valid = bits[:, 0] & ~bits[:, 11]
    code = np.zeros(len(frames), int)
    for k in range(9):
        code |= bits[:, 2 + k].astype(int) << (8 - k)
    ff = bits[:, 1].astype(int)
    # 取连续两帧一致的读数, 过滤切换瞬间的过渡帧; 读不出时沿用上一个状态
    state, cur = [], (0, 0)
    for i in range(len(frames)):
        if valid[i] and i + 1 < len(frames) and valid[i + 1] and code[i] == code[i + 1] and ff[i] == ff[i + 1]:
            cur = (int(code[i]), int(ff[i]))
        state.append(cur)
    return state, float(valid.mean())


def runs(values, fps):
    """把逐帧序列压成 [(值, 开始秒, 结束秒)]。"""
    out, start = [], 0
    for i in range(1, len(values) + 1):
        if i == len(values) or values[i] != values[start]:
            out.append((values[start], start / fps, i / fps))
            start = i
    return out


def align(cues, state, fps):
    """用标记里的字幕序号求出每条字幕在录像里的起止时间; 个别读不到的按相邻字幕的偏移估算。"""
    first = {}
    for code, a, b in runs([s[0] for s in state], fps):
        if code and code not in first:
            first[code] = (a, b)
    found = 0
    for i, c in enumerate(cues):
        span = first.get(i + 1)
        if span:
            c["vstart"], c["vend"] = span
            found += 1
    for i, c in enumerate(cues):
        if "vstart" not in c:
            near = min((j for j in range(len(cues)) if "vstart" in cues[j]), key=lambda j: abs(j - i), default=None)
            off = (cues[near]["vstart"] - cues[near]["start"]) if near is not None else 0.0
            c["vstart"], c["vend"] = c["start"] + off, c["end"] + off
    return found


# ------------------------------------------------------------------ 2. 节奏
class TimeMap:
    """录像时间 → 成片时间的分段线性映射。pieces: [(va, vb, oa, ob, fast)], 首尾相接。"""

    def __init__(self, pieces):
        self.p = pieces

    def __call__(self, t):
        p = self.p
        if t <= p[0][0]:
            return p[0][2] + (t - p[0][0])
        for va, vb, oa, ob, _ in p:
            if t <= vb:
                return oa + (t - va) * (ob - oa) / (vb - va)
        return p[-1][3] + (t - p[-1][1])

    @property
    def total(self):
        return self.p[-1][3]

    def setpts_expr(self):
        """ffmpeg setpts 表达式: 按分段二分的 if 树 (深度约 log2(段数)), 输入时间 T → 成片秒数。"""
        def lin(pc):
            va, vb, oa, ob, _ = pc
            return f"{oa:.4f}+(T-{va:.4f})*{(ob - oa) / (vb - va):.6f}"

        def tree(lo, hi):
            if hi - lo == 1:
                return lin(self.p[lo])
            mid = (lo + hi) // 2
            return f"if(lt(T,{self.p[mid][0]:.4f}),{tree(lo, mid)},{tree(mid, hi)})"

        f, l = self.p[0], self.p[-1]
        return (f"(if(lt(T,{f[0]:.4f}),T-{f[0]:.4f}+{f[2]:.4f},"
                f"if(gte(T,{l[1]:.4f}),T-{l[1]:.4f}+{l[3]:.4f},{tree(0, len(self.p))})))/TB")


def plan(cues, state, fps, t0, t1, k, read, ff_speed, ff_min):
    """按字幕分段重排节奏:
    - 录像时间先换算回真实时间 (录像被拉长的部分还原);
    - 每段操作最多加速到 k 倍, 但不短于这条字幕的阅读时间 (每字 read 秒, 至少 2.5 秒);
    - 超过 ff_min 秒的等待段按 ff_speed 倍快进。"""
    ff_runs = [(a, b) for f, a, b in runs([s[1] for s in state], fps) if f]
    pieces, out = [], 0.0

    def emit(va, vb, olen, fast=False):
        nonlocal out
        if vb - va > 1e-3 and olen > 1e-3:
            pieces.append((va, vb, out, out + olen, fast))
            out += olen

    emit(t0, cues[0]["vstart"], cues[0]["vstart"] - t0)
    for j, c in enumerate(cues):
        va = c["vstart"]
        vb = cues[j + 1]["vstart"] if j + 1 < len(cues) else t1
        wall = (cues[j + 1]["start"] - c["start"]) if j + 1 < len(cues) else (c["end"] - c["start"] + (t1 - c["vend"]))
        if vb - va < 1e-3:
            continue
        rho = max(wall, 0.1) / (vb - va)                    # 每秒录像对应的真实秒数
        fast = [(max(a, va), min(b, vb)) for a, b in ff_runs if b > va and a < vb]
        fast = [(a, b) for a, b in fast if (b - a) * rho >= ff_min]
        v_fast = sum(b - a for a, b in fast)
        ln = (vb - va - v_fast) * rho                         # 非快进部分的真实时长
        need = max(2.5, len(c["text"]) * read)
        if c.get("min"):
            need = min(need, c["min"])
        o_norm = max(ln / k, min(ln, need))
        cur = va
        for a, b in fast + [(vb, vb)]:
            if a > cur:
                emit(cur, a, o_norm * (a - cur) / max(vb - va - v_fast, 1e-6))
            if b > a:
                emit(a, b, (b - a) * rho / ff_speed, True)
            cur = max(cur, b)
    return TimeMap(pieces)


# ------------------------------------------------------------------ 3. 字幕
def units(s):
    return sum(1.0 if ord(ch) > 0x2E80 else 0.55 for ch in s)


def split_cue(text):
    """按标点拆成不超过一行的短句; 句末的逗号、句号去掉 (字幕习惯)。"""
    parts = [p for p in re.split(r"(?<=[,，;；。:：?？!！])\s*", text.strip()) if p]
    lines, cur = [], ""
    for p in parts:
        if cur and units(cur + " " + p) > MAX_UNITS:
            lines.append(cur)
            cur = p
        else:
            cur = (cur + " " + p) if cur else p
    if cur:
        lines.append(cur)
    out = []
    for ln in lines:                    # 单句仍然过长时, 在顿号处或硬拆
        while units(ln) > MAX_UNITS:
            cut = ln.rfind("、", 0, 24)
            cut = cut + 1 if cut > 8 else 24
            out.append(ln[:cut])
            ln = ln[cut:].lstrip()
        out.append(ln)
    return [re.sub(r"[,，;；、。]\s*$", "", ln).strip() for ln in out if ln.strip()]


def ass_time(t):
    t = max(t, 0.0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def build_ass(cues, tmap, speed, path):
    events = []

    def ev(layer, a, b, style, text):
        if b - a > 0.05:
            events.append(f"Dialogue: {layer},{ass_time(a)},{ass_time(b)},{style},,0,0,0,,{text}")

    for c in cues:
        a, b = tmap(c["vstart"]), tmap(c["vend"])
        chunks = split_cue(c["text"])
        weights = [units(x) + 2 for x in chunks]
        t = a
        for x, wgt in zip(chunks, weights):
            d = (b - a) * wgt / sum(weights)
            ev(1, t, t + d, "Sub", f"{{\\an5\\pos({OUT_W // 2},{BAR_MID})}}{ass_escape(x)}")
            t += d
    # 章节标签: 从章节标题卡结束到下一章开始
    chapters = [(c, i) for i, c in enumerate(cues) if c.get("chapter")]
    for k, (c, i) in enumerate(chapters):
        a = tmap(c["vend"])
        nxt = chapters[k + 1][0]["vstart"] if k + 1 < len(chapters) else next(
            (x["vstart"] for x in cues[i:] if x.get("scene") == "outro"), cues[-1]["vend"])
        ev(0, a, tmap(nxt), "Chap", f"{{\\an4\\pos(44,{BAR_MID})}}{ass_escape(c['chapter'])}")
    for va, vb, oa, ob, fast in tmap.p:
        if fast:
            ev(0, oa, ob, "FF", f"{{\\an6\\pos({OUT_W - 44},{BAR_MID})}}快进 ×{speed:g} ▶▶")
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{FONT},44,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,1,0,0,5,0,0,0,1
Style: Chap,{FONT},25,&H00FFA98F,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,1,0,0,4,0,0,0,1
Style: FF,{FONT},25,&H0024BFFB,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,1,0,1,0,0,6,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(events) + "\n")
    return len(events)


# ------------------------------------------------------------------ 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--out", required=True)
    ap.add_argument("--speed", type=float, default=4.0, help="快进倍数")
    ap.add_argument("--min-ff", type=float, default=3.0, help="等待超过这么多秒才快进")
    ap.add_argument("--pace", type=float, default=1.35, help="操作过程最多加速到几倍 (不短于字幕阅读时间)")
    ap.add_argument("--read", type=float, default=0.19, help="字幕阅读时间: 每字秒数")
    ap.add_argument("--plan", action="store_true", help="只计算时间线和字幕, 不输出视频")
    ap.add_argument("--music", default=None, help="配乐 wav; 不给时按成片长度用 make_music.py 生成")
    ap.add_argument("--music-db", type=float, default=-3.5, help="配乐音量调整 (dB)")
    ap.add_argument("--crf", default="20")
    ap.add_argument("--preset", default="slow")
    ap.add_argument("--preview", type=float, default=None, help="调试: 只输出前 N 秒")
    a = ap.parse_args()
    src = os.path.join(a.dir, "raw.webm")
    cues = json.load(open(os.path.join(a.dir, "cues.json"), encoding="utf-8"))
    fps = probe_fps(src)

    state, valid_ratio = read_marks(src)
    found = align(cues, state, fps)
    print(f"同步标记: {valid_ratio:.0%} 的帧可读; 字幕 {found}/{len(cues)} 条按标记对齐", flush=True)
    t0 = max(0.0, cues[0]["vstart"] - 0.4)
    t1 = min(len(state) / fps, cues[-1]["vend"] + 1.0)
    tmap = plan(cues, state, fps, t0, t1, a.pace, a.read, a.speed, a.min_ff)
    total = tmap.total
    fast = [(va, vb, oa, ob) for va, vb, oa, ob, f in tmap.p if f]
    print(f"录像 {t1 - t0:.0f} 秒 (真实操作 {cues[-1]['end'] - cues[0]['start']:.0f} 秒) → 成片 {total:.0f} 秒 ({total / 60:.1f} 分钟); "
          f"快进 {len(fast)} 段 (录像 {sum(vb - va for va, vb, _, _ in fast):.0f} 秒 → {sum(ob - oa for _, _, oa, ob in fast):.0f} 秒)", flush=True)

    work = os.path.join(a.dir, "build")
    os.makedirs(work, exist_ok=True)
    ass = os.path.join(work, "subs.ass")
    n = build_ass(cues, tmap, a.speed, ass)
    json.dump({"pieces": tmap.p, "total": total, "cues": cues}, open(os.path.join(work, "timeline.json"), "w"), ensure_ascii=False, indent=1)
    print(f"字幕事件 {n} 条 → {ass}", flush=True)
    if a.plan:
        return

    music = a.music
    if not music:
        music = os.path.join(work, "music.wav")
        run([sys.executable, os.path.join(HERE, "make_music.py"), "--seconds", f"{total + 0.5:.2f}", "--out", music])

    dur = a.preview or total
    # 旧录像的封面左上角会残留光标: 开场期间用旁边的背景盖住 (新录像的卡片上已隐藏光标, 这一步无副作用)
    intro_end = max((tmap(c["vend"]) for c in cues if c.get("scene") == "intro"), default=0.0) + 0.5
    graph = (
        f"[0:v]setpts='{tmap.setpts_expr()}',trim=start=0:end={dur:.3f},fps={fps:g},split=2[m][p];"
        f"[p]crop=32:34:40:0[patch];[m][patch]overlay=0:0:enable='lte(t,{intro_end:.2f})',"
        f"crop={W}:{H - MARK_H}:0:0,scale={OUT_W}:{VIDEO_H}:flags=lanczos,"
        f"pad={OUT_W}:{OUT_H}:0:0:color=0x0f172a,"
        f"drawbox=x=0:y={BAR_Y}:w={OUT_W}:h=3:color=0x2446c7:t=fill,"
        f"subtitles=filename='{ass}',format=yuv420p[v];"
        f"[1:a]atrim=0:{dur:.3f},volume={a.music_db}dB,afade=t=out:st={max(dur - 3, 0):.3f}:d=3[a]"
    )
    gpath = os.path.join(work, "graph.txt")
    open(gpath, "w").write(graph)
    run(["ffmpeg", "-v", "error", "-y", "-i", src, "-i", music, "-filter_complex_script", gpath,
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", a.preset, "-crf", a.crf,
         "-r", f"{fps:g}", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-t", f"{dur:.3f}", a.out])
    print(f"成片: {a.out} ({os.path.getsize(a.out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
