const {selectVisibleOption} = require('./select_visible_option.cjs')
// Run on the Mac isolated lab. Each case creates a fresh table or graph schema through the real UI.
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const { chromium } = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core')) : require('playwright')

const [base, out, ...options] = process.argv.slice(2)
const record = options.includes('--record')
const root = path.resolve(__dirname, '../..')
const cases = [
  ['eam', 'PostgreSQL', 'intent', 'public'], ['wms', 'MySQL', 'intent', 'zz'],
  ['lims_ddl', '达梦 DM8', 'intent', 'SYSDBA'], ['srm', '金仓 KingbaseES', 'intent', 'PUBLIC'],
  ['eam', 'PostgreSQL', 'csv', 'public'], ['eam', 'PostgreSQL', 'json', 'public'],
  ['trace', 'Neo4j', 'graph', '']
]
const need = '给纸板来料质检建一张表，只要三个字段。批号 batch_no 是唯一的主键，用长度 16 的字符串保留前导零。检验日期 inspected_on 必填，只记日期。费用 fee 可为空，用十进制定点数，总精度 9、小数 4 位。'
const hold = ms => new Promise(resolve => setTimeout(resolve, ms))
const escape = s => String(s).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')
const stamp = ms => new Date(Math.max(0, Math.round(ms))).toISOString().slice(11, 23).replace('.', ',')

function evidencePage(rows) {
  const relational = rows.filter(r => r.mode !== 'graph')
  const graph = rows.find(r => r.mode === 'graph')
  const esc = escape
  return `<!doctype html><html lang="zh"><meta charset="utf-8"><title>建表独立回读验收</title>
<style>body{max-width:1250px;margin:34px auto;padding:0 30px;font:19px/1.55 system-ui;color:#152f3d;background:#f8fafb}h1{font-size:32px}h2{font-size:23px;margin:22px 0 8px}table{border-collapse:collapse;width:100%;background:white}th,td{text-align:left;padding:9px;border-bottom:1px solid #d3dfe2}th{background:#e6eff1}code,small{font-size:15px}p{margin:7px 0}b{color:#00665c}</style>
<h1>Mac 建模与建表 · 独立数据库回读</h1>
<p>下表来自单独建立的 JDBC 连接。每张新表写入三行纸板来料样本，逐值读取后回滚，再次连接核对空表。</p>
<table><thead><tr><th>输入与目标库</th><th>实际表</th><th>实际主键</th><th>批号类型</th><th>费用类型</th><th>回滚后行数</th></tr></thead><tbody>${relational.map(r => {const d=r.database;return `<tr><td>${esc(r.mode==='intent'?'自然语言':r.mode.toUpperCase())} · ${esc(r.target)}</td><td><code>${esc(d.schema+'.'+d.table)}</code></td><td>${esc(d.primary_key.join(','))}</td><td>${esc(d.columns.batch_no.type)}</td><td>${esc(d.columns.fee.type)}</td><td>${d.rows_after_rollback}</td></tr>`}).join('')}</tbody></table>
${relational.length ? '<h2>事务内实际读回</h2><p>'+relational[0].database.transaction_rows.map(row=>row.map(esc).join('　')).join('　｜　')+'</p>' : ''}
${graph ? `<h2>Neo4j · 独立 Bolt 连接</h2><p>库内约束 <code>${esc(graph.database.constraints[0].name)}</code>，关系索引 <code>${esc(graph.database.relationship_indexes[0].name)}</code>。</p><p>读回批号 <b>${esc(graph.database.relationship_readback.batch)}</b>、站点 ${esc(graph.database.relationship_readback.station)}、得分 ${graph.database.relationship_readback.score}。重复批号被数据库拒绝，错误码 <code>${esc(graph.database.duplicate_error)}</code>。</p>` : ''}</html>`
}

