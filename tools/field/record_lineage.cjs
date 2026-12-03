// Record verified browser interactions. Caption times follow the completion of each action.
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { chromium } = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core')) : require('playwright')

const [base, evidenceFile, output] = process.argv.slice(2)
const hold = ms => new Promise(resolve => setTimeout(resolve, ms))

async function login(ctx, username) {
  const reply = await ctx.request.post(base + '/api/v1/auth/login', {
    data: { username, password: process.env.FIELD_APP_PASSWORD } })
  assert.ok(reply.ok(), '登录失败 ' + reply.status())
}

function stamp(ms) {
  return new Date(Math.max(0, Math.round(ms))).toISOString().slice(11, 23).replace('.', ',')
}

async function main() {
  if (!output || !process.env.FIELD_APP_PASSWORD) throw new Error('用法：设置 FIELD_APP_PASSWORD 并传入 Core 地址、验收 JSON 和视频目录')
  const m = JSON.parse(fs.readFileSync(evidenceFile))
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'field-lineage-'))
  fs.mkdirSync(output, { recursive: true })
  const size = { width: 1600, height: 960 }
  const browser = await chromium.launch({ channel: process.env.FIELD_BROWSER_CHANNEL || 'chrome', headless: true })
  try {
    const ctx = await browser.newContext({ viewport: size, recordVideo: { dir: tmp, size }, locale: 'zh-CN' })
    await login(ctx, 'admin')
    const start = performance.now()
    const page = await ctx.newPage()
    const video = page.video()
    const cues = []
    async function scene(caption, ms = 3400) {
      cues.push({ start: performance.now() - start, caption })
      await hold(ms)
    }
    async function follow(label, title) {
      await page.locator('a.lt-edge').filter({ hasText: label }).first().click()
      await page.locator('.lt-heading h3').filter({ hasText: title }).waitFor()
    }
    async function replay(id) {
      const pending = page.waitForResponse(r => r.url().endsWith('/records') && r.request().method() === 'POST')
      await page.getByRole('button', { name: '查看记录 ' + id, exact: true }).click()
      assert.ok((await pending).ok(), '规则复算失败')
      const result = page.locator('.lt-result')
      await result.waitFor()
      await result.scrollIntoViewIfNeeded()
      return result
    }
    async function batchesInOutput(code, expected) {
      const result = await replay(code)
      const rows = await result.locator('tbody tr').allTextContents()
      assert.equal(rows.length, expected.length)
      for (const lot of expected) assert.ok(rows.some(row => row.includes(lot)))
    }

    await page.goto(base + '/#/assets')
    await page.getByRole('textbox', { name: '搜索资产' }).fill(m.api_name)
    const item = page.getByRole('row').filter({ hasText: m.api_name })
    await item.waitFor()
    await scene('从资产目录检索已发布的纸板批次查询接口。')
    await item.getByRole('link', { name: '上下游' }).click()
    await page.locator('.lt-heading h3').filter({ hasText: m.api_name }).waitFor()
    await page.getByRole('heading', { name: '本版本最近调用' }).waitFor()
    await scene('接口显示两次发布。v2 当前生效，下方列出该版实际调用返回的行数。')
    await follow('当前生效', 'v2')
    await scene('v2 的发布人、时间、编排修订和源表均来自发布记录。')
    await follow(m.table.identifier, m.table.name)
    await scene('源表同时连到上游上传回执、当前编排和使用它的发布快照。')
    await follow(m.filename, m.filename)
    await scene('DOC 原件保留下载入口；每次写入都有目标表和行数。')
    await follow(m.table.identifier, m.table.name)
    await follow(m.pipeline_name, m.pipeline_name)
    await scene('顺向进入已保存的治理编排，检查每条规则的输入、条件与输出。')
    const quality = await replay('measured')
    assert.equal(await quality.getByRole('row').filter({ hasText: '0021' }).getByText('剔除').count(), 1)
    await scene('厚度缺失的 0021 被剔除；其他三批进入下一步。')
    await quality.getByRole('textbox', { name: '查找样本记录' }).fill('0021')
    await quality.locator('tbody tr').nth(1).waitFor({ state: 'hidden' })
    assert.equal(await quality.locator('tbody tr').count(), 1)
    await scene('按批号查找这条记录，可以直接看到空值和规则判定。', 2700)
    await follow('v2', 'v2')
    await batchesInOutput('out', ['0830'])
    await scene('按 v2 冻结的查询和默认参数 1.0 复算，结果为 0830。')
    await page.getByRole('textbox', { name: 'min_mm', exact: true }).fill('1.1')
    await batchesInOutput('out', [])
    await scene('把最低厚度改为 1.1，当前样本中没有满足 v2 规则的记录。')
    await follow('当前生效', m.api_name)
    await follow('历史发布', 'v1')
    await batchesInOutput('out', ['0007', '0830'])
    await scene('回查 v1。同样使用默认参数，旧版结果为 0007 和 0830。', 4200)
    await login(ctx, 'qa_wang')
    await page.reload()
    await page.getByText('资产不存在或不可见', { exact: true }).waitFor()
    await scene('切换为未获该数据源授权的业务账号后，原追溯链接也无法查看。')
    const end = performance.now() - start
    await ctx.close()
    const raw = await video.path()
    const duration = Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', raw]))
    const subtitle = cues.map((c, i) => {
      const until = Math.min((cues[i + 1]?.start || end) - 80, duration * 1000)
      return (i + 1) + '\n' + stamp(c.start) + ' --> ' + stamp(until) + '\n' + c.caption + '\n'
    }).join('\n')
    const srt = path.join(tmp, 'walkthrough.srt')
    fs.writeFileSync(srt, subtitle)
    const dest = path.join(output, '治理结果上下游追溯.mp4')
    execFileSync('ffmpeg', ['-nostdin', '-v', 'error', '-y', '-i', raw, '-i', srt,
      '-map', '0:v', '-map', '1:s', '-c:v', 'libx264', '-crf', '18', '-preset', 'veryfast',
      '-pix_fmt', 'yuv420p', '-c:s', 'mov_text', '-metadata:s:s:0', 'language=zho',
      '-disposition:s:0', 'default', '-movflags', '+faststart', dest])
    console.log('已录制 ' + duration.toFixed(2) + ' 秒，' + cues.length + ' 段字幕')
  } finally {
    await browser.close()
    fs.rmSync(tmp, { recursive: true, force: true })
  }
}
main().catch(err => { console.error(err); process.exitCode = 1 })
