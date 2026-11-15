/* 图挖掘页 (指标 5 的 5-B1 交互式图视图 / 5-B2 社区着色与成员统计) 真浏览器走查 + 自动证据。
 *
 * 走查顺序与人工验收一致:
 *   登录 → 侧边栏「图关系挖掘」→ 切「社区发现」→ 上限 600 → 发现社区
 *   → 读社区列表的颜色/成员数/规模 → 读画布像素确认真的按社区着色
 *   → 画布上单击节点看属性面板 → 拖拽节点 → 滚轮缩放 (画布范围变化)
 *
 * 用法:
 *   node tools/e2e_graphmine_browser.cjs --base http://localhost:3110
 *   PLAYWRIGHT_DIR=/path/to/node_modules node tools/e2e_graphmine_browser.cjs
 */
const fs = require('fs')
const path = require('path')
const { chromium } = require(resolvePlaywright())

function resolvePlaywright() {
  const candidates = []
  if (process.env.PLAYWRIGHT_DIR) candidates.push(path.join(process.env.PLAYWRIGHT_DIR, 'playwright'))
  const root = path.resolve(__dirname, '..')
  const siblings = path.dirname(path.dirname(root))
  for (const name of fs.readdirSync(siblings)) {
    candidates.push(path.join(siblings, name, 'node_modules', 'playwright'))
  }
  for (const c of candidates) {
    try {
      if (fs.existsSync(c)) return c
    } catch (_) { /* ignore */ }
  }
  throw new Error('找不到 playwright, 请设置 PLAYWRIGHT_DIR 或 npm i playwright')
}

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name)
  return i > -1 ? process.argv[i + 1] : dflt
}

const BASE = arg('base', 'http://localhost:3110')
const USER = arg('user', 'admin')
const PASS = arg('password', 'demo123')
const LIMIT = Number(arg('limit', '2000'))
const OUT = path.resolve(__dirname, '..', 'docs', 'acceptance', 'evidence', 'closure')
const SHOTS = path.join(OUT, 'screenshots')

const steps = []
const consoleErrors = []
const pageErrors = []
const badResponses = []
let shot = 0

function record(name, ok, detail) {
  steps.push({ name, ok, detail: detail === undefined ? null : detail })
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (detail === undefined ? '' : ' :: ' + JSON.stringify(detail)))
}

const rgb = (css) => css.match(/\d+/g).slice(0, 3).map(Number)

/* 扫描画布像素: 取不透明像素最多的那张图层, 返回范围与颜色直方图 */
async function scan(page) {
  return page.evaluate(() => {
    const list = [...document.querySelectorAll('.gm-canvas canvas')]
    let best = null
    for (const c of list) {
      const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data
      let n = 0
      for (let p = 3; p < d.length; p += 16) if (d[p] > 60) n++
      if (!best || n > best.n) best = { n, w: c.width, h: c.height, d }
    }
    if (!best || !best.n) return { opaque: 0, bbox: null, colors: {}, width: best ? best.w : 0 }
    const { d, w, h } = best
    const colors = {}
    let minx = 1e9, miny = 1e9, maxx = -1, maxy = -1
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const p = (y * w + x) * 4
        if (d[p + 3] > 60) {
          if (x < minx) minx = x
          if (x > maxx) maxx = x
          if (y < miny) miny = y
          if (y > maxy) maxy = y
          const k = d[p] + ',' + d[p + 1] + ',' + d[p + 2]
          colors[k] = (colors[k] || 0) + 1
        }
      }
    }
    return { opaque: best.n, width: w, height: h, bbox: [minx, miny, maxx, maxy], colors }
  })
}

