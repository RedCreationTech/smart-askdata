// Exercise the production UI with the frozen carton inspection files and verify every stored value.
const fs = require('node:fs')
const path = require('node:path')
const crypto = require('node:crypto')
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { chromium } = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core')) : require('playwright')

const [base, out] = process.argv.slice(2)
const fixtures = path.join(__dirname, 'fixtures', '纸箱质检')
const expected = JSON.parse(fs.readFileSync(path.join(fixtures, '逐格预期.json')))
const hold = ms => new Promise(resolve => setTimeout(resolve, ms))
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex')
const save = (name, obj) => fs.writeFileSync(path.join(out, name), JSON.stringify(obj, null, 2) + '\n')

async function clickFor(page, button, route) {
  const pending = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith(route),
    { timeout: 240000 })
  await page.getByRole('button', { name: button, exact: true }).click()
  const response = await pending
  const result = await response.json()
  assert.ok(response.ok(), route + ' ' + response.status() + ' ' + JSON.stringify(result.error || {}))
  return result
}

async function authenticate(context, username) {
  const res = await context.request.post(base + '/api/v1/auth/login',
    { data: { username, password: process.env.FIELD_APP_PASSWORD } })
  assert.ok(res.ok(), '登录失败 ' + username + ' ' + res.status())
}

function readback(table) {
  assert.match(table, /^qc_[a-z]+_[0-9]+$/)
  const sql = 'WITH data AS (SELECT * FROM field_bench.' + table + ' ORDER BY col_1) ' +
    "SELECT json_build_object('rows', (SELECT json_agg(row_to_json(data) ORDER BY col_1) FROM data), " +
    "'types', (SELECT json_agg(data_type ORDER BY ordinal_position) FROM information_schema.columns " +
    "WHERE table_schema='field_bench' AND table_name='" + table + "'))"
  return JSON.parse(execFileSync('docker', ['compose', '-p', 'zhizhi-field', '-f',
    path.join(__dirname, '..', 'local', 'perf-isolated.yml'), 'exec', '-T', 'pg', 'psql', '-XAt',
    '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', 'postgres', '-c', sql], { encoding: 'utf8' }))
}

const manualParser = `import re

def parse(text):
    rows = []
    for date, lot, thickness, disposition in re.findall(
            r"(\\d{4}-\\d{2}-\\d{2}) 收到标签「(\\d+)」，(?:厚度读数 ([0-9.]+) mm|厚度尚待补测)，处置为([^。]+)。", text):
        rows.append([lot, date, thickness or None, disposition])
    return {"columns": ["批号", "检验日期", "测量厚度", "处置"], "rows": rows}`

async function parseNotes(page) {
  const editor = page.getByRole('textbox', { name: '解析代码', exact: true })
  let original = manualParser, generated = null
  if (process.env.FIELD_DOC_MODEL === '1') {
    await page.getByRole('textbox', { name: '目标字段', exact: true }).fill(expected.columns.join('，'))
    await page.getByPlaceholder(/可选.*说明字段/).fill('按原文顺序每个批号一行。严格输出批号、检验日期、测量厚度、处置四列。批号与日期保持原字符串；厚度用保留两位小数的原字符串，未测用 None。')
    generated = await clickFor(page, '生成解析代码', '/parse/codegen')
    save('模型生成.json', generated)
    fs.writeFileSync(path.join(out, '生成的解析代码.py'), generated.code + '\n')
    assert.ok(generated.model && generated.attempts > 0)
    assert.deepEqual(generated.preview.columns, expected.columns)
    assert.deepEqual(generated.preview.rows, expected.rows)
    original = generated.code
  }
  if (process.env.FIELD_DOC_VIDEO === '1') {
    await editor.scrollIntoViewIfNeeded()
    await hold(2200)
  }
  const edited = original + '\n\nparse_report = parse\n\ndef parse(text):\n    result = parse_report(text)\n' +
    '    index = result["columns"].index("测量厚度")\n    result["columns"].append("需补测")\n' +
    '    for row in result["rows"]:\n        row.append(row[index] is None)\n    return result\n'
  await editor.fill(edited)
  if (process.env.FIELD_DOC_VIDEO === '1') await hold(1700)
  const run = await clickFor(page, '用这段代码试跑', '/parse/run')
  fs.writeFileSync(path.join(out, '已确认的解析代码.py'), edited)
  save('交班摘录-手改试跑.json', { original_source: generated ? 'model' : 'manual', edited, run })
  return { frame: run, model: generated?.model || null, attempts: generated?.attempts || 0 }
}

