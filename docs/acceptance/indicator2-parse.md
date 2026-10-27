# 指标 2 验收记录：多模态数据解析

- 验收日期：2026-10-27
- 环境：本机 Docker 靶实例 + AI Plane（`127.0.0.1:8101`，DeepSeek `deepseek-chat`，key 仅在进程环境变量中）
- 代码版本：`feat/zhizhi-engine`

## 1. 测试样本集（28 个文本样本）

样本由 `demo/verify_parse.py` 在内存中生成，覆盖四类文本的正常与脏数据场景；二进制编码（GBK/BOM）
不经 Git 保存，均以 `content_base64` 发给平台，由平台自行解码识别。

| 类别 | 数量 | 样本 |
|---|---|---|
| CSV | 6 | 标准、BOM+CRLF+空行+引号嵌套、GBK 中文、分号分隔、TSV、字段内含换行 |
| JSON | 6 | 对象数组、缺字段/null/布尔、`{data:[...]}` 包装、标量数组、JSONL、JSONL 行尾逗号 |
| 日志 | 6 | 应用日志、中文级别日志、HTTP 访问日志、审计日志、CRLF+空行、多级别混合 |
| Markdown/键值对 | 6 | Markdown 表格、对齐分隔符、转义竖线、中文冒号、Markdown 列表、`key=value` |
| 试验/归零报告 | 2 | 重复字段块，规则识别为键值对，字段重组交给大模型 |
| 自由文本 | 2 | 客户投诉叙述、试验计划叙述 |
| 未预置格式（2-C1） | 1 | XML 记录文件，仅用自然语言描述完成解析 |

## 2. 结果

运行命令：

```bash
services/ai/.venv/bin/python demo/verify_parse.py        # 需要 AI Plane 已启动
```

| 类别 | 样本 | 格式识别 | 字段提取 | 通过门槛 | 结果 |
|---|---|---|---|---|---|
| CSV | 6 | 6/6 | 100.0% | 识别 ≥90%，结构化 100% | 通过 |
| JSON | 6 | 6/6 | 100.0% | 识别 ≥90%，结构化 100% | 通过 |
| 日志 | 6 | 6/6 | 100.0% | 识别 ≥90%，半结构化 ≥85% | 通过 |
| Markdown/键值对 | 6 | 6/6 | 100.0% | 识别 ≥90%，结构化 100% | 通过 |
| 试验/归零报告（大模型） | 2 | 2/2 | 100.0% | 半结构化 ≥85% | 通过 |
| 自由文本（大模型） | 2 | 2/2 | 90.9%（10/11 单元格） | ≥85% | 通过 |

逐格未命中的唯一单元格：投诉样本中模型把“华东销售张伟”整体当作提交人，ground truth 为“张伟”；
该类别整体 90.9%，满足 ≥85% 门槛。其余 27 个样本逐格全部命中。

### 2-C1 未预置格式扩展

XML 样本被识别为 `text`（未命中确定性规则），以自然语言描述“每条 record 一行，提取 id/name/qty”
交给大模型生成 `parse(text)`，沙箱一次执行成功，2 行结果与 ground truth 一致。

### 2-B1 解析代码自主生成与自动修复

- 上表 4 个大模型样本均返回可执行代码（沙箱执行、字段顺序与声明一致）。
- 自动重试/修正路径由 `services/ai/tests/test_parse.py::test_author_auto_fixes_after_bad_code` 覆盖：
  脚本化模型第一次返回 0 行代码，平台把错误回灌后第二次生成成功（`attempts=2, fixed=True`）。
- 本次 28 个样本均在首次生成后成功，未触发线上重试。

## 3. 格式转换与落库（2-A3）

```bash
ASKDATA_PARSE_LIVE=1 ASKDATA_DATASOURCES='{"erp":{...writable...}}' \
  services/ai/.venv/bin/python -m pytest tests/test_parse_live.py -q -k load
# 1 passed
```

测试内容：内置 CSV 解析 → `CREATE TABLE`（IR → DDL）→ 参数化分批写入 → 回读行数与字段名，
全部一致；测试结束删除临时表。

## 4. 编码与脏数据鲁棒性（2-B2）

以下样本均解析成功且逐格命中：GBK 中文 CSV、UTF-8 BOM + CRLF + 空行、字段内含逗号/换行、
`""` 转义引号、JSONL 行尾多余逗号、日志空行与 CRLF、Markdown 转义竖线。

## 5. 单元测试

```bash
cd services/ai && .venv/bin/python -m pytest tests/test_parse.py -q
# 35 passed
```

## 6. 本次验收发现并修复的问题

- 键值对识别不支持 Markdown 列表前缀（`- 名称：值`），此类文本此前会落到“未知格式”交给大模型；
  已放宽 `parse/detect.py` 的 `KV_LINE`，列表形式的键值对可直接走确定性解析器。
