#!/bin/bash
# 双击运行: 停止本机的红创智能问数 (数据保留), 等同于 tools/local/down.sh
cd "$(dirname "$0")/../.." || exit 1
tools/local/down.sh
echo
echo "已停止, 这个窗口可以关闭。"
