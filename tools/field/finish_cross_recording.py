"""合并同一轮跨源实操录像，以页面操作作配音锚点，逐句校验最终音轨。"""
import argparse
from array import array
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import subprocess
import tempfile

from narrate_modeling import VOICE, narrate, stamp

CROSS_CHAPTERS = [("federation", "三库联查与源记录复查"), ("graph", "两跳邻居、最短路径与社区"),
            ("candidates", "图模式写入本体草稿"), ("evolution", "发布、下游查询与回滚")]
ACCESS_CHAPTERS = [("eam", "PostgreSQL 接入与无主键预览"), ("wms","MySQL 稳定翻页"),
                   ("lims_ddl","达梦元数据"), ("srm","金仓版本与数据核验"), ("kg","Neo4j 节点与关系")]
DOCUMENT_CHAPTERS = [("txt","交班摘录与改列"),("csv","CSV 分隔记录"),("json","JSON 对象数组"),
                     ("xml","XML 记录元素"),("pdf","PDF 文字层与表格"),("docx","Word 原生表格"),
                     ("db","独立数据库回读")]
ROOT = Path(__file__).resolve().parents[2]


def probe(path):
    return json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                                               "-show_chapters", "-of", "json", str(path)]))


def digest(path):
    h = sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024*1024):
            h.update(chunk)
    return h.hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def document_hashes(out):
    runtime = ROOT/"services/ai/askdata"
    files = [runtime/"app.py", *(runtime/"parse").glob("*.py")]
    return {"ai_source_sha256": {str(p.relative_to(ROOT)):digest(p) for p in sorted(files)},
            "model_code_sha256": {p.name:digest(p) for p in sorted((out/"模型原始代码").glob("*.py"))},
            "readback_html_sha256":digest(out/"独立数据库回读.html")}