async function main() {
  assert.ok(out && process.env.FIELD_APP_PASSWORD, '需传入站点、输出目录并设置 FIELD_APP_PASSWORD')
  fs.mkdirSync(out, { recursive: true })
  const tag = randomBytes(4).toString('hex')
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'model-evidence-'))
  const size = { width: 1600, height: 960 }
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const rows = [], cues = []
  try {
    const ctx = await browser.newContext({ viewport: size, locale: 'zh-CN',
      ...(record ? { recordVideo: { dir: tmp, size } } : {}) })
    const login = await ctx.request.post(base + '/api/v1/auth/login', { data: {
      username: 'admin', password: process.env.FIELD_APP_PASSWORD } })
    assert.ok(login.ok(), '登录失败')
    const ds = await (await ctx.request.get(base + '/api/v1/datasources')).json()
    const start = performance.now()
    const page = await ctx.newPage()
    const video = page.video()
    page.setDefaultTimeout(20000)
    const scene = async (text, ms = 1800) => {
      if (record) { cues.push({ time: performance.now() - start, text }); await hold(ms) }
    }
    async function action(suffix, btn) {
      const [resp] = await Promise.all([page.waitForResponse(r => r.url().endsWith('/ddl/'+suffix) &&
        r.request().method() === 'POST', {timeout: 190000}), btn.click()])
      const data = await resp.json()
      assert.ok(resp.ok(), suffix + ' HTTP ' + resp.status() + ' ' + (data.error?.message || ''))
      return data
    }
    await page.goto(base + '/#/ddl')
    for (const [code, target, mode, schema] of cases) {
      if (process.env.FIELD_MODEL_CASES && !process.env.FIELD_MODEL_CASES.split(',').includes(code+'/'+mode)) continue
      const dsName = ds.items.find(d => d.code === code).name
      const table = 'qc_' + mode + '_' + tag
      const rel = 'QC_AT_' + tag.toUpperCase()
      const graph = mode === 'graph', sample = !graph && mode !== 'intent'
      console.log(target, mode, table)
      await page.locator('.ant-select').first().click()
      await selectVisibleOption(page,dsName)
      await page.locator('.ant-segmented-item').filter({hasText: sample ? '数据样本' : '自然语言描述'}).click()
      await page.getByPlaceholder('batch_release', {exact:true}).fill(table)
      await page.getByPlaceholder('public', {exact:true}).fill(schema)
      const intent = graph ? `在 Neo4j 建纸板质检批次节点，标签必须是 ${table}，节点唯一业务主键是 batch_no（字符串，长度16）。从这个标签到 QcStation 站点标签的关系类型必须是 ${rel}，关系有属性 score。为 score 建关系属性索引。只输出这个批次节点的模型，并包含上述关系定义。` : need
      if (sample) {
        await page.getByLabel('选择样本文件').setInputFiles(path.join(__dirname, 'fixtures', '纸板来料建表.'+mode))
        await page.getByText('纸板来料建表.'+mode+' · 3 行样本 · 4 列').waitFor()
      } else { await page.getByLabel('建表需求').fill(intent) }
      await scene(sample ? '选择 '+mode.toUpperCase()+' 样本。三行中包含前导零、日期、四位小数和空费用。' : target+' · 输入纸板质检'+(graph?'节点、关系和业务唯一键。':'字段、主键和精度要求。'))
      const draft = await action('draft', page.getByRole('button',{name:'生成建表语句'}))
      assert.equal(draft.ir.table, table)
      assert.equal(draft.meta.source, sample ? 'sample' : 'intent')
      if (!sample) assert.ok(draft.meta.model)
      if (graph) {
        assert.ok(draft.ir.relationships.some(r => r.from_label===table && r.to_label==='QcStation' && r.type===rel && r.properties.includes('score')))
        assert.ok(draft.ir.columns.some(c=>c.name==='batch_no' && c.pk))
      } else {
        const expected = (sample ? ['batch_id'] : []).concat(['batch_no','inspected_on','fee'])
        assert.deepEqual(draft.ir.columns.map(c=>c.name).sort(), [...expected].sort())
        const fee = draft.ir.columns.find(c=>c.name==='fee')
        assert.equal(fee.precision,9); assert.equal(fee.scale,4)
      }
      await page.locator('.ddl-statements').scrollIntoViewIfNeeded()
      await scene(sample ? '按样本推断字段并编译 DDL。' : '查看本次模型生成的逻辑结构和 '+target+' 语句。')
      const run = page.getByRole('button',{name:'确认执行',exact:true})
      assert.ok(await run.isDisabled())
      const preview = await action('apply', page.getByRole('button',{name:'预检 (dry-run)',exact:true}))
      assert.equal(preview.executed,0); assert.deepEqual(preview.statements,draft.ddl)
      await page.locator('.ddl-preview').scrollIntoViewIfNeeded()
      await scene('预检查到 '+preview.statements.length+' 条语句，此时执行数为零。',1100)
      await run.click()
      await scene('确认目标库和表名后执行。',850)
      const applied = await action('apply', page.getByRole('button',{name:'执行',exact:true}))
      assert.equal(applied.executed,preview.statements.length)
      assert.ok(applied.readback.ok, '库内回读 '+JSON.stringify(applied.readback))
      await page.locator('.ant-alert').filter({hasText:'回读校验通过'}).last().scrollIntoViewIfNeeded()
      if (!graph) {
        assert.equal(await page.locator('.ddl-readback tbody tr').count(), draft.ir.columns.length)
        assert.ok(applied.governance?.ok, '自动重扫画像 '+JSON.stringify(applied.governance?.warning))
      }
      await scene(graph ? '图库回读节点唯一约束和关系属性索引。' : '从实际数据库逐列对照类型、长度、主键和可空性。')
      const cli = [path.join(__dirname, 'check_model_db.py'),code,mode,table]
      if (graph) cli.push('--relationship',rel)
      const database = JSON.parse(execFileSync(process.env.FIELD_AI_PYTHON || path.join(root,'services/ai/.venv/bin/python'),
        cli, {encoding:'utf8',timeout:100000}))
      rows.push({code,target,mode,table,input:sample?'纸板来料建表.'+mode:intent,
        draft,preview,executed:applied.executed,page_readback:applied.readback,database})
      console.log('PASS',code,mode)
    }
    assert.ok(rows.length)
    if (record) assert.equal(rows.length, cases.length)
    fs.writeFileSync(path.join(out,'独立数据库核验.html'),evidencePage(rows))
    await page.goto(pathToFileURL(path.resolve(out,'独立数据库核验.html')).href)
    await page.getByText('Mac 建模与建表 · 独立数据库回读').waitFor()
    await scene('独立 JDBC 连接逐值读回三行并回滚；Bolt 连接验证关系与重复批号拦截。',6500)
    const end = performance.now() - start
    await ctx.close()
    if (video) {
      const raw = await video.path()
      const duration = Number(execFileSync('ffprobe',['-v','error','-show_entries','format=duration','-of','csv=p=0',raw]))
      const srt = path.join(tmp,'actions.srt')
      fs.writeFileSync(srt,cues.map((c,i)=> (i+1)+'\n'+stamp(c.time)+' --> '+stamp(Math.min((cues[i+1]?.time || end)-50,duration*1000))+'\n'+c.text+'\n').join('\n'))
      execFileSync('ffmpeg',['-nostdin','-v','error','-y','-i',raw,'-i',srt,'-map','0:v','-map','1:s',
        '-c:v','libx264','-preset','veryfast','-crf','19','-pix_fmt','yuv420p','-c:s','mov_text',
        '-metadata:s:s:0','language=zho','-disposition:s:0','default','-movflags','+faststart',path.join(tmp,'操作实录.mp4')])
      execFileSync(process.env.FIELD_AI_PYTHON || path.join(root,'services/ai/.venv/bin/python'),
        [path.join(__dirname,'narrate_modeling.py'),path.join(tmp,'操作实录.mp4'),path.join(out,'自然语言建模与样本建表.mp4')],
        {stdio:'inherit'})
      console.log('录屏秒数',duration)
    }
    fs.writeFileSync(path.join(out,'建模实测.json'),JSON.stringify({at:new Date().toISOString(),run:tag,cases:rows},null,2))
  } finally { await browser.close(); fs.rmSync(tmp,{recursive:true,force:true}) }
}
main().catch(e=>{console.error(e);process.exitCode=1})
