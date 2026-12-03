// Exercise six independent model-generated parsers through the production page.
const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const {execFileSync} = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core')) : require('playwright')
const { readback } = require('./check_documents.cjs')
const [base, output, run, ext] = process.argv.slice(2)
const dir = path.resolve(output)
const fixtures = path.join(__dirname,'fixtures','纸箱质检')
const gold = JSON.parse(fs.readFileSync(path.join(fixtures,'逐格预期.json')))
const formats = {txt:'text',csv:'csv',json:'json',xml:'xml',pdf:'document_table',docx:'document_table'}
const sourceHint = {
  txt:'从每句交班记录中提取。末列改名为处置结论。',
  csv:'使用 csv 和 io 按表头取值；空字段转为 None。',
  json:'读取 JSON 对象数组，按目标列取值，null 对应 None。',
  xml:'提取重复的记录元素，空的自闭合元素表示缺值。可用 re 处理这一固定结构。',
  pdf:'输入是 PDF 提取文本，只解析以批号和日期开始的数据行。表内厚度缺失时该位置没有数字。',
  docx:'输入是 Word 提取文本，表内行用制表符分列。保留相邻制表符之间的空字段，只处理数据行。'}
const detectSpeech = {txt:'从交班摘录开始。这里把末列改名为处置结论。',csv:'导入逗号分隔的质检记录。',json:'这份文件是包含四条记录的对象数组。',
  xml:'这份检验单按重复的记录元素组织。',pdf:'这一页有文字层和表格线，原文定位到了第一页的第一张表。',
  docx:'这里导入原始 Word 表格，保留单元格中的空位。'}
const runSpeech = {txt:'页面显示本次生成的代码。用原代码在沙箱再跑一遍。',csv:'这份生成代码把空的厚度字段转换为空值。',json:'模型读出对象数组，批号仍是带前导零的字符串。',
  xml:'第二条记录的厚度是空元素，解析后仍为空。',pdf:'按文档提取的文字试跑，缺厚度的第二批没有发生串列。',docx:'四条记录通过试跑，字段顺序与表头一致。'}
