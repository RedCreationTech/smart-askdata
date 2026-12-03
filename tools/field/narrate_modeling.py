"""按真实操作字幕的时间给建模实录配微软云扬普通话，复用录像的画面与操作字幕。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import wave

VOICE = "zh-CN-YunyangNeural"
HZ = 24000
# 锚点取自 record_modeling.cjs 的操作字幕，复跑时跟随本轮页面节奏。
CUES = [
    ("PostgreSQL · 输入", "先用自然语言描述纸板质检表。批号作主键，检验日期必填。"),
    ("预检查到", "预检后确认建表，再逐列核对数据库里的实际类型。"),
    ("MySQL · 输入", "同一段需求切换到 MySQL，重新生成建表语句。"),
    ("预检查到", "费用保留四位小数。执行后，回读结果和草案一致。"),
    ("达梦 DM8 · 输入", "接着在达梦数据库建表。先核对库名和表名，再确认执行。"),
    ("从实际数据库逐列对照", "三个字段的主键和空值约束，都与草案一致。"),
    ("金仓 KingbaseES · 输入", "金仓按字节记录字符长度。这里批号的长度上限是四十八字节。"),
    ("从实际数据库逐列对照", "回读时，按目标库的长度核验。"),
    ("选择 CSV 样本", "也可以直接选择样本文件。这里选了三行纸板质检数据。"),
    ("从实际数据库逐列对照", "记录号是主键，批号保留前导零。"),
    ("选择 JSON 样本", "换成 JSON 文件，系统根据列值推断字段、日期和金额精度。"),
    ("从实际数据库逐列对照", "四个字段，逐列匹配。"),
    ("Neo4j · 输入", "最后建立图模型，用批号唯一标识节点，给质检关系的评分建立索引。"),
    ("独立 JDBC 连接", "独立连接读回了三行数据。图库也拒绝了重复批号。"),
]


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def stamp(ms):
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def cue_times(video, action_stream, read_captions=False):
    data = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(video), "-map", action_stream,
                                   "-f", "srt", "-"], text=True)
    cues = []
    for block in re.split(r"\n\s*\n", data.strip()):
        _, times, *lines = block.splitlines()
        h, m, s, ms = map(int, re.split("[:,]", times.split(" --> ")[0]))
        cues.append(((h*3600+m*60+s)*1000 + ms, "".join(lines)))
    if read_captions:
        return [ms for ms, _ in cues], [(line, line) for _, line in cues]
    i = 0
    starts = []
    for anchor, _ in CUES:
        while i < len(cues) and not cues[i][1].startswith(anchor):
            i += 1
        if i == len(cues):
            raise ValueError(f"操作字幕中缺少配音锚点 {anchor}")
        starts.append(cues[i][0])
        i += 1
    starts[0] = min(450, starts[0])
    return starts, CUES


def synthesize(tmp, item):
    i, (_, text) = item
    mp3 = tmp / f"{i}.mp3"
    for attempt in range(3):
        try:
            run(["edge-tts", "--voice", VOICE, "--rate=+0%", "--text", text, "--write-media", str(mp3)],
                capture_output=True, timeout=60)
            break
        except (subprocess.SubprocessError, OSError):
            if attempt == 2:
                raise RuntimeError(f"第 {i+1} 段微软语音合成失败") from None
            time.sleep(2**attempt)
    # 去掉服务在每段前后添加的静音，只留句内自然停顿。
    trim = "silenceremove=start_periods=1:start_duration=0.015:start_threshold=-55dB:start_silence=0.06"
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(mp3), "-af",
                                    f"{trim},areverse,{trim},areverse", "-ar", str(HZ), "-ac", "1",
                                    "-f", "s16le", "-"])


def narrate(source, output, read_captions=False):
    duration = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                              "-of", "csv=p=0", str(source)], text=True))
    streams = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "s",
                                                  "-show_streams", "-of", "json", str(source)]))["streams"]
    if not streams:
        raise ValueError("缺少原始页面的操作字幕")
    actions = next((s for s in streams if s.get("tags", {}).get("handler_name") == "操作提示"), streams[0])
    action_stream = f"0:{actions['index']}"
    starts, script = cue_times(source, action_stream, read_captions)
    ends = starts[1:] + [round(duration*1000)]
    track = bytearray(round(duration * HZ) * 2)
    subs = []
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        tmp = Path(td)
        with ThreadPoolExecutor(max_workers=3) as pool:
            pieces = list(pool.map(lambda item: synthesize(tmp, item), enumerate(script)))
        for i, (pcm, start, limit, (_, text)) in enumerate(zip(pieces, starts, ends, script)):
            audio_ms = len(pcm) * 500 / HZ
            room = limit - start - 150
            if audio_ms < 250 or room < 250:
                raise ValueError(f"第 {i+1} 段语音或操作窗口过短")
            if audio_ms > room:
                rate = audio_ms / (room-60)
                if rate > 1.2:
                    raise ValueError(f"第 {i+1} 段需要缩短文案。自然时长 {audio_ms:.0f} 毫秒，窗口 {room} 毫秒")
                pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "s16le", "-ac", "1",
                                               "-ar", str(HZ), "-i", "-", "-af", f"atempo={rate:.6f}",
                                               "-f", "s16le", "-"], input=pcm)
            stop = start + math.ceil(len(pcm) * 500 / HZ)
            if stop >= limit:
                raise ValueError("配音片段重叠")
            offset = round(start * HZ / 1000) * 2
            track[offset:offset+len(pcm)] = pcm
            subs.append(f"{i+1}\n{stamp(start)} --> {stamp(stop)}\n{text}\n")
            print(f"{i+1:02} {stamp(start)} ~ {stamp(stop)} {text}", flush=True)
        wav = tmp / "voice.wav"
        with wave.open(str(wav), "wb") as writer:
            writer.setparams((1, 2, HZ, 0, "NONE", ""))
            writer.writeframes(track)
        srt = tmp / "旁白.srt"
        srt.write_text("\n".join(subs), encoding="utf-8")
        muxed = tmp / "narrated.mp4"
        run(["ffmpeg","-nostdin","-v","error","-y","-i",str(source),"-i",str(wav),"-i",str(srt),
             "-map","0:v:0","-map","1:a:0","-map","2:s:0","-map",action_stream,
             "-c:v","copy","-c:a","aac","-ar","48000","-b:a","144k","-af",f"loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000,apad,atrim=duration={duration:.6f}",
             "-c:s","mov_text","-metadata:s:a:0","language=zho","-metadata:s:a:0","handler_name=微软云扬 · 普通话",
             "-metadata:s:s:0","language=zho","-metadata:s:s:0","handler_name=旁白字幕",
             "-metadata:s:s:1","language=zho","-metadata:s:s:1","handler_name=操作提示",
             "-disposition:a:0","default","-disposition:s:0","default","-disposition:s:1","0",
             "-movflags","+faststart",str(muxed)])
        info = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json",str(muxed)]))
        assert any(s["codec_type"]=="audio" and s["disposition"]["default"] for s in info["streams"])
        os.replace(muxed, output)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--read-captions", action="store_true", help="按输入录像的操作字幕逐段配音")
    args = ap.parse_args()
    narrate(args.source, args.output, args.read_captions)
