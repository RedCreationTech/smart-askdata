# 指标 2 验收记录：多模态数据解析

- 验收日期：2026-10-27（首轮，含大模型样本）／2026-10-28（增补 YAML、XML 加分项；本机配置模型密钥后全量复跑）
- 环境：本机 Docker 靶实例 + AI Plane；10-27 走主仓 `127.0.0.1:8101`（DeepSeek `deepseek-chat`，key 仅在进程环境变量中），10-28 走 worktree `127.0.0.1:8110`（15:22 起在同一进程环境注入 key，全量 37 例复跑）
- 代码版本：`feat/zhizhi-dm-jvm`（与 `feat/zhizhi-engine` 同解析实现）

## 1. 测试样本集（37 个文本样本 + 1 个未预置格式样本）

样本由 `demo/verify_parse.py` 在内存中生成，覆盖正常与脏数据场景；二进制编码（GBK/BOM）
不经 Git 保存，均以 `content_base64` 发给平台，由平台自行解码识别。

| 类别 | 数量 | 样本 |
|---|---|---|
| CSV | 6 | 标准、BOM+CRLF+空行+引号嵌套、GBK 中文、分号分隔、TSV、字段内含换行 |
| JSON | 6 | 对象数组、缺字段/null/布尔、`{data:[...]}` 包装、标量数组、JSONL、JSONL 行尾逗号 |
| 日志 | 6 | 应用日志、中文级别日志、HTTP 访问日志、审计日志、CRLF+空行、多级别混合 |
| Markdown/键值对 | 6 | Markdown 表格、对齐分隔符、转义竖线、中文冒号、Markdown 列表、`key=value` |
| YAML（加分项） | 5 | 包装记录、顶层列表+中文键、配置树、GBK、BOM+CRLF |
| XML（加分项） | 4 | 属性+子元素记录、命名空间+同名子元素、配置树、GBK |
| 试验/归零报告 | 2 | 重复字段块，规则识别为键值对，字段重组交给大模型 |
| 自由文本 | 2 | 客户投诉叙述、试验计划叙述 |

另有一个单独跑的 **2-C1 未预置格式**样本：定宽报表（无分隔符、靠列宽对齐），见 §4。

## 2. 结果

运行命令：

```bash
services/ai/.venv/bin/python demo/verify_parse.py        # 需要 AI Plane 已启动
```

### 2.1 确定性规则（2026-10-28 实测，33 个样本，不产生任何模型调用）

| 类别 | 样本 | 格式识别 | 字段提取 | 通过门槛 | 结果 |
|---|---|---|---|---|---|
| CSV | 6 | 6/6 | 100.0% | 识别 ≥90%，结构化 100% | 通过 |
| JSON | 6 | 6/6 | 100.0% | 识别 ≥90%，结构化 100% | 通过 |
| 日志 | 6 | 6/6 | 100.0% | 识别 ≥90%，半结构化 ≥85% | 通过 |
| Markdown/键值对 | 6 | 6/6 | 100.0% | 识别 ≥90%，结构化 100% | 通过 |
| YAML+XML（加分项） | 9 | 9/9 | 100.0% | 与 JSON 同档：结构化 100% | 通过 |

33 个样本逐格全部命中，无缺行、无列序错位。

### 2.2 大模型路径（2026-10-28 复跑，worktree AI Plane `:8110`，`deepseek-chat`）

| 类别 | 样本 | 格式识别 | 字段提取 | 通过门槛 | 结果 |
|---|---|---|---|---|---|
| 试验/归零报告 | 2 | 2/2 | 100.0% | 半结构化 ≥85% | 通过 |
| 自由文本 | 2 | 2/2 | 90.9%（10/11 单元格） | ≥85% | 通过 |

逐格未命中的唯一单元格：投诉样本中模型把"华东销售张伟"整体当作提交人，ground truth 为"张伟"；
该类别整体 90.9%，满足 ≥85% 门槛，与 10-27 首轮结果一致。

证据：`docs/acceptance/evidence/indicator2/parse-accuracy.json`（`at` 2026-10-28T07:23:31Z，
`ai` 为 `127.0.0.1:8110`，37 个样本逐格结果 + `unpreset_c1`）。

### 2-B1 解析代码自主生成与自动修复

- 大模型样本均返回可执行代码（沙箱执行、字段顺序与声明一致）。
- **线上自动修复实测**：10-28 复跑中 `text/fault_report.txt` 首次生成未通过校验，
  平台把错误回灌后第二次生成成功（`attempts=2, fixed=True`，10/10 单元格命中）。
- 脚本化覆盖：`services/ai/tests/test_parse.py::test_author_auto_fixes_after_bad_code`
  用桩模型固定复现"第一次 0 行代码 → 回灌错误 → 第二次成功"。

## 3. 加分项：YAML / XML 新格式（确定性规则，不走大模型）

需求原文把"新增 XML、YAML 等数据格式的解析支持"列为加分项。实现口径与判定边界：

- **YAML 只在出现块结构时才认领**（`---`/`...` 文档标记、裸 `key:`、`- key:`），且 `yaml.safe_load_all`
  必须得到 dict 或 dict 列表；平铺的 `key: value` 仍归键值对解析器，两个口径不重叠。
  记录型 → 一行一条；配置树 → `path`/`value` 两列（点号路径 + `[i]` 下标）；多文档按文档类型聚合。
