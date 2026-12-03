/* Usage: node browser.cjs <base URL> <output directory>. Uses the installed Chrome browser. */
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core')) : require('playwright')
const [base, dir] = process.argv.slice(2)
const fixtures = path.join(__dirname, 'fixtures')
const expected = JSON.parse(fs.readFileSync(path.join(fixtures, 'expected.json')))
const trials = Number(process.env.FIELD_BROWSER_TRIALS || 10)
const result = { at: new Date().toISOString(), platform: process.platform, arch: process.arch, pages: {}, warm: {}, traces: [], checks: [] }
const check = (label, condition) => { if (!condition) throw Error(label); result.checks.push(label) }
async function main () {
  fs.mkdirSync(dir, { recursive: true })
  const browser = await chromium.launch({ channel: process.env.FIELD_BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : 'chrome'), headless: true })
  try {
    result.browser = browser.version()
    const admin = await browser.newContext()
    const login = await admin.request.post(base + '/api/v1/auth/login', { data: {
      username: process.env.FIELD_USER || 'admin', password: process.env.FIELD_APP_PASSWORD } })
    check('登录', login.ok())
    const state = await admin.storageState()
    // A fresh context per navigation gives each trial an empty HTTP cache and an existing session.
    const routes = ['login', 'parse', 'sources', 'pipelines', 'graph-mine', 'assets']
    for (const route of routes) {
      result.pages[route] = []
      result.warm[route] = []
      for (let i = 0; i < trials; i++) {
        const ctx = await browser.newContext({ storageState: route === 'login' ? undefined : state,
          viewport: { width: 1440, height: 900 } })
        try {
          await ctx.addInitScript(() => {
            window.fieldLCP = null
            new PerformanceObserver(list => {
              for (const entry of list.getEntries()) window.fieldLCP = entry.startTime
            }).observe({ type: 'largest-contentful-paint', buffered: true })
          })
          const page = await ctx.newPage()
          for (const cache of ['cold', 'warm']) {
            await page.goto(base + '/#/' + (route === 'login' ? '' : route), { waitUntil: 'commit' })
            if (route === 'login') await page.locator('#login-username').waitFor()
            if (route === 'parse') await page.getByRole('button', { name: '上传文件' }).waitFor()
            if (route === 'sources') await page.getByText('现场赛容量样本', { exact: true }).first().waitFor()
            if (route === 'pipelines') await page.locator('.pl-side-item .pl-side-name').first().waitFor()
            if (route === 'graph-mine') await page.locator('.gm-overview').getByText('33 节点', { exact: true }).waitFor()
            if (route === 'assets') await page.locator('.ant-table-tbody tr.ant-table-row').first().waitFor()
            const trace = await page.evaluate(() => new Promise(resolve =>
              requestAnimationFrame(() => requestAnimationFrame(() => resolve({
                ready_ms: Math.round(performance.now()), lcp_at_ready_ms: window.fieldLCP,
                resources: performance.getEntriesByType('resource').map(r => ({ path: new URL(r.name).pathname,
                  start: Math.round(r.startTime), end: Math.round(r.responseEnd), bytes: r.transferSize }))
              })))))
            result[cache === 'cold' ? 'pages' : 'warm'][route].push(trace.ready_ms)
            result.traces.push({ route, trial: i + 1, cache, ...trace })
            if (cache === 'cold') await page.goto('about:blank')
          }
        } finally { await ctx.close() }
      }
    }
    const page = await admin.newPage()
    await page.goto(base + '/#/parse')
    const input = page.locator('input[type=file]')
    const detect = async file => {
      await input.setInputFiles(path.join(fixtures, file))
      await page.getByText(file, { exact: true }).waitFor()
      const done = page.waitForResponse(r => r.url().endsWith('/parse/detect') && r.request().method() === 'POST')
      await page.getByRole('button', { name: '识别格式' }).click()
      const response = await done
      check(file + ' 识别', response.ok())
    }
    await detect('inspections-width.csv')
    await page.getByText('第 4 行起有 6 列，表头 5 列', { exact: true }).waitFor()
    check('错行阻止写入', await page.getByRole('button', { name: '写入数据源', exact: true }).isDisabled())
    await page.screenshot({ path: path.join(dir, 'parse-width.png'), fullPage: true })
    await detect('inspections.csv')
    await page.getByRole('combobox', { name: '核对业务键' }).click()
    await page.locator('.ant-select-item-option-content').getByText('batch_no', { exact: true }).click()
    await page.getByRole('switch', { name: '仅看问题记录' }).click()
    const ids = await page.locator('.parse-frame .ant-table-row td:first-child').allTextContents()
    check('重复及缺键行与独立标注一致', JSON.stringify(ids.map(Number)) === JSON.stringify(expected.key_issue_rows))
    await page.screenshot({ path: path.join(dir, 'parse-keys.png'), fullPage: true })
    await page.getByRole('button', { name: '清除', exact: true }).click()
    check('清除文件后旧预览已消失', await page.locator('.parse-frame').count() === 0)
    await page.goto(base + '/#/assets')
    await page.getByRole('textbox', { name: '搜索资产' }).fill('volume_20m')
    await page.getByRole('cell', { name: 'field_bench.volume_20m', exact: true }).waitFor()
    await page.screenshot({ path: path.join(dir, 'assets.png'), fullPage: true })
    check('目录按表名检索', await page.locator('.ant-table-row').count() === 1)
    result.functional = true
    result.within_3s = [...Object.values(result.pages), ...Object.values(result.warm)].every(samples => samples.length === trials && Math.max(...samples) <= 3000)
    if (!result.within_3s) process.exitCode = 2
  } catch (err) { result.error = err.message; process.exitCode = 1 } finally {
    fs.writeFileSync(path.join(dir, 'P4-browser.json'), JSON.stringify(result, null, 2))
    console.log(JSON.stringify({ pages: result.pages, warm: result.warm, error: result.error, within_3s: result.within_3s }))
    await browser.close()
  }
}
main().catch(e => { console.error(e); process.exitCode = 1 })
