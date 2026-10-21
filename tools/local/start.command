#!/bin/bash
# 双击运行 (macOS 会在 “终端” 里打开): 启动本机的红创智能问数, 等同于 tools/local/up.sh
cd "$(dirname "$0")/../.." || exit 1
tools/local/up.sh
status=$?
echo
if [ $status -eq 0 ]; then
  echo "服务在后台运行, 这个窗口可以关闭。停止: 双击 tools/local/stop.command (或运行 tools/local/down.sh)"
else
  echo "启动没有完成, 请看上面的提示 (日志在 tools/local/.run/)"
fi