const loadSpeech = {
  "txt": "写库回执显示四行。原件编号关联到本次写入的独立目标表。",
  "csv": "回执列出四个中文表头，对应四个物理列。",
  "json": "这份对象数组生成了四行，已从源文件全量写入。",
  "xml": "记录元素各占一行，四行都已写入。",
  "pdf": "写库使用本次生成的代码，数据库里有四行。",
  "docx": "写入回执保留了原件编号，可以继续追溯到这份抽检单。"
}
const hash = data => crypto.createHash('sha256').update(data).digest('hex')
const write = (file,data) => fs.writeFileSync(path.join(dir,file),JSON.stringify(data,null,2)+'\n')
async function main() {
  assert.match(run,/^\d{10,14}$/)
  assert.ok(Object.hasOwn(formats,ext))
  assert.equal(new URL(base).hostname,'127.0.0.1')
  fs.mkdirSync(dir,{recursive:true})
  const name=ext==='txt'?'交班摘录.txt':'纸板厚度抽检单.'+ext
  const bytes=fs.readFileSync(path.join(fixtures,name))
  const columns=[...gold.columns]
  if(ext==='txt') columns[3]='处置结论'
  const instruction=sourceHint[ext]+' 按原始顺序每批一行，批号和日期保留原字符串；测量厚度返回保留两位小数的字符串，未测统一返回 None。根据输入解析，不写死数据。'
  const table='qc_'+ext+'_'+run
  const exists=execFileSync('docker',['exec','zhizhi-field-pg-1','psql','-d','postgres','-U','postgres','-XAtc',
    "SELECT to_regclass('field_bench."+table+"') IS NOT NULL"],{encoding:'utf8'}).trim()==='t'
  if(exists) throw new Error('本轮目标表已存在，请使用新运行编号，以免重复写入 '+table)
  const checks={file:name,sha256:hash(bytes),target_columns:columns,instruction,table:'field_bench.'+table}
  const browser=await chromium.launch({channel:'chrome'})
  const size={width:1600,height:960}
  const ctx=await browser.newContext({locale:'zh-CN',viewport:size,recordVideo:{dir,size}})
  let page
  try {
    const login=await ctx.request.post(base+'/api/v1/auth/login',{data:{username:'admin',password:process.env.FIELD_APP_PASSWORD}})
    assert.ok(login.ok(),'评测账号登录失败')
    const start=performance.now(), cues=[]
    page=await ctx.newPage()
    page.setDefaultTimeout(18000)
    const say=async text=>{
      cues.push({ms:performance.now()-start,text})
      await page.waitForTimeout(6400)
    }
    const click=async (button,suffix,code)=>{
      const [res]=await Promise.all([
        page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith(suffix),{timeout:310000}),
        page.getByRole('button',{name:button,exact:true}).click()])
      const body=await res.json(),sent=res.request().postDataJSON()
      if(!res.ok())throw new Error(suffix+' HTTP '+res.status()+' '+JSON.stringify(body.error||body).slice(0,650))
      assert.equal(sent.file_name,name)
      assert.equal(hash(Buffer.from(sent.content_base64,'base64')),checks.sha256)
      if(code!==undefined) assert.equal(hash(sent.code),hash(code),'运行、导出和入库须使用原生成代码')
      console.log(ext,suffix,body.model||'',body.attempts||'',flushTime())
      return body
    }
    await page.goto(base+'/#/parse')
    await page.locator('input[type=file]').setInputFiles(path.join(fixtures,name))
    await page.getByText(name,{exact:true}).first().waitFor()
    const d=await click('识别格式','/parse/detect')
    assert.equal(d.detect.format,formats[ext]);assert.equal(d.document.checksum,checks.sha256)
    checks.detect={format:d.detect.format,evidence:d.detect.evidence,encoding:d.source.encoding,
      locations:d.source.table_locations||[],source_excerpt:d.source.source_excerpt,document_id:d.document.id}
    if(ext!=='txt'){
      assert.deepEqual(d.parse.columns,gold.columns)
      const rows=gold.rows.map(row=>row.map(v=>ext==='csv'&&v===null?'':v))
      assert.deepEqual(d.parse.rows,rows)
    }
    await page.getByText('查看原文摘录',{exact:true}).click()
    await page.getByRole('textbox',{name:'目标字段',exact:true}).fill(columns.join('，'))
    await page.getByPlaceholder(/可选.*说明字段/).fill(instruction)
    await page.getByText('查看原文摘录',{exact:true}).scrollIntoViewIfNeeded()
    await say(detectSpeech[ext])
    const g=await click('生成解析代码','/parse/codegen')
    checks.generation={model:g.model,attempts:g.attempts,review:g.review,notes:g.notes,code:g.code,code_sha256:hash(g.code),preview:g.preview}
    write(ext+'-checkpoint.json',checks)
    assert.ok(g.model&&g.attempts>=1&&g.code.includes('def parse('))
    assert.deepEqual(g.preview.columns,columns)
    assert.deepEqual(g.preview.rows,gold.rows)
    const editor=page.getByRole('textbox',{name:'解析代码',exact:true})
    await page.waitForFunction(code=>document.querySelector('textarea[aria-label="解析代码"]')?.value===code,g.code)
    await editor.scrollIntoViewIfNeeded();await say(runSpeech[ext])
    const r=await click('用这段代码试跑','/parse/run',g.code)
    assert.deepEqual(r.rows,gold.rows);assert.deepEqual(r.columns,columns)
    assert.equal(r.truncated,false)
    checks.sandbox={row_count:r.row_count,columns:r.columns,rows:r.rows,elapsed_ms:r.elapsed_ms}
    const download=page.waitForEvent('download')
    const exported=await click('导出全量 JSON','/parse/export',g.code)
    const downloaded=await download
    const downloadedBytes=fs.readFileSync(await downloaded.path())
    const expectedObjects=gold.rows.map(row=>Object.fromEntries(columns.map((c,i)=>[c,row[i]])))
    assert.deepEqual(JSON.parse(downloadedBytes),expectedObjects);assert.equal(exported.parse.mode,'sandbox')
    checks.export={rows:exported.row_count,mode:exported.parse.mode,sha256:hash(downloadedBytes)}
    await page.getByRole('combobox',{name:'写入目标数据源'}).fill('现场赛容量样本')
    await page.locator('.ant-select-item-option-content',{hasText:'现场赛容量样本'}).click()
    await page.getByPlaceholder('public',{exact:true}).fill('field_bench')
    await page.getByPlaceholder('如 trial_report_parsed').fill(table)
    const loaded=await click('写入数据源','/parse/load',g.code)
    assert.equal(loaded.parse.mode,'sandbox');assert.equal(loaded.parse.full_parse,true)
    assert.equal(loaded.document.id,d.document.id);assert.equal(loaded.total_rows,4);assert.equal(loaded.inserted,4)
    assert.equal(loaded.table,table);assert.equal(loaded.schema,'field_bench')
    checks.load={mode:loaded.parse.mode,parsed_rows:loaded.parse.parsed_rows,full_parse:loaded.parse.full_parse,
      inserted:loaded.inserted,columns:loaded.columns,document_id:loaded.document.id}
    const read=readback(table)
    assert.deepEqual(read.types,['character varying','date','numeric','character varying'])
    const dbRows=read.rows.map(row=>loaded.columns.map(c=>row[c]))
    const expectedDB=gold.rows.map(([a,b,c,d])=>[a,b,c===null?null:Number(c),d])
    assert.deepEqual(dbRows,expectedDB)
    checks.database={connection:'独立 psql / PostgreSQL / field_bench',types:read.types,rows:dbRows,cells_compared:16}
    await page.getByText('已写入 4 行 → field_bench.'+table,{exact:true}).scrollIntoViewIfNeeded()
    await say(loadSpeech[ext])
    const v=page.video();await ctx.close();await v.saveAs(path.join(dir,ext+'.webm'));await v.delete()
    write(ext+'.json',{run,chapter:ext,cues,checks})
  }catch(e){
    write(ext+'-error.json',{file:name,run,error:e.message,checks})
    throw e
  }finally{await browser.close()}
}
function flushTime(){return new Date().toISOString()}
main().catch(e=>{console.error(e.message);process.exitCode=1})