/* 找指定颜色的所有连通块 (节点是圆形, 一个块即一个节点), 返回按面积排序的中心点 */
async function blobs(page, [r, g, b]) {
  return page.evaluate(([r, g, b]) => {
    const list = [...document.querySelectorAll('.gm-canvas canvas')]
    let best = null
    for (const c of list) {
      const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data
      let n = 0
      for (let p = 0; p < d.length; p += 4) {
        if (d[p + 3] > 60 && Math.abs(d[p] - r) < 5 && Math.abs(d[p + 1] - g) < 5 && Math.abs(d[p + 2] - b) < 5) n++
      }
      if (!best || n > best.n) best = { n, w: c.width, h: c.height, d }
    }
    if (!best || !best.n) return { pixels: 0, components: [] }
    const { d, w, h } = best
    const seen = new Uint8Array(w * h)
    const hit = (x, y) => {
      const p = (y * w + x) * 4
      return d[p + 3] > 60 && Math.abs(d[p] - r) < 5 && Math.abs(d[p + 1] - g) < 5 && Math.abs(d[p + 2] - b) < 5
    }
    const components = []
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const i = y * w + x
        if (seen[i] || !hit(x, y)) continue
        let area = 0, sx = 0, sy = 0
        const stack = [i]
        seen[i] = 1
        while (stack.length) {
          const cur = stack.pop()
          const cx = cur % w
          const cy = (cur - cx) / w
          area++
          sx += cx
          sy += cy
          const nb = [[cx - 1, cy], [cx + 1, cy], [cx, cy - 1], [cx, cy + 1]]
          for (const [nx, ny] of nb) {
            if (nx < 0 || ny < 0 || nx >= w || ny >= h) continue
            const j = ny * w + nx
            if (!seen[j] && hit(nx, ny)) { seen[j] = 1; stack.push(j) }
          }
        }
        components.push({ area, cx: sx / area, cy: sy / area })
      }
    }
    components.sort((a, b2) => b2.area - a.area)
    return { pixels: best.n, w, h, components: components.slice(0, 60) }
  }, [r, g, b])
}

