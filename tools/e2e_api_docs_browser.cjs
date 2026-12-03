/* 用真实浏览器验证 GET/POST 文档、可复制地址和在线调试。 */
const fs = require('fs')
const path = require('path')
const candidates = [process.env.PLAYWRIGHT_DIR, path.resolve('node_modules'), path.resolve('apps/core/node_modules')]
const siblings = path.dirname(path.dirname(path.resolve(__dirname, '..')))
for (const name of fs.readdirSync(siblings)) candidates.push(path.join(siblings, name, 'node_modules'))
const moduleDir = candidates.find(dir => dir && fs.existsSync(path.join(dir, 'playwright')))
if (!moduleDir) throw new Error('找不到 Playwright，请设置 PLAYWRIGHT_DIR')
const { chromium } = require(path.join(moduleDir, 'playwright'))
const base = process.env.CORE_BASE || 'http://127.0.0.1:3000'
const outDir = process.env.EVIDENCE_DIR || path.resolve('tools/local/.run/api-docs-browser')

async function main () {
  fs.mkdirSync(outDir, { recursive: true })
  const checks = [], created = []
  const check = (name, ok) => {
    checks.push({ name, ok: !!ok })
    console.log(`${ok ? 'PASS' : 'FAIL'} ${name}`)
    if (!ok) throw new Error(name)
  }
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' })
  let cleanupOK = true
  try {
    await page.goto(base, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('#login-username', { timeout: 60000 })
    await page.fill('#login-username', process.env.ASKDATA_USER || 'admin')
    await page.fill('#login-password', process.env.ASKDATA_PASSWORD || 'demo123')
    await page.click('button:has-text("登录")')
    await page.waitForSelector('.ant-layout-sider', { timeout: 60000 })
    const stamp = Date.now().toString().slice(-8)
    const graph = { nodes: [
      { id: 's', type: 'source', x: 0, y: 0, config: { datasource: 'erp', schema_name: 'public', table: 'sales_order_line' } },
      { id: 'o', type: 'output', x: 200, y: 0, config: { params: [] } }
    ], edges: [{ id: 'e', source: 's', target: 'o' }] }
    const endpoints = []
    for (const method of ['get', 'post']) {
      const slug = `doc_${method}_${stamp}`
      const create = await page.request.post(`${base}/api/v1/pipelines`, { data: { code: slug, name: `文档 ${method}`, graph } })
      check(`${method}.create`, create.status() === 201)
      const id = (await create.json()).id
      created.push(id)
      const published = await page.request.post(`${base}/api/v1/pipelines/${id}/publish`, { data: { slug, method, max_rows: 3 } })
      check(`${method}.publish`, published.status() === 200)
      endpoints.push({ method, slug, token: (await published.json()).token })
    }
    await page.goto(`${base}/api/open/docs`, { waitUntil: 'domcontentloaded' })
    for (const endpoint of endpoints) {
      const card = page.locator(`#api-${endpoint.slug}`)
      check(`${endpoint.method}.curl_absolute`, (await card.locator('pre.curl').innerText()).includes(`${base}/api/open/v1/${endpoint.slug}`))
      await page.fill('#token', endpoint.token)
      await card.locator('.try-run').click()
      await card.locator('.try-out').waitFor({ state: 'visible' })
      await page.waitForFunction(slug => {
        const pre = document.querySelector(`#api-${slug} .try-out`)
        return pre && pre.textContent.includes('row_count')
      }, endpoint.slug, { timeout: 60000 })
      const result = JSON.parse(await card.locator('.try-out').innerText())
      check(`${endpoint.method}.try_it`, result.row_count === 3)
    }
    await page.screenshot({ path: path.join(outDir, 'docs.png'), fullPage: true })
  } finally {
    for (const id of created) {
      try { const response = await page.request.delete(`${base}/api/v1/pipelines/${id}`); cleanupOK = cleanupOK && response.ok() } catch (_) { cleanupOK = false }
    }
    await browser.close()
    fs.writeFileSync(path.join(outDir, 'result.json'), JSON.stringify({ at: new Date().toISOString(), base,
      checks, cleanup_ok: cleanupOK, passed: checks.filter(x => x.ok).length, total: checks.length,
      complete: checks.length === 8 && checks.every(x => x.ok) && cleanupOK }, null, 2))
  }
  if (!cleanupOK) throw new Error('临时编排清理失败')
}

main().catch(e => { console.error(e.message); process.exitCode = 1 })
