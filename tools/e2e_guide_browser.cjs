/* 跨源向导页 (指标 4 的 4-A4 视图定义低代码) 真浏览器走查 + 自动证据。
 *
 * 走查顺序与人工验收一致:
 *   登录 → 侧边栏「跨源向导」→ 选数据源 (PostgreSQL + PostgreSQL + 达梦 DM8)
 *   → 选实体(表) → 配关联关系 → 过滤条件 (命名参数) → 生成跨源 SQL → 试算
 *   → 保存为逻辑视图 → 联邦视图列表里出现 → 删除 (保持演示环境干净)
 *
 * 用法:
 *   node tools/e2e_guide_browser.cjs --base http://localhost:3110
 *   PLAYWRIGHT_DIR=/path/to/node_modules node tools/e2e_guide_browser.cjs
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
const OUT = path.resolve(__dirname, '..', 'docs', 'acceptance', 'evidence', 'indicator4')
const SHOTS = path.join(OUT, 'screenshots')
const STAMP = new Date().toISOString().replace(/[-:TZ.]/g, '').slice(0, 14)
const VIEW_CODE = 'cross_ui_guide_' + STAMP

const steps = []
const consoleErrors = []
const pageErrors = []
const badResponses = []
let shot = 0

function record(name, ok, detail) {
  steps.push({ name, ok, detail: detail === undefined ? null : detail })
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (detail === undefined ? '' : ' :: ' + JSON.stringify(detail)))
}

async function main() {
  fs.mkdirSync(SHOTS, { recursive: true })
  const browser = await chromium.launch({ headless: true })
  const ctx = await browser.newContext({ viewport: { width: 1680, height: 1200 }, locale: 'zh-CN' })
  const page = await ctx.newPage()
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()) })
  page.on('pageerror', (e) => pageErrors.push(String(e)))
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

  // 在 scope 里打开第 idx 个 antd Select, 再按文案点选项
  // 选项一律走 DOM click: antd 的下拉挂在 body 上, Playwright 的命中测试会被卡片挡住。
  const openDropdown = async (scope, idx) => {
    const sel = scope.locator('.ant-select').nth(idx)
    await sel.scrollIntoViewIfNeeded()
    await page.waitForTimeout(200)
    await sel.click()
    const dd = page.locator('.ant-select-dropdown:visible').last()
    await dd.waitFor({ state: 'visible', timeout: 15000 })
    await page.waitForTimeout(350)
    return dd
  }

  const pickOption = async (scope, idx, optText) => {
    const dd = await openDropdown(scope, idx)
    const opt = dd.locator('.ant-select-item-option').filter({ hasText: optText }).first()
    await opt.waitFor({ state: 'attached', timeout: 15000 })
    const text = (await opt.innerText()).trim()
    await opt.evaluate((el) => el.click())
    await page.waitForTimeout(300)
    await page.keyboard.press('Escape')
    await page.waitForTimeout(200)
    return text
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
  const menuItem = page.locator('.ant-menu-item:has-text("跨源向导")')
  record('sidebar.entry', (await menuItem.count()) > 0, { count: await menuItem.count() })
  await menuItem.first().click()
  await page.waitForURL(/#\/guide/, { timeout: 15000 })
  await page.waitForSelector('.page-title:has-text("跨源向导")', { timeout: 15000 })
  record('route.guide', page.url().includes('#/guide'), { url: page.url() })

  const cardTitles = await page.locator('.ant-card-head-title').allInnerTexts()
  record('page.cards', cardTitles.length >= 6, { cards: cardTitles.map((t) => t.trim()) })
  record('page.no_handwrite_sql',
         cardTitles.some((t) => t.includes('① 选择数据源')) &&
         cardTitles.some((t) => t.includes('⑤ 生成跨源 SQL')),
         { hint: '向导不提供 SQL 编辑框, 只提供配置项' })
  const hasSqlEditor = await page.locator('.guide-sql textarea[readonly="false"], .guide-sql textarea:not([readonly])').count()
  record('page.sql_readonly_only', hasSqlEditor === 0, { editable_sql_boxes: hasSqlEditor })
  record('shot.empty', true, { file: await snap('guide-empty') })

  // ---------------------------------------------------------------- ① 选数据源
  const srcCard = page.locator('.ant-card').filter({ hasText: '① 选择数据源' }).first()
  const srcDd = await openDropdown(srcCard, 0)
  for (const code of ['erp', 'qms', 'lims']) {
    const opt = srcDd.locator('.ant-select-item-option').filter({ hasText: '· ' + code + ' ·' }).first()
    await opt.waitFor({ state: 'attached', timeout: 15000 })
    await opt.evaluate((el) => el.click())
    await page.waitForTimeout(250)
  }
  await page.keyboard.press('Escape')
  await page.waitForTimeout(300)
  const chosen = await srcCard.locator('.ant-select-selection-item').allInnerTexts()
  record('step1.sources', chosen.length === 3 && chosen.some((t) => t.includes('lims')),
         { chosen: chosen.map((t) => t.trim()) })

  // ---------------------------------------------------------------- ② 选实体 (表)
  const picks = page.locator('.guide-pick')
  record('step2.pick_blocks', (await picks.count()) === 3, { count: await picks.count() })

  const pickTable = async (code, tableLabel) => {
    const block = page.locator('.guide-pick').filter({ has: page.locator(`.ant-tag:text-is("${code}")`) }).first()
    const dd = await openDropdown(block, 0)
    const opt = dd.locator('.ant-select-item-option').filter({ hasText: tableLabel }).first()
    await opt.waitFor({ state: 'attached', timeout: 15000 })
    const text = (await opt.innerText()).trim()
    await opt.evaluate((el) => el.click())
    await page.waitForTimeout(300)
    await page.keyboard.press('Escape')
    await page.waitForTimeout(200)
    return text
  }

  const t1 = await pickTable('qms', 'public.field_feedback')
  const t2 = await pickTable('erp', 'public.sales_order')
  const t3 = await pickTable('lims', 'SYSDBA.sample_receive')
  record('step2.tables', true, { picked: [t1, t2, t3] })

  const entityCards = page.locator('.guide-entity')
  await page.waitForTimeout(400)
  record('step2.entities', (await entityCards.count()) === 3, { count: await entityCards.count() })
  const entityHead = await entityCards.allInnerTexts()
  record('step2.entity_names',
         entityHead.some((t) => t.includes('qms.public.field_feedback')) &&
         entityHead.some((t) => t.includes('erp.public.sales_order')) &&
         entityHead.some((t) => t.includes('lims.SYSDBA.sample_receive')),
         { entities: entityHead.map((t) => t.split('\n').slice(0, 2).join(' ')) })

  // 实体序号 (t0/t1/t2) 由后端按配置顺序生成, 界面上的标签才是准的 —— 从 DOM 读回来用。
  const entityTags = await page.locator('.guide-entity').evaluateAll(
    (cards) => cards.map((c) => c.querySelector('.ant-tag').textContent.trim()))
  const entityLabels = await page.locator('.guide-entity').allInnerTexts()
  const entities = entityLabels.map((text, i) => ({
    tag: entityTags[i].trim(),
    full: text.split('\n')[1].trim()
  }))
  record('step2.entity_order',
         entities.map((e) => e.full).join(',') ===
         'qms.public.field_feedback,erp.public.sales_order,lims.SYSDBA.sample_receive',
         { 顺序: entities.map((e) => `${e.tag}=${e.full}`) })
  const tagOf = (needle) => {
    const hit = entities.find((e) => e.full.includes(needle))
    if (!hit) throw new Error('找不到实体 ' + needle)
    return hit.tag + ' · ' + hit.full
  }
  record('shot.entities', true, { file: await snap('guide-entities') })

  // ---------------------------------------------------------------- ③ 关联关系
  const joinCard = page.locator('.ant-card').filter({ hasText: '③ 配置关联关系' }).first()
  await joinCard.locator('button:has-text("添加关联")').click()
  await page.waitForTimeout(400)
  let row = page.locator('.guide-join').first()
  await pickOption(row, 0, tagOf('qms.public.field_feedback'))
  await pickOption(row, 1, 'order_no')
  await pickOption(row, 2, tagOf('erp.public.sales_order'))
  await pickOption(row, 3, 'order_no')
  record('step3.join1', true, { join: 'qms.order_no = erp.order_no' })

  await joinCard.locator('button:has-text("添加关联")').click()
  await page.waitForTimeout(400)
  row = page.locator('.guide-join').nth(1)
  await pickOption(row, 0, tagOf('qms.public.field_feedback'))
  await pickOption(row, 1, 'batch_no')
  await pickOption(row, 2, tagOf('lims.SYSDBA.sample_receive'))
  await pickOption(row, 3, 'batch_no')
  record('step3.join2', true, { join: 'qms.batch_no = lims.batch_no' })
  record('shot.joins', true, { file: await snap('guide-joins') })

  // ---------------------------------------------------------------- ④ 过滤条件
  const filterCard = page.locator('.ant-card').filter({ hasText: '④ 过滤条件' }).first()
  await filterCard.locator('button:has-text("添加过滤条件")').click()
  await page.waitForTimeout(400)
  const frow = page.locator('.guide-filter').first()
  await pickOption(frow, 0, tagOf('erp.public.sales_order'))
  await pickOption(frow, 1, 'status')
  await pickOption(frow, 2, '等于')
  await frow.locator('input.ant-input').first().fill('completed')
  await page.waitForTimeout(300)
  record('step4.filter', true, { filter: 'erp.status = completed (命名参数, 不拼进 SQL)' })
  record('shot.filter', true, { file: await snap('guide-filter') })

  // ---------------------------------------------------------------- ⑤ 生成跨源 SQL
  const genCard = page.locator('.ant-card').filter({ hasText: '⑤ 生成跨源 SQL' }).first()
  await genCard.locator('button:has-text("生成跨源 SQL")').click()
  await page.waitForSelector('.guide-sql textarea', { timeout: 60000 })
  const sql = (await page.locator('.guide-sql textarea').inputValue()).trim()
  record('step5.sql_generated', sql.length > 0, { lines: sql.split('\n').length })
  record('step5.sql_cross_source',
         sql.includes('"qms"') && sql.includes('"erp"') && sql.includes('"lims"') && sql.includes('JOIN'),
         { sql: sql.split('\n') })
  record('step5.sql_param',
         sql.includes('$f0') && !/status = 'completed'/.test(sql),
         { 命名参数: sql.split('\n').filter((l) => l.includes('$f0')) })
  const sqlText = await page.locator('.guide-sql').innerText()
  record('step5.params_shown', sqlText.includes('$f0=completed'),
         { params_line: sqlText.split('\n').filter((l) => l.includes('$f0')) })
  record('shot.sql', true, { file: await snap('guide-sql') })

  // ---------------------------------------------------------------- ⑤ 试算
  await genCard.locator('button:has-text("试算")').click()
  await page.waitForSelector('.guide-result', { timeout: 120000 })
  await page.waitForTimeout(500)
  const resultText = await page.locator('.guide-result').innerText()
  const rowCount = Number((resultText.match(/(\d+)\s*行/) || [0, 0])[1])
  record('step5.preview_rows', rowCount > 0, { row_count: rowCount, 摘要: resultText.split('\n').filter(Boolean).slice(0, 6) })
  const modeText = resultText.includes('直连') && resultText.includes('抽取')
  record('step5.preview_modes', modeText, { 说明: 'PG 直连 attach / 达梦抽取 materialize' })
  const resultRows = await page.locator('.guide-result .ant-table-tbody tr.ant-table-row').count()
  record('step5.preview_table', resultRows > 0, { rendered_rows: resultRows })
  record('shot.preview', true, { file: await snap('guide-preview') })

  // ---------------------------------------------------------------- ⑥ 保存为逻辑视图
  const saveCard = page.locator('.ant-card').filter({ hasText: '⑥ 保存为逻辑视图' }).first()
  await saveCard.locator('input').first().fill(VIEW_CODE)
  await saveCard.locator('input').nth(1).fill('跨源向导联调视图 ' + STAMP)
  await saveCard.locator('button:has-text("保存为逻辑视图")').click()
  await page.waitForURL(/#\/federation/, { timeout: 30000 })
  await page.waitForSelector('.ant-table-tbody', { timeout: 20000 })
  await page.waitForTimeout(800)
  const viewRows = await page.locator('.ant-table-tbody').innerText()
  record('step6.saved_and_listed', viewRows.includes(VIEW_CODE), { code: VIEW_CODE })
  record('shot.saved', true, { file: await snap('guide-saved') })

  // ---------------------------------------------------------------- 清理: 删掉联调视图
  const listRes = await page.request.get(BASE + '/api/v1/federation/views')
  const listJson = await listRes.json()
  const saved = (listJson.items || []).find((v) => v.code === VIEW_CODE)
  let deleted = false
  if (saved && saved.id) {
    const delRes = await page.request.delete(BASE + '/api/v1/federation/views/' + saved.id)
    deleted = delRes.ok()
  }
  record('cleanup.view_deleted', deleted, { id: saved && saved.id })

  // ---------------------------------------------------------------- 健康检查
  record('console.no_errors', consoleErrors.filter((t) => !/Failed to load resource/.test(t)).length === 0,
         { errors: consoleErrors.filter((t) => !/Failed to load resource/.test(t)) })
  record('http.no_unexpected_errors', badResponses.filter((r) => !isExpected(r)).length === 0,
         { errors: badResponses.filter((r) => !isExpected(r)), 预期: badResponses.filter(isExpected) })
  record('page.no_exceptions', pageErrors.length === 0, { errors: pageErrors })

  const out = {
    ran_at: new Date().toISOString().replace('T', ' ').slice(0, 19),
    base: BASE,
    user: USER,
    view_code: VIEW_CODE,
    sources: ['qms', 'erp', 'lims'],
    sql,
    steps,
    pass: steps.filter((s) => s.ok).length,
    total: steps.length
  }
  fs.writeFileSync(path.join(OUT, 'guide-browser.json'), JSON.stringify(out, null, 2) + '\n')
  await browser.close()
  console.log(`\n${out.pass}/${out.total} 通过, 证据: docs/acceptance/evidence/indicator4/guide-browser.json`)
  if (out.pass !== out.total) process.exit(1)
}

main().catch((e) => { console.error(e); process.exit(1) })
