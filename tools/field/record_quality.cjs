// Record authenticated Chrome page operations and retain the responses those clicks produced.
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const {pathToFileURL} = require('node:url')
const {execFileSync} = require('node:child_process')
const os = require('node:os')
const {chromium} = process.env.PLAYWRIGHT_DIR ? require(path.join(process.env.PLAYWRIGHT_DIR,'playwright-core')) : require('playwright')
const [base, scenes, mode, output] = process.argv.slice(2)
const read = name => JSON.parse(fs.readFileSync(path.join(scenes,name+'.json'),'utf8'))
const fixture = read('fixture')
const size = {width:1600,height:960}
const types = ['source','quality','derive','deduplicate','output']
const labels = ['数据源','质量规则','字段转换','去重','输出']
const wait = ms => new Promise(resolve=>setTimeout(resolve,ms))
const expression = 'UPPER(TRIM(batch_raw)) AS batch_key\nCAST(thickness_um AS DECIMAL(12,3)) / 1000 AS thickness_mm'
const rule = "batch_raw IS NOT NULL AND TRIM(batch_raw) <> '' AND score BETWEEN 60 AND 100"

async function response(page, predicate, click) {
  const [r] = await Promise.all([page.waitForResponse(r => r.request().method() === 'POST' && predicate(r.url()),{timeout:320000}),click()])
  const j = await r.json()
  if (!r.ok()) throw Error(r.status()+' '+JSON.stringify(j.error)+' '+new URL(r.url()).pathname)
  return j
}
function records(j) {
  assert.equal(j.truncated,false)
  const fields = j.columns.map(c => c.name || c)
  assert.equal(j.row_count,j.rows.length)
  return j.rows.map(r=>Object.fromEntries(fields.map((c,i)=>[c,r[i]]))).sort((a,b)=>a.sample_id-b.sample_id)
}

async function preview(page,id) {
  const j = await response(page,url=>url.endsWith(id ? '/pipelines/'+id+'/run' : '/pipelines/0/preview'),()=>page.locator('.pl-toolbar button',{hasText:id ? '运行已存版本' : '试算'}).click())
  await page.locator('.pl-preview-body .ant-table').scrollIntoViewIfNeeded()
  if (id) {
    assert.equal(j.pipeline_id,id)
    assert.equal(j.revision,1)
    await page.getByText('已执行修订 1',{exact:true}).waitFor()
  }
  return {rows:records(j),receipt:{pipeline_id:j.pipeline_id,revision:j.revision,elapsed_ms:j.elapsed_ms,
    row_count:j.row_count,truncated:j.truncated,sql:j.sql}}
}

async function canvas(page,cue) {
  await page.goto(base+'/#/pipelines')
  await page.locator('.pl-side-head button',{hasText:'新建'}).click()
  const tag = Date.now().toString().slice(-8)
  const name = '纸板来料质检 · '+tag
  await page.locator('.pl-name').fill(name)
  await page.locator('.pl-code').fill('qc_flow_'+tag)
  const plane = page.locator('.pl-plane')
  assert.equal(await page.locator('.pl-node').count(),0)
  cue('从空画布拖入五个节点。')
  for (const [i,label] of labels.entries()) {
    const box = await plane.boundingBox()
    await page.locator('.pl-palette-item',{hasText:label}).dragTo(plane,{targetPosition:{x:Math.round(box.width*(.04+i*.19)),y:Math.round(box.height*.32)}})
    await page.locator('.pl-node-'+types[i]).waitFor()
    await wait(620)
  }
  cue('依次连接五个节点。')
  for(let i=1;i<types.length;i++) {
    await page.locator('.pl-node-'+types[i-1]+' .pl-port-out').click()
    await page.locator('.pl-node-'+types[i]+' .pl-port-in').click()
    await wait(470)
  }
  assert.equal(await page.locator('.pl-edge').count(),4)
  await page.locator('.pl-node-source').click()
  await page.locator('.pl-inspector .pl-node-id').filter({hasText:'· source'}).waitFor()
  await page.locator('.pl-inspector .ant-select').first().click()
  await page.locator('.pl-inspector input[role=combobox]').first().fill('sprint_volume')
  await page.getByText('现场赛容量样本 · sprint_volume',{exact:true}).last().click()
  await page.getByPlaceholder('public / dbo / SYSDBA').fill('field_bench')
  await page.getByPlaceholder('表名, 如 sales_order').fill(fixture.table)
  await wait(2000)
  await page.locator('.pl-node-quality').click()
  await page.locator('.pl-inspector .pl-node-id').filter({hasText:'· quality'}).waitFor()
  await page.locator('.pl-inspector textarea').fill(rule)
  cue('批号不能为空或全是空格，得分要在六十到一百分之间，含两个边界。')
  await wait(6400)
  await page.locator('.pl-node-derive').click()
  await page.locator('.pl-inspector .pl-node-id').filter({hasText:'· derive'}).waitFor()
  await page.locator('.pl-inspector textarea').fill(expression)
  cue('批号去空格、转大写，保留前导零。厚度从文本微米换算成数值毫米。')
  await wait(6700)
  await page.locator('.pl-node-deduplicate').click()
  await page.locator('.pl-inspector .pl-node-id').filter({hasText:'· deduplicate'}).waitFor()
  await page.getByPlaceholder('person_id').fill('batch_key')
  await page.getByPlaceholder('updated_at DESC').fill('revision DESC\nsample_id DESC')
  cue('同一批号保留最新合格修订。修订号相同，就取记录号较大的一条。')
  await wait(6500)
  const trial = await preview(page,0)
  assert.equal(trial.rows.length,5)
  cue('首次试算返回五条。保存后，重新打开同一版编排，再执行一次。')
  await wait(4900)
  await page.getByRole('button',{name:'关闭',exact:true}).last().click()
  const saved = await response(page,u=>u.endsWith('/api/v1/pipelines'),()=>page.locator('.pl-toolbar button',{hasText:'保存'}).click())
  assert.equal(saved.revision,1)
  await page.reload()
  const pending = page.waitForResponse(r=>r.url().endsWith('/pipelines/'+saved.id) && r.request().method()==='GET')
  await page.locator('.pl-side-item',{hasText:name}).click()
  const reopenedGraph = await (await pending).json()
  assert.deepEqual(reopenedGraph.graph,saved.graph)
  assert.equal(reopenedGraph.revision,saved.revision)
  const reopened = await preview(page,saved.id)
  assert.deepEqual(reopened.rows,trial.rows)
  await wait(4300)
  return {pipeline:{id:saved.id,revision:saved.revision,name,code:saved.code,graph:saved.graph},trial:trial.rows,reopened:reopened.rows,trial_receipt:trial.receipt,saved_run_receipt:reopened.receipt}
}

