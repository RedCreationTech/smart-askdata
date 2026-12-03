# 验收记录：问数页「提问必须有回音」

- 验收日期：2026-10-27
- 环境：本机 Core `127.0.0.1:3100` + AI Plane `127.0.0.1:8101`，前端 shadow-cljs 编译产物 `apps/core/resources/public/js/app.js`
- 账号：admin
- 代码版本：`feat/zhizhi-engine`
- 回归脚本：`tools/e2e_ask_flow.py`（Playwright，5 步全通过）
- 证据：`docs/acceptance/evidence/ask-page/`（`results.json` + 6 张截图）

## 1. 用户报告的现象

「智能问数」页面上：

1. 点六个建议按钮（上个月各大区销售收入排名 / 上个月华东大区各产品线销售收入同比 / 今年每个月的销售收入趋势 /
   今年各产线的产量和收率 / 列出上个月被拒收的批次 / 最近业绩怎么样?）**没有任何反应**；
2. 在输入框里打字后点「发送」**没有反应**，输入框里的字还会消失，「发送」按钮变灰。

## 2. 根因（前端把后端的失败全吞了）

不是按钮没绑事件，也不是后端不通，而是**任何后端拒绝在前端都表现为「点了没反应」**：

| 位置 | 原来的行为 | 后果 |
|---|---|---|
| `events.cljs` `:http` effect | 没有 `on-err` 时，失败响应直接丢弃 | 建会话 POST 失败时前端毫无反馈 |
| `events.cljs` `::ask` | `POST /conversations` 没有 `:on-err` 分支 | 会话建不起来就静默结束 |
| `events.cljs` `::ask` | 输入框内容在**请求被接受之前**就被清空 | 用户打的字被吞掉 |
| `events.cljs` `:sse` effect | SSE 非 2xx 走 `catch`，错误体被丢掉 | 会话失效 / 越权时看不到原因 |
| 全局 | 401 不会退回登录页 | 会话失效后界面停在问数页，继续点也没有反应 |

取证（改前）：Core 日志与 `askdata.audit_log` 里只有 11:55～12:10 的登录记录、第一条 `ask` 出现在 12:13；
用户点建议按钮的那段时间**没有产生任何会话与问答记录**——说明请求在写库之前就被拒了，而拒绝的过程前端一个字都没显示。
同一时段 Core 无 500 异常日志，`curl` 直连接口全部正常（`/me` 200、`POST /conversations` 201），因此排除后端不可用。

## 3. 修改

| 文件 | 修改 |
|---|---|
| `apps/core/src/cljs/hongchuang/askdata/events.cljs` | ① `:http` effect 统一解析响应：失败一律走 `on-err`，没有 `on-err` 的走 `::http-error`（弹提示）；401 额外触发 `::session-expired`<br>② `::ask` 补 `:on-err [::ask-failed ...]`，失败时卡片写明原因、**把输入框里的字还给用户**<br>③ `::session-expired`：本来登录着才提示「登录已失效, 请重新登录」并退回登录页（首次 `/me` 的 401 不打扰用户）<br>④ `:sse` effect 传扁平错误信息，401 同样退回登录页 |
| `apps/core/src/cljs/hongchuang/askdata/sse.cljs` | 新增 `http-error`：非 2xx 响应优先用后端给的 JSON 错误体，否则用原始文本兜底；网络异常统一成 `{code "network" message ...}` |
| `tools/e2e_ask_flow.py`（新增） | 5 步回归：登录进页 / 点建议按钮真的发到后端 / 打字点发送真的发到后端 / 断网失败必须看得见 / 会话失效回登录页且不丢问题 |

失败时用户看到的三样东西（都有截图）：

1. 问数卡片变成红色告警「这次没能完成查询 / <原因> (<code>)」；
2. 右上角弹出错误提示；
3. **输入框里的原话还在**，可以直接再点一次「发送」。

## 4. 回归结果（`tools/e2e_ask_flow.py`，5/5 通过）

```
✓ A1 登录后进入问数页 — 输入框可见, 建议按钮 6 个
✓ A2 点建议按钮: 请求真的发到后端 — POST /api/v1/conversations 201; POST /api/v1/conversations/conv_01a17cf1a51144fc36467b72/ask 200
✓ A3 打字 + 点发送: 提问真的发出去了 — POST /api/v1/conversations/conv_01a17cf1a51144fc36467b72/ask 200; 发送后输入框: ''
✓ A4 提问发不出去: 失败必须看得见 — 卡片: 这次没能完成查询 网络请求失败: TypeError: Failed to fetch (network); 输入框保留: '这句话不该被吞掉'
✓ A5 会话失效: 回登录页并保留问题 — 回到登录页; 提示: 登录已失效, 请重新登录 | 请先登录; 重新登录后输入框: '会话失效也要看得见'
```

| 截图 | 内容 |
|---|---|
| `A1.png` | 登录后的问数页，六个建议按钮可见 |
| `A2.png` | 点建议按钮后的答案卡：结论 + 口径标签 + 图表 + 追问 + 「查看 SQL 与来源」 |
| `A3.png` | 打字点发送后新增一轮问答，发送后输入框已清空 |
| `A4.png` | 断网时红色告警卡「这次没能完成查询 网络请求失败…」，输入框保留原话 |
| `A5.png` | 会话失效后回到登录页，顶部提示「登录已失效, 请重新登录」 |
| `A5-relogin.png` | 重新登录后原问题仍在输入框里 |

复现命令：

```bash
services/ai/.venv/bin/python tools/e2e_ask_flow.py --base http://127.0.0.1:3100 --out /tmp/e2e-ask
```

## 5. 说明

- 18:34 本机 PostgreSQL 容器崩溃过一次（`all server processes terminated; reinitializing`，18:35 自动恢复），
  期间有一次回归整批失败。那次失败是数据库不可用造成的，**也正说明这次修复的价值**：
  修复前数据库一挂，用户看到的仍然是「点了没反应」；修复后同一种故障会直接显示失败原因并保留问题原文。
- 本记录只覆盖问数页的失败反馈链路；语义理解、口径审批、SQL 执行等问数主链路由 `tools/e2e_roles_flow.py` 覆盖。
