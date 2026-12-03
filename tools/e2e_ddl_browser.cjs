/* 智能建表页 (指标 3) 真浏览器走查 + 自动证据。
 *
 * 走查顺序与人工验收一致:
 *   登录 → 侧边栏「智能建表」→ 选目标数据源 → 数据样本 (不需要大模型)
 *   → 生成建表语句 → 预检 (dry-run) → 确认执行 → 回读校验 → 问数页快捷入口
 *
 * 用法:
 *   node tools/e2e_ddl_browser.mjs --base http://localhost:3110
 *   PLAYWRIGHT_DIR=/path/to/node_modules node tools/e2e_ddl_browser.mjs
 *
 * Playwright 从相邻仓库的 node_modules 借用 (本仓库不装前端测试依赖):
 *   相邻目录下的 node_modules/playwright, 或 PLAYWRIGHT_DIR 环境变量。
 */
const fs = require('fs')
const path = require('path')
const { chromium } = require(resolvePlaywright())

function resolvePlaywright() {
  const candidates = []
  if (process.env.PLAYWRIGHT_DIR) candidates.push(path.join(process.env.PLAYWRIGHT_DIR, 'playwright'))
  const root = path.resolve(__dirname, '..')
  const siblings = path.dirname(path.dirname(root))
  for (const name of fs.readdirSync(siblings)) {
    candidates.push(path.join(siblings, name, 'node_modules', 'playwright'))
  }
  for (const c of candidates) {
    try {
      if (fs.existsSync(c)) return c
    } catch (_) { /* ignore */ }
  }
  throw new Error('找不到 playwright, 请设置 PLAYWRIGHT_DIR 或 npm i playwright')
}

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name)
  return i > -1 ? process.argv[i + 1] : dflt
}

const BASE = arg('base', 'http://localhost:3110')
const USER = arg('user', 'admin')
const PASS = arg('password', 'demo123')
const OUT = path.resolve(arg('out', path.join(__dirname, '..', 'docs', 'acceptance', 'evidence', 'indicator3')))
const SHOTS = path.join(OUT, 'screenshots')
const TABLE = 'zz_ui_ddl_' + new Date().toISOString().replace(/[-:TZ.]/g, '').slice(0, 14)

const SAMPLE = [
  'batch_no,product_name,made_at,yield_rate,qty',
  'B20251001,阿莫西林胶囊,2025-10-01,0.9875,120',
  'B20251002,头孢克肟片,2025-10-02,0.9650,80',
  'B20251003,阿奇霉素颗粒,2025-10-03,0.9210,45'
].join('\n')

const steps = []
const consoleErrors = []
const pageErrors = []
let shot = 0

function record(name, ok, detail) {
  steps.push({ name, ok, detail: detail === undefined ? null : detail })
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (detail === undefined ? '' : ' :: ' + JSON.stringify(detail)))
}

