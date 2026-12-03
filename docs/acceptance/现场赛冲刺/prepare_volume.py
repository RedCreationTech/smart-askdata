"""生成现场赛的合成 CSV 和独立算出的核对值。仅用 Python 标准库。"""
import argparse
import hashlib
import json
from pathlib import Path


def expected_values(rows):
    # 37 与 100000 互质，每个完整周期恰好遍历所有可能的金额。
    period = 100_000
    periods, tail = divmod(rows, period)
    amount_sum = periods * period * (period - 1) // 2
    amount_sum += sum(i * 37 % period for i in range(1, tail + 1))
    return {
        "rows": rows,
        "distinct_record_ids": rows,
        "min_id": 1,
        "max_id": rows,
        "sum_id": rows * (rows + 1) // 2,
        "sum_amount_cent": amount_sum,
        "flagged_rows": rows // 1000,
    }


def generate(rows, directory):
    directory.mkdir(parents=True, exist_ok=False)
    path = directory / "volume.csv"
    checksum = hashlib.sha256()
    with path.open("xb") as stream:
        header = b"record_id,site_id,amount_cent,quality_flag\n"
        stream.write(header)
        checksum.update(header)
        for start in range(1, rows + 1, 50_000):
            end = min(start + 50_000, rows + 1)
            chunk = "".join(
                f"{i},{1 + (i - 1) % 100},{i * 37 % 100_000},{int(i % 1000 != 0)}\n"
                for i in range(start, end)
            ).encode("ascii")
            stream.write(chunk)
            checksum.update(chunk)

    manifest = {
        "fixture": "zhizhi-volume-v1",
        "file": path.name,
        "encoding": "UTF-8 (ASCII subset), LF",
        "bytes": path.stat().st_size,
        "sha256": checksum.hexdigest(),
        "expected": expected_values(rows),
    }
    # 清单最后才发布，中断留下的目录可与完整数据区分。
    pending = directory / "manifest.tmp"
    pending.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    pending.rename(directory / "manifest.json")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, required=True, help="数据行数，不含表头")
    parser.add_argument("--out", type=Path, required=True, help="一个新的输出目录")
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows 必须是正整数")
    try:
        manifest = generate(args.rows, args.out)
    except FileExistsError:
        parser.exit(1, f"目标已存在，请选择新的目录：{args.out}\n")
    except OSError as exc:
        parser.exit(1, f"生成中断，需在新目录重新生成：{exc}\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
