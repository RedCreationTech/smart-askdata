"""Build a ZIP64 model add-on and validate every released member against the collocated frozen kits."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = "offline/qwen-models"


def sha(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def file_sha(path):
    with path.open("rb") as stream:
        return sha(stream)

def launcher(module, mode):
    command = (f'@echo off\r\ncd /d "%~dp0"\r\n"%~dp0python\\python.exe" -X utf8 '
               f'"%~dp0tools\\{module}" {mode} %*\r\nset "FIELD_RC=%ERRORLEVEL%"\r\npause\r\nexit /b %FIELD_RC%\r\n')
    return command.encode("ascii")


def memory_pack(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        path = Path(folder) / output.name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("FieldQA/QwenMemory.cmd", launcher("windows_qa_qwen.py", "memory"))
            z.write(HERE / "qwen_host.py", "FieldQA/tools/qwen_host.py")
            z.write(HERE.parent / "windows_qa.py", "FieldQA/tools/windows_qa_qwen.py")
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:
                raise ValueError("Baseline ZIP CRC error")
        os.replace(path, output)


def compile_core(base_zip, folder):
    namespace = Path("hongchuang/askdata/ai/client.clj")
    source = HERE.parents[2] / "apps/core/src/clj" / namespace
    base_jar = folder / "frozen.jar"
    with zipfile.ZipFile(base_zip) as base, base.open("FieldQA/askdata-standalone.jar") as old, base_jar.open("wb") as target:
        shutil.copyfileobj(old, target)
    sources, classes = folder / "src", folder / "classes"
    (sources / namespace).parent.mkdir(parents=True)
    shutil.copyfile(source, sources / namespace)
    classes.mkdir()
    classpath = os.pathsep.join(map(str, (classes, sources, base_jar)))
    subprocess.run(["java", "-Xmx384m", "-Dclojure.compile.path=" + str(classes),
                    "-cp", classpath, "clojure.main", "-e", "(compile 'hongchuang.askdata.ai.client)"], check=True)
    record = classes / "hongchuang/askdata/ai/client/HttpAIPlane.class"
    if b"askdata.ddl-draft-timeout-ms" not in record.read_bytes():
        raise ValueError("Compiled Core did not include the local deadline option")
    output = folder / "core-draft.jar"
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as jar:
        for compiled in sorted(classes.rglob("*.class")):
            name = compiled.relative_to(classes).as_posix()
            if name.startswith("hongchuang/askdata/ai/client"):
                jar.write(compiled, name)
        jar.write(source, namespace.as_posix())
    return output


def build(media, base_zip, source_zip, output):
    with zipfile.ZipFile(base_zip) as base, zipfile.ZipFile(source_zip) as extra:
        existing = set(base.namelist()) | set(extra.namelist())
        base_hash = hashlib.sha256(base.read("FieldQA/manifest.json")).hexdigest()
        for name in ("tools/windows_qa.py", "offline/llama/llama-server.exe", "offline/databases/dm8.tar"):
            if "FieldQA/" + name not in existing:
                raise ValueError("Incompatible base kit: " + name)
    files = {f"tools/{n}": HERE / n for n in ("qwen_field.py", "qwen_host.py", "qwen_models.py", "qwen_network.ps1")}
    files.update({"tools/windows_qa_qwen.py": HERE.parent / "windows_qa.py", "tools/qwen_bench.py": HERE.parent / "bench.py",
                  "Qwen现场操作.md": HERE / "现场操作.md",
                  f"{MODELS}/models.ini": HERE / "models.ini", f"{MODELS}/models.json": HERE / "models.json",
                  f"{MODELS}/Apache-2.0.txt": media / "LICENSE-3.6.txt", f"{MODELS}/模型来源.md": HERE / "模型来源.md"})
    weights = json.loads((HERE / "models.json").read_text(encoding="utf-8"))
    for w in weights:
        files[f"{MODELS}/{w['file']}"] = media / w["file"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        temp = Path(folder)
        files[f"{MODELS}/core-draft.jar"] = compile_core(base_zip, temp)
        for name, args in {"QwenStart": "windows_qa_qwen.py models", "QwenMemory": "windows_qa_qwen.py memory", "QwenCheck": "qwen_field.py check",
                           "QwenTest": "qwen_field.py test", "QwenImage": "qwen_field.py image"}.items():
            module, mode = args.split()
            path = temp / (name + ".cmd")
            path.write_bytes(launcher(module, mode))
            files[path.name] = path
        manifest = {n: {"bytes": p.stat().st_size, "sha256": file_sha(p)} for n, p in files.items()}
        for w in weights:
            if manifest[f"{MODELS}/{w['file']}"] != {"bytes": w["bytes"], "sha256": w["sha256"]}:
                raise ValueError("Upstream size or SHA-256 mismatch: " + w["file"])
        manifest_path = temp / "qwen-manifest.json"
        manifest_path.write_text(json.dumps({"base_manifest_sha256": base_hash, "files": manifest},
                                            ensure_ascii=False, indent=2), encoding="utf-8")
        files[manifest_path.name] = manifest_path
        collisions = {("FieldQA/" + name).casefold() for name in files} & {name.casefold() for name in existing}
        if collisions:
            raise ValueError("Base kit paths overlap " + str(collisions))
        packed = temp / output.name
        with zipfile.ZipFile(packed, "w", allowZip64=True) as bundle:
            for name, path in files.items():
                bundle.write(path, "FieldQA/" + name, compress_type=(
                    zipfile.ZIP_STORED if name.endswith(".gguf") else zipfile.ZIP_DEFLATED))
        with zipfile.ZipFile(packed) as bundle:
            if len(bundle.infolist()) != len(files):
                raise ValueError("ZIP member count differs")
            for name in files:
                with bundle.open("FieldQA/" + name) as stream:
                    expected = manifest[name]["sha256"] if name in manifest else file_sha(manifest_path)
                    if sha(stream) != expected:  # reading to EOF also validates the ZIP member CRC
                        raise ValueError("Archive round-trip mismatch: " + name)
        digest = file_sha(packed)
        os.replace(packed, output)
        sidecar = temp / "zip.sha256"
        sidecar.write_text(f"{digest}  {output.name}\n", encoding="utf-8")
        os.replace(sidecar, output.with_suffix(".zip.sha256"))
        shutil.copy2(HERE / "现场操作.md", output.parent / "Windows模型现场操作.md")
        print(json.dumps({"output": str(output), "bytes": output.stat().st_size, "sha256": digest,
                          "members_checked": len(files)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("media", "base_zip", "source_zip", "output"):
        ap.add_argument(name, type=Path)
    p = ap.parse_args()
    build(p.media, p.base_zip, p.source_zip, p.output)
