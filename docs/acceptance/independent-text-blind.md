# 独立文本盲测流程

当前没有第三方独立文本与人工标注，本流程的可运行性不代表盲测已经完成。应由独立人员准备经授权、脱敏、未用于开发或调参的样本，并事先约定抽样范围、预期格式和评分阈值。文本可能发送到所配置的大模型服务，提供样本前应确认数据与服务的使用范围。单条目前最多预览 100 行，超出范围不能直接按全量正确计算。

1. 第三方准备 UTF-8 JSON 样本数组，每条只含 `id`、`name`、`text`、`instruction` 和 `columns`。不要在样本或指令中放入答案。比如格式为 `[{"id":"case-1","name":"case-1.txt","text":"脱敏文本","instruction":"提取字段","columns":["field"]}]`。此示例仅说明格式，并非验收数据。
2. 独立标注方准备另一个 JSON 数组，每条只含 `id`、预期检测 `format`、有序 `columns` 和二维数组 `rows`；每个样本必须有唯一且一致的 ID，行顺序与字段顺序须事先定义。标注不提供给预测程序或模型。
3. 在未查看标注的情况下生成并冻结预测，输出文件包含原始预测，应放在允许保存测试数据的私有目录：

   ```bash
   python3 demo/verify_parse_blind.py predict --samples /私有目录/samples.json --out tools/local/.run/blind-predictions.json
   ```

   将终端输出的 SHA-256、样本文件的 SHA-256、生成时间及软件版本交给独立见证人登记；程序不会覆盖已有预测文件。
4. 冻结后再由标注方提供答案，通过独立留存的预测哈希评分：

   ```bash
   python3 demo/verify_parse_blind.py grade --samples /私有目录/samples.json \
     --predictions tools/local/.run/blind-predictions.json --labels /私有目录/labels.json \
     --prediction-sha256 见证人登记的哈希 --out tools/local/.run/blind-report.json
   ```

评分采用严格类型与逐格比较，`"001"`、`1` 和 `true` 互不等价；额外或遗漏的行列会导致整例失败，请求失败也计入应有字段分母。报告保留逐例格式、列、行及命中数，不保存原文或原值。报告的哈希只能证明文件没有在生成后改变，不能自行证明样本的独立性、冻结时点或人工标注正确性，必须保留第三方见证和标注复核记录。阈值及类别覆盖按现场验收方案另行约定；当前脚本退出码 0 表示所有例子严格匹配，不能替代需求阈值的人工审核。
