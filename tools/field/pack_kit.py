"""在 Mac 上刷新已备齐 Windows x64 运行时的复测包，并校验档案内全部文件。"""
import argparse
import hashlib
import json
import shutil
import tarfile
import tempfile
import zipfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[1]


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pack(kit, playwright_dir, archive):
    required = ["field_meta.dump", "browser/node.exe", "python/python.exe", "jre/bin/java.exe",
                "requirements-win.txt", "duckdb-extensions/postgres_scanner.duckdb_extension",
                "duckdb-extensions/mysql_scanner.duckdb_extension"]
    for name in required:
        file = kit / name
        if not file.is_file() or file.stat().st_size == 0:
            raise ValueError("缺少文件 " + name)
    for name in ["pg-amd64.tar", "neo-amd64.tar"]:
        with tarfile.open(kit / name) as image:
            manifest = json.load(image.extractfile("manifest.json"))[0]
            config = json.load(image.extractfile(manifest["Config"]))
            if (config["os"], config["architecture"]) != ("linux", "amd64"):
                raise ValueError(f"{name} 的平台有误")
    installed = kit / "python/Lib/site-packages/askdata"
    for source in (REPO / "services/ai/askdata").rglob("*.py"):
        target = installed / source.relative_to(REPO / "services/ai/askdata")
        if not target.is_file() or digest(source) != digest(target):
            raise ValueError(f"请先更新套件中的 AI wheel，源码不一致 {source}")
    for file in ["prepare.py", "bench.py", "concurrency.py", "graph.py", "graph.yml",
                 "flow.py", "browser.cjs", "windows_qa.py", "field_images.py"]:
        (kit / "tools").mkdir(exist_ok=True)
        shutil.copy2(TOOLS / file, kit / "tools" / file)
    shutil.copy2(REPO / "tools/e2e_field_quality_ui.cjs", kit / "tools/canvas.cjs")
    shutil.copytree(TOOLS / "fixtures", kit / "tools/fixtures", dirs_exist_ok=True)
    shutil.copy2(REPO / "tools/local/perf-isolated.yml", kit / "tools/perf-isolated.yml")
    shutil.copy2(REPO / "apps/core/target/askdata-standalone.jar", kit)
    shutil.copy2(REPO / "artifacts/现场赛冲刺/容量测试数据.zip", kit / "volume.zip")
    if (kit / "offline/assistant.vsix").exists():
        shutil.copy2(TOOLS / "现场操作清单.html", kit)
        shutil.copy2(TOOLS / "README-Offline.md", kit / "README.md")
    else:
        shutil.copy2(TOOLS / "README-Windows.md", kit / "README.md")
    shutil.copytree(playwright_dir / "playwright-core", kit / "browser/playwright-core", dirs_exist_ok=True)
    shutil.copy2(kit / "jre/bin/msvcp140.dll", kit / "python/msvcp140.dll")
    (kit / "python/python312._pth").write_bytes(b"python312.zip\r\n.\r\nLib/site-packages\r\n../tools\r\nimport site\r\n")
    for filename, command in [("Test.cmd", "test"), ("Start.cmd", "serve"), ("Verify.cmd", "verify")]:
        (kit / filename).write_bytes(('@echo off\r\ncd /d "%~dp0"\r\n'
          f'"%~dp0python\\python.exe" -X utf8 "%~dp0tools\\windows_qa.py" {command}\r\n'
          'set "FIELD_RC=%ERRORLEVEL%"\r\npause\r\nexit /b %FIELD_RC%\r\n').encode("ascii"))
    files = sorted(p for p in kit.rglob("*") if p.is_file()
                   and p.name not in {".DS_Store", "manifest.json.tmp"} and p != kit / "manifest.json"
                   and not any(x in {"__pycache__", "run"} for x in p.relative_to(kit).parts))
    manifest = {p.relative_to(kit).as_posix(): digest(p) for p in files}
    (kit / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    with tempfile.NamedTemporaryFile(dir=archive.parent, delete=False, suffix=".zip") as tmp:
        temporary = Path(tmp.name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as z:
            for p in files + [kit / "manifest.json"]:
                z.write(p, "FieldQA/" + p.relative_to(kit).as_posix())
        with zipfile.ZipFile(temporary) as z:
            for name, expected in manifest.items():
                with z.open("FieldQA/" + name) as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                        raise ValueError("压缩包内校验失败 " + name)
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"{len(files)} files; {archive.stat().st_size} bytes; SHA256 {digest(archive)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kit", type=Path, required=True)
    ap.add_argument("--playwright-dir", type=Path, required=True)
    ap.add_argument("--zip", type=Path, required=True)
    args = ap.parse_args()
    pack(args.kit, args.playwright_dir, args.zip)
