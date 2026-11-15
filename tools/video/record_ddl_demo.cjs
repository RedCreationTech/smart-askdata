/* 智能建库建表详细操作演示：2K 横屏真实操作 + 中文 TTS 时间轴。 */
const fs = require('fs')
const path = require('path')
const { execFile, execFileSync } = require('child_process')
const { chromium } = require(resolvePlaywright())

function resolvePlaywright () {
  const candidates = []
  if (process.env.PLAYWRIGHT_DIR) candidates.push(path.join(process.env.PLAYWRIGHT_DIR, 'playwright'))
  const mine = path.resolve(__dirname, '..', '..', '..')
  for (const name of fs.readdirSync(mine)) candidates.push(path.join(mine, name, 'node_modules', 'playwright'))
  for (const candidate of candidates) if (fs.existsSync(candidate)) return candidate
  throw new Error('找不到 playwright，请设置 PLAYWRIGHT_DIR')
}

function arg (name, fallback) {
  const i = process.argv.indexOf('--' + name)
  return i >= 0 ? process.argv[i + 1] : fallback
}

const BASE = arg('base', 'http://127.0.0.1:3000')
const OUT = path.resolve(arg('out', path.join(process.cwd(), 'videos', '智能建库建表-详细操作演示')))
const TTS = path.join(OUT, 'tts')
const VIDEO = path.join(OUT, 'video')
const W = 2560
const H = 1440

const lines = [
  ['intro-1', '这条修订版视频演示“智能建库建表”的实际页面，并重点补录自然语言生成和字段注释。', '开场'],
  ['intro-2', '功能在左侧“数据接入”分组的“智能建表”页面，问数页右上角也提供同名快捷入口。', '一、页面入口'],
  ['entry-1', '登录后首先看问数页。右上角的“智能建表”按钮，会直接跳转到独立建表页。', '一、页面入口'],
  ['page-1', '页面顶部明确写明：支持自然语言或数据样本，生成目标库 DDL，并在预检后执行和回读验证。', '二、目标与输入'],
  ['page-2', '目标方言由所选数据源自动决定，页面列出 PostgreSQL、MySQL、达梦、金仓和 Neo4j 五种目标。', '二、目标与输入'],
  ['input-1', '输入方式有“自然语言描述”和“数据样本”两种。先完整演示自然语言分支。', '二、自然语言输入'],
  ['input-2', '选择“检验实验室·建表账号”，它对应真实的达梦 DM8 验收靶库。', '二、自然语言输入'],
  ['nl-input', '用业务语言描述批次放行记录表，同时明确字段、唯一性、小数精度和中文注释要求，再填写英文表名。', '二、自然语言输入'],
  ['nl-generate', '点击生成。页面实际调用本地配置的大模型，标题会显示“大模型生成”和模型名称，不是预置结果。', '三、自然语言生成'],
  ['nl-comments', '逻辑结构已经生成五个字段，最右侧“注释”列分别显示批次号、产品名称、生产日期、收率和放行数量。', '三、自然语言生成'],
  ['nl-ddl', '下方是确定性编译后的达梦 DDL。字段注释被转换成独立的 COMMENT ON COLUMN 语句。', '三、自然语言生成'],
  ['guard-1', '进入执行前，先点击“预检”。这一步只做 dry-run，页面会标记“未执行”，不会修改目标库。', '四、预检与守卫'],
  ['guard-2', '建表守卫只允许创建表、创建索引和注释；删除、修改、截断和删除数据等危险语句会被拦截。', '四、预检与守卫'],
  ['apply-1', '预检通过后，“确认执行”按钮才会启用。点击后还有二次确认，弹窗明确显示目标数据源、表名和不可回滚提示。', '五、真实执行与回读'],
  ['apply-2', '确认后，系统在达梦靶库真实执行 DDL，然后重新读取表结构。', '五、真实执行与回读'],
  ['apply-3', '只有回读到的表名、字段数和类型与逻辑结构一致，页面才会显示“回读校验通过”。', '五、真实执行与回读'],
  ['sample-input', '接着切换到“数据样本”，粘贴反馈截图中的同类 CSV。表头仍然是普通英文字段名。', '六、样本注释修复验证'],
  ['sample-generate', '再次生成。样本分支不调用大模型，而是按列值推断类型，并为常见业务字段生成中文注释。', '六、样本注释修复验证'],
  ['sample-comments', '可以看到之前为空的“注释”列现在已经完整填充，这正是本次修复的验证点。', '六、样本注释修复验证'],
  ['sample-ddl', '生成后的达梦 DDL 同样包含每个字段的 COMMENT ON COLUMN，不再只停留在页面展示。', '六、样本注释修复验证'],
  ['outro-1', '因此，这项要求在“智能建表”独立页面体现，并同时覆盖自然语言和数据样本两种输入。', '结论'],
  ['outro-2', '两种输入都会生成带字段注释的逻辑结构和目标库 DDL，并可继续预检、确认执行和回读校验。', '结论']
]

