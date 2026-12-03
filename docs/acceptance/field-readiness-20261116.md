# 现场实测加强：进展与证据（2026-11-16）

## 验证口径

除明确标注的 GPU 目标机隔离演练外，本记录为本机测试结果，不代表已在最终现场环境完成整体验收。测试数据为演示或合成数据；本地模型测试使用配置的 `deepseek-chat`，GPU 环境尚未配置大模型。基线提交为 `938cbb1`；本轮修改尚需结合当前工作区复现。

## 已有证据

| 项目 | 本轮结果 | 证据与边界 |
|---|---|---|
| 真正的 MySQL | 演示 MES 和验收靶库均为 MySQL Community Server 8.4.13 | [服务器身份](evidence/indicator1/mysql-server-20261115.json)；[连接和建表回读测试](evidence/indicator1/live-mysql-neo4j-20261115.json)。旧 MariaDB 数据未自动迁移。 |
| 关系库元数据 | MySQL、PostgreSQL、金仓、达梦各 10 张业务表的列名、类型、主键、可空性与直连数据库目录一致 | [MySQL](evidence/indicator1/mysql-metadata-20261115.json)、[PostgreSQL](evidence/indicator1/pg-metadata-20261116.json)、[金仓](evidence/indicator1/kingbase-metadata-after-comments-20261116.json)、[达梦](evidence/indicator1/dameng-metadata-20261116.json)逐表对照。达梦基准使用独立 JDBC 连接，但与平台读取同一系统目录。 |
| 声明外键与注释 | PostgreSQL 与 MySQL 各三张业务表对照 6/6；金仓、达梦合成样本对照 4/4，包含金仓复合外键和达梦只读账号 | [业务表对照](evidence/indicator1/metadata-relationships-20261116.json)、[信创数据库实测](evidence/indicator1/enterprise-foreign-keys-secure-20261116.json)，后者含内部通道未认证、无效会话及无效输入的拒绝检查。区分声明外键和推断关系；[历史只读账号证据更正](evidence/indicator1/enterprise-foreign-keys-qualification-20261116.md)。 |
| Neo4j 元数据 | 8 个业务节点标签、7 个关系类型的属性名和数据类型与独立驱动读取实例一致，15/15 | [逐项对照](evidence/indicator1/neo4j-metadata-20261116.json)。主键检查针对平台投影生成的 elementId，业务唯一约束及属性混合类型仍需另行覆盖。 |
| 连接异常 | 五种数据库正确连接、错误密码、错误端口共 15/15 | [连接测试](evidence/indicator1/connection-errors-20261116.json)。未覆盖超时地址与所有驱动版本。 |
| 额外数据库版本与权限 | PostgreSQL 15.19、17.10、MySQL Community 9.6.0 三个临时实例均通过连接、声明外键与注释、两页值核对、实际 DDL 回读；独立驱动只读建表均被权限错误拒绝 | [逐版本证据](evidence/indicator1/database-version-permissions-20261116.json)。初版权限检查存在错误，[错误记录](evidence/indicator1/database-version-permissions-check-bug-20261116.json)保留，结果以上述修复后的重测为准。仅覆盖合成表和这三种版本，不代表所有信创版本及权限组合。 |
| 部署恢复隔离演练 | PostgreSQL 16 临时项目中，损坏压缩包、错误 SQL、缺表预演均未切换原库；成功恢复并保留原库；健康检查失败返回错误 | [演练结果](evidence/closure/restore-isolated-20261116.json)。应用容器与健康接口为替身，不代表真实服务业务完整性或现场恢复已验收。 |
| 数据预览分页 | 五种数据库各三张业务表的前两页与独立驱动对照 15/15；浏览器翻页检查 4/4 | [逐表对照](evidence/indicator1/preview-pagination-final-20261116.json)、[浏览器结果](evidence/indicator1/preview-browser-20261116/result.json)。关系表按全部主键排序；无主键时仅提供首页，Neo4j 按 elementId 排序；并发写入时不提供跨页快照。 |
| 预览特殊字符 | 独立 PostgreSQL 副本上的合成数据覆盖中文、NULL、引号、换行、反斜线和 emoji，分页结果与直连一致；页面显示检查 5/5 | [逐行对照](evidence/indicator1/preview-special-characters-20261116.json)、[浏览器结果](evidence/indicator1/preview-characters-browser-20261116/result.json)。其他数据库尚未对同一组合成数据逐一核对。 |
| 自然语言 DDL | 5 方言 × 3 描述：生成检查 15/15，真实执行并回读 15/15 | [严格回读](evidence/indicator3/ddl-nl-strict-readback-20261116.json)。关系库回读覆盖字段类型参数、非空和主键；并非所有约束、索引均已逐条覆盖。 |
| 样本 DDL | 5 方言 × CSV、JSON 两份样本：生成检查 10/10，真实执行及回读 10/10；前端 CSV/JSON 粘贴生成检查 5/5 | [逐条证据](evidence/indicator3/ddl-samples-20261116.json)、[浏览器结果](evidence/indicator3/ddl-sample-browser-20261116/result.json)。覆盖前导零编码、八位小数、带引号逗号、换行和不合法 CSV；Neo4j 回读约束或索引，不能据此声称图库强制属性类型。 |
| Neo4j 关系索引 | 独立关系属性索引创建及回读通过 | [真实数据库测试](evidence/indicator1/live-mysql-neo4j-20261115.json)。 |
| 达梦大文本画像 | 可返回空值统计；不能可靠计算的 LOB 去重与分布返回未知并提示 | [真实数据库回读](evidence/indicator3/dameng-lob-profile-20261116.json)。 |
| 跨源正确性 | 达梦、PostgreSQL、MySQL 三源 JOIN 63 行与各自独立驱动的基准一致；源数据修改后重查可见 | [独立基准及联邦用例](evidence/closure/federation-independent-20261115.json)。达梦经独立 JVM JDBC 只读连接，不走平台投影。 |
| 三源性能复测 | 三轮各 20 次均成功，超时改动后 P95 339.7ms；每次结果与首轮一致且与直连基准一致 | [改动后逐轮证据](evidence/closure/federation-perf-timeoutfix-20261116.json)、[此前复测](evidence/closure/federation-perf-isolated-rounds-20261116.json)。三个逻辑数据源中 ERP、QMS 为同一 PostgreSQL 实例的不同库；独立数据副本与容器受资源限制，但仍共享 Docker 主机和 CPU/IO，不能代替目标环境实测。 |
| GPU 目标机恢复与性能 | 隔离部署中恢复探针回读正确，恢复后冒烟 10/10；新镜像冷启动后 20 次三源查询全部成功，P95 1,097.4 ms，逐轮结果与独立驱动基准一致 | [环境、恢复及性能记录](evidence/closure/gpu-deployment-recovery-20261116.md)。首次查询此前发生 504，修复及失败记录均保留；ERP、QMS 为同一 PostgreSQL 的不同库；GPU 为共享主机，配置了资源限制，且目标机模型服务未配置。 |
| 图挖掘 | 关系、路径、社区与本体回写接口检查通过；全图 629 节点的社区图点击、拖拽、缩放与着色浏览器检查 17/17 | [接口自检](evidence/closure/graphmine-20261115.json)、[浏览器结果](evidence/closure/graphmine-browser-20261116/graphmine-browser.json)。 |
| API | 四个独立路径调用；参数过滤、分页、升降序、GET/POST 方法限制与 OpenAPI 对应；结果与 PostgreSQL 直连比较 | [外部调用及数据库对照](evidence/closure/pipeline-api-post-body-20261116.json)。自定义路径限制在 `/api/open/v1/<slug>`；SQL 示例通过逻辑视图，未声称支持任意自定义 Cypher API。 |
| API 在线文档 | GET 和 POST 分别发布后，绝对地址示例与在线调试浏览器检查 8/8 | [浏览器结果](evidence/closure/api-docs-browser-20261116/result.json)及同目录截图。 |
| 解析正确性 | 原有 37 例的一轮模型复核后全命中；新增 5 个合成样本，两轮各 24/24 | [原有样本](evidence/indicator2/parse-standard-after-review-20261116.json)、[新增样本第一轮](evidence/indicator2/parse-regression-review-1-20261115.json)、[第二轮](evidence/indicator2/parse-regression-review-2-20261116.json)。样本规模小，且新增样本已用于调试，不是独立盲测。 |
| 解析波动 | 修复前的一轮自由文本为 9/11；新增样本较早一轮为 19/24 | [原有样本失败轮](evidence/indicator2/parse-standard-before-review-20261115.json)、[新增样本较早结果](evidence/indicator2/parse-holdout-before-20261115.json)。模型辅助复核不能证明结果正确，仍需人工核对。 |
| 解析页面 | 复核提示、字面来源定位、修改代码后旧预览失效，浏览器 5/5 | [浏览器结果](evidence/indicator2/browser-review-20261116/result.json)及同目录截图。来源定位只针对预览中的字面匹配。 |
| 一键自检 | 某轮 12 个脚本步骤通过 | [自检报告](evidence/closure/selfcheck-20261115.json)。其中 pytest 自身有外部集成跳过项；脚本步骤 0 跳过不等于全部需求均已验收。 |

