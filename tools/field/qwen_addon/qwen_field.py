"""Run the Qwen Windows add-on with the existing frozen five-database kit."""
import argparse
import os
import shutil
import sys
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path

import qwen_host as host
from qwen_models import BASE, MODELS, TEXT, VISION, Router, read_image, render_vision, sample_image, text_test


def release_models(router):
    try:
        router.unload()
    except Exception as error:
        print("卸载模型时请检查启动日志", error, flush=True)


def serve(receipt):
    available = receipt["snapshots"][-1]["memory"]["available_GiB"]
    print(f"五库已验证，可用物理内存 {available} GiB。识别与建表模型均已登记。", flush=True)
    print(f"软件地址 {BASE}  admin / demo123。保持此窗口打开，另开 QwenTest.cmd。", flush=True)
    if not receipt["startup_network"]["passed"]:
        print("本次启动的断网证据未通过。可先练习，正式取证前断网并重新启动。", flush=True)
    webbrowser.open(BASE)
    while True:
        time.sleep(1)


@contextmanager
def exercise_lock():
    import msvcrt
    with (host.WORK / "qwen-exercise.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("另一个读图或建表测试正在运行，请稍后再试。") from None
        yield


def environment():
    if not host.RECEIPT.is_file():
        raise ValueError("请先运行 QwenStart.cmd，等待显示五库已验证。")
    os.environ.update(host.read(host.WORK / "local.json"))
    os.environ.update(FIELD_APP_PASSWORD="demo123", FIELD_USER="admin", NO_PROXY="localhost,127.0.0.1")
    os.environ["PATH"] = str(Path(os.environ["ProgramFiles"]) / "Docker/Docker/resources/bin") + os.pathsep + os.environ["PATH"]
    return host.read(host.RECEIPT), Router(os.environ["AI_PLANE_TOKEN"])


def assess(args):
    startup, router = environment()
    out = host.output_folder()
    print("本次证据目录", out, flush=True)
    scope = "custom_image_inference" if args.image else args.action
    report = {"started": host.utc(), "scope": scope, "passed": False, "snapshots": [], "tests": {},
              "startup_folder": startup["startup_folder"], "media": startup["media"],
              "startup_network": startup["startup_network"]}
    path = out / "result.json"
    host.write(path, report)
    net = host.NetworkProof(out)
    net.pids = startup["pids"]
    def observe(label):
        state = host.snapshot(label)
        report["snapshots"].append(state)
        host.write(path, report)
        if state["databases"]["running_count"] != 5:
            raise ValueError("五库运行数不足 5，详见 result.json")
        return state["memory"]["available_bytes"]

    weights = host.read(host.ROOT / MODELS / "models.json")
    text_floor = next(m["bytes"] for m in weights if m["file"].startswith("Qwen3.6")) + 2 * host.GIB
    net.start()
    try:
        old = host.WORK / startup["startup_folder"]
        if host.sha256(old / "five-databases.json") != startup["five_database_truth_sha256"]:
            raise ValueError("五库回读文件与本次启动记录不一致")
        for name in ("qwen-startup.json", "five-databases.json"):
            shutil.copyfile(old / name, out / name)
        shutil.copyfile(old / "network.jsonl", out / "startup-network.jsonl")
        report["weight_sources"] = weights
        for model in ([VISION] if args.action == "image" else [VISION, TEXT]):
            test = report["tests"][model] = {"passed": False, "status": "started"}
            try:
                router.unload()
                available = observe(model + " 加载前")
                if model == TEXT and available < text_floor and not args.try_text:
                    test.update(status="skipped_memory", available_GiB=round(available / host.GIB, 2),
                                suggested_GiB=round(text_floor / host.GIB, 2))
                    print("当前余量低于建表模型文件加 2 GiB 的建议值，已保存读图结果。", flush=True)
                    continue
                test["load"] = router.load(model)
                observe(model + " 已加载")
                if model == VISION:
                    if args.image:
                        src = args.image.resolve()
                        if src.stat().st_size > 8 * 1024**2:
                            raise ValueError("请选择 8 MiB 以内的 PNG 或 JPEG 图片")
                        pic = out / ("input.jpg" if src.suffix.lower() in {".jpg", ".jpeg"} else "input.png")
                        shutil.copyfile(src, pic)
                        expected = None
                    else:
                        pic = out / "inspection.png"
                        expected = sample_image(pic)
                    host.write(out / "vision-input.json", {"file": pic.name, "sha256": host.sha256(pic),
                               "expected": expected, "source": "user" if args.image else "random_fixture"})
                    result = read_image(router, pic, expected)
                    host.write(out / "vision.json", result)
                    render_vision(out, result)
                    if args.action == "image":
                        webbrowser.open((out / "vision.html").as_uri())
                else:
                    result = text_test(out)
                test.update(passed=result["passed"], status="passed" if result["passed"] else "mismatch")
            except Exception as error:
                test.update(status="error", error=str(error))
                print(model, error, flush=True)
            finally:
                host.write(path, report)
                release_models(router)
                observe(model + " 卸载后")
            print(model, test["status"], flush=True)
    except (Exception, KeyboardInterrupt) as error:
        report["error"] = str(error) or "测试被中断"
    finally:
        release_models(router)
        report["test_network"] = net.finish()
        report["functional_passed"] = (len(report["tests"]) == (1 if args.action == "image" else 2)
            and all(t["passed"] for t in report["tests"].values()) and "error" not in report)
        report["passed"] = (report["functional_passed"] and report["startup_network"]["passed"]
                            and report["test_network"]["passed"])
        report["finished"] = host.utc()
        host.write(path, report)
    print("功能验证", report["functional_passed"], "断网启动及推理验证", report["passed"], flush=True)
    print("结果", path, flush=True)
    return 0 if report["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "test", "image"])
    parser.add_argument("--try-text", action="store_true", help="低于建议可用内存时仍尝试 3.6 建表")
    parser.add_argument("image", nargs="?", type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("此入口需要在 Windows x64 上运行")
    if args.image and args.action != "image":
        parser.error("自选图片仅用于 image 入口")
    if args.action == "check":
        out = host.output_folder()
        report = {"check": host.snapshot("检查时"), "media": host.media()}
        host.write(out / "check.json", report)
        print("主包版本、五库介质及增量文件检查完成", out, flush=True)
        return 0
    host.WORK.mkdir(exist_ok=True)
    with exercise_lock():
        return assess(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
