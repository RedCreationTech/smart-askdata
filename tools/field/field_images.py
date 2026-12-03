"""Verify an amd64 Docker image before reuse across classic and containerd image stores."""
import json
import subprocess
import tarfile

def ensure_image(archive,tag):
    with tarfile.open(archive) as z:
        entry=next(i for i in json.load(z.extractfile("manifest.json")) if tag in i["RepoTags"])
        config=json.load(z.extractfile(entry["Config"]))
    if (config["os"],config["architecture"])!=("linux","amd64"):
        raise ValueError("交付镜像平台不符 "+tag)
    def matches():
        flags=["--platform","linux/amd64"]
        for options in (flags,[]):
            result=subprocess.run(["docker","image","inspect",*options,tag],capture_output=True,text=True)
            if result.returncode!=0:continue
            image=json.loads(result.stdout)[0]
            if (image["Os"],image["Architecture"])!=("linux","amd64"):continue
            fields=["User","Env","Entrypoint","Cmd","WorkingDir","Volumes","ExposedPorts","Healthcheck","StopSignal"]
            return (image["RootFS"]["Layers"]==config["rootfs"]["diff_ids"] and
                    all(image["Config"].get(k)==config["config"].get(k) for k in fields))
        return False
    if not matches():
        subprocess.run(["docker","load","-i",str(archive)],check=True)
        if not matches():raise ValueError("已加载镜像与交付配置不一致 "+tag)
