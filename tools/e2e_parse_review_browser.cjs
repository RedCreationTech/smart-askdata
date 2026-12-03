/* 真实浏览器验证：模型预览复核、来源定位，以及编辑代码后旧预览失效。 */
const fs = require('fs')
const path = require('path')
const candidates = [process.env.PLAYWRIGHT_DIR, path.resolve('node_modules'), path.resolve('apps/core/node_modules')]
const siblings = path.dirname(path.dirname(path.resolve(__dirname, '..')))
for (const name of fs.readdirSync(siblings)) candidates.push(path.join(siblings, name, 'node_modules'))
const moduleDir = candidates.find(dir => dir && fs.existsSync(path.join(dir, 'playwright')))
if (!moduleDir) throw new Error('找不到 Playwright，请设置 PLAYWRIGHT_DIR')
const { chromium } = require(path.join(moduleDir, 'playwright'))
const base = process.env.CORE_BASE || 'http://127.0.0.1:3000'
const outDir = process.env.EVIDENCE_DIR || path.resolve('tools/local/.run/parse-review-browser')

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
    await page.goto(`${base}/#/parse`)
    await page.waitForSelector('textarea[aria-label="待解析的文本"]', { timeout: 60000 })
    await page.fill('textarea[aria-label="待解析的文本"]', '设备 S-09 于 2026-09-08 完成维护，负责人周宁。')
    await page.locator('input[placeholder^="可选: 说明字段"]').fill('提取设备编号、日期和负责人，一行一条')
    const responsePromise = page.waitForResponse(r => r.url().includes('/parse/codegen') && r.request().method() === 'POST', { timeout: 180000 })
    await page.click('button:has-text("生成解析代码")')
    const response = await responsePromise
    const generated = await response.json()
    console.log('codegen', JSON.stringify({ status: response.status(), review: generated.review,
      source_evidence_count: (generated.source_evidence || []).length }))
    await page.waitForSelector('textarea[aria-label="解析代码"]', { timeout: 180000 })
    const alert = page.locator('.ant-alert:has-text("模型已复核解析预览"), .ant-alert:has-text("自动复核暂不可用")')
    await alert.first().waitFor({ state: 'visible', timeout: 10000 }).catch(async () => {
      await page.screenshot({ path: path.join(outDir, 'missing-review.png'), fullPage: true })
      console.log('parse-card', (await page.locator('.parse-card').nth(1).innerText()).slice(0, 1000))
    })
    check('review_status_visible', await alert.count() === 1)
    const details = page.locator('details:has(summary:has-text("查看预览字段原文定位"))')
    check('source_evidence_visible', await details.count() === 1)
    await details.locator('summary').click()
    check('source_evidence_items', await details.locator('li').count() > 0)
    await page.screenshot({ path: path.join(outDir, 'review.png'), fullPage: true })
    const code = page.locator('textarea[aria-label="解析代码"]')
    await code.fill((await code.inputValue()) + '\n')
    check('stale_source_evidence_removed', await details.count() === 0)
    check('write_disabled_until_rerun', await page.locator('button:has-text("写入数据源")').isDisabled())
    await page.screenshot({ path: path.join(outDir, 'edited.png'), fullPage: true })
  } finally {
    await browser.close()
    fs.writeFileSync(path.join(outDir, 'result.json'), JSON.stringify({
      at: new Date().toISOString(), base, checks, passed: checks.filter(x => x.ok).length,
      total: checks.length, complete: checks.length === 5 && checks.every(x => x.ok)
    }, null, 2))
  }
}

main().catch(e => { console.error(e.message); process.exitCode = 1 })
