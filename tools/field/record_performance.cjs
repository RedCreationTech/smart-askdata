/* Mac or Windows. Record actual clicks and results against the isolated evaluation source. */
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const { chromium } = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core')) : require('playwright')
const [base, data, output, only] = process.argv.slice(2)
const viewport = { width: 1600, height: 900 }
const title = { profile: '01-两千万行全表画像', import: '02-三万行CSV导入', timing: '03-核心页面首屏计时', cold: '04-登录和五个业务页冷缓存首屏' }
const hold = ms => new Promise(resolve => setTimeout(resolve, ms))
function verify(ok, message) { if (!ok) throw new Error(message) }

async function profile(page) {
  await page.goto(base + '/#/sources')
  await page.getByRole('link', { name: '现场赛容量样本', exact: true }).click()
  await page.locator('#table-search').fill('volume_20m')
  await page.locator('.ds-tables tr', { hasText: 'volume_20m' }).click()
  const tab = page.getByRole('tab', { name: '全量数据画像' })
  await tab.scrollIntoViewIfNeeded()
  await hold(1200)
  const reply = page.waitForResponse(r => /\/tables\/\d+\/profile$/.test(r.url()) && r.request().method() === 'POST', { timeout: 300000 })
  await tab.click()
  const res = await reply
  verify(res.ok(), '全量画像请求失败 ' + res.status())
  const result = await res.json()
  const expected = JSON.parse(fs.readFileSync(path.join(data, 'test-20m/manifest.json'))).expected
  const info = Object.fromEntries(result.columns.map(c => [c.name, c]))
  const flagged = info.quality_flag.top_values.find(v => String(v.value) === '0')
  verify(result.scope === 'full_table' && result.row_count === expected.rows &&
    info.record_id.distinct_count === expected.distinct_record_ids && flagged?.count === expected.flagged_rows, '画像与清单不符')
  await page.getByText(/全表统计完成/).scrollIntoViewIfNeeded()
  await hold(3000)
  return { source: 'field_bench.volume_20m', scope: result.scope, rows: result.row_count,
    distinct_ids: info.record_id.distinct_count, flagged: flagged.count, elapsed_ms: result.elapsed_ms }
}

async function ingest(page) {
  const folder = path.join(data, 'test-30k')
  const expected = JSON.parse(fs.readFileSync(path.join(folder, 'manifest.json'))).expected
  const table = 'ui_batch_' + Date.now()
  await page.goto(base + '/#/parse')
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: '上传文件' }).click()
  await (await chooser).setFiles(path.join(folder, 'volume.csv'))
  await page.getByText('volume.csv', { exact: true }).waitFor()
  await page.getByRole('button', { name: '识别格式' }).click()
  const preview = page.locator('.parse-frame').first()
  await preview.waitFor()
  await preview.scrollIntoViewIfNeeded()
  await hold(1200)
  const selector = page.getByRole('combobox', { name: '写入目标数据源' })
  await selector.fill('现场赛容量样本')
  await page.locator('.ant-select-item-option-content', { hasText: '现场赛容量样本' }).click()
  await page.getByPlaceholder('public', { exact: true }).fill('field_bench')
  await page.getByPlaceholder('如 trial_report_parsed').fill(table)
  await hold(1200)
  const reply = page.waitForResponse(r => r.url().endsWith('/parse/load') && r.request().method() === 'POST', { timeout: 180000 })
  await page.getByRole('button', { name: '写入数据源', exact: true }).click()
  const res = await reply
  verify(res.ok(), '导入请求失败 ' + res.status())
  const result = await res.json()
  const count = Number(execFileSync('docker', ['compose', '-p', 'zhizhi-field', '-f',
    path.join(__dirname, '../local/perf-isolated.yml'), 'exec', '-T', 'pg', 'psql', '-XAt', '-U', 'postgres',
    '-d', 'postgres', '-c', 'SELECT count(*) FROM field_bench.' + table], { encoding: 'utf8' }).trim())
  verify(result.inserted === expected.rows && result.total_rows === count && count === expected.rows &&
    result.governance?.profile?.row_count === count, '写入结果与数据库回读不符')
  const timing = page.locator('.import-timing')
  await timing.scrollIntoViewIfNeeded()
  const receipt = await timing.innerText()
  verify(/\d+\.\d{3} 秒/.test(receipt) && receipt.includes('条/分钟'), '页面缺少本批实测耗时或吞吐')
  await hold(3500)
  return { table, rows: count, profile_rows: result.governance.profile.row_count, receipt }
}

