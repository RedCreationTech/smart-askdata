# 三源性能隔离复测记录

本次在当前 Mac 的共享 Docker 虚拟机中，新建 `askdata-perf-isolated` Compose 项目，使用独立的 PostgreSQL、MySQL 8.4 容器、数据卷、回环地址端口（分别为 56432、54306）和数据副本。每个数据库容器限制为 1.5 CPU、768 MiB 内存；Core 使用独立端口 3110、最大 512 MiB JVM 堆，AI Plane 使用独立端口 8110。容器配置见 [`perf-isolated.yml`](../../tools/local/perf-isolated.yml)。复测没有重启或修改原有应用容器；从原有演示数据库只读导出到独立副本，基准为合成数据与演示数据。ERP 与 QMS 是同一个 PostgreSQL 实例中的两个数据库，MES 为 MySQL。

这隔离了数据、服务进程和数据库资源上限，但 **不隔离宿主机 CPU、磁盘 I/O 或 Docker 虚拟机**。测试不能替代独占服务器、真实网络和目标现场的测量。数据库上限是保护共享环境的设置，不是对现场机器配置的要求。

三轮各 20 次的 4-C1 查询分别记录在 [第一轮](evidence/closure/federation-perf-isolated-20261116.json)、[逐轮记录](evidence/closure/federation-perf-isolated-rounds-20261116.json) 和 [超时改动后](evidence/closure/federation-perf-timeoutfix-20261116.json)。最后一轮逐次 HTTP 200，结果一致且与独立 PostgreSQL/MySQL 驱动基准一致，P95 339.7 ms。测试期间数据库容器未重启，复测后两个容器的 `memory.events` 中 `oom` 和 `oom_kill` 均为 0。后续查到原事故期间 Docker 虚拟机发生过全局 OOM，但两次 PostgreSQL 工作进程退出及 502 的直接原因仍无足够证据确认，详见[故障记录](evidence/closure/federation-perf-failure-20261116.md)。

本轮把联邦查询的计时范围扩展到数据源连接和准备阶段，并在计时到期后阻止回退抽取。DuckDB 中断与各驱动的连接/读取超时是尽力取消机制，无法保证所有底层网络阻塞都恰好在请求截止时返回；故障原因和最坏耗时仍需要在目标环境进一步验证。

已有隔离环境且已启动独立 Core/AI 时，可用下面命令复测；必须先保证平台内 `erp`、`qms`、`mes` 与指定直连端口指向同一批基准数据，否则脚本会拒绝执行。输出文件请使用新的名称，以保留历史结果。

```bash
PERF_PG_PORT=56432 PERF_MYSQL_PORT=54306 \
  services/ai/.venv/bin/python tools/e2e_federation_perf.py \
  --base http://127.0.0.1:3110 --bench-only --runs 20 \
  --docker-memory-guard askdata-perf-isolated-pg-1 \
  --out tools/local/.run/federation-perf-new.json
```

`tools/local/perf-isolated.yml` 只创建隔离容器，不会自动导入数据或启动 Core/AI。准备数据时应使用测试数据、独立数据库账号和新的目标卷，明确核对地址；不要将演示账号或密码用于生产。

`--docker-memory-guard` 会在每轮前通过指定容器只读检查该 Docker 虚拟机的 `MemAvailable`；默认低于 1536 MiB，或无法读取时，停止测试。阈值可用 `--min-docker-available-mib` 设置，成功轮次的读数与响应结果一并记录。它是保护共享环境的检查，不是内存隔离，也不能阻止两次采样之间出现突发内存耗尽。[故障注入结果](evidence/closure/federation-memory-guard-20261116.json)使用特意设置的不可达到阈值，验证了在第一轮查询之前中止；不代表实际可用内存低于默认阈值。

后续的一次受保护单次查询只用于连通性检查，早期脚本错误地标记该单次结果的 P95 通过；[口径说明](evidence/closure/federation-guarded-smoke-20261116.md)保留了这一问题。现在不足 20 轮时脚本不会给出 P95 验收通过，并以非零状态退出。