const LINE = Object.fromEntries(lines.map(([id, text, chapter]) => [id, { id, text, chapter }]))

function duration (file) {
  return Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', file], { encoding: 'utf8' }).trim())
}

async function prepareTts () {
  fs.mkdirSync(TTS, { recursive: true })
  const jobs = lines.map(([id, text]) => ({ id, text, file: path.join(TTS, id + '.aiff') }))
  let cursor = 0
  const worker = async () => {
    while (cursor < jobs.length) {
      const job = jobs[cursor++]
      if (!fs.existsSync(job.file)) {
        await new Promise((resolve, reject) => execFile('say', ['-v', 'Tingting', '-r', '205', '-o', job.file, job.text], error => error ? reject(error) : resolve()))
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(6, jobs.length) }, worker))
  for (const { id, file } of jobs) {
    LINE[id].file = file
    LINE[id].duration = duration(file)
  }
}

const cursorScript = `(() => {
  const install=()=>{ if(document.getElementById('__ddl_cursor')) return;
    const s=document.createElement('style');s.textContent='@keyframes ddlclick{0%{transform:scale(.2);opacity:1}100%{transform:scale(1.8);opacity:0}}#__ddl_cursor{position:fixed;left:-50px;top:-50px;width:30px;height:30px;z-index:2147483647;pointer-events:none}.ddl-ripple{position:fixed;width:52px;height:52px;border:4px solid #43d7ff;border-radius:50%;z-index:2147483646;pointer-events:none;animation:ddlclick .65s ease-out forwards}.ddl-focus{position:fixed;z-index:2147483645;border:4px solid #43d7ff;border-radius:10px;box-shadow:0 0 0 5px rgba(67,215,255,.18),0 0 28px rgba(67,215,255,.45);pointer-events:none;transition:all .25s ease}';document.head.appendChild(s);
    const c=document.createElement('div');c.id='__ddl_cursor';c.innerHTML='<svg width="30" height="30" viewBox="0 0 30 30"><path d="M4 2 L4 24 L10 18 L14 27 L18 25 L14 17 L23 17 Z" fill="#10233f" stroke="#fff" stroke-width="2"/></svg>';document.documentElement.appendChild(c);
    document.addEventListener('mousemove',e=>{c.style.left=(e.clientX-3)+'px';c.style.top=(e.clientY-2)+'px'},true);
    document.addEventListener('mousedown',e=>{const r=document.createElement('div');r.className='ddl-ripple';r.style.left=(e.clientX-26)+'px';r.style.top=(e.clientY-26)+'px';document.documentElement.appendChild(r);setTimeout(()=>r.remove(),700)},true);
  }; if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install);else install();
})()`

function cardHtml (eyebrow, title, sub, pills, footer = '智治引擎 · 真实操作演示') {
  return `<!doctype html><html><head><meta charset="utf-8"><style>
  *{box-sizing:border-box}body{margin:0;width:100vw;height:100vh;overflow:hidden;color:#fff;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:radial-gradient(1100px 800px at 78% 18%,rgba(18,190,220,.28),transparent 62%),radial-gradient(900px 700px at 18% 88%,rgba(55,92,255,.34),transparent 65%),linear-gradient(135deg,#07152a,#102e55 55%,#071a31)}
  .grid{position:absolute;inset:0;opacity:.14;background-image:linear-gradient(rgba(255,255,255,.18) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.18) 1px,transparent 1px);background-size:64px 64px}.wrap{position:relative;width:2080px;margin:0 auto;padding-top:260px}.brand{display:flex;align-items:center;gap:18px;font-size:28px;letter-spacing:.18em;color:#8be8ff}.mark{display:grid;place-items:center;width:58px;height:58px;border-radius:15px;background:linear-gradient(135deg,#39e6ff,#4f6cff);font-size:34px;font-weight:900;box-shadow:0 16px 50px rgba(52,212,255,.35)}h1{margin:52px 0 24px;font-size:104px;line-height:1.08;letter-spacing:.025em}.sub{font-size:38px;line-height:1.55;color:#c5d9ed;max-width:1900px}.pills{display:flex;gap:18px;flex-wrap:wrap;margin-top:65px}.pill{font-size:27px;padding:13px 25px;border-radius:999px;background:rgba(115,218,255,.09);border:1px solid rgba(139,232,255,.36);color:#d9f7ff}.foot{position:absolute;top:1240px;font-size:24px;color:#7695b7;letter-spacing:.08em}</style></head><body><div class="grid"></div><div class="wrap"><div class="brand"><div class="mark">智</div>${eyebrow}</div><h1>${title}</h1><div class="sub">${sub}</div><div class="pills">${pills.map(x => `<span class="pill">${x}</span>`).join('')}</div><div class="foot">${footer}</div></div></body></html>`
}