async function timings(page, cold = false) {
  const result = []
  const cdp = cold ? await page.context().newCDPSession(page) : null
  async function readPanel(route, label) {
    const panel = page.getByRole('complementary', { name: '首屏计时结果' })
    const value = panel.locator('output[data-ms]')
    await value.waitFor({ timeout: 35000 })
    verify((await panel.innerText()).includes(label), '计时路由不一致')
    const ms = Number(await value.getAttribute('data-ms'))
    const appBytes = await page.evaluate(() =>
      performance.getEntriesByType('resource').find(r => new URL(r.name).pathname === '/js/app.js')?.transferSize)
    if (cold) verify(appBytes > 300, '主程序未从服务端传输')
    result.push({ route, ms, app_transfer_bytes: appBytes, within_3s: ms <= 3000 })
    await hold(2400)
  }
  if (cold) {
    await cdp.send('Network.enable')
    await cdp.send('Network.clearBrowserCache')
    await page.goto(base + '/?screenTime=1#/')
    await readPanel('/login', '登录')
    await page.locator('#login-username').fill(process.env.FIELD_USER || 'admin')
    await page.locator('#login-password').fill(process.env.FIELD_APP_PASSWORD)
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await page.locator('.ant-layout-sider').waitFor()
  }
  for (const [route, label] of [['/sources','数据源列表'],['/parse','多模态解析'],['/pipelines','治理编排'],
    ['/graph-mine','图关系挖掘'],['/assets','资产目录']]) {
    await page.goto(base + '/#' + route)
    const measure = page.getByRole('button', { name: '测量本页首屏' })
    await measure.waitFor()
    await hold(700)
    if (cold) await cdp.send('Network.clearBrowserCache')
    await measure.click()
    await readPanel(route, label)
  }
  if (cdp) await cdp.detach()
  return { cache: cold ? '每次完整导航前清空 Chrome HTTP 缓存，检查主程序实际网络传输量' : '当前浏览器缓存，逐页完整导航', result }
}

async function main() {
  if (!base || !data || !output || (only && !(only in title))) {
    throw new Error('用法：node record_performance.cjs <Core地址> <容量来源目录> <录像目录> [profile|import|timing|cold]')
  }
  fs.mkdirSync(output, { recursive: true })
  const browser = await chromium.launch({ channel: process.env.FIELD_BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : 'chrome'), headless: true, slowMo: 140 })
  try {
    const auth = await browser.newContext()
    const response = await auth.request.post(base + '/api/v1/auth/login', { data: {
      username: process.env.FIELD_USER || 'admin', password: process.env.FIELD_APP_PASSWORD } })
    verify(response.ok(), '登录失败 ' + response.status())
    const state = await auth.storageState()
    await auth.close()
    for (const [name, record] of Object.entries({ profile, import: ingest, timing: timings, cold: page => timings(page, true) })) {
      if (only && name !== only) continue
      const temp = fs.mkdtempSync(path.join(output, '.capture-'))
      const context = await browser.newContext({ viewport, storageState: name === 'cold' ? undefined : state, recordVideo: { dir: temp, size: viewport } })
      const page = await context.newPage()
      const video = page.video()
      try {
        const result = await record(page)
        const now = new Date().toISOString()
        await context.close()
        const input = await video.path()
        execFileSync('ffmpeg', ['-nostdin', '-loglevel', 'error', '-y', '-i', input, '-an', '-c:v', 'libx264',
          '-pix_fmt', 'yuv420p', '-preset', 'veryfast', '-crf', '17', '-movflags', '+faststart',
          path.join(output, title[name] + '.mp4')])
        fs.writeFileSync(path.join(output, name + '.json'), JSON.stringify({ now, browser: browser.version(), ...result }, null, 2))
        console.log(name, JSON.stringify(result))
        fs.rmSync(temp, { force: true, recursive: true })
      } catch (err) {
        if (!page.isClosed()) await page.screenshot({ path: path.join(temp, 'error.png') }).catch(() => {})
        await context.close()
        throw err
      }
    }
  } finally { await browser.close() }
}
main().catch(err => { console.error(err.message); process.exitCode = 1 })
