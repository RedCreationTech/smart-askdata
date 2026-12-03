/* 浏览器验证数据源样例翻页与上一页恢复。 */
const fs = require('fs')
const path = require('path')
const candidates = [process.env.PLAYWRIGHT_DIR, path.resolve('node_modules'), path.resolve('apps/core/node_modules')]
const siblings = path.dirname(path.dirname(path.resolve(__dirname, '..')))
for (const name of fs.readdirSync(siblings)) candidates.push(path.join(siblings, name, 'node_modules'))
const moduleDir = candidates.find(dir => dir && fs.existsSync(path.join(dir, 'playwright')))
if (!moduleDir) throw new Error('找不到 Playwright，请设置 PLAYWRIGHT_DIR')
const { chromium } = require(path.join(moduleDir, 'playwright'))
const base = process.env.CORE_BASE || 'http://127.0.0.1:3110'
const outDir = process.env.EVIDENCE_DIR || path.resolve('tools/local/.run/preview-browser')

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
    await page.fill('#login-username', process.env.ASKDATA_USER || 'admin')
    await page.fill('#login-password', process.env.ASKDATA_PASSWORD || 'demo123')
    await page.click('button:has-text("登录")')
    await page.waitForSelector('.ant-layout-sider', { timeout: 60000 })
    await page.goto(`${base}/#/sources`)
    await page.waitForTimeout(1000)
    if (!await page.locator('.ant-table-tbody tr', { hasText: 'EAM 设备与能源库' }).count()) {
      await page.screenshot({ path: path.join(outDir, 'sources-debug.png'), fullPage: true })
      console.log('sources page:', (await page.locator('body').innerText()).slice(0, 2500))
    }
    await page.locator('.ant-table-tbody tr', { hasText: 'EAM 设备与能源库' }).first().click()
    await page.fill('#table-search', 'maint_order')
    await page.locator('.ds-tables .ant-table-tbody tr', { hasText: 'maint_order' }).first().click()
    const firstReq = page.waitForResponse(r => r.url().includes('/sample?') && r.url().includes('offset=0'))
    await page.locator('.ant-tabs-tab', { hasText: '样例数据' }).click()
    const first = await (await firstReq).json()
    await page.getByText('第 1 页 · 20 行').waitFor()
    check('first_page', first.offset === 0 && first.rows.length === 20)
    check('previous_disabled', await page.getByRole('button', { name: '上一页' }).isDisabled())
    const nextReq = page.waitForResponse(r => r.url().includes('/sample?') && r.url().includes('offset=20'))
    await page.getByRole('button', { name: '下一页' }).click()
    const second = await (await nextReq).json()
    await page.getByText('第 2 页 · 20 行').waitFor()
    check('second_page_distinct', second.offset === 20 && JSON.stringify(second.rows) !== JSON.stringify(first.rows))
    await page.screenshot({ path: path.join(outDir, 'page-two.png'), fullPage: true })
    const backReq = page.waitForResponse(r => r.url().includes('/sample?') && r.url().includes('offset=0'))
    await page.getByRole('button', { name: '上一页' }).click()
    const back = await (await backReq).json()
    await page.getByText('第 1 页 · 20 行').waitFor()
    check('previous_restores_first', JSON.stringify(back.rows) === JSON.stringify(first.rows))
  } finally {
    await browser.close()
    fs.writeFileSync(path.join(outDir, 'result.json'), JSON.stringify({
      at: new Date().toISOString(), base, checks, passed: checks.filter(x => x.ok).length,
      total: checks.length, complete: checks.length === 4 && checks.every(x => x.ok)
    }, null, 2))
  }
}

main().catch(e => { console.error(e.message); process.exitCode = 1 })