def finish(fixture, scenes, out, scenario="cross"):
    if scenario == "quality_api":
        sections = [("catalog","目录定位原编排"),("publish","配置参数并发布"),("business","业务账号 GET 与 POST"),
                    ("denied","访问范围与拒绝"),("lineage","双向追溯与版本复算"),("rotation","外部令牌轮换"),
                    ("readback","独立客户端与数据库核对")]
        title, opening = "质检资产目录与数据API", "先在资产目录定位质检编排。"
    elif scenario == "quality":
        sections = [("canvas","空画布到保存复跑"),("govern","逐条复核规则和去重"),
                    ("profile","质检表与两千万行全量统计"),("sql","独立 SQL 核对")]
        title, opening = "纸板质检拖拽治理与全量统计", "从纸板来料质检开始。"
    elif scenario == "documents":
        sections, title, opening = DOCUMENT_CHAPTERS, "六类文件AI解析与写库", "六类文件，逐个实测。"
    elif scenario == "access":
        sections, title, opening = ACCESS_CHAPTERS, "五库接入与数据预览", "先从数据源页面登记五类数据库。"
    else:
        sections, title, opening = CROSS_CHAPTERS, "跨源治理与本体演化", "先看三库联查。"
    inputs = json.loads(fixture.read_text())
    out.mkdir(parents=True, exist_ok=True)
    checks, cues, chapters = {}, [], []
    offset = 0
    with tempfile.TemporaryDirectory(dir=out) as folder:
        tmp = Path(folder)
        concat = ["ffconcat version 1.0"]
        metadata = [";FFMETADATA1"]
        for key, chapter_title in sections:
            page = json.loads((scenes / f"{key}.json").read_text())
            assert page["run"] == inputs["run"] and page["chapter"] == key and page["cues"]
            video = (scenes / f"{key}.webm").resolve()
            length = round(float(probe(video)["format"]["duration"]) * 1000)
            start = offset
            spans = [(0, length)]
            if scenario == "access" and key != "eam" and len(page["cues"]) >= 2:
                first, second = [round(c["ms"]) for c in page["cues"][:2]]
                if second - first > 8500:
                    spans = [(max(0,first-1300),first+5500), (second-1300,length)]
            if scenario == "quality" and key == "profile":
                submitted, finished = [round(c["ms"]) for c in page["cues"][-2:]]
                if finished - submitted > 18000:
                    spans = [(0,submitted+9000),(finished-1700,length)]
            for part,(lo,hi) in enumerate(spans):
                clip, duration = video, hi-lo
                if scenario in {"access", "quality", "quality_api"}:
                    clip = tmp/f"{key}-{part}.mp4"
                    subprocess.run(["ffmpeg","-nostdin","-v","error","-ss",f"{lo/1000:.3f}","-i",str(video),
                                    "-t",f"{duration/1000:.3f}","-an","-c:v","libx264","-pix_fmt","yuv420p",
                                    "-crf","18","-preset","veryfast",str(clip)],check=True)
                    duration=round(float(probe(clip)["format"]["duration"])*1000)
                for cue in page["cues"]:
                    ms=round(cue["ms"])
                    assert 0 <= ms < length
                    if lo <= ms < hi:
                        cues.append((offset+ms-lo, cue["text"]))
                concat.append("file '" + str(clip.resolve()).replace("'", "'\\''") + "'")
                offset+=duration
            checks[key] = page["checks"]
            chapters.append({"chapter":key,"name":chapter_title,"start_ms":start,"duration_ms":offset-start,
                             "source_intervals_ms":spans})
            metadata.extend(["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={offset}",
                             "title=" + chapter_title])
        (tmp/"clips.txt").write_text("\n".join(concat)+"\n")
        (tmp/"chapters.txt").write_text("\n".join(metadata)+"\n")
        opening_room = {"access":5200,"documents":2600,"cross":3200,"quality":3800,"quality_api":4200}[scenario]
        if cues[0][0] > opening_room:
            cues.insert(0, (300, opening))
        ends = [ms for ms, _ in cues[1:]] + [offset]
        subtitles = [f"{i}\n{stamp(start)} --> {stamp(min(start+6200, end-80))}\n{line}\n"
                     for i, ((start, line), end) in enumerate(zip(cues, ends), 1)]
        (tmp/"操作.srt").write_text("\n".join(subtitles))
        raw, voiced = tmp/"操作.mp4", tmp/"有声.mp4"
        encoding = ["-c:v","copy"] if scenario in {"access","quality","quality_api"} else ["-c:v","libx264","-preset","veryfast","-crf","18","-pix_fmt","yuv420p"]
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(tmp/"clips.txt"),
                        "-i", str(tmp/"操作.srt"), "-f", "ffmetadata", "-i", str(tmp/"chapters.txt"),
                        "-map", "0:v:0", "-map", "1:s:0", "-map_chapters", "2", *encoding, "-c:s", "mov_text",
                        "-metadata:s:s:0", "language=zho", "-metadata:s:s:0", "handler_name=操作提示", str(raw)], check=True)
        narrate(raw, voiced, read_captions=True)
        info = probe(voiced)
        streams = info["streams"]
        audio = next(s for s in streams if s["codec_type"] == "audio")
        video = next(s for s in streams if s["codec_type"] == "video")
        assert audio["codec_name"] == "aac" and audio["disposition"]["default"] and audio["tags"]["language"] == "zho"
        assert len(info["chapters"]) == len(sections)
        assert (video["width"], video["height"]) == (1600, 960)
        assert abs(float(info["format"]["duration"]) * 1000 - offset) < 150
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(voiced), "-map", "0:v:0",
                        "-map", "0:a:0", "-f", "null", "-"], check=True)
        pcm = array("h", subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(voiced), "-map", "0:a:0",
                                                  "-ar", "16000", "-ac", "1", "-f", "s16le", "-"]))
        levels = []
        for (start, line), end in zip(cues, ends):
            samples = pcm[start*16:end*16]
            rms = math.sqrt(sum(s*s for s in samples) / len(samples))
            db = 20 * math.log10(max(rms, 1) / 32768)
            assert db > -38, f"配音过低 {line} {db:.1f} dBFS"
            levels.append({"start_ms": start, "text": line, "rms_dbfs": round(db, 1)})
        dest = out/f"{title}-云扬配音.mp4"
        voiced.replace(dest)
    evidence = out/f"{title}实测.json"
    write_json(evidence, {"run": inputs["run"], "fixture": inputs, "verified_pages": checks, "chapters": chapters})
    hashes = document_hashes(out) if scenario == "documents" else {}
    if scenario == "quality":
        hashes = {"ai_profile_sha256": digest(ROOT/"services/ai/askdata/profiling.py"),
                  "fixture_sql_sha256": digest(ROOT/"tools/field/fixtures/纸箱质检/质检修订样本.sql"),
                  "readback_sha256": {name:digest(out/name) for name in ("独立核对.sql","数据库核对.json","独立核对.html")}}
    if scenario == "quality_api":
        hashes = {"readback_sha256": {name:digest(out/name) for name in ("独立核对.sql","独立客户端与数据库核对.json","调用核对.html")}}
    write_json(out/"版本与录像校验.json", {**hashes,
               "run": inputs["run"], "macOS": platform.mac_ver()[0],
               "arch": platform.machine(), "jar_sha256": digest(ROOT/"apps/core/target/askdata-standalone.jar"),
               "evidence_sha256": digest(evidence), "video_sha256": digest(dest), "duration_s": info["format"]["duration"],
               "video": [video["codec_name"], video["width"], video["height"]],
               "audio": [audio["codec_name"], audio["sample_rate"], audio["tags"]["language"], VOICE],
               "subtitles": [s["tags"]["handler_name"] for s in streams if s["codec_type"] == "subtitle"],
               "chapters": chapters, "decoded_entire_video_and_audio": True, "voice_cues": levels})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("fixture", "scenes", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--scenario", choices=["access","cross","documents","quality","quality_api"], default="cross")
    args = parser.parse_args()
    finish(args.fixture, args.scenes, args.output, args.scenario)