- **XML**：根元素可被 `xml.etree.ElementTree` 整体解析才认领；重复兄弟元素视为记录行
  （属性 + 子元素，同名子元素汇成 JSON 列表），其余结构走 `路径/叶子`、`@属性`、`#text` 的配置树；
  命名空间前缀剥离。
- **安全边界（实测）**：含 `<!DOCTYPE` / `<!ENTITY` 的 XML **既不认领也不交给解析器执行**，
  防实体膨胀与外部实体引用（XXE）。识别层直接跳过，解析层抛 `ParseError`。
- 依赖：`PyYAML 6.0.3`（已写入 `services/ai/pyproject.toml`），XML 走标准库。

证据：

| 证据 | 内容 |
|---|---|
| `tools/e2e_parse_formats.py` → `docs/acceptance/evidence/closure/parse-formats.json` | 经登录态走 Core `/api/v1/parse/detect`（`http://127.0.0.1:3110`），12/12 通过：yaml 5 例 + xml 4 例逐格比对、`safety.xml_dtd_not_claimed`（返回 `text` + `requires_llm=true`）、`boundary.flat_pairs_stay_kv`、`llm_path.still_open_for_unpreset`（定宽报表仍返回 `requires_llm=true`，2-C1 通路未被新规则抢走） |
| `services/ai/tests/test_parse.py` | 55 passed，含 `test_xml_dtd_is_not_parsed`、`test_yaml_broken_syntax_is_not_claimed`、`test_flat_pairs_are_still_kv` |
| 浏览器走查 `#/parse` | 在页面文本框粘贴样本 → 点"识别格式" → 读回步骤 2 卡片真实 DOM：YAML 显示 `格式 YAML / 置信度 95% / 块结构 + YAML 解析通过 (根 dict, 1 个文档)`，预览 `2 行 × 3 列`（`batch_no / product / qty`，值 `B25010001 液压泵 3`、`B25010002 伺服阀 5`），步骤 4 同步提示"将写入 2 行"；XML 显示 `格式 XML / 97% / 根元素 <records>, 整体可被 XML 解析器接受`，预览 `2 行 × 3 列`（`id / name / qty`，值 `1 液压泵 3`、`2 伺服阀 5`）；带 `<!DOCTYPE>/<!ENTITY>` 的 XML 显示 `格式 自由文本 / 50%` 并出现"内置规则拿不准这个格式"提示，即页面上也不会执行实体。步骤 1 副标题已如实列出 YAML / XML。注：应用内浏览器视口为隐藏态，原生指针点击被拒，按钮以 DOM `click()` 触发，故本轮以 DOM/app-db 读回为证据、无截图 |

## 4. 2-C1 未预置格式扩展（定宽报表）

XML 已有确定性解析器后，2-C1 改用**没有预置解析器的定宽报表**：识别为 `text`、`requires_llm=true`
（10-28 已实测，见上表 `llm_path.still_open_for_unpreset`），再用自然语言"按列宽切分成 名称/数量/交期
三列，每行一条"交给大模型生成 `parse(text)`，沙箱试跑后与 ground truth（2 行）逐格比对。
最后一步已于 2026-10-28 在本机复跑通过：模型生成 32 行 `parse(text)`（1 次生成即通过沙箱试跑，
`attempts=1`），切出 `名称/数量/交期` 三列、2 行，与 ground truth 逐格一致
（证据同上 `parse-accuracy.json` 的 `unpreset_c1`）。

## 5. 格式转换与落库（2-A3）

```bash
ASKDATA_PARSE_LIVE=1 ASKDATA_DATASOURCES='{"erp":{...writable...}}' \
  services/ai/.venv/bin/python -m pytest tests/test_parse_live.py -q -k load
# 1 passed
```

测试内容：内置 CSV 解析 → `CREATE TABLE`（IR → DDL）→ 参数化分批写入 → 回读行数与字段名，
全部一致；测试结束删除临时表。

## 6. 编码与脏数据鲁棒性（2-B2）

以下样本均解析成功且逐格命中：GBK 中文 CSV、GBK YAML、GBK XML、UTF-8 BOM + CRLF + 空行
（CSV 与 YAML 各一例）、字段内含逗号/换行、`""` 转义引号、JSONL 行尾多余逗号、日志空行与 CRLF、
Markdown 转义竖线、YAML 内含逗号的引号标量。

## 7. 本次验收发现并修复的问题

- 键值对识别不支持 Markdown 列表前缀（`- 名称：值`），此类文本此前会落到"未知格式"交给大模型；
  已放宽 `parse/detect.py` 的 `KV_LINE`，列表形式的键值对可直接走确定性解析器。
- `#/parse` 步骤 2 的解析预览表格**一直没渲染过**（不只新格式）：`views/parse.cljs` 的
  `detect-card` 取了 `(:parse detect)`，而 `parse` 字段在 detect 响应顶层。已改为解构 `parse` 并渲染，
  浏览器实测确认表格出现。
- 前端格式字典缺 YAML / XML，识别后会显示"未知"；已补 `YAML`、`XML` 两个标签。
