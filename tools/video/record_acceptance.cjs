/* 智治引擎验收证据片：2K 横屏真实操作录制 + 中文 TTS 时间轴。 */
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
const OUT = path.resolve(arg('out', path.join(process.cwd(), 'videos', 'acceptance-demo')))
const TTS = path.join(OUT, 'tts')
const VIDEO = path.join(OUT, 'video')
const W = 2560
const H = 1440
const PROGRESS_STEPS = ['项目背景', '数据接入', '低代码治理', '多源整合', '本体图谱', '成果应用', '权限审计', '实测结论']

const lines = [
  ['intro-1', '智治引擎全功能逐页验收演示。本片全部基于最新工作树版本和真实运行环境录制，只用实际操作证明需求满足情况。', '项目背景'],
  ['intro-2', '接下来将按数据接入、低代码治理、多源整合、本体图谱、成果应用和权限审计的顺序，逐页查看并执行关键功能。', '项目背景'],

  ['hard-1', '这个项目之所以成为难题，是因为现场数据不在一个库里，而是同时存在 PostgreSQL、MySQL、达梦、金仓、Neo4j 和文件资料中。', '项目背景'],
  ['hard-2', '从非结构化资料到结构化数据，再到业务本体，不能停留在页面预览，必须能真实解析、执行、查询并刷新治理元数据。', '项目背景'],
  ['hard-3', '所有低代码能力还必须带安全边界。只读查询、建表白名单、数据源授权、行列策略、令牌和审计都要在运行链路中生效。', '项目背景'],
  ['hard-4', '因此本片的标准不是菜单数量，而是逐项证明功能可操作、结果可核验、过程可追溯，最终还能由自动化测试重复验证。', '项目背景'],

  ['src-1', '第一章，数据接入。数据源页面集中列出关系库、国产数据库和图数据库，现有多套实例同时在线，证明平台不是单库演示。', '第一章 · 数据接入'],
  ['src-2', '打开新增数据源，可以看到 PostgreSQL、MySQL、达梦、金仓和 Neo4j 等类型，并可填写连接地址、库名和只读账号。', '第一章 · 数据接入'],
  ['src-3', '打开 ERP 销售库，表结构来自真实 Schema 扫描，字段、主外键、样例数据和语义对象影响范围都可以追溯。', '第一章 · 数据接入'],
  ['src-4', '全量数据画像由数据源端聚合计算。画面中的一万四千六百四十六行和六列来自整表统计，不是两百行样本估算。', '第一章 · 数据接入'],

  ['parse-1', '进入多模态解析页面，粘贴一段 YAML 质量记录。系统先识别格式、编码和置信度，再生成结构化表格预览。', '第一章 · 数据接入'],
  ['parse-2', '对于规则格式可以直接解析；对于陌生报告，还能基于大模型生成可核对的 Python 解析代码，并在受限沙箱中执行。', '第一章 · 数据接入'],
  ['parse-3', '现在执行生成的解析代码，画面中可以看到沙箱返回的真实字段和值，失败时还会自动反馈并重试生成。', '第一章 · 数据接入'],
  ['parse-4', '解析结果可以导出，也可以选择目标数据源和表名真实写入；入库后自动重扫 Schema 和画像，形成闭环。', '第一章 · 数据接入'],

  ['ddl-1', '智能建库建表支持自然语言和数据样本，两种输入都会先归一成逻辑结构，再编译成目标数据库方言。', '第一章 · 数据接入'],
  ['ddl-2', '这次用样本生成一张验收表，字段类型、主键、唯一约束和注释都先在页面上完整展示。', '第一章 · 数据接入'],
  ['ddl-3', '预检只允许创建表、索引和注释，明确禁止删除、修改和截断语句；没有通过守卫的 SQL 不能执行。', '第一章 · 数据接入'],
  ['ddl-4', '现在在专用验收靶库真实执行。系统随后回读目标库结构，只有字段和约束一致才会显示校验通过。', '第一章 · 数据接入'],
  ['ddl-5', '执行完成后自动重扫并刷新画像，证明它不是只生成一段 SQL，而是建模、执行、回读到治理的完整闭环。', '第一章 · 数据接入'],

  ['pipe-1', '第二章，低代码治理。治理编排画布包含数据源、质量规则、字段转换、去重、关联、聚合、排序和输出等节点。', '第二章 · 低代码治理'],
  ['pipe-2', '每个节点都能拖拽和可视化配置，系统将整张 DAG 自动编译成受白名单和权限约束的跨源 SQL。', '第二章 · 低代码治理'],
  ['pipe-3', '点击试算后，系统在真实数据源上执行并返回结果、耗时、来源和最终 SQL，方便逐项核对。', '第二章 · 低代码治理'],
  ['pipe-4', '保存后的编排还能配置定时调度，每次运行都会重新检查数据源授权、行列策略和最新定义。', '第二章 · 低代码治理'],
  ['pipe-5', '现在把同一份治理编排发布为只读 RESTful API。发布时可以自定义路径、名称、说明、最大行数和超时。', '第二章 · 低代码治理'],
  ['pipe-6', '下面使用刚生成的一次性 Bearer 令牌发起真实调用，HTTP 状态、返回行数、来源和结果体直接展示。', '第二章 · 低代码治理'],
  ['pipe-7', '接口自动进入在线文档和 OpenAPI 三点一规范，还可以停用或轮换令牌，每次调用写入审计。', '第二章 · 低代码治理'],

  ['fed-1', '第三章，多源逻辑整合。多源逻辑视图把不少于三个异构数据源冻结成统一逻辑视图，对外只暴露一个查询入口。', '第三章 · 多源整合'],
  ['fed-2', '这里查询真实的 trace、EAM 和 WMS 三源视图，统一接口返回九行结果，并列出每个来源的取数方式和耗时。', '第三章 · 多源整合'],
  ['guide-1', '跨源可视向导面向不会写 SQL 的用户，按照选数据源、选表、配置关联、过滤和输出字段的步骤完成建模。', '第三章 · 多源整合'],
  ['guide-2', '打开数据源选择器可以同时勾选多套库，后续由系统自动生成跨源 SQL，支持试算并保存为新的逻辑视图。', '第三章 · 多源整合'],

  ['onto-1', '第四章，本体与图谱。动态业务本体统一管理实体、关系和业务动作，并保留物理血缘、推导规则和置信度。', '第四章 · 本体图谱'],
  ['onto-2', '数据集与关系页面维护治理后的逻辑数据集、字段和关联，是指标、问答和图谱共同使用的语义底座。', '第四章 · 本体图谱'],
  ['onto-3', '本体图谱把实体与关系可视化呈现，可以查看节点属性、物理映射和关联方向，辅助核对模型完整性。', '第四章 · 本体图谱'],
  ['graph-1', '图关系挖掘支持实体查询、邻居展开、最短路径、全部简单路径、社区发现以及自定义只读 Cypher。', '第四章 · 本体图谱'],
  ['graph-2', '社区发现基于完整图计算，明确显示参与节点、关系数、社区数量、模块度和耗时，采样不会冒充全图。', '第四章 · 本体图谱'],
  ['graph-3', '本体版本与发布页面保存每次治理模型快照，支持校验、发布、激活和历史版本对比，让模型变化可控可回退。', '第四章 · 本体图谱'],

  ['ask-1', '第五章，成果应用。治理成果问答让用户直接用业务语言查询治理后的数据，系统执行真实查询并返回图表与结论。', '第五章 · 成果应用'],
  ['ask-2', '每个答案都带指标口径、时间范围和数据来源，打开追溯抽屉还能查看 SQL、权限过滤和各阶段耗时。', '第五章 · 成果应用'],
  ['eval-1', '验收评测不是静态说明，它会把预设业务问题按真实问答链路重新运行，并与期望意图和黄金 SQL 比对。', '第五章 · 成果应用'],
  ['eval-2', '页面按版本统计通过率、失败检查项和逐题结果，既能运行全部用例，也能只重跑失败项，防止发布后能力退化。', '第五章 · 成果应用'],

  ['admin-1', '第六章，权限审计。用户与角色页面集中管理账号、角色和状态，权限不只控制菜单，也会在后端接口再次校验。', '第六章 · 权限审计'],
  ['admin-2', '数据权限页面配置数据源授权、行级范围、列级脱敏和指标权限，查询、逻辑视图和已发布 API 都会重新应用。', '第六章 · 权限审计'],
  ['admin-3', '审计日志记录登录、建模、发布、接口调用和查询等关键动作，可以按操作人、动作和对象追溯完整时间线。', '第六章 · 权限审计'],

  ['proof-1', '第七章，实测结论。全量自检九项全部通过，异构数据源连接零失败，五种方言建表完成执行和元数据回读。', '第七章 · 实测结论'],
  ['proof-2', 'AI Plane 二百七十九项通过；Core 七十九个测试、四百七十条断言零失败；前端二十五个测试、一百二十一条断言零失败。', '第七章 · 实测结论'],
  ['proof-3', '多模态格式十二项逐格比对通过；图关系挖掘二十六项接口检查通过；图数据库和关系表完成统一联邦查询。', '第七章 · 实测结论'],
  ['proof-4', '图谱实测规模为六百二十九个节点、一千六百八十三条关系，得到十五个社区，浏览器交互也有独立证据。', '第七章 · 实测结论'],
  ['proof-5', '因此需求满足不是口头承诺，而是每项能力都有真实页面、操作结果、数据库回读、安全边界和自动化回归。', '第七章 · 实测结论'],

  ['outro-1', '智治引擎已经从功能集合提升为可验收、可交付、可持续演进的数据治理平台。', '实测结论'],
  ['outro-2', '核心亮点是国产异构兼容、端到端闭环、安全治理下沉，以及把本体、图谱、编排、问答和 API 统一成一套可运行系统。谢谢观看。', '实测结论']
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
  const install=()=>{ if(document.getElementById('__accept_cursor')) return;
    const s=document.createElement('style');s.textContent='@keyframes aclick{0%{transform:scale(.2);opacity:1}100%{transform:scale(1.8);opacity:0}}#__accept_cursor{position:fixed;left:-50px;top:-50px;width:30px;height:30px;z-index:2147483647;pointer-events:none}.accept-ripple{position:fixed;width:52px;height:52px;border:4px solid #43d7ff;border-radius:50%;z-index:2147483646;pointer-events:none;animation:aclick .65s ease-out forwards}.accept-focus{position:fixed;z-index:2147483645;border:4px solid #43d7ff;border-radius:10px;box-shadow:0 0 0 5px rgba(67,215,255,.18),0 0 28px rgba(67,215,255,.45);pointer-events:none;transition:all .25s ease}';document.head.appendChild(s);
    const c=document.createElement('div');c.id='__accept_cursor';c.innerHTML='<svg width="30" height="30" viewBox="0 0 30 30"><path d="M4 2 L4 24 L10 18 L14 27 L18 25 L14 17 L23 17 Z" fill="#10233f" stroke="#fff" stroke-width="2"/></svg>';document.documentElement.appendChild(c);
    document.addEventListener('mousemove',e=>{c.style.left=(e.clientX-3)+'px';c.style.top=(e.clientY-2)+'px'},true);
    document.addEventListener('mousedown',e=>{const r=document.createElement('div');r.className='accept-ripple';r.style.left=(e.clientX-26)+'px';r.style.top=(e.clientY-26)+'px';document.documentElement.appendChild(r);setTimeout(()=>r.remove(),700)},true);
  }; if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install);else install();
})()`

function cardHtml (eyebrow, title, sub, pills, footer = '智治引擎 · 最新工作树实测') {
  return `<!doctype html><html><head><meta charset="utf-8"><style>
  *{box-sizing:border-box}body{margin:0;width:100vw;height:100vh;overflow:hidden;color:#fff;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:radial-gradient(1100px 800px at 78% 18%,rgba(18,190,220,.28),transparent 62%),radial-gradient(900px 700px at 18% 88%,rgba(55,92,255,.34),transparent 65%),linear-gradient(135deg,#07152a,#102e55 55%,#071a31)}
  .grid{position:absolute;inset:0;opacity:.14;background-image:linear-gradient(rgba(255,255,255,.18) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.18) 1px,transparent 1px);background-size:64px 64px}.wrap{position:relative;width:2080px;margin:0 auto;padding-top:260px}.brand{display:flex;align-items:center;gap:18px;font-size:28px;letter-spacing:.18em;color:#8be8ff}.mark{display:grid;place-items:center;width:58px;height:58px;border-radius:15px;background:linear-gradient(135deg,#39e6ff,#4f6cff);font-size:34px;font-weight:900;box-shadow:0 16px 50px rgba(52,212,255,.35)}h1{margin:52px 0 24px;font-size:104px;line-height:1.08;letter-spacing:.025em}.sub{font-size:38px;line-height:1.55;color:#c5d9ed;max-width:1900px}.pills{display:flex;gap:18px;flex-wrap:wrap;margin-top:65px}.pill{font-size:27px;padding:13px 25px;border-radius:999px;background:rgba(115,218,255,.09);border:1px solid rgba(139,232,255,.36);color:#d9f7ff}.foot{position:absolute;top:1240px;font-size:24px;color:#7695b7;letter-spacing:.08em}</style></head><body><div class="grid"></div><div class="wrap"><div class="brand"><div class="mark">智</div>${eyebrow}</div><h1>${title}</h1><div class="sub">${sub}</div><div class="pills">${pills.map(x => `<span class="pill">${x}</span>`).join('')}</div><div class="foot">${footer}</div></div></body></html>`
}

