/* 浏览器核验 CSV/JSON 样本到真实 DDL 草案的输入与类型。 */
const fs = require('fs')
const path = require('path')
const candidates = [process.env.PLAYWRIGHT_DIR, path.resolve('node_modules'), path.resolve('apps/core/node_modules')]
const siblings = path.dirname(path.dirname(path.resolve(__dirname, '..')))
for (const name of fs.readdirSync(siblings)) candidates.push(path.join(siblings, name, 'node_modules'))
const moduleDir = candidates.find(dir => dir && fs.existsSync(path.join(dir, 'playwright')))
if (!moduleDir) throw new Error('找不到 Playwright，请设置 PLAYWRIGHT_DIR')
const { chromium } = require(path.join(moduleDir, 'playwright'))
const base = process.env.CORE_BASE || 'http://127.0.0.1:3110'
const outDir = process.env.EVIDENCE_DIR || path.resolve('tools/local/.run/ddl-samples-browser')

async function main () {
  fs.mkdirSync(outDir, { recursive: true })
  const checks = []
  const check = (name, ok) => {
    checks.push({ name, ok: !!ok })
    console.log(`${ok ? 'PASS' : 'FAIL'} ${name}`)
    if (!ok) throw new Error(name)
  }
  const browser = await chromium.launch({ headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' })
    await page.goto(base, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('#login-username', { timeout: 60000 })
    await page.fill('#login-username', 'admin')
    await page.fill('#login-password', 'demo123')
    await page.click('button:has-text("登录")')
    await page.waitForSelector('.ant-layout-sider', { timeout: 60000 })
    await page.goto(`${base}/#/ddl`)
    await page.click('.ant-select')
    await page.locator('.ant-select-item-option', { hasText: 'WMS' }).first().click()
    await page.locator('.ant-segmented-item', { hasText: '数据样本' }).click()
    const input = page.locator('textarea[aria-label="数据样本"]')
    await input.fill('batch_id,name,code,amount\n1,"设备, ""一号""\n第二行",00123,1.12345678\n2,普通,00124,2.12345678')
    await page.fill('input[placeholder="batch_release"]', 'zz_browser_csv_draft')
    const csvReq = page.waitForResponse(r => r.url().includes('/ddl/draft') && r.request().method() === 'POST')
    await page.getByRole('button', { name: '生成建表语句' }).click()
    const csvResp = await csvReq
    const csvRequest = csvResp.request().postDataJSON()
    const csvDraft = await csvResp.json()
    check('csv_quoted_fields_preserved', csvResp.status() === 200 &&
      csvRequest.sample.rows[0][1] === '设备, "一号"\n第二行' && csvRequest.sample.rows[0][2] === '00123')
    const csvCols = Object.fromEntries(csvDraft.ir.columns.map(c => [c.name, c]))
    check('csv_code_and_precision', csvCols.code.type === 'varchar' && csvCols.amount.scale >= 8)
    await page.screenshot({ path: path.join(outDir, 'csv-draft.png'), fullPage: true })
    await input.fill('[{"device_id":1,"serial_no":"00019","temperature":0.0000001},{"device_id":2,"serial_no":"00020","temperature":1.23456789}]')
    await page.fill('input[placeholder="batch_release"]', 'zz_browser_json_draft')
    const jsonReq = page.waitForResponse(r => r.url().includes('/ddl/draft') && r.request().method() === 'POST')
    await page.getByRole('button', { name: '生成建表语句' }).click()
    const jsonResp = await jsonReq
    const jsonRequest = jsonResp.request().postDataJSON()
    const jsonDraft = await jsonResp.json()
    const jsonCols = Object.fromEntries(jsonDraft.ir.columns.map(c => [c.name, c]))
    check('json_rows_preserved', jsonResp.status() === 200 && jsonRequest.sample.rows[0][1] === '00019')
    check('json_code_and_precision', jsonCols.serial_no.type === 'varchar' && jsonCols.temperature.scale >= 8)
    await input.fill('id,name\n1,"未闭合')
    await page.getByRole('button', { name: '生成建表语句' }).click()
    await page.getByText('CSV/TSV 格式错误，请检查引号是否成对').waitFor()
    check('malformed_csv_rejected', true)
  } finally {
    await browser.close()
    fs.writeFileSync(path.join(outDir, 'result.json'), JSON.stringify({
      at: new Date().toISOString(), base, checks, passed: checks.filter(x => x.ok).length,
      total: checks.length, complete: checks.length === 5 && checks.every(x => x.ok)
    }, null, 2))
  }
}

main().catch(e => { console.error(e.message); process.exitCode = 1 })
