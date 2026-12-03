"""在独立的现场赛 PostgreSQL 中装载已生成的 2000 万行 CSV，供 Mac 和 Windows 共用。"""
import argparse
import hashlib
import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

COMPOSE = Path(__file__).with_name("perf-isolated.yml")
if not COMPOSE.exists():
    COMPOSE = Path(__file__).resolve().parents[1] / "local" / "perf-isolated.yml"
DOCKER = ["docker", "compose", "-p", "zhizhi-field", "-f", str(COMPOSE)]
PSQL = DOCKER + ["exec", "-T", "pg", "psql", "-XAt", "-U", "postgres",
                 "-d", "postgres", "-v", "ON_ERROR_STOP=1"]
SIZES = {"test-30k": 30_000, "test-100k": 100_000, "test-1m": 1_000_000, "test-20m": 20_000_000}


def unpack(archive, dest):
    manifests = {}
    with zipfile.ZipFile(archive) as bundle:
        for folder, rows in SIZES.items():
            target = dest / folder
            target.mkdir(parents=True, exist_ok=True)
            meta = json.loads(bundle.read(folder + "/manifest.json"))
            if meta["expected"]["rows"] != rows or meta["fixture"] != "zhizhi-volume-v1":
                raise ValueError(f"{folder} 清单不符")
            with bundle.open(folder + "/volume.csv") as src, tempfile.NamedTemporaryFile(
                    dir=target, delete=False) as tmp:
                pending = Path(tmp.name)
                try:
                    digest = hashlib.sha256()
                    size = 0
                    while block := src.read(1 << 20):
                        tmp.write(block)
                        digest.update(block)
                        size += len(block)
                    if size != meta["bytes"] or digest.hexdigest() != meta["sha256"]:
                        raise ValueError(f"{folder} 完整性检查失败")
                except BaseException:
                    tmp.close()
                    pending.unlink(missing_ok=True)
                    raise
            pending.replace(target / "volume.csv")
            (target / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            manifests[folder] = meta
    return manifests


def query(sql):
    return subprocess.check_output(PSQL + ["-c", sql], text=True).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    meta = unpack(args.archive, args.out)["test-20m"]
    subprocess.run(DOCKER + ["up", "-d", "--wait", "pg"], check=True)
    if query("select to_regclass('field_bench.volume_20m') is null") == "t":
        with (args.out / "test-20m" / "volume.csv").open("rb") as stream:
            subprocess.run(PSQL + ["-1", "-c", "create schema if not exists field_bench",
                "-c", """create table field_bench.volume_20m (
                    record_id integer primary key, site_id integer not null,
                    amount_cent integer not null, quality_flag smallint not null)""",
                "-c", "copy field_bench.volume_20m from stdin with (format csv, header true)",
                "-c", "analyze field_bench.volume_20m"], stdin=stream, check=True)
    actual = list(map(int, query("""select count(*), count(distinct record_id), min(record_id),
        max(record_id), sum(record_id), sum(amount_cent), count(*) filter (where quality_flag=0)
        from field_bench.volume_20m""").split("|")))
    expected = meta["expected"]
    keys = ["rows", "distinct_record_ids", "min_id", "max_id", "sum_id", "sum_amount_cent", "flagged_rows"]
    if actual != [expected[k] for k in keys]:
        raise ValueError(f"库内核对失败 {dict(zip(keys, actual))}")
    print(json.dumps({"database": "postgres", "relation": "field_bench.volume_20m",
                      "server": query("show server_version"), "sha256": meta["sha256"],
                      "verified": dict(zip(keys, actual))}, ensure_ascii=False))


if __name__ == "__main__":
    main()