async function govern(page,cue) {
  const {pipeline} = read('canvas').checks
  await page.goto(base+'/#/pipelines')
  await page.locator('.pl-side-item',{hasText:pipeline.name}).click()
  await page.getByRole('link',{name:'追溯已保存的编排与规则记录'}).click()
  const result = {decision_column:'rule_decision'}
  for (const [type,caption] of [
    ['quality','逐条复核质量规则。十三条来料记录中，五条因批号或得分被剔除。'],
    ['derive','八条合格记录完成转换。一千二百五十微米，换算成一点二五毫米。'],
    ['deduplicate','两个批号有多条合格修订。按设定的顺序，剔除三条旧记录。']]) {
    const node = pipeline.graph.nodes.find(n=>n.type===type)
    const j = await response(page,u=>u.endsWith('/records'),()=>page.getByRole('button',{name:'查看记录 '+node.id,exact:true}).click())
    assert.equal(j.decision,type!=='derive')
    result[type] = records(j)
    await page.locator('.lt-result').scrollIntoViewIfNeeded()
    cue(caption)
    await wait(6700)
  }
  return result
}

async function profile(page,cue) {
  const result = {}
  for (const table of [fixture.table,fixture.large]) {
    await page.goto(base+'/#/sources')
    await page.reload()
    await page.getByRole('link',{name:'现场赛容量样本',exact:true}).click()
    await page.locator('#table-search').fill(table)
    await page.locator('.ds-tables tr',{hasText:table}).click()
    const tab = page.getByRole('tab',{name:'全量数据画像'})
    await page.locator('.ant-card-head-title code').filter({hasText:'field_bench.'+table}).waitFor()
    await page.getByRole('tab',{name:table===fixture.large ? '字段 (4)' : '字段 (6)',exact:true}).waitFor()
    await tab.waitFor()
    if (table===fixture.large) { cue('换到两千万行容量表，用相同的页面入口发起全量统计。'); await wait(4700) }
    const data = await response(page,u=>/\/tables\/\d+\/profile$/.test(u),()=>tab.click())
    assert.equal(data.table,table)
    assert.equal(data.scope,'full_table')
    await page.getByText(/全表统计完成/).scrollIntoViewIfNeeded()
    cue(table===fixture.table?'对原始质检表做全量画像。逐列查看空值、去重值、范围和高频值。':'容量表完成两千万行、四列统计。接下来用独立数据库连接核对两张表。')
    result[table] = data
    await wait(7200)
  }
  return result
}
async function recordSql(browser) {
  execFileSync(process.env.PYTHON || 'python3',[path.join(__dirname,'quality_report.py'),output])
  const ctx = await browser.newContext({viewport:size,locale:'zh-CN'})
  const frames = fs.mkdtempSync(path.join(os.tmpdir(),'qc-sql-frames-'))
  try {
    const page = await ctx.newPage()
    await page.goto(pathToFileURL(path.join(output,'独立核对.html')).href)
    await page.getByRole('heading',{name:'13 条输入 → 8 条通过质量规则 → 5 条保留'}).waitFor()
    await page.evaluate(()=>document.fonts.ready)
    const shots = [], cues = []
    // Capture the rendered report on a clock. Static file pages can omit compositor frames.
    async function capture() {
      const data = await page.screenshot({type:'png'})
      const at = performance.now()
      if (shots.length && data.equals(shots[shots.length-1].data)) return
      const file = 'frame-'+shots.length+'.png'
      fs.writeFileSync(path.join(frames,file),data)
      shots.push({at,file,data})
    }
    await capture()
    const start = shots[0].at
    const mark = text=>cues.push({ms:Math.round(performance.now()-start),text})
    async function show(ms) {
      const until = performance.now()+ms
      while(performance.now()<until) {await wait(100); await capture()}
    }
    await show(350)
    mark('独立数据库查询逐条核对了质检判定和毫米值。源表前后十三条记录完全一致。')
    await show(7700)
    await page.mouse.wheel(0,740)
    await show(500)
    await page.getByRole('heading',{name:'两张关系表的独立核对'}).evaluate(el=>el.scrollIntoView({block:'start'}))
    await capture()
    mark('两张表共十个字段。空值、去重、范围和前五个高频值，都与页面结果一致。')
    await show(7800)
    const end = performance.now()
    assert(shots.length>1)
    const listing = shots.flatMap((shot,i)=>["file '"+shot.file+"'",'duration '+(((shots[i+1]?.at ?? end)-shot.at)/1000).toFixed(4)])
    listing.push("file '"+shots[shots.length-1].file+"'")
    fs.writeFileSync(path.join(frames,'frames.txt'),listing.join('\n')+'\n')
    execFileSync('ffmpeg',['-y','-nostdin','-v','error','-f','concat','-safe','0','-i',path.join(frames,'frames.txt'),
      '-vf','fps=25','-c:v','libvpx-vp9','-deadline','realtime','-cpu-used','6','-crf','22','-b:v','0','-pix_fmt','yuv420p',path.join(scenes,'sql.webm')])
    fs.writeFileSync(path.join(scenes,'sql.json'),JSON.stringify({run:fixture.run,chapter:'sql',cues,
      checks:{source:'独立核对.html',captured_states:shots.length,rows:await page.locator('tbody tr').count()}},null,2)+'\n')
  } finally {await ctx.close();fs.rmSync(frames,{recursive:true,force:true})}
}

