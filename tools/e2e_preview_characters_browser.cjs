/* 浏览器核验中文、空值及特殊字符；只读取先前创建的独立演示表。 */
const fs = require('fs')
const path = require('path')
const candidates = [process.env.PLAYWRIGHT_DIR, path.resolve('node_modules'), path.resolve('apps/core/node_modules')]
const siblings = path.dirname(path.dirname(path.resolve(__dirname, '..')))
for (const name of fs.readdirSync(siblings)) candidates.push(path.join(siblings, name, 'node_modules'))
const moduleDir = candidates.find(dir => dir && fs.existsSync(path.join(dir, 'playwright')))
if (!moduleDir) throw new Error('找不到 Playwright，请设置 PLAYWRIGHT_DIR')
const { chromium } = require(path.join(moduleDir, 'playwright'))
const base = process.env.CORE_BASE || 'http://127.0.0.1:3110'
const outDir = process.env.EVIDENCE_DIR || path.resolve('tools/local/.run/preview-chars-browser')
const table = JSON.parse(fs.readFileSync('docs/acceptance/evidence/indicator1/preview-special-characters-20261116.json', 'utf8')).table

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
    await page.goto(`${base}/#/sources`)
    await page.locator('.ant-table-tbody tr', { hasText: 'ERP/CRM 销售库' }).first().click()
    await page.fill('#table-search', table)
    await page.locator('.ds-tables .ant-table-tbody tr', { hasText: table }).first().click()
    await page.locator('.ant-tabs-tab', { hasText: '样例数据' }).click()
    await page.getByText('第 1 页 · 4 行').waitFor()
    const text = await page.locator('.ant-table-tbody').last().innerText()
    check('chinese', text.includes('中文'))
    check('null_marker', text.includes('∅'))
    check('quotes_and_newline', text.includes(`引号 ' "，换行`) && text.includes('第二行'))
    check('symbols_and_emoji', text.includes('%_\\🙂'))
    check('last_page_disabled', await page.getByRole('button', { name: '下一页' }).isDisabled())
    await page.screenshot({ path: path.join(outDir, 'characters.png'), fullPage: true })
  } finally {
    await browser.close()
    fs.writeFileSync(path.join(outDir, 'result.json'), JSON.stringify({
      at: new Date().toISOString(), base, table, checks, passed: checks.filter(x => x.ok).length,
      total: checks.length, complete: checks.length === 5 && checks.every(x => x.ok)
    }, null, 2))
  }
}

main().catch(e => { console.error(e.message); process.exitCode = 1 })
