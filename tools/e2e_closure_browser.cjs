/* 补齐项真浏览器验收：动态本体、全量画像、质量编排。 */
const fs = require('fs')
const path = require('path')
const { chromium } = require(resolvePlaywright())

function resolvePlaywright() {
  const candidates = []
  if (process.env.PLAYWRIGHT_DIR) candidates.push(path.join(process.env.PLAYWRIGHT_DIR, 'playwright'))
  const root = path.resolve(__dirname, '..')
  const siblings = path.dirname(path.dirname(root))
  for (const name of fs.readdirSync(siblings)) candidates.push(path.join(siblings, name, 'node_modules', 'playwright'))
  for (const candidate of candidates) if (fs.existsSync(candidate)) return candidate
  throw new Error('找不到 playwright，请设置 PLAYWRIGHT_DIR')
}

function arg(name, fallback) {
  const i = process.argv.indexOf('--' + name)
  return i > -1 ? process.argv[i + 1] : fallback
}

const BASE = arg('base', 'http://127.0.0.1:3110')
const OUT = path.resolve(__dirname, '..', 'docs', 'acceptance', 'evidence', 'closure')
const SHOTS = path.join(OUT, 'screenshots')
const steps = []
const consoleErrors = []
const pageErrors = []
const badResponses = []
let shot = 0

function record(name, ok, detail) {
  steps.push({ name, ok: Boolean(ok), detail })
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name} :: ${JSON.stringify(detail)}`)
}

async function main() {
  fs.mkdirSync(SHOTS, { recursive: true })
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({ viewport: { width: 1680, height: 1100 }, locale: 'zh-CN' })
  const page = await context.newPage()
  page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()) })
  page.on('pageerror', e => pageErrors.push(String(e)))
  page.on('response', r => { if (r.status() >= 400) badResponses.push({ url: r.url(), status: r.status() }) })

  const snap = async label => {
    shot += 1
    const file = path.join(SHOTS, `${String(shot).padStart(2, '0')}-${label}.png`)
    await page.screenshot({ path: file, fullPage: true })
    return path.relative(path.resolve(__dirname, '..'), file)
  }

  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  await page.fill('#login-username', 'admin')
  await page.fill('#login-password', 'demo123')
  await page.click('button:has-text("登录")')
  await page.waitForSelector('.ant-layout-sider', { timeout: 30000 })
  record('login', true, { user: 'admin' })

  // 给动作类型留下一条真实草稿，重复运行保持幂等。
  const action = await page.evaluate(async () => {
    const ontology = await fetch('/api/v1/semantic/ontology').then(r => r.json())
    if ((ontology.objects || []).some(x => x.ref === 'action.alert_deviation')) return { existed: true }
    const response = await fetch('/api/v1/semantic/objects', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'action', definition: {
        ref: 'action.alert_deviation', label: '质量偏差预警', entity: 'entity.deviation',
        kind: 'alert', description: '发现高等级质量偏差时触发人工处置'
      } })
    })
    return { existed: false, status: response.status, body: await response.json() }
  })
  record('ontology.action_draft', action.existed || action.status === 201, action)

  await page.locator('.ant-menu-item', { hasText: '动态业务本体' }).click()
  await page.waitForURL(/#\/model\/ontology/, { timeout: 15000 })
  await page.waitForSelector('.ant-card-head-title:has-text("动态业务本体")', { timeout: 15000 })
  // 统计卡要等 /semantic/ontology 回来才渲染, 直接读会偶尔读到空数组
  await page.waitForSelector('.ant-statistic', { timeout: 20000 })
  const stats = await page.locator('.ant-statistic').allInnerTexts()
  const pageText = await page.locator('.page').innerText()
  record('ontology.objects', pageText.includes('entity.') && pageText.includes('100%'), { stats })
  record('ontology.types', ['新建实体', '新建关系', '新建动作'].every(t => pageText.includes(t)), {})
  record('shot.ontology', true, { file: await snap('ontology') })

  await page.locator('.ant-menu-item', { hasText: '数据源' }).first().click()
  await page.waitForURL(/#\/sources$/, { timeout: 15000 })
  await page.locator('.ant-table-tbody tr', { hasText: 'ERP/CRM 销售库' }).click()
  await page.waitForURL(/#\/sources\//, { timeout: 15000 })
  await page.fill('#table-search', 'sales_order')
  const orderRow = page.locator('.ds-tables .ant-table-tbody tr', { hasText: 'sales_order' }).first()
  await orderRow.waitFor({ state: 'visible', timeout: 15000 })
  await orderRow.click()
  await page.locator('.ant-tabs-tab', { hasText: '全量数据画像' }).click()
  await page.waitForSelector('.ant-alert-success:has-text("全表统计完成")', { timeout: 210000 })
  const profileText = await page.locator('.ant-alert-success').innerText()
  record('profile.full_table', profileText.includes('14,646') && profileText.includes('6 列'), { text: profileText })
  record('profile.not_sample', profileText.includes('不是 200 行抽样估算'), {})
  record('shot.profile', true, { file: await snap('full-profile') })

  await page.locator('.ant-menu-item', { hasText: '编排与 API' }).click()
  await page.waitForURL(/#\/pipelines/, { timeout: 15000 })
  await page.locator('button', { hasText: '示例' }).first().click()
  await page.waitForSelector('.pl-node-quality', { timeout: 15000 })
  const nodeTypes = await page.locator('.pl-node-type').allInnerTexts()
  record('pipeline.quality_chain', ['质量规则', '字段转换', '去重'].every(t => nodeTypes.includes(t)), { nodeTypes })
  record('pipeline.node_count', nodeTypes.length === 15, { count: nodeTypes.length })
  record('shot.pipeline', true, { file: await snap('pipeline-quality-chain') })

  await page.locator('.pl-toolbar button', { hasText: '试算' }).click()
  await page.waitForSelector('.pl-preview-sql:has-text("编译后的 SQL")', { timeout: 210000 })
  const previewText = await page.locator('.pl-preview').innerText()
  record('pipeline.preview', previewText.includes('normalized_amount') && previewText.includes('row_number()'),
         { rows: previewText.split('\n')[0] })
  record('shot.preview', true, { file: await snap('pipeline-preview') })

  const unexpectedHttp = badResponses.filter(r => !(r.status === 401 && r.url.endsWith('/api/v1/me')))
  const unexpectedConsole = consoleErrors.filter(x => !x.includes('Failed to load resource'))
  record('browser.console_clean', unexpectedConsole.length === 0, unexpectedConsole)
  record('browser.page_clean', pageErrors.length === 0, pageErrors)
  record('browser.http_clean', unexpectedHttp.length === 0, unexpectedHttp)

  const result = {
    ran_at: new Date().toISOString(), base: BASE,
    pass: steps.filter(x => x.ok).length, total: steps.length, steps
  }
  fs.writeFileSync(path.join(OUT, 'closure-browser.json'), JSON.stringify(result, null, 2) + '\n')
  await browser.close()
  console.log(`\n${result.pass}/${result.total} 通过`)
  if (result.pass !== result.total) process.exit(1)
}

main().catch(error => { console.error(error); process.exit(1) })
