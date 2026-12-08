"""Online preparation for a Windows x64 source checkout. Start and verify run without downloads."""
import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile
from pathlib import Path

def fetch(url, path, record):
    """Resume incomplete transfers. Publish a file only after checking its size and digest."""
    from qwen_host import sha256
    path.parent.mkdir(parents=True, exist_ok=True)
    size, digest = record["bytes"], record["sha256"]
    if path.is_file() and path.stat().st_size == size and sha256(path) == digest:
        return
    partial = path.with_suffix(path.suffix + ".part")
    if partial.exists() and partial.stat().st_size >= size:
        if partial.stat().st_size == size and sha256(partial) == digest:
            partial.replace(path)
            return
        partial.unlink()
    print(f"下载 {path.name}，共 {size:,} 字节", flush=True)
    command = ["curl.exe", "--fail", "--location", "--retry", "3", "--output", str(partial)]
    result = sp.run([*command, "--continue-at", "-", url])
    if result.returncode == 33:  # remote host does not support resuming this transfer
        sp.run([*command, url], check=True)
    else:
        result.check_returncode()
    if partial.stat().st_size < size:
        raise ValueError("下载中断，已保留可续传文件 " + partial.name)
    if partial.stat().st_size > size or sha256(partial) != digest:
        partial.unlink()
        raise ValueError("下载的大小或 SHA-256 与仓库清单不符，请重试 " + path.name)
    partial.replace(path)


def prepare_models(field, state):
    addon = field / "qwen_addon"
    manifest = json.loads((field / "offline_media.json").read_text(encoding="utf-8"))
    name, runtime = next((n, r) for n, r in manifest.items() if n.startswith("llama-"))
    archive = state / "downloads" / name
    fetch(runtime["url"], archive, runtime)
    with zipfile.ZipFile(archive) as z:
        z.extractall(state / "offline/llama")
    if not (state / "offline/llama/llama-server.exe").is_file():
        raise FileNotFoundError("llama.cpp 压缩包缺少 Windows 推理服务")
    weights = state / "offline/qwen-models"
    endpoint = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    for model in json.loads((addon / "models.json").read_text(encoding="utf-8")):
        url = f"{endpoint}/{model['repo']}/resolve/{model['revision']}/{model['file']}"
        fetch(url, weights / model["file"], model)
    shutil.copyfile(addon / "models.ini", weights / "models.ini")


def prepare_python(repo, state, interpreter):
    sp.run([sys.executable, "-m", "venv", state / "venv"], check=True)
    with tempfile.TemporaryDirectory(dir=state) as folder:
        package = Path(folder) / "ai"
        shutil.copytree(repo / "services/ai/askdata", package / "askdata", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(repo / "services/ai/pyproject.toml", package / "pyproject.toml")
        sp.run([interpreter, "-m", "pip", "install", "--prefer-binary", "-c",
                repo / "tools/windows/constraints-win-py312.txt", package, "pillow", "cryptography"], check=True)
    # Ask this installation of DuckDB for the exact signed files it loaded.
    sp.run([interpreter, __file__, str(state / "duckdb-extensions")], check=True)


def cache_extensions(directory):
    import duckdb
    directory.mkdir(exist_ok=True)
    with duckdb.connect() as conn:
        for name in ("postgres_scanner", "mysql_scanner"):
            conn.execute(f"INSTALL {name}")
            conn.execute(f"LOAD {name}")
            origin = conn.execute("SELECT install_path FROM duckdb_extensions() WHERE extension_name = ?",
                                  [name]).fetchone()[0]
            shutil.copyfile(origin, directory / (name + ".duckdb_extension"))


def install(repo, state, interpreter, compose):
    from qwen_host import sha256
    installed = state / "installed.json"
    installed.unlink(missing_ok=True)
    sp.run([*compose, "pull", "--policy", "always"], check=True)
    # Export just the newly compiled portable JAR, with no dependency on a former Mac build.
    with tempfile.TemporaryDirectory(dir=state) as dest:
        sp.run(["docker", "build", "--file", repo / "tools/windows/Core.Dockerfile",
                "--output", "type=local,dest=.", repo / "apps/core"], cwd=dest, check=True)
        jar = Path(dest) / "askdata-standalone.jar"
        with zipfile.ZipFile(jar) as z:
            for name in ("public/js/app.js", "hongchuang/askdata/core.class"):
                if not z.getinfo(name).file_size:
                    raise ValueError("JAR 缺少应用组件 " + name)
        jar.replace(state / jar.name)
    prepare_python(repo, state, interpreter)
    prepare_models(repo / "tools/field", state)
    from offline_assistant import make_vsix
    make_vsix(repo / "tools/field/assistant", state / "offline/assistant.vsix")
    commit = sp.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    record = {"commit": commit, "core_sha256": sha256(state / "askdata-standalone.jar")}
    pending = installed.with_suffix(".tmp")
    pending.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(pending, installed)
    print("联网准备完成。启动应用请运行 field.py start。")


if __name__ == "__main__":
    cache_extensions(Path(sys.argv[1]))