async function exercise(page, other, ext) {
  const file = ext === 'txt' ? '交班摘录.txt' : '纸板厚度抽检单.' + ext
  const filePath = path.join(fixtures, file)
  const digest = hash(fs.readFileSync(filePath))
  const table = 'qc_' + ext + '_' + Date.now()
  await page.goto(base + '/#/parse')
  await page.getByRole('button', { name: /上传文件|换个文件/ }).waitFor()
  await page.locator('input[type=file]').setInputFiles(filePath)
  await page.getByText(file, { exact: true }).first().waitFor()
  const detected = await clickFor(page, '识别格式', '/parse/detect')
  assert.equal(detected.document.checksum, digest)
  await page.getByText('查看原文摘录', { exact: true }).click()
  const pause = ['docx', 'txt'].includes(ext) && process.env.FIELD_DOC_VIDEO === '1' ? 2200 : 250
  await hold(pause)
  const notes = ext === 'txt' ? await parseNotes(page) : null
  const columns = notes ? [...expected.columns, '需补测'] : expected.columns
  const rows = expected.rows.map(row => {
    const cells = [...row]
    if (ext === 'csv' && cells[2] === null) cells[2] = ''
    if (notes) cells.push(cells[2] === null)
    return cells
  })
  const frame = notes?.frame || detected.parse
  assert.deepEqual(frame.columns, columns)
  assert.deepEqual(frame.rows, rows)
  await page.locator('.parse-frame').last().scrollIntoViewIfNeeded()
  await hold(pause)
  const exported = await clickFor(page, '导出全量 JSON', '/parse/export')
  const records = rows.map(row => Object.fromEntries(columns.map((c, i) => [c, row[i]])))
  assert.deepEqual(JSON.parse(exported.content), records)
  await page.getByRole('combobox', { name: '写入目标数据源' }).fill('现场赛容量样本')
  await page.locator('.ant-select-item-option-content', { hasText: '现场赛容量样本' }).click()
  await page.getByPlaceholder('public', { exact: true }).fill('field_bench')
  await page.getByPlaceholder('如 trial_report_parsed').fill(table)
  await hold(pause)
  const loaded = await clickFor(page, '写入数据源', '/parse/load')
  assert.equal(loaded.document.id, detected.document.id)
  assert.equal(loaded.total_rows, rows.length)
  assert.equal(loaded.inserted, rows.length)
  assert.equal(loaded.governance?.ok, true)
  const read = readback(table)
  assert.deepEqual(read.types, ['character varying', 'date', 'numeric', 'character varying', ...(notes ? ['boolean'] : [])])
  const dbRows = read.rows.map(row => loaded.columns.map(column => row[column]))
  const dbExpected = expected.rows.map(([lot, date, value, disposition]) =>
    [lot, date, value === null ? null : Number(value), disposition, ...(notes ? [value === null] : [])])
  assert.deepEqual(dbRows, dbExpected)
  const catalogLink = page.getByRole('link', { name: '在资产目录查看原文件与写入记录' })
  await catalogLink.scrollIntoViewIfNeeded()
  await hold(pause)
  await catalogLink.click()
  await page.getByRole('textbox', { name: '搜索资产' }).fill('DOC-' + detected.document.id)
  const asset = page.getByRole('row').filter({ hasText: file }).filter({ hasText: table })
  await asset.waitFor()
  await hold(pause)
  const dest = await asset.getByText('下载原件', { exact: true }).getAttribute('href')
  const excerpt = await asset.getByText('原文摘录', { exact: true }).getAttribute('href')
  const download = page.waitForEvent('download')
  await asset.getByText('下载原件', { exact: true }).click()
  const saved = await download
  assert.equal(saved.suggestedFilename(), file)
  assert.equal(hash(fs.readFileSync(await saved.path())), digest)
  const popup = page.waitForEvent('popup')
  await asset.getByText('原文摘录', { exact: true }).click()
  const excerptPage = await popup
  await excerptPage.getByText('0007', { exact: false }).first().waitFor()
  await hold(600)
  const popupVideo = excerptPage.video()
  await excerptPage.close()
  if (popupVideo) await popupVideo.delete()
  for (const route of [dest, excerpt]) assert.equal((await other.request.get(base + route)).status(), 404)
  const inventory = await (await other.request.get(base + '/api/v1/assets')).json()
  assert.ok(!inventory.items.some(x => x.document_id === detected.document.id))
  const result = { file, sha256: digest, document_id: detected.document.id, format: detected.detect.format,
    locations: detected.source.table_locations, preview: { columns, rows }, model: notes?.model,
    attempts: notes?.attempts, table: 'field_bench.' + table, parse_mode: loaded.parse.mode,
    exported_rows: exported.row_count, stored_columns: loaded.columns, db_types: read.types, db_rows: dbRows,
    downloaded_original_verified: true, non_owner_status: 404 }
  save(ext + '.json', result)
  return result
}

async function main() {
  if (!out || !base || !process.env.FIELD_APP_PASSWORD)
    throw new Error('用法：设置 FIELD_APP_PASSWORD，再传入 Core 地址与新证据目录')
  fs.mkdirSync(out, { recursive: true })
  const browser = await chromium.launch({ channel: process.env.FIELD_BROWSER_CHANNEL || 'chrome', headless: true })
  try {
    const account = await browser.newContext()
    await authenticate(account, 'admin')
    const state = await account.storageState()
    await account.close()
    const other = await browser.newContext()
    await authenticate(other, process.env.FIELD_DOC_OTHER_USER || 'lisi')
    const extensions = (process.env.FIELD_DOC_FORMATS || 'docx,pdf,csv,json,xml,txt').split(',')
    for (const ext of extensions) {
      assert.ok(['docx','pdf','csv','json','xml','txt'].includes(ext))
      const record = ['docx', 'txt'].includes(ext) && process.env.FIELD_DOC_VIDEO === '1'
      const size = { width: 1600, height: 900 }
      const ctx = await browser.newContext({ storageState: state, viewport: size,
        recordVideo: record ? { dir: out, size } : undefined })
      try {
        const page = await ctx.newPage()
        const video = page.video()
        const result = await exercise(page, other, ext)
        await hold(850)
        await ctx.close()
        if (video) {
          const raw = await video.path()
          execFileSync('ffmpeg', ['-nostdin', '-loglevel', 'error', '-y', '-i', raw, '-an', '-c:v',
            'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', path.join(out, ext === 'docx' ? '质检单从上传到原件追溯.mp4' : '交班摘录解析代码试跑入库.mp4')])
          await video.delete()
        }
        console.log(result.file, result.format, result.table)
      } finally { await ctx.close() }
    }
  } finally { await browser.close() }
}
module.exports = { readback }
if (require.main === module) main().catch(err => { console.error(err); process.exitCode = 1 })