## 仍需完成或现场复核

1. 三源性能：事故期间 Docker 虚拟机发生过全局 OOM，内核杀死了其他容器中的 Java 进程；当时 502 及 PostgreSQL 工作进程两次异常退出的直接原因仍未确定，见[异常记录](evidence/closure/federation-perf-failure-20261116.md)。GPU 目标机的 504 冷启动问题另有证据与处理，不能将两个问题混为一谈；仍需最终现场负载及长期稳定性验证。
2. 信创数据库不同版本及权限配置、图数据库业务唯一约束、其他数据库的异常字符展示等，仍需按需求矩阵逐条补齐；现有 `lims` 数据源使用 `SYSDBA`，不能当作只读账号，需要由配置负责人按实际用途调整或使用专用只读数据源。
3. 独立第三方提供的新文本盲测、业务人员自主操作、低置信结果人工确认、完整来源血缘和数据规模上限，需要继续验证和加强。模型辅助复核只覆盖预览，不是独立事实核验。
4. 本体的最终前端全流程、完整离线部署、生产权限配置和旧 MariaDB 数据迁移仍需验证；GPU 目标机恢复只覆盖上述单次真实备份与回读及恢复后业务冒烟。
5. 加分项性能、图表联合查询和本体联动需要在目标机器、真实网络和规定数据规模下重测；测试结果必须保存环境、轮次和失败情况。

用户确认当前没有独立第三方文本与人工标注；[盲测操作及保密边界](independent-text-blind.md)已准备，仍需第三方提供新样本、标注并见证冻结，不能以工具自测代替盲测成绩。

详细要求以 [需求描述与验收方案](../../../智治引擎-需求描述与验收方案.md) 为准。`verify.sh --full --llm` 只执行脚本内列明的检查；`--fail-on-skip` 会将脚本步骤及 pytest 内的跳过项视为失败，不能替代完整验收矩阵。