async function checkDraft(browser) {
  const ctx = await browser.newContext({viewport:size,locale:'zh-CN'})
  const login = await ctx.request.post(base+'/api/v1/auth/login',{data:{username:'admin',password:process.env.FIELD_APP_PASSWORD}})
  assert(login.ok())
  const page = await ctx.newPage()
  const saved = read('canvas').checks
  await page.goto(base+'/#/pipelines')
  await page.locator('.pl-side-item',{hasText:saved.pipeline.name}).click()
  await page.locator('.pl-node-quality').click()
  await page.locator('.pl-inspector .pl-node-id').filter({hasText:'· quality'}).waitFor()
  await page.locator('.pl-inspector textarea').fill('score = 100')
  const trial = await preview(page,0)
  assert.deepEqual(trial.rows.map(r=>r.sample_id),[11])
  await page.getByRole('button',{name:'关闭',exact:true}).last().click()
  const persisted = await preview(page,saved.pipeline.id)
  assert.deepEqual(persisted.rows,saved.reopened)
  const p = await (await ctx.request.get(base+'/api/v1/pipelines/'+saved.pipeline.id)).json()
  assert.deepEqual(p.graph,saved.pipeline.graph)
  assert.equal(p.revision,persisted.receipt.revision)
  fs.mkdirSync(output,{recursive:true})
  fs.writeFileSync(path.join(output,'草稿与已存版本核对.json'),JSON.stringify({run:fixture.run,
    pipeline_id:p.id,revision:p.revision,draft_rule:'score = 100',draft:trial,saved:persisted,persisted_graph_unchanged:true},null,2)+'\n')
  await ctx.close()
}

async function main() {
  const browser = await chromium.launch({channel:process.env.FIELD_BROWSER_CHANNEL || 'chrome'})
  try {
    if (mode==='draft') return await checkDraft(browser)
    if (mode==='sql') return await recordSql(browser)
    for (const [name,record] of [['canvas',canvas],['govern',govern],['profile',profile]]) {
      const ctx = await browser.newContext({viewport:size,locale:'zh-CN',recordVideo:{dir:scenes,size}})
      const resp = await ctx.request.post(base+'/api/v1/auth/login',{data:{username:'admin',password:process.env.FIELD_APP_PASSWORD}})
      assert(resp.ok(),'本地登录失败')
      const t = performance.now(), cues=[]
      const page = await ctx.newPage()
      try {
        const checks = await record(page,text=>cues.push({ms:Math.round(performance.now()-t),text}))
        const video = page.video()
        await ctx.close()
        await video.saveAs(path.join(scenes,name+'.webm'))
        await video.delete()
        fs.writeFileSync(path.join(scenes,name+'.json'),JSON.stringify({run:fixture.run,chapter:name,cues,checks},null,2)+'\n')
        console.log(name+' 页面完成')
      } catch(e) {
        console.error(name, page.url(), e.message)
        await page.screenshot({path:path.join(scenes,name+'-failure.png')}).catch(()=>{})
        throw e
      }
    }
  } finally { await browser.close() }
}
main().catch(e=>{console.error(e);process.exitCode=1})
