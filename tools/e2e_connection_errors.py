"""验收五库正确连接、错误密码和错误端口；不保存凭据与原始错误文本。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from local.seed_sources import client, specs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--out", default="tools/local/.run/connection-errors.json")
    args = parser.parse_args()
    call = client(args.base, "admin", "demo123")
    configured = specs()
    results = []
    for code in ("eam", "wms", "lims", "srm", "trace"):
        source = configured[code]
        for scenario in ("valid", "wrong_password", "wrong_port"):
            conn = dict(source["conn"])
            password = source["password"]
            if scenario == "wrong_password":
                password = "intentionally_invalid_9f01"
            if scenario == "wrong_port":
                conn["port"] = 1
            status, response = call("POST", "/datasource-tests", {
                "type": source["type"], "conn": conn, "password": password})
            connected = response.get("ok") is True if isinstance(response, dict) else False
            has_error = bool(response.get("error")) if isinstance(response, dict) else False
            passed = status == 200 and (connected if scenario == "valid" else (not connected and has_error))
            results.append({"source": code, "type": source["type"], "scenario": scenario,
                            "http_status": status, "connected": connected, "error_present": has_error,
                            "passed": passed})
            print(f"{'PASS' if passed else 'FAIL'} {code}/{scenario}", flush=True)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "checks": results, "passed": sum(r["passed"] for r in results), "total": len(results)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{evidence['passed']}/{evidence['total']}；证据：{out}")
    return 0 if evidence["passed"] == evidence["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