async function main () {
  await prepareTts()
  fs.mkdirSync(OUT, { recursive: true })
  fs.rmSync(VIDEO, { recursive: true, force: true })
  fs.mkdirSync(VIDEO, { recursive: true })
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext({ viewport: { width: W, height: H }, locale: 'zh-CN', deviceScaleFactor: 1, recordVideo: { dir: VIDEO, size: { width: W, height: H } } })
  await context.addInitScript(cursorScript)
  const page = await context.newPage()
  const started = Date.now()
  const cues = []
  const errors = []
  const now = () => (Date.now() - started) / 1000
  const wait = ms => page.waitForTimeout(ms)

  async function narrated (id, action, hold = 0) {
    const line = LINE[id]
    const start = now()
    cues.push({ id, text: line.text, chapter: line.chapter, start, end: start + line.duration, audio: line.file })
    try { if (action) await action() } catch (e) { errors.push({ id, error: String(e).split('\n')[0] }); console.log('WARN', id, String(e).split('\n')[0]) }
    const remain = Math.max(line.duration + 0.35, hold) - (now() - start)
    if (remain > 0) await wait(remain * 1000)
  }

  async function focus (locator, ms = 1400) {
    await locator.waitFor({ state: 'visible', timeout: 30000 })
    await locator.scrollIntoViewIfNeeded()
    const box = await locator.boundingBox()
    if (!box) throw new Error('控件没有可见区域')
    await page.evaluate(({ x, y, w, h }) => { const old = document.querySelector('.ddl-focus'); if (old) old.remove(); const d = document.createElement('div'); d.className = 'ddl-focus'; Object.assign(d.style, { left: (x - 7) + 'px', top: (y - 7) + 'px', width: (w + 14) + 'px', height: (h + 14) + 'px' }); document.documentElement.appendChild(d) }, { x: box.x, y: box.y, w: box.width, h: box.height })
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 20 })
    await wait(ms)
    await page.evaluate(() => document.querySelector('.ddl-focus')?.remove())
  }

  async function smoothClick (locator, timeout = 30000) {
    await locator.waitFor({ state: 'visible', timeout })
    await locator.scrollIntoViewIfNeeded()
    const box = await locator.boundingBox()
    if (!box) throw new Error('控件没有可点击区域')
    const x = box.x + box.width / 2; const y = box.y + box.height / 2
    await page.evaluate(({ x, y, w, h }) => { const old = document.querySelector('.ddl-focus'); if (old) old.remove(); const d = document.createElement('div'); d.className = 'ddl-focus'; Object.assign(d.style, { left: (x - 7) + 'px', top: (y - 7) + 'px', width: (w + 14) + 'px', height: (h + 14) + 'px' }); document.documentElement.appendChild(d) }, { x: box.x, y: box.y, w: box.width, h: box.height })
    await page.mouse.move(x, y, { steps: 18 }); await wait(250); await page.mouse.click(x, y); await wait(650)
    await page.evaluate(() => document.querySelector('.ddl-focus')?.remove())
  }

  async function chapter (no, title, sub) {
    await page.evaluate(({ no, title, sub }) => {
      const d = document.createElement('div'); d.id = '__ddl_chapter'; d.style.cssText = 'position:fixed;inset:0;z-index:2147483644;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,rgba(5,22,44,.98),rgba(13,63,91,.97));color:white;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif'; d.innerHTML = `<div style="width:1700px"><div style="font-size:28px;color:#6ee9ff;letter-spacing:.25em">${no}</div><div style="font-size:90px;font-weight:800;margin-top:32px">${title}</div><div style="font-size:34px;color:#bad0e5;margin-top:28px">${sub}</div></div>`; document.documentElement.appendChild(d)
    }, { no, title, sub }); await wait(1800); await page.evaluate(() => document.querySelector('#__ddl_chapter')?.remove()); await wait(450)
  }

  await page.setContent(cardHtml('智治引擎｜详细操作演示', '智能建库建表', '自然语言 / 数据样本 → 逻辑结构 → 五库方言 DDL → 预检 → 执行 → 回读', ['PostgreSQL', 'MySQL', '达梦 DM8', '金仓 KingbaseES', 'Neo4j']))
  await narrated('intro-1', null, 6)
  await narrated('intro-2', null, 6)

  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  await page.fill('#login-username', 'admin')
  await page.fill('#login-password', 'demo123')
  await smoothClick(page.locator('button', { hasText: '登录' }).first())
  await page.waitForSelector('.ant-layout-sider', { timeout: 30000 })
  await chapter('第一步', '找到功能入口', '左侧菜单与问数页快捷入口')
  await narrated('entry-1', async () => {
    const shortcut = page.locator('.ask-ddl-entry').first()
    await focus(shortcut, 2200)
    await smoothClick(shortcut)
    await page.waitForURL(/#\/ddl/, { timeout: 15000 })
    await page.waitForSelector('.page-title:has-text("智能建表")', { timeout: 15000 })
  }, 8)

  await chapter('第二步', '自然语言描述', '真实调用本地模型生成逻辑结构')
  await narrated('page-1', async () => { await focus(page.locator('.page-head').first(), 2600) }, 7)
  await narrated('page-2', async () => { await focus(page.locator('.ant-card').first(), 3000) }, 7)
  await narrated('input-1', async () => {
    await smoothClick(page.locator('.ant-segmented-item', { hasText: '自然语言描述' }).first())
    await focus(page.locator('.ant-segmented').first(), 2200)
  }, 7)
  await narrated('input-2', async () => {
    const select = page.locator('.ant-select').first()
    await smoothClick(select)
    const options = page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option')
    await options.first().waitFor({ state: 'visible', timeout: 10000 })
    const texts = await options.allTextContents()
    let i = texts.findIndex(x => /建表账号.*达梦/.test(x))
    if (i < 0) i = texts.findIndex(x => /达梦/.test(x))
    if (i < 0) throw new Error('未找到达梦数据源')
    await smoothClick(options.nth(i))
  }, 7)
  const suffix = String(Date.now()).slice(-8)
  const naturalTable = 'video_nl_' + suffix
  const sampleTable = 'video_sample_' + suffix
  const intentText = '创建一张药品批次放行记录表：记录批次号（文本且唯一）、产品名称、生产日期、收率（小数，保留4位）、放行数量（整数）。每个字段都要有清晰的中文注释。'
  await narrated('nl-input', async () => {
    const intent = page.locator('textarea[aria-label="建表需求"]')
    await intent.fill(intentText)
    await page.locator('input[placeholder="batch_release"]').fill(naturalTable)
    await focus(intent, 3000)
  }, 9)

  await chapter('第三步', '自然语言生成 DDL', '大模型理解意图，程序编译达梦方言')
  await narrated('nl-generate', async () => {
    await smoothClick(page.getByRole('button', { name: '生成建表语句' }))
    await page.waitForSelector('.ddl-statements', { timeout: 180000 })
    await page.getByText(/大模型生成.*qwen2\.5-coder:3b/).first().waitFor({ state: 'visible', timeout: 30000 })
    await focus(page.locator('.ant-card').nth(1), 3000)
  }, 10)
  await narrated('nl-comments', async () => {
    const table = page.locator('.ant-table').last()
    const text = await table.innerText()
    for (const comment of ['批次号', '产品名称', '生产日期', '收率', '放行数量']) {
      if (!text.includes(comment)) throw new Error('自然语言结果缺少字段注释：' + comment)
    }
    await focus(table, 3800)
  }, 9)
  await narrated('nl-ddl', async () => {
    const ddl = page.locator('.ddl-statements').first()
    if (!(await ddl.innerText()).includes('COMMENT ON COLUMN')) throw new Error('自然语言 DDL 缺少字段注释语句')
    await focus(ddl, 3800)
  }, 9)

  await chapter('第四步', '预检与安全守卫', 'dry-run 先审查，未预检不可执行')
  await narrated('guard-1', async () => {
    await smoothClick(page.getByRole('button', { name: '预检 (dry-run)' }))
    await page.waitForSelector('.ddl-preview', { timeout: 120000 })
    await focus(page.locator('.ddl-preview').first(), 3000)
  }, 8)
  await narrated('guard-2', async () => { await focus(page.locator('.ant-alert-info').first(), 3000) }, 8)

  await chapter('第五步', '真实执行与回读', '二次确认、目标库执行、结构一致性校验')
  await narrated('apply-1', async () => {
    await smoothClick(page.getByRole('button', { name: '确认执行' }))
    const pop = page.locator('.ant-popover').first()
    await pop.waitFor({ state: 'visible', timeout: 15000 })
    await focus(pop, 2600)
  }, 9)
  await narrated('apply-2', async () => {
    await smoothClick(page.locator('.ant-popover button', { hasText: '执行' }).first())
    await page.waitForSelector('.ant-alert-success:has-text("回读校验通过")', { timeout: 210000 })
  }, 10)
  await narrated('apply-3', async () => {
    const success = page.locator('.ant-alert-success:has-text("回读校验通过")').first()
    await success.scrollIntoViewIfNeeded()
    await focus(success, 3800)
  }, 9)

  const sample = [
    'batch_no,product_name,made_at,yield_rate,qty',
    'B20261001,阿莫西林胶囊,2026-10-01,0.9875,120',
    'B20261002,头孢克肟片,2026-10-02,0.9650,80',
    'B20261003,阿奇霉素颗粒,2026-10-03,0.9210,45'
  ].join('\n')
  await chapter('第六步', '验证样本字段注释', '修复后：逻辑结构与 DDL 都保留字段含义')
  await narrated('sample-input', async () => {
    await smoothClick(page.locator('.ant-segmented-item', { hasText: '数据样本' }).first())
    await page.locator('textarea[aria-label="数据样本"]').fill(sample)
    await page.locator('input[placeholder="batch_release"]').fill(sampleTable)
    await focus(page.locator('textarea[aria-label="数据样本"]'), 2600)
  }, 8)
  await narrated('sample-generate', async () => {
    await smoothClick(page.getByRole('button', { name: '生成建表语句' }))
    await page.waitForSelector('.ddl-statements', { timeout: 120000 })
    await page.getByText(/按样本推断/).first().waitFor({ state: 'visible', timeout: 30000 })
    await focus(page.locator('.ant-card').nth(1), 3000)
  }, 10)
  await narrated('sample-comments', async () => {
    const table = page.locator('.ant-table').last()
    const text = await table.innerText()
    for (const comment of ['批次号', '产品名称', '生产日期', '收率', '数量']) {
      if (!text.includes(comment)) throw new Error('样本结果缺少字段注释：' + comment)
    }
    await focus(table, 4000)
  }, 9)
  await narrated('sample-ddl', async () => {
    const ddl = page.locator('.ddl-statements').first()
    const text = await ddl.innerText()
    if ((text.match(/COMMENT ON COLUMN/g) || []).length < 5) throw new Error('样本 DDL 字段注释语句不足 5 条')
    await focus(ddl, 4200)
  }, 10)

  await page.setContent(cardHtml('结论', '两种输入均已真实验证', '自然语言大模型生成 + 数据样本确定性推断 + 字段注释 + 达梦 DDL + 预检与回读', ['自然语言实录', '样本注释已修复', 'DDL 注释完整', '执行可控', '结构可验']))
  await narrated('outro-1', null, 9)
  await narrated('outro-2', null, 5)
  await wait(900)

  const video = page.video()
  await context.close()
  const rawPath = await video.path()
  fs.copyFileSync(rawPath, path.join(OUT, 'raw.webm'))
  await browser.close()
  const result = { base: BASE, width: W, height: H, duration: now(), cues, errors, natural_table: naturalTable, sample_table: sampleTable }
  fs.writeFileSync(path.join(OUT, 'timeline.json'), JSON.stringify(result, null, 2) + '\n')
  console.log(`录制完成：${result.duration.toFixed(1)} 秒，${cues.length} 条旁白，${errors.length} 个降级步骤`)
  if (errors.length) console.log(JSON.stringify(errors, null, 2))
  if (errors.length) process.exitCode = 1
}

main().catch(error => { console.error(error); process.exit(1) })