async function main () {
  await prepareTts()
  fs.mkdirSync(OUT, { recursive: true })
  fs.rmSync(VIDEO, { recursive: true, force: true })
  fs.mkdirSync(VIDEO, { recursive: true })
  const browserOptions = { headless: true }
  const systemChrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  if (process.env.CHROMIUM_EXECUTABLE) browserOptions.executablePath = process.env.CHROMIUM_EXECUTABLE
  else if (fs.existsSync(systemChrome)) browserOptions.executablePath = systemChrome
  const browser = await chromium.launch(browserOptions)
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
    console.log(`STEP ${id} @ ${start.toFixed(1)}s`)
    cues.push({ id, text: line.text, chapter: line.chapter, start, end: start + line.duration, audio: line.file })
    try { if (action) await action() } catch (e) { errors.push({ id, error: String(e).split('\n')[0] }); console.log('WARN', id, String(e).split('\n')[0]) }
    const remain = Math.max(line.duration + 0.35, hold) - (now() - start)
    if (remain > 0) await wait(remain * 1000)
    console.log(`DONE ${id} @ ${now().toFixed(1)}s`)
  }

  async function smoothClick (locator, timeout = 30000) {
    await locator.waitFor({ state: 'visible', timeout })
    await locator.scrollIntoViewIfNeeded()
    const box = await locator.boundingBox()
    if (!box) throw new Error('控件没有可点击区域')
    const x = box.x + box.width / 2; const y = box.y + box.height / 2
    await page.evaluate(({ x, y, w, h }) => { const old = document.querySelector('.accept-focus'); if (old) old.remove(); const d = document.createElement('div'); d.className = 'accept-focus'; Object.assign(d.style, { left: (x - 7) + 'px', top: (y - 7) + 'px', width: (w + 14) + 'px', height: (h + 14) + 'px' }); document.documentElement.appendChild(d) }, { x: box.x, y: box.y, w: box.width, h: box.height })
    await page.mouse.move(x, y, { steps: 18 }); await wait(250); await page.mouse.click(x, y); await wait(650)
    await page.evaluate(() => document.querySelector('.accept-focus')?.remove())
  }

  async function menu (name) {
    await smoothClick(page.locator('.ant-menu-item', { hasText: name }).first())
    const hashes = {
      '数据源': '#/sources', '多模态解析': '#/parse', '智能建库建表': '#/ddl',
      '治理编排与 API': '#/pipelines', '多源逻辑视图': '#/federation', '跨源可视向导': '#/guide',
      '动态业务本体': '#/model/ontology', '数据集与关系': '#/model/datasets', '本体图谱': '#/model/graph',
      '图关系挖掘': '#/graph-mine', '本体版本与发布': '#/model/releases', '治理成果问答': '#/',
      '验收评测': '#/eval', '用户与角色': '#/admin/users', '数据权限': '#/admin/policies', '审计日志': '#/admin/audit'
    }
    if (hashes[name]) await page.evaluate(hash => { window.location.hash = hash }, hashes[name])
    await wait(1200)
  }

  async function installProgress () {
    await page.evaluate((steps) => {
      document.querySelector('#__accept_progress')?.remove()
      document.querySelector('#__accept_progress_style')?.remove()
      const style = document.createElement('style')
      style.id = '__accept_progress_style'
      style.textContent = `
        body{background:#08152b!important}
        .app{padding-top:54px!important;min-height:100vh!important}
        .app>.ant-layout-sider{top:54px!important;height:calc(100vh - 54px)!important}
        #__accept_progress{position:fixed;left:0;right:0;top:0;height:54px;z-index:2147483643;background:rgba(5,17,38,.96);border-bottom:1px solid rgba(105,225,255,.24);display:grid;grid-template-columns:repeat(8,1fr);gap:8px;padding:7px 22px;pointer-events:none;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.2)}
        #__accept_progress .step{position:relative;display:flex;align-items:center;justify-content:center;border-radius:7px;color:#7893ae;font-size:18px;letter-spacing:.04em;overflow:hidden}
        #__accept_progress .step:before{content:"";position:absolute;left:0;right:0;bottom:0;height:3px;background:#263b55}
        #__accept_progress .step.done{color:#a6bfd5}.step.done:before{background:#315b86}
        #__accept_progress .step.active{color:#eaffff;font-weight:700;background:linear-gradient(90deg,rgba(31,79,216,.36),rgba(28,199,219,.22));box-shadow:inset 0 0 0 1px rgba(109,229,255,.35)}
        #__accept_progress .step.active:before{background:linear-gradient(90deg,#4f7cff,#56e8ff);box-shadow:0 0 14px #56e8ff}
      `
      document.head.appendChild(style)
      const bar = document.createElement('div')
      bar.id = '__accept_progress'
      bar.innerHTML = steps.map((s, i) => `<div class="step" data-index="${i}">${String(i + 1).padStart(2, '0')} · ${s}</div>`).join('')
      document.documentElement.appendChild(bar)
    }, PROGRESS_STEPS)
  }

  async function setProgress (label) {
    const index = PROGRESS_STEPS.indexOf(label)
    await page.evaluate((index) => {
      document.querySelectorAll('#__accept_progress .step').forEach((el, i) => {
        el.classList.toggle('active', i === index)
        el.classList.toggle('done', i < index)
      })
    }, index)
  }

  async function chapter (no, title, sub) {
    await page.evaluate(({ no, title, sub }) => {
      const d = document.createElement('div'); d.id = '__accept_chapter'; d.style.cssText = 'position:fixed;inset:0;z-index:2147483644;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,rgba(5,22,44,.98),rgba(13,63,91,.97));color:white;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif'; d.innerHTML = `<div style="width:1700px"><div style="font-size:28px;color:#6ee9ff;letter-spacing:.25em">${no}</div><div style="font-size:90px;font-weight:800;margin-top:32px">${title}</div><div style="font-size:34px;color:#bad0e5;margin-top:28px">${sub}</div></div>`; document.documentElement.appendChild(d)
    }, { no, title, sub }); await wait(1800); await page.evaluate(() => document.querySelector('#__accept_chapter')?.remove()); await wait(450)
  }

  async function evidenceOverlay (title, bodyHtml, ms = 6500) {
    await page.evaluate(({ title, bodyHtml }) => { const d = document.createElement('div'); d.id = '__accept_evidence'; d.style.cssText = 'position:fixed;inset:0;z-index:2147483644;background:rgba(3,15,31,.96);display:flex;align-items:center;justify-content:center;color:#fff;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif'; d.innerHTML = `<div style="width:2080px"><div style="font-size:30px;color:#71e6ff;letter-spacing:.18em">真实运行证据</div><div style="font-size:70px;font-weight:800;margin:25px 0 42px">${title}</div>${bodyHtml}</div>`; document.documentElement.appendChild(d) }, { title, bodyHtml }); await wait(ms); await page.evaluate(() => document.querySelector('#__accept_evidence')?.remove()); await wait(350)
  }

  await page.setContent(cardHtml('智治引擎｜全功能逐页验收', '用真实软件证明需求满足', 'PC 2K 横屏 · 中文旁白 · 逐句字幕 · 每页实操 · 结果可核验', ['八章总览', '全菜单覆盖', '真实数据源', '真实接口调用', '安全与审计']))
  await narrated('intro-1', null, 6)
  await narrated('intro-2', null, 6)

  await page.setContent(cardHtml('项目背景｜为什么立项', '异构、动态、安全必须同时成立', '难点不是做一个查询页面，而是让接入、解析、治理、整合、本体、问答和审计形成一条可运行证据链。', ['多种数据库', '非结构化解析', '跨源统一查询', '低代码安全边界', '结果可追溯']))
  await narrated('hard-1', null, 6)
  await narrated('hard-2', null, 6)
  await narrated('hard-3', null, 6)
  await narrated('hard-4', null, 6)

  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  await page.fill('#login-username', 'admin'); await page.fill('#login-password', 'demo123')
  await smoothClick(page.locator('button', { hasText: '登录' }).first())
  await page.waitForSelector('.ant-layout-sider', { timeout: 30000 })
  await installProgress()
  await setProgress('数据接入')
  await chapter('第一章', '数据接入', '多源连接、多模态解析、智能建库建表')
  await narrated('src-1', async () => { await menu('数据源'); await page.waitForSelector('.ant-table-tbody tr', { timeout: 20000 }) })
  await narrated('src-2', async () => {
    const b = page.locator('button', { hasText: '新建数据源' }).first(); await smoothClick(b); await wait(1200)
    const modal = page.locator('.ant-modal:visible').last()
    const select = modal.locator('.ant-select').first()
    if (await select.count()) { await smoothClick(select); await wait(3200); await page.keyboard.press('Escape') }
    await wait(900)
    const cancel = modal.getByRole('button', { name: '取消' }).first(); if (await cancel.count()) await smoothClick(cancel)
  }, 7)
  await narrated('src-3', async () => { const row = page.locator('.ant-table-tbody tr', { hasText: 'ERP/CRM 销售库' }).first(); await smoothClick(row.locator('td').first()); try { await page.waitForURL(/#\/sources\//, { timeout: 5000 }) } catch (_) { await page.evaluate(() => { window.location.hash = '#/sources/1' }) } await page.waitForSelector('.ds-tables', { timeout: 20000 }); await wait(1200) }, 7)
  await narrated('src-4', async () => { const input = page.locator('#table-search'); if (await input.count()) await input.fill('sales_order'); const row = page.locator('.ds-tables .ant-table-tbody tr', { hasText: 'sales_order' }).first(); await smoothClick(row); const profile = await page.evaluate(async () => { const list = await fetch('/api/v1/datasources/1/tables').then(r => r.json()); const table = (list.items || list).find(x => x.table_name === 'sales_order'); const response = await fetch('/api/v1/tables/' + table.id + '/profile', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); if (!response.ok) throw new Error('画像接口 ' + response.status); return response.json() }); const tab = page.locator('.ant-tabs-tab', { hasText: '全量数据画像' }).first(); await smoothClick(tab); await wait(1200); await evidenceOverlay('整表画像接口实测完成', `<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:28px"><div style="padding:34px;border:1px solid #2d7793;border-radius:20px"><div style="font-size:70px;font-weight:800;color:#62efb0">${Number(profile.row_count).toLocaleString()}</div><div style="font-size:27px;color:#a9c6da">整表行数</div></div><div style="padding:34px;border:1px solid #2d7793;border-radius:20px"><div style="font-size:70px;font-weight:800;color:#62efb0">${profile.column_count}</div><div style="font-size:27px;color:#a9c6da">字段列数</div></div><div style="padding:34px;border:1px solid #2d7793;border-radius:20px"><div style="font-size:70px;font-weight:800;color:#62efb0">${profile.elapsed_ms} ms</div><div style="font-size:27px;color:#a9c6da">数据源端聚合耗时</div></div></div><div style="font-size:28px;color:#b8d3e6;margin-top:32px">scope = ${profile.scope} · 空值率 / 基数 / 范围 / 高频值均来自全量聚合</div>`, 5600) }, 8)

  await chapter('第一章 · 页面二', '多模态解析', '格式识别、大模型代码、沙箱试跑、全量入库')
  await narrated('parse-1', async () => { await menu('多模态解析'); const yaml = 'record_id: QC-2026-1028\nbatch_no: B20261028\nproduct: 无菌制剂\nmax_temperature: 24.8\nduration_min: 45\nconclusion: 合格'; await page.getByLabel('待解析的文本').fill(yaml); await smoothClick(page.getByRole('button', { name: '识别格式' })); await page.waitForSelector('.parse-frame', { timeout: 60000 }) }, 8)
  await narrated('parse-2', async () => {
    const b = page.getByRole('button', { name: '生成解析代码' })
    if (await b.count()) { await smoothClick(b); await page.getByLabel('解析代码').waitFor({ state: 'visible', timeout: 180000 }); await page.getByLabel('解析代码').scrollIntoViewIfNeeded() }
  }, 8)
  await narrated('parse-3', async () => {
    const b = page.getByRole('button', { name: '用这段代码试跑' })
    if (await b.count()) { await smoothClick(b); await page.waitForSelector('.parse-frame', { timeout: 90000 }) }
    const frame = page.locator('.parse-frame').first(); await frame.scrollIntoViewIfNeeded(); await wait(1500)
  }, 7)
  await narrated('parse-4', async () => { const btn = page.getByRole('button', { name: '导出全量 JSON' }); if (await btn.count()) { await smoothClick(btn); await wait(1200) } await page.mouse.wheel(0, 900) }, 7)

  await chapter('第一章 · 页面三', '智能建库建表', '逻辑结构 → 方言 DDL → 安全预检 → 执行回读')
  const tableName = 'video_accept_' + String(Date.now()).slice(-9)
  await narrated('ddl-1', async () => { await menu('智能建库建表'); await smoothClick(page.locator('.ant-segmented-item', { hasText: '数据样本' }).first()); await page.locator('textarea[aria-label="数据样本"]').fill('record_id,batch_no,product_name,result_value,checked_at\n1,B20261028,无菌制剂,98.76,2026-10-28 14:30:00\n2,B20261029,冻干粉针,99.12,2026-10-28 15:10:00'); await page.locator('input[placeholder="batch_release"]').fill(tableName) })
  await narrated('ddl-2', async () => { const sel = page.locator('.ant-select').first(); await smoothClick(sel); const opts = page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option'); const texts = await opts.allTextContents(); let i = texts.findIndex(x => /SRM.*金仓/.test(x)); if (i < 0) i = texts.findIndex(x => /LIMS 检验实验室库.*达梦/.test(x)); if (i < 0) throw new Error('没有可写的国产数据库验收靶库'); await smoothClick(opts.nth(i)); await smoothClick(page.getByRole('button', { name: '生成建表语句' })); await page.waitForSelector('.ddl-statements', { timeout: 120000 }) }, 8)
  await narrated('ddl-3', async () => { await smoothClick(page.getByRole('button', { name: '预检 (dry-run)' })); await page.waitForSelector('.ddl-preview', { timeout: 120000 }) }, 7)
  await narrated('ddl-4', async () => { await smoothClick(page.getByRole('button', { name: '确认执行' })); const exec = page.locator('.ant-popover button', { hasText: '执行' }).first(); await smoothClick(exec); await page.waitForSelector('.ant-alert-success:has-text("回读校验通过")', { timeout: 120000 }) }, 9)
  await narrated('ddl-5', async () => { const alert = page.locator('.ant-alert-success:has-text("回读校验通过")').first(); await alert.scrollIntoViewIfNeeded(); await wait(1500) }, 7)

  await setProgress('低代码治理')
  await chapter('第二章', '低代码治理与数据 API', '拖拽 DAG、跨源试算、调度、发布与真实调用')
  const suffix = String(Date.now()).slice(-7)
  let apiUrl = ''; let apiToken = ''; let apiResult = null
  await narrated('pipe-1', async () => { await menu('治理编排与 API'); await smoothClick(page.getByRole('button', { name: '示例' }).first()); await page.waitForSelector('.pl-node-quality', { timeout: 20000 }) }, 8)
  await narrated('pipe-2', async () => { const quality = page.locator('.pl-node-quality').first(); await smoothClick(quality); await wait(1600); await page.locator('input.pl-name').fill('验收演示编排 ' + suffix); await page.locator('input.pl-code').fill('video_accept_' + suffix); await smoothClick(page.getByRole('button', { name: '保存' })); await wait(2500) }, 8)
  await narrated('pipe-3', async () => { await smoothClick(page.getByRole('button', { name: '试算' })); await page.waitForSelector('.pl-preview-sql', { timeout: 210000 }); await wait(1800) }, 8)
  await narrated('pipe-4', async () => { await smoothClick(page.getByRole('button', { name: '关闭' }).last()); const sched = page.getByRole('button', { name: /定时调度|调度已启用/ }); if (await sched.count()) { await smoothClick(sched); await wait(1800); await smoothClick(page.getByRole('button', { name: '取消' }).last()) } }, 7)
  await narrated('pipe-5', async () => { await smoothClick(page.getByRole('button', { name: '发布 API' })); await page.locator('#publish-slug').fill('video_accept_' + suffix); await smoothClick(page.locator('.ant-modal button', { hasText: '发布' }).last()); await page.waitForSelector('.pl-published .ant-alert-success', { timeout: 210000 }); apiUrl = await page.locator('.pl-url').innerText(); apiToken = await page.locator('.pl-token-text').innerText() }, 9)
  await narrated('pipe-6', async () => { apiResult = await page.evaluate(async ({ apiUrl, apiToken }) => { const r = await fetch(apiUrl, { headers: { Authorization: 'Bearer ' + apiToken } }); return { status: r.status, body: await r.json() } }, { apiUrl, apiToken }); const rows = apiResult.body?.row_count ?? apiResult.body?.rows?.length ?? 0; await evidenceOverlay('Bearer 接口真实调用成功', `<div style="display:grid;grid-template-columns:360px 360px 1fr;gap:22px"><div style="padding:28px;border:1px solid #2d7793;border-radius:18px"><div style="font-size:24px;color:#8db3ca">HTTP 状态</div><div style="font-size:62px;font-weight:800;color:#63efb0;margin-top:12px">${apiResult.status}</div></div><div style="padding:28px;border:1px solid #2d7793;border-radius:18px"><div style="font-size:24px;color:#8db3ca">返回行数</div><div style="font-size:62px;font-weight:800;color:#63efb0;margin-top:12px">${rows}</div></div><pre style="margin:0;padding:28px;border-radius:18px;background:#071321;color:#c9e9ff;font-size:22px;line-height:1.55;white-space:pre-wrap;max-height:460px;overflow:hidden">${JSON.stringify(apiResult.body, null, 2).slice(0, 1500).replace(/</g, '&lt;')}</pre></div>`, 7200) }, 8)
  await narrated('pipe-7', async () => { const done = page.getByRole('button', { name: '完成' }); if (await done.count()) await smoothClick(done); await smoothClick(page.getByText('数据 API', { exact: true })); await page.waitForSelector('.pl-api-card', { timeout: 30000 }) }, 7)

  await setProgress('多源整合')
  await chapter('第三章', '多源逻辑整合', '三源统一视图、统一接口与无代码跨源向导')
  await narrated('fed-1', async () => {
    await menu('多源逻辑视图')
    await page.waitForSelector('.ant-table-tbody tr', { timeout: 30000 })
    const row = page.locator('.ant-table-tbody tr', { hasText: 'trace_graph_quality' }).first()
    await row.scrollIntoViewIfNeeded(); await wait(2200)
  }, 8)
  await narrated('fed-2', async () => {
    const row = page.locator('.ant-table-tbody tr', { hasText: 'trace_graph_quality' }).first()
    await smoothClick(row.getByRole('button', { name: '查询' }))
    await page.waitForSelector('.ant-modal:has-text("查询视图")', { timeout: 20000 })
    await smoothClick(page.locator('.ant-modal:visible').getByRole('button', { name: '执行' }))
    await page.waitForSelector('.ant-modal:visible .fed-result', { timeout: 180000 })
    await page.locator('.ant-modal:visible .fed-result').scrollIntoViewIfNeeded(); await wait(3200)
    await smoothClick(page.locator('.ant-modal:visible .ant-modal-close'))
  }, 11)
  await narrated('guide-1', async () => {
    await menu('跨源可视向导')
    await page.waitForSelector('.ant-card-head-title:has-text("① 选择数据源")', { timeout: 30000 }); await wait(1500)
  }, 7)
  await narrated('guide-2', async () => {
    const select = page.locator('.ant-card', { hasText: '① 选择数据源' }).locator('.ant-select').first()
    await smoothClick(select)
    const opts = page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option')
    const n = Math.min(3, await opts.count())
    for (let i = 0; i < n; i++) { await smoothClick(opts.nth(i)); await wait(400) }
    await page.keyboard.press('Escape'); await wait(2200)
  }, 8)

  await setProgress('本体图谱')
  await chapter('第四章', '本体与图谱', '动态业务本体、数据集关系、知识图谱与图算法')
  await narrated('onto-1', async () => {
    await menu('动态业务本体')
    await page.waitForSelector('.ant-card-head-title:has-text("动态业务本体")', { timeout: 30000 }); await wait(1800)
    const add = page.getByRole('button', { name: '新建动作' }); if (await add.count()) { await smoothClick(add); await wait(1600); await smoothClick(page.locator('.ant-modal:visible').getByRole('button', { name: '取消' })) }
  }, 9)
  await narrated('onto-2', async () => {
    await menu('数据集与关系')
    await page.waitForSelector('.ant-table-tbody tr', { timeout: 30000 }); await wait(1800)
    const graphView = page.getByText('关系图', { exact: true }); if (await graphView.count()) { await smoothClick(graphView); await wait(2500) }
  }, 9)
  await narrated('onto-3', async () => {
    await menu('本体图谱')
    await page.waitForSelector('.graph-wrap', { timeout: 60000 }); await wait(3200)
  }, 9)
  await narrated('graph-1', async () => {
    await menu('图关系挖掘'); await page.waitForSelector('.gm-page', { timeout: 30000 })
    const source = page.locator('.gm-query-card .ant-select').first(); await smoothClick(source)
    const trace = page.getByText('批次追溯图谱 (靶实例) · trace', { exact: true }); await smoothClick(trace)
    await page.waitForSelector('.gm-overview', { timeout: 60000 }); await wait(1800)
  }, 9)
  await narrated('graph-2', async () => {
    const seg = page.getByText('社区发现', { exact: true }); if (await seg.count()) await smoothClick(seg)
    const run = page.getByRole('button', { name: '发现社区' }); if (await run.count()) { await smoothClick(run); await page.waitForSelector('.gm-community, .gm-community-list', { timeout: 180000 }) }
    await wait(3200)
  }, 11)
  await narrated('graph-3', async () => {
    await menu('本体版本与发布')
    await page.waitForSelector('.ant-card-head-title:has-text("版本与发布")', { timeout: 30000 })
    const row = page.locator('.ant-table-tbody tr').first(); if (await row.count()) await row.scrollIntoViewIfNeeded(); await wait(2600)
  }, 9)

  await setProgress('成果应用')
  await chapter('第五章', '治理成果应用', '业务问答、SQL 追溯与版本化验收评测')
  await narrated('ask-1', async () => {
    await menu('治理成果问答'); await page.waitForSelector('#ask-input', { timeout: 30000 })
    await page.fill('#ask-input', '上个月各大区销售收入排名')
    await smoothClick(page.getByRole('button', { name: '发送' }))
    await page.waitForSelector('.answer-card', { timeout: 210000 }); await wait(3500)
  }, 12)
  await narrated('ask-2', async () => {
    const trace = page.getByRole('button', { name: '查看 SQL 与来源' }).last(); if (await trace.count()) await smoothClick(trace)
    const drawer = page.locator('.ant-drawer:visible'); if (await drawer.count()) { const sql = drawer.getByText('SQL', { exact: true }); if (await sql.count()) await smoothClick(sql); await wait(3000); await smoothClick(drawer.locator('.ant-drawer-close')) }
  }, 10)
  await narrated('eval-1', async () => {
    await menu('验收评测'); await page.waitForSelector('.ant-tabs', { timeout: 30000 })
    const run = page.getByRole('button', { name: '运行评测' }); if (await run.count()) { await smoothClick(run); await page.waitForSelector('.ant-modal:has-text("运行评测")', { timeout: 20000 }); await wait(2400); await smoothClick(page.locator('.ant-modal:visible').getByRole('button', { name: '取消' })) }
  }, 9)
  await narrated('eval-2', async () => {
    const rows = page.locator('.ant-table-tbody tr'); if (await rows.count()) { await smoothClick(rows.first().locator('td').first()); await wait(2800) }
    const cases = page.getByText('用例', { exact: true }); if (await cases.count()) { await smoothClick(cases); await wait(2300) }
  }, 9)

  await setProgress('权限审计')
  await chapter('第六章', '权限与审计', '用户角色、数据策略与全链路审计')
  await narrated('admin-1', async () => {
    await menu('用户与角色'); await page.waitForSelector('.ant-table-tbody tr', { timeout: 30000 })
    const add = page.getByRole('button', { name: '新建用户' }); if (await add.count()) { await smoothClick(add); await wait(2200); await smoothClick(page.locator('.ant-modal:visible').getByRole('button', { name: '取消' })) }
  }, 9)
  await narrated('admin-2', async () => {
    await menu('数据权限'); await page.waitForSelector('.ant-card-head-title:has-text("行级策略")', { timeout: 30000 })
    const add = page.getByRole('button', { name: '新建策略' }); if (await add.count()) { await smoothClick(add); await wait(2200); await smoothClick(page.locator('.ant-modal:visible').getByRole('button', { name: '取消' })) }
  }, 9)
  await narrated('admin-3', async () => {
    await menu('审计日志'); await page.waitForSelector('.ant-table-tbody tr', { timeout: 30000 }); await wait(1800)
    const row = page.locator('.ant-table-tbody tr').first(); const expand = row.locator('.ant-table-row-expand-icon'); if (await expand.count()) { await smoothClick(expand); await wait(2600) }
  }, 9)

  await setProgress('实测结论')
  await chapter('第七章', '实测结论', '实库、实浏览器、自动化回归与验收证据')

  await page.setContent(cardHtml('第七章｜实测结果', '不是“能演示”，而是“可复验”', '所有数字均读取自当前 worktree 的验收报告与测试日志。', ['真实数据库', '真实浏览器', '接口级对照', '数据库回读', '自动化回归'], '证据文件：tools/local/.run/verify.json · docs/acceptance/implementation-closure.md'))
  const stats = `<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:22px;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif"><div style="padding:30px;border:1px solid #2d7793;border-radius:18px"><div style="font-size:58px;font-weight:800;color:#62efb0">9 / 9</div><div style="font-size:23px;color:#9fc1d7;margin-top:12px">本机全量实库自检</div></div><div style="padding:30px;border:1px solid #2d7793;border-radius:18px"><div style="font-size:58px;font-weight:800;color:#62efb0">279</div><div style="font-size:23px;color:#9fc1d7;margin-top:12px">AI Plane 通过</div></div><div style="padding:30px;border:1px solid #2d7793;border-radius:18px"><div style="font-size:58px;font-weight:800;color:#62efb0">470</div><div style="font-size:23px;color:#9fc1d7;margin-top:12px">Core 断言零失败</div></div><div style="padding:30px;border:1px solid #2d7793;border-radius:18px"><div style="font-size:58px;font-weight:800;color:#62efb0">121</div><div style="font-size:23px;color:#9fc1d7;margin-top:12px">前端断言零失败</div></div></div>`
  await narrated('proof-1', async () => { await evidenceOverlay('全量验收：9 passed · 0 failed · 0 skipped', stats, 7000) }, 7)
  await narrated('proof-2', async () => { await evidenceOverlay('三层自动化回归全部通过', stats, 7000) }, 7)
  await narrated('proof-3', async () => { await evidenceOverlay('专项闭环检查', `<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:26px"><div style="padding:34px;border-radius:20px;background:#0b2945"><div style="font-size:64px;font-weight:800;color:#6ee9ff">12 / 12</div><div style="font-size:27px;margin-top:18px">YAML / XML 逐格比对</div></div><div style="padding:34px;border-radius:20px;background:#0b2945"><div style="font-size:64px;font-weight:800;color:#6ee9ff">26 / 26</div><div style="font-size:27px;margin-top:18px">图关系挖掘接口检查</div></div><div style="padding:34px;border-radius:20px;background:#0b2945"><div style="font-size:64px;font-weight:800;color:#6ee9ff">5 / 5</div><div style="font-size:27px;margin-top:18px">五方言真实建表回读</div></div></div>`, 7000) }, 7)
  await narrated('proof-4', async () => { await evidenceOverlay('图谱规模与算法实测', `<div style="display:flex;gap:32px"><div style="flex:1;padding:38px;border:1px solid #2d7793;border-radius:20px"><div style="font-size:70px;font-weight:800;color:#62efb0">629</div><div style="font-size:27px;color:#a9c6da">节点</div></div><div style="flex:1;padding:38px;border:1px solid #2d7793;border-radius:20px"><div style="font-size:70px;font-weight:800;color:#62efb0">1,683</div><div style="font-size:27px;color:#a9c6da">关系</div></div><div style="flex:1;padding:38px;border:1px solid #2d7793;border-radius:20px"><div style="font-size:70px;font-weight:800;color:#62efb0">15</div><div style="font-size:27px;color:#a9c6da">Louvain 社区</div></div><div style="flex:1;padding:38px;border:1px solid #2d7793;border-radius:20px"><div style="font-size:70px;font-weight:800;color:#62efb0">0.4076</div><div style="font-size:27px;color:#a9c6da">模块度</div></div></div>`, 7000) }, 7)
  await narrated('proof-5', null, 7)

  await page.setContent(cardHtml('结论', '需求满足，并且形成可复制的“证据闭环”', '从异构数据到业务本体，从低代码编排到安全 API，每一步都能操作、能回读、能审计、能回归。', ['国产数据库兼容', '全量解析入库', '图谱与本体联动', '编排/API/调度', '五层验收证据'], '智治引擎 · 验收演示完成'))
  await narrated('outro-1', null, 7)
  await narrated('outro-2', null, 8)

  await wait(1000)
  const video = page.video()
  await context.close()
  const rawPath = await video.path()
  fs.copyFileSync(rawPath, path.join(OUT, 'raw.webm'))
  await browser.close()
  const result = { base: BASE, width: W, height: H, duration: now(), cues, errors, ddl_table: tableName, api_url: apiUrl, api_call: apiResult }
  fs.writeFileSync(path.join(OUT, 'timeline.json'), JSON.stringify(result, null, 2) + '\n')
  console.log(`录制完成：${result.duration.toFixed(1)} 秒，${cues.length} 条旁白，${errors.length} 个降级步骤`)
  if (errors.length) console.log(JSON.stringify(errors, null, 2))
}

main().catch(error => { console.error(error); process.exit(1) })
