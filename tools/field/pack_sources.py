"""Bundle the three optional x64 database images. Keep each transfer archive below 4 GiB."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pack_kit import digest, TOOLS

def stage(kit, image_dir, archive, mysql_driver):
    target=kit/"offline/databases";target.mkdir(parents=True,exist_ok=True)
    images={}
    for name in ["mysql","kingbase","dm8"]:
        tar=image_dir/(name+".tar")
        tag="field-extra-"+name+":x64"
        with tarfile.open(tar) as saved:
            entries=json.load(saved.extractfile("manifest.json"))
            entry=next(e for e in entries if tag in e["RepoTags"])
            config=saved.extractfile(entry["Config"]).read()
            meta=json.loads(config)
            if (meta["os"],meta["architecture"])!=("linux","amd64"):raise ValueError("镜像架构不符 "+name)
        images[name]={"tag":tag,"image_id":"sha256:"+hashlib.sha256(config).hexdigest(),"sha256":digest(tar),"bytes":tar.stat().st_size}
    (target/"images.json").write_text(json.dumps(images,indent=2),encoding="utf-8")
    for name in ["extra_sources.py","access_sources.py","cross_sources.py","check_model_db.py","extra-sources.yml"]:
        shutil.copy2(TOOLS/name,kit/"tools"/name)
    cp=kit/"tools/jdbc";cp.mkdir(exist_ok=True)
    shutil.copy2(mysql_driver,cp)
    subprocess.run(["javac","--release","17","-d",str(cp),str(TOOLS/"ModelJdbcProbe.java")],check=True)
    # OCI layers inside these docker-save archives already use compression.
    with tempfile.NamedTemporaryFile(dir=archive.parent,suffix=".zip",delete=False) as tmp:
        pending=Path(tmp.name)
    try:
        with zipfile.ZipFile(pending,"w",zipfile.ZIP_STORED) as z:
            for name in images:z.write(image_dir/(name+".tar"),f"FieldQA/offline/databases/{name}.tar")
        with zipfile.ZipFile(pending) as z:
            for name,meta in images.items():
                with z.open(f"FieldQA/offline/databases/{name}.tar") as stream:
                    if hashlib.file_digest(stream,"sha256").hexdigest()!=meta["sha256"]:raise ValueError(name)
        pending.replace(archive)
    finally:pending.unlink(missing_ok=True)
    Path(str(archive)+".sha256").write_text(digest(archive)+"  "+archive.name+"\n",encoding="utf-8")