async function main() {
  fs.mkdirSync(SHOTS, { recursive: true })
  const browser = await chromium.launch({ headless: true })
  const ctx = await browser.newContext({ viewport: { width: 1680, height: 1200 }, locale: 'zh-CN' })
  const page = await ctx.newPage()
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()) })
  page.on('pageerror', (e) => pageErrors.push(String(e)))
  // 未登录时 App 会探测 /api/v1/me 得到 401, 这是预期行为, 不算页面缺陷
  page.on('response', (r) => {
    if (r.status() >= 400 && !r.url().endsWith('/api/v1/me')) {
      badResponses.push({ url: r.url(), status: r.status() })
    }
  })

  const snap = async (label) => {
    shot += 1
    const file = path.join(SHOTS, `${String(shot).padStart(2, '0')}-${label}.png`)
    await page.screenshot({ path: file, fullPage: true })
    return path.relative(path.resolve(__dirname, '..'), file)
  }

  // ---------------------------------------------------------------- 登录
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('#login-username', { timeout: 30000 })
  await page.fill('#login-username', USER)
  await page.fill('#login-password', PASS)
  await page.click('button:has-text("登录")')
  await page.waitForSelector('.ant-layout-sider', { timeout: 30000 })

  // ---------------------------------------------------------------- 侧边栏入口
  const menuItem = page.locator('.ant-menu-item:has-text("图关系挖掘")')
  await menuItem.first().scrollIntoViewIfNeeded()
  await menuItem.first().click()
  await page.waitForURL(/#\/graph-mine/, { timeout: 15000 })
  await page.waitForSelector('.page-title:has-text("图关系挖掘")', { timeout: 15000 })
  record('route.graphmine', page.url().includes('#/graph-mine'), { url: page.url() })
  await page.waitForSelector('.gm-overview .ant-tag', { timeout: 30000 })
  record('overview.loaded', (await page.locator('.gm-overview .ant-tag').count()) >= 2,
         { tags: (await page.locator('.gm-overview .ant-tag').allInnerTexts()).map((t) => t.trim()) })

  // ---------------------------------------------------------------- 社区发现
  await page.locator('.gm-modes .ant-segmented-item:has-text("社区发现")').click()
  await page.waitForSelector('button:has-text("发现社区")', { timeout: 10000 })
  const limitInput = page.locator('.gm-query-card .ant-input-number-input').first()
  await limitInput.fill(String(LIMIT))
  await limitInput.press('Enter')
  await page.waitForTimeout(300)

  await page.click('button:has-text("发现社区")')
  await page.waitForSelector('.gm-community', { timeout: 120000 })
  await page.waitForTimeout(2500)

  const communities = await page.$$eval('.gm-community', (els) => els.map((e) => {
    const head = e.querySelector('.gm-community-head')
    return {
      title: head.innerText.replace(/\s+/g, ' ').trim(),
      color: getComputedStyle(head.querySelector('.gm-node-dot')).backgroundColor,
      size: Number((head.querySelector('span.ant-typography')?.innerText || '0').replace(/\D+/g, '')),
      labels: [...e.querySelectorAll('.gm-community-labels .ant-tag')].map((t) => t.innerText.trim()),
      members: [...e.querySelectorAll('.gm-member')].map((x) => x.innerText.trim()),
    }
  }))
  const metaTags = (await page.locator('.gm-result-meta .ant-tag').allInnerTexts()).map((t) => t.trim())
  const canvasHead = (await page.locator('.gm-canvas-card').innerText()).replace(/\s+/g, ' ')
  const legend = await page.$$eval('.gm-legend-item', (els) => els.map((e) => ({
    text: e.innerText.trim(),
    color: e.querySelector('.gm-node-dot') ? getComputedStyle(e.querySelector('.gm-node-dot')).backgroundColor : null,
  })))

  const distinct = new Set(communities.map((c) => c.color))
  const sizesSum = communities.reduce((a, c) => a + c.size, 0)
  const graphTotal = Number((canvasHead.match(/全图 (\d+) 节点/) || [])[1] || 0)
  const scopeMatch = canvasHead.match(/(?:本次参与|全量参与) (\d+) 节点 \/ (\d+) 边/)
  const scanned = Number(scopeMatch ? scopeMatch[1] : 0)
  record('community.list_rendered', communities.length >= 2 && sizesSum === scanned && scanned >= 500,
         { communities: communities.length, sizes_sum: sizesSum, scanned, graph_total: graphTotal,
           sizes: communities.map((c) => c.size) })
  record('community.meta_disclosed',
         metaTags.some((t) => t.includes(String(communities.length) + ' 个社区')) &&
         metaTags.some((t) => t.startsWith('模块度')) &&
         graphTotal === 629 && scanned === graphTotal && canvasHead.includes('全量参与'),
         { tags: metaTags, graph_total: graphTotal, scanned,
           scope: canvasHead.slice(canvasHead.indexOf('全图'), canvasHead.indexOf('画布只呈现')) })
  record('community.color_per_community', distinct.size === communities.length,
         { distinct: distinct.size, communities: communities.length, colors: [...distinct].slice(0, 6) })
  record('community.member_counts',
         communities.every((c) => c.members.length > 0 && c.members.length <= 8) &&
         communities[0].members.length === 8,
         { first: communities[0].title, members_shown: communities[0].members.length,
           sample: communities[0].members.slice(0, 3),
           label_chips: communities[0].labels })
  record('community.legend_colored',
         legend.filter((l) => l.color).length === Math.min(8, communities.length) &&
         new Set(legend.filter((l) => l.color).map((l) => l.color)).size === legend.filter((l) => l.color).length &&
         legend[legend.length - 1].text.includes('个社区'),
         { legend })
  record('shot.communities', true, { file: await snap('graphmine-communities') })

  // ---------------------------------------------------------------- 画布真的按社区着色
  let canvas = await scan(page)
  const wanted = new Set([...distinct].map((c) => rgb(c).join(',')))
  const painted = Object.entries(canvas.colors)
    .map(([k, n]) => ({ rgb: k.split(',').map(Number), n }))
    .filter((c) => wanted.has(c.rgb.join(',')) && c.n >= 30)
  record('canvas.painted_communities',
         canvas.opaque > 20000 && painted.length >= Math.min(10, communities.length),
         { opaque_pixels: canvas.opaque, painted_colors: painted.length,
           communities: communities.length,
           pixels_per_color: painted.map((p) => p.n),
           canvas: [canvas.width, canvas.height], bbox: canvas.bbox })

  // ---------------------------------------------------------------- 单击节点看属性
  const best = [...painted].sort((a, b) => a.n - b.n)[0] || null
  const rect = await page.locator('.gm-canvas').boundingBox()
  const scale = rect.width / canvas.width
  let clickedNode = null
  if (best) {
    const found = await blobs(page, best.rgb)
    const node = found.components.find((c) => c.area >= 100 && c.area <= 4000) || found.components[0]
    if (node) {
      const x = rect.x + node.cx * scale
      const y = rect.y + node.cy * scale
      await page.mouse.click(x, y)
      await page.waitForTimeout(600)
      const selected = await page.locator('.gm-selected').count()
      const name = selected ? (await page.locator('.gm-selected-head b').innerText()).trim() : null
      const props = selected ? await page.locator('.gm-selected .gm-prop').count() : 0
      const propPairs = selected
        ? await page.$$eval('.gm-selected .gm-prop', (els) => els.slice(0, 5).map((e) => e.innerText.replace(/\s+/g, ' ').trim()))
        : []
      clickedNode = { x, y, color: best.rgb.join(','), area: node.area }
      record('canvas.click_node_shows_props', selected > 0 && props >= 3 && !!name,
             { node: clickedNode, name, props, sample: propPairs })
      record('shot.selected', true, { file: await snap('graphmine-node-selected') })
    } else {
      record('canvas.click_node_shows_props', false, { reason: '没有找到可点的节点连通块', found })
    }
  } else {
    record('canvas.click_node_shows_props', false, { reason: '画布上没有社区颜色像素' })
  }

  // ---------------------------------------------------------------- 拖拽节点
  if (clickedNode) {
    const before = await blobs(page, best.rgb)
    const src = before.components
      .map((c) => ({ ...c, d: Math.hypot(c.cx * scale + rect.x - clickedNode.x, c.cy * scale + rect.y - clickedNode.y) }))
      .sort((a, b) => a.d - b.d)[0]
    const dropX = clickedNode.x + 120
    const dropY = clickedNode.y + 70
    await page.mouse.move(clickedNode.x, clickedNode.y)
    await page.mouse.down()
    await page.mouse.move(dropX, dropY, { steps: 12 })
    await page.mouse.up()
    await page.waitForTimeout(900)
    const after = await blobs(page, best.rgb)
    const moved = after.components
      .map((c) => ({ ...c, d: Math.hypot(c.cx * scale + rect.x - dropX, c.cy * scale + rect.y - dropY) }))
      .sort((a, b) => a.d - b.d)[0]
    record('canvas.drag_node_moves',
           !!src && !!moved && moved.d < 45 &&
           Math.hypot(moved.cx - src.cx, moved.cy - src.cy) * scale > 40,
           { from: src ? [Math.round(src.cx * scale), Math.round(src.cy * scale)] : null,
             to: moved ? [Math.round(moved.cx * scale), Math.round(moved.cy * scale)] : null,
             distance_to_drop_px: moved ? Math.round(moved.d) : null,
             moved_px: src && moved ? Math.round(Math.hypot(moved.cx - src.cx, moved.cy - src.cy) * scale) : null })
    record('shot.dragged', true, { file: await snap('graphmine-node-dragged') })
  }

  // ---------------------------------------------------------------- 滚轮缩放
  const width0 = canvas.bbox[2] - canvas.bbox[0]
  const height0 = canvas.bbox[3] - canvas.bbox[1]
  await page.mouse.move(rect.x + rect.width / 2, rect.y + rect.height / 2)
  await page.mouse.wheel(0, -420)
  await page.waitForTimeout(900)
  const zoomed = await scan(page)
  const width1 = zoomed.bbox[2] - zoomed.bbox[0]
  const height1 = zoomed.bbox[3] - zoomed.bbox[1]
  record('canvas.wheel_zoom_changes_view',
         Math.abs(width1 / width0 - 1) > 0.05 || Math.abs(height1 / height0 - 1) > 0.05,
         { before: [width0, height0], after: [width1, height1],
           ratio: Number((width1 / width0).toFixed(3)) })
  record('shot.zoomed', true, { file: await snap('graphmine-zoomed') })

  // ---------------------------------------------------------------- 前端状态交叉核对
  const appDb = await page.evaluate(() => {
    try {
      const kw = cljs.core.keyword, get = cljs.core.get, pr = cljs.core.pr_str
      const gm = get(re_frame.db.app_db.state, kw('graphmine'))
      const com = get(gm, kw('communities'))
      return {
        mode: pr(get(gm, kw('mode'))),
        scanned_nodes: get(com, kw('scanned_nodes')),
        graph_nodes: get(com, kw('graph_nodes')),
        sampled: get(com, kw('sampled')),
        scope_limit: get(com, kw('scope_limit')),
        assignment: cljs.core.count(get(gm, kw('assignment'))),
        canvas_nodes: cljs.core.count(cljs.core.get(get(gm, kw('graph')), kw('nodes'))),
        selected: pr(cljs.core.some_QMARK_(get(gm, kw('selected')))),
      }
    } catch (e) { return { error: String(e) } }
  })
  record('frontend.state_matches',
         appDb.mode === '"communities"' && appDb.scanned_nodes === graphTotal &&
         appDb.assignment === graphTotal && appDb.canvas_nodes === graphTotal &&
         appDb.sampled === false && appDb.selected === 'true',
         appDb)

  // 资源加载失败由 badResponses 逐条核对 (已排除 /me 的 401), 这里只看 JS 运行期报错
  const runtimeErrors = consoleErrors.filter((t) => !/Failed to load resource/.test(t))
  record('console.clean', runtimeErrors.length === 0 && pageErrors.length === 0 &&
         badResponses.length === 0,
         { console: runtimeErrors.slice(0, 3), page: pageErrors.slice(0, 3),
           bad_responses: badResponses.slice(0, 3),
           note: '未登录探测 /api/v1/me 的 401 已排除' })

  await browser.close()
  const evidence = {
    verified_at: new Date().toISOString(),
    base: BASE,
    page: BASE + '/#/graph-mine (侧边栏「图关系挖掘」真实点击)',
    method: 'Playwright 无头 Chromium (1680×1200) 真实鼠标点击/拖拽/滚轮 + 画布像素直方图 + DOM 与 re-frame app-db 交叉核对',
    scope: { datasource: 'kg', limit: LIMIT, scanned, graph_total: graphTotal,
             full_graph: scanned === graphTotal, communities: communities.length,
             sizes: communities.map((c) => c.size), distinct_colors: distinct.size,
             canvas: [canvas.width, canvas.height], painted_pixels: canvas.opaque },
    steps,
    screenshots: steps.filter((s) => s.name.startsWith('shot.')).map((s) => s.detail.file),
    all_passed: steps.every((s) => s.ok),
  }
  const file = path.join(OUT, 'graphmine-browser.json')
  fs.writeFileSync(file, JSON.stringify(evidence, null, 2))
  console.log(`\n证据已写入 ${path.relative(process.cwd(), file)} (${steps.length} 项检查, all_passed=${evidence.all_passed})`)
  if (!evidence.all_passed) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