async function main() {
  fs.mkdirSync(SHOTS, { recursive: true })
  const browser = await chromium.launch({ headless: true })
  const ctx = await browser.newContext({ viewport: { width: 1680, height: 1050 }, locale: 'zh-CN' })
  const page = await ctx.newPage()
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()) })
  page.on('pageerror', (e) => pageErrors.push(String(e)))
  // 登录前前端会探一次 /api/v1/me, 未登录时必然 401, 属于预期行为
  const badResponses = []
  page.on('response', (r) => {
    if (r.status() >= 400) badResponses.push({ url: r.url(), status: r.status() })
  })
  const isExpected = (r) => r.url.endsWith('/api/v1/me')

  const snap = async (label) => {
    shot += 1
    const file = path.join(SHOTS, `${String(shot).padStart(2, '0')}-${label}.png`)
    await page.screenshot({ path: file, fullPage: true })
    return path.relative(path.resolve(__dirname, '..'), file)
  }

  // ---------------------------------------------------------------- 登录
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('#login-username', { timeout: 30000 })
  await page.fill('#login-username', USER)
  await page.fill('#login-password', PASS)
  await page.click('button:has-text("登录")')
  await page.waitForSelector('.ant-layout-sider', { timeout: 30000 })
  record('login', true, { user: USER, url: page.url() })

  // ---------------------------------------------------------------- 侧边栏入口
  const menuItem = page.locator('.ant-menu-item:has-text("智能建表")')
  record('sidebar.entry', (await menuItem.count()) > 0, { count: await menuItem.count() })
  await menuItem.first().click()
  await page.waitForURL(/#\/ddl/, { timeout: 15000 })
  await page.waitForSelector('.page-title:has-text("智能建表")', { timeout: 15000 })
  record('route.ddl', page.url().includes('#/ddl'), { url: page.url() })
  record('shot.empty', true, { file: await snap('ddl-empty') })

  // ---------------------------------------------------------------- 选数据源
  await page.click('.ant-select')
  await page.waitForSelector('.ant-select-item-option', { timeout: 10000 })
  const opt = page.locator('.ant-select-item-option', { hasText: '建表账号' }).first()
  const optText = await opt.innerText()
  await opt.click()
  record('select.datasource', optText.includes('达梦'), { option: optText })

  // ---------------------------------------------------------------- 自然语言描述 (大模型)
  const NL_TABLE = 'zz_nl_ddl_' + new Date().toISOString().replace(/[-:TZ.]/g, '').slice(0, 14)
  const NL_INTENT = '一张批次放行记录表, 记录批次号(文本, 唯一)、产品名称、生产日期、收率(小数, 保留4位)、放行数量(整数)'
  await page.click('.ant-segmented-item:has-text("自然语言描述")')
  await page.waitForSelector('textarea[aria-label="建表需求"]', { timeout: 10000 })
  await page.fill('textarea[aria-label="建表需求"]', NL_INTENT)
  await page.fill('input[placeholder="batch_release"]', NL_TABLE)
  record('nl.input', true, { intent: NL_INTENT, table: NL_TABLE })
  await page.click('button:has-text("生成建表语句")')
  await page.waitForSelector('.ddl-sql-item', { timeout: 120000 })
  const nlStmts = await page.locator('.ddl-sql-item').allInnerTexts()
  const nlTitle = await page.locator('.ant-card-head-title').nth(1).innerText()
  const nlSql = nlStmts.join('\n')
  record('nl.draft_generated', nlStmts.length > 0, { statements: nlStmts.length })
  record('nl.model_used', nlTitle.includes('大模型生成') && /deepseek|gpt|qwen/i.test(nlTitle), { title: nlTitle })
  record('nl.dialect', nlTitle.includes('达梦') && /CREATE TABLE/i.test(nlSql), { title: nlTitle })
  record('nl.guard', !/DROP |TRUNCATE|DELETE |ALTER /i.test(nlSql), { sql_head: nlSql.slice(0, 200) })
  record('shot.nl_draft', true, { file: await snap('ddl-nl-draft') })
  const nlStmtsForEvidence = nlStmts

  // ---------------------------------------------------------------- 数据样本
  await page.click('.ant-segmented-item:has-text("数据样本")')
  await page.waitForSelector('textarea[aria-label="数据样本"]', { timeout: 10000 })
  await page.fill('textarea[aria-label="数据样本"]', SAMPLE)
  await page.fill('input[placeholder="batch_release"]', TABLE)
  record('input.sample', true, { table: TABLE, rows: SAMPLE.split('\n').length - 1 })

  // ---------------------------------------------------------------- 生成建表语句
  // 等样本草案替换掉上一步的大模型草案, 避免读到旧卡片
  await page.click('button:has-text("生成建表语句")')
  await page.waitForSelector('.ant-card-head-title:has-text("按样本推断")', { timeout: 60000 })
  await page.waitForSelector(`.ddl-meta:has-text("${TABLE}")`, { timeout: 60000 })
  await page.waitForSelector('.ddl-sql-item', { timeout: 60000 })
  const stmts = await page.locator('.ddl-sql-item').allInnerTexts()
  const draftTitle = await page.locator('.ant-card-head-title').nth(1).innerText()
  record('draft.generated', stmts.length > 0, { statements: stmts.length, target: draftTitle })
  record('draft.dialect', draftTitle.includes('达梦'), { title: draftTitle })
  const irRows = await page.locator('.ant-table-tbody tr.ant-table-row').count()
  record('draft.ir_table', irRows > 0, { ir_rows: irRows })
  const irText = await page.locator('.ant-table-tbody').innerText()
  record('draft.type_inference',
         /integer/.test(irText) && /decimal\(\d+,\d+\)/.test(irText) && /date/.test(irText),
         { 数值列: irText.split('\n').filter((l) => /integer|decimal|date/.test(l)) })
  record('shot.draft', true, { file: await snap('ddl-draft') })

  // ---------------------------------------------------------------- 预检 (dry-run)
  await page.click('button:has-text("预检")')
  await page.waitForSelector('.ddl-preview', { timeout: 60000 })
  const previewText = await page.locator('.ddl-preview').innerText()
  record('preview.dry_run', previewText.includes('未执行'), { preview: previewText.split('\n').slice(0, 4) })
  record('shot.preview', true, { file: await snap('ddl-preview') })

  // ---------------------------------------------------------------- 确认执行
  const execBtn = page.locator('button:has-text("确认执行")')
  record('execute.button_enabled', !(await execBtn.isDisabled()), {})
  await execBtn.click()
  await page.waitForSelector('.ant-popover:has-text("不可回滚")', { timeout: 15000 })
  const popText = await page.locator('.ant-popover').innerText()
  record('execute.popconfirm', popText.includes(TABLE) && popText.includes('不可回滚'), { popconfirm: popText.split('\n').filter(Boolean) })
  await page.locator('.ant-popover button:has-text("执行")').click()
  await page.waitForSelector('.ant-alert-success', { timeout: 90000 })
  const okText = await page.locator('.ant-alert-success').innerText()
  record('execute.readback', okText.includes('回读校验通过'), { alert: okText.split('\n').filter(Boolean) })
  const readback = await page.locator('.ddl-meta').last().innerText()
  record('execute.readback_detail', readback.includes(TABLE.toUpperCase()) || readback.includes(TABLE), { readback })
  record('shot.applied', true, { file: await snap('ddl-applied') })

  // ---------------------------------------------------------------- 问数页快捷入口
  await page.goto(BASE + '/#/', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.composer', { timeout: 20000 })
  const shortcut = page.locator('.ask-ddl-entry')
  record('ask.shortcut', (await shortcut.count()) > 0, { count: await shortcut.count(), text: await shortcut.first().innerText() })
  record('shot.ask', true, { file: await snap('ask-shortcut') })
  await shortcut.first().click()
  await page.waitForURL(/#\/ddl/, { timeout: 15000 })
  record('ask.shortcut_navigates', page.url().includes('#/ddl'), { url: page.url() })

  record('console.no_errors', consoleErrors.filter((t) => !/Failed to load resource/.test(t)).length === 0,
         { errors: consoleErrors.filter((t) => !/Failed to load resource/.test(t)) })
  record('http.no_unexpected_errors', badResponses.filter((r) => !isExpected(r)).length === 0,
         { errors: badResponses.filter((r) => !isExpected(r)), 预期: badResponses.filter(isExpected) })
  record('page.no_exceptions', pageErrors.length === 0, { errors: pageErrors })

  const out = {
    ran_at: new Date().toISOString().replace('T', ' ').slice(0, 19),
    base: BASE,
    user: USER,
    table: TABLE,
    statements: stmts,
    nl: { intent: NL_INTENT, table: NL_TABLE, statements: nlStmtsForEvidence },
    steps,
    pass: steps.filter((s) => s.ok).length,
    total: steps.length
  }
  fs.writeFileSync(path.join(OUT, 'ddl-browser.json'), JSON.stringify(out, null, 2) + '\n')
  await browser.close()
  console.log(`\n${out.pass}/${out.total} 通过, 证据: docs/acceptance/evidence/indicator3/ddl-browser.json`)
  if (out.pass !== out.total) process.exit(1)
}

main().catch((e) => { console.error(e); process.exit(1) })
