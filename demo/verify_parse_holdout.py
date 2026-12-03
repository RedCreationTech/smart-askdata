"""用外部 JSON 样本和标注评估解析；标注不发送给模型。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import verify_parse


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="demo/parse_holdout.json")
    parser.add_argument("--out", default="tools/local/.run/parse-holdout.json")
    parser.add_argument("--include-values", action="store_true", help="记录实际值与标注；只用于允许留存的测试样本")
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    results = []
    for case in cases:
        try:
            result = verify_parse.run_sample(case, include_values=args.include_values)
        except Exception as exc:
            result = {"name": case["name"], "ok": False, "rows_ok": False,
                      "columns_ok": False, "cell_hit": 0,
                      "cell_total": sum(len(row) for row in case["rows"]),
                      "error_type": type(exc).__name__}
        results.append(result)
        print(f"{'PASS' if result.get('ok') else 'FAIL'} {result['name']} "
              f"cells={result.get('cell_hit', 0)}/{result.get('cell_total', 0)}", flush=True)
    total = sum(r["cell_total"] for r in results)
    hits = sum(r["cell_hit"] for r in results)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "cases_file": args.cases, "sample_count": len(results), "cell_hit": hits,
                "cell_total": total, "accuracy": hits / total if total else None,
                "format_correct": sum(bool(r.get("format_ok")) for r in results),
                "all_records_and_columns_match": all(r.get("rows_ok") and r.get("columns_ok") for r in results),
                "cases": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"字段 {hits}/{total}，证据：{out}")
    return 0 if (total and hits / total >= .85 and results
                 and evidence["format_correct"] / len(results) >= .9
                 and evidence["all_records_and_columns_match"]) else 1


if __name__ == "__main__":
    sys.exit(main())
