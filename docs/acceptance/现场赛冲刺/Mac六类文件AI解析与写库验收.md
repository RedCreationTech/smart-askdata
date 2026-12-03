# Mac 六类文件 AI 解析与写库验收

2026 年 12 月 3 日在 Apple M1、macOS 26.5 的生产版页面完成 F04–F07，运行编号 `1796269153`。同一批纸板在六种文件里各有四条记录。每份都在页面上单独上传、识别、调用 Mac 已配置的在线 `deepseek-chat` 生成代码，再用原代码试跑、下载全量 JSON、写入独立 PostgreSQL 目标表。六次生成均在首次尝试通过，均取得模型对预览的复核结果。人工预期在这轮生成前已冻结。[样本和预期](../../../tools/field/fixtures/纸箱质检) · [证据与六次模型返回](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/六类文件AI解析与写库实测.json)

| 输入 | 文件识别与核验重点 | 原件 | 本次模型返回及 SHA-256 前十位 | 独立查库 |
|---|---|---|---|---|
| TXT | 自由文本，末列改为“处置结论” | DOC-11 | [原代码](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/模型原始代码/txt.py) · `8670769ebe` | 4 行，16/16 单元格 |
| CSV | CSV，UTF-8 BOM，空字段转换为 NULL | DOC-5 | [原代码](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/模型原始代码/csv.py) · `41693bf3d5` | 4 行，16/16 单元格 |
| JSON | 对象数组，原始 null 保留为空值 | DOC-7 | [原代码](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/模型原始代码/json.py) · `0ec01f3b7f` | 4 行，16/16 单元格 |
| XML | 重复记录，自闭合厚度元素转换为 NULL | DOC-9 | [原代码](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/模型原始代码/xml.py) · `89b6eeb1db` | 4 行，16/16 单元格 |
| PDF | 文字层及表格线，第 1 页表 1 | DOC-3 | [原代码](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/模型原始代码/pdf.py) · `594332eea6` | 4 行，16/16 单元格 |
| DOCX | Word 原生表格，表 1 | DOC-1 | [原代码](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/模型原始代码/docx.py) · `cbcf553a76` | 4 行，16/16 单元格 |

## 结果怎样核对

- **F04 上传和识别。** 六份原件的 SHA-256 都与页面归档返回的校验值一致。证据同时保留文字编码或文档表格位置、提取文本摘录。上传一个缺少 PDF 结构的测试文件时，页面显示“无法读取文档，请检查文件格式和完整性”，返回 HTTP 422。
- **F05 提取与转换。** 生成后的沙箱预览、显式试跑和实际下载的 JSON，都按冻结预期逐行逐列匹配。CSV 的原始空字段、JSON 的 null、XML 的空元素和文档的空单元格统一为缺失厚度。批号、ISO 日期和原始两位小数在解析输出中均保留。
- **F06 代码生成。** TXT 的源字段“处置”按要求输出为“处置结论”。同一份 TXT 代码另外解析三条未参与生成的交班记录，批号、日期、厚度和处置共 12 个值全对。六个文件各自保存模型名、生成次数、代码全文、代码哈希及实际输出。[留出交班摘录](../../../tools/field/fixtures/纸箱质检/留出交班摘录.txt)
- **F07 执行与写库。** 浏览器核对编辑器、试跑、导出、写库所用的代码与当次模型返回完全相同。六张写库回执均为全量沙箱解析。另用 psql 直连，按批号排序检查全部 24 行、96 个单元格和四列类型。批号 `0007` 为字符值、检验日期为 date、厚度为 numeric；独立读取 numeric 的文本表示仍为 `1.20`，批号 `0021` 的厚度为 SQL NULL。[查看六张表的回读结果与实际 SQL](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/独立数据库回读.html)

**边界结果。** 用本次 CSV 生成代码试跑 50,000 条记录，实际解析 50,000 行，未截断。增加一条后触发行数限制，导出和写库均返回 422。另一个有限的重复批号计数任务在 1 秒预算内超时，导出和写库也均返回 422。psql 分别在这两个写库请求前后检查，均没有创建目标表。代码生成现会要求模型遍历完整输入，并识别本轮遇到的按返回行数静默停止模式；沙箱会拒绝错列输出。运行器反馈的截断会传到全量导出和写库入口。

## 录像与复演

实录长 3 分 16 秒。00:00 TXT，00:30 CSV，01:00 JSON，01:30 XML，01:57 PDF，02:26 DOCX，02:54 进入独立数据库回读。默认音轨为微软云扬中文男声，21 段旁白均已校验。PDF 样本有文字层和表格线；本轮未测扫描件 OCR。模型生成在 Mac 上联网执行，Windows 离线模型另行复测。[打开多模态解析页](http://127.0.0.1:3111/#/parse) · [播放实操录像](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/六类文件AI解析与写库-云扬配音.mp4) · [程序、音视频与模型代码校验](../../../artifacts/现场赛冲刺/Mac六类文件AI解析/版本与录像校验.json)

在已准备好五库、生产版、Chrome、Playwright、FFmpeg 和 edge-tts 的 Mac 上，从 `wt-dm` 执行。设置评测登录口令 `FIELD_APP_PASSWORD`、含 `playwright-core` 的 Node 模块目录 `PLAYWRIGHT_DIR`，确认 AI 服务已配置可用模型。每轮使用新编号和六张新表，导出目录同时保留真实录屏和断言结果。

```bash
set -e
bash tools/field/start_mac.command
work="$(mktemp -d)"
run="$(date +%s)"
site=http://127.0.0.1:3111
for ext in txt csv json xml pdf docx; do
  node tools/field/record_document_models.cjs "$site" "$work/pages" "$run" "$ext"
done
python3 tools/field/check_document_boundaries.py "$site" "$work/pages" "$work/边界.json"
node tools/field/record_document_readback.cjs "$site" "$work/pages" "$work/成果" "$work/边界.json"
python3 tools/field/finish_cross_recording.py "$work/pages/inputs.json" "$work/pages" "$work/成果" --scenario documents
```

本轮生产构建的 ClojureScript 编译告警为 0。Core 回归在临时 PostgreSQL 执行 85 项测试、496 个断言，全部通过。AI 非数据库标记测试 328 项通过、40 项跳过、21 项未选中。上述六份文件的写库与回读另在实际 PostgreSQL 实例执行。
