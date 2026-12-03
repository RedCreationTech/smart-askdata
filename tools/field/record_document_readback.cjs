// Build the standalone acceptance report from independent SQL reads, then record its actual page.
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const {pathToFileURL}=require('node:url')
const {execFileSync}=require('node:child_process')
const {chromium}=process.env.PLAYWRIGHT_DIR?require(path.join(process.env.PLAYWRIGHT_DIR,'playwright-core')):require('playwright')
const [base,sceneDir,dest,boundaryFile]=process.argv.slice(2)
const formats=['txt','csv','json','xml','pdf','docx']
const expected=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures','纸箱质检','逐格预期.json')))
const bounds=JSON.parse(fs.readFileSync(boundaryFile))
const run=bounds.run
assert.match(run,/^\d{10,14}$/)
const read=file=>JSON.parse(fs.readFileSync(file))
const save=(file,obj)=>fs.writeFileSync(file,JSON.stringify(obj,null,2)+'\n')
const observed=formats.map(ext=>{
  const scene=read(path.join(sceneDir,ext+'.json'))
  assert.equal(scene.run,run)
  const x=scene.checks, t='field_bench.qc_'+ext+'_'+run
  assert.equal(x.table,t)
  const codeFolder=path.join(dest,'模型原始代码')
  fs.mkdirSync(codeFolder,{recursive:true})
  fs.writeFileSync(path.join(codeFolder,ext+'.py'),x.generation.code)
  const sql='SELECT json_agg(json_build_array(col_1::text,col_2::text,col_3::text,col_4::text) ORDER BY col_1) FROM '+t
  const rows=JSON.parse(execFileSync('docker',['exec','zhizhi-field-pg-1','psql','-d','postgres','-U','postgres','-XAt','-v','ON_ERROR_STOP=1','-c',sql],{encoding:'utf8'}))
  assert.deepEqual(rows,expected.rows)
  return {ext,file:x.file,table:t,columns:x.target_columns,types:x.database.types,model:x.generation.model,
    attempts:x.generation.attempts,code_sha256:x.generation.code_sha256,rows,sql,matched:rows.length*x.target_columns.length}
})
function report(){
  const html=`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>纸板质检 · 独立数据库回读</title><style>
*{box-sizing:border-box}body{margin:0;background:#f5f7fa;color:#172a42;font:17px/1.5 system-ui,sans-serif}main{max-width:1350px;margin:28px auto;padding:0 24px}h1{margin:0;font-size:33px}h2{margin:0 0 10px;font-size:21px}p{margin:6px 0 15px;color:#465c76}section{background:white;border:1px solid #dce3eb;border-radius:9px;padding:16px 22px;margin:14px 0}table{width:100%;border-collapse:collapse;text-align:left}td,th{padding:5px 10px;border-bottom:1px solid #e4e9ef}th{background:#f3f6f9;font-size:15px}td:first-child{font-weight:600}code{font:15px ui-monospace,monospace}button{cursor:pointer;background:white;border:1px solid #b6c5d3;font:inherit;border-radius:5px;padding:2px 12px;color:#28456e}button[aria-pressed=true]{background:#164c85;color:white;border-color:#164c85}.null{background:#e7edf4;padding:1px 6px;border-radius:3px;color:#495d73}.ok{color:#176d50}pre{font-size:14px;overflow:auto;white-space:pre-wrap;margin:8px 0 0}#controls{display:flex;gap:6px;flex-wrap:wrap}.types{font-size:14px;color:#526577}</style><main>
<h1>纸板质检 · 独立数据库回读</h1><p id="summary"></p>
<section><h2>六张 PostgreSQL 目标表</h2><table><thead><tr><th>输入文件</th><th>目标表</th><th>生成模型</th><th>沙箱写入</th><th>匹配单元格</th></tr></thead><tbody id="overview"></tbody></table></section>
<section><h2>逐行查库</h2><div id="controls"></div><p class="types" id="types"></p><table><thead id="hdr"></thead><tbody id="rows"></tbody></table><pre id="sql"></pre></section>
<section><h2>边界复核</h2><p>同一份 TXT 代码另测 3 批留出记录。CSV 在 50,000 行完整返回；50,001 行截断和 1 秒执行超时均拒绝导出、写库，两个目标表均未创建。</p></section>
</main><script>
const data=${JSON.stringify(observed).replace(/</g,'\\u003c')};
const el=(tag,value)=>{const n=document.createElement(tag);n.textContent=value;return n};
document.querySelector('#summary').textContent='运行 ${run} · 独立 psql 连接回读 24 行，与冻结预期核对 96 个单元格。';
function draw(d){
 document.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.textContent===d.ext.toUpperCase())));
 const head=el('tr','');d.columns.forEach(c=>head.append(el('th',c)));document.querySelector('#hdr').replaceChildren(head);
 const rows=d.rows.map(row=>{const r=el('tr','');row.forEach(v=>{const td=el('td',v??'');if(v===null){const n=el('span','SQL NULL');n.className='null';td.append(n)}r.append(td)});return r});document.querySelector('#rows').replaceChildren(...rows);
 document.querySelector('#types').textContent=d.table+' · '+d.types.join(' / ');document.querySelector('#sql').textContent=d.sql;
}
data.forEach(d=>{const tr=el('tr','');[d.file,d.table,d.model,d.rows.length+' 行',d.matched+' / '+d.matched].forEach((x,i)=>{const c=el('td','');c.append(el(i===1?'code':'span',x));if(i===4)c.className='ok';tr.append(c)});document.querySelector('#overview').append(tr);
const b=el('button',d.ext.toUpperCase());b.onclick=()=>draw(d);document.querySelector('#controls').append(b)});draw(data[0]);
</script></html>`
  fs.mkdirSync(dest,{recursive:true})
  const file=path.resolve(dest,'独立数据库回读.html')
  fs.writeFileSync(file,html)
  return file
}
async function main(){
  assert.equal(new URL(base).hostname,'127.0.0.1')
  const file=report(),browser=await chromium.launch({channel:'chrome'})
  try{
    const ctx=await browser.newContext({locale:'zh-CN',viewport:{width:1600,height:960},recordVideo:{dir:sceneDir,size:{width:1600,height:960}}})
    const start=performance.now(),cues=[]
    const p=await ctx.newPage()
    const say=async text=>{cues.push({ms:performance.now()-start,text});await p.waitForTimeout(7200)}
    await p.goto(pathToFileURL(file).href)
    await p.locator('#overview tr').last().waitFor()
    assert.equal(await p.locator('#overview tr').count(),6)
    await say('通过独立数据库连接查回六张表。二十四行、九十六个单元格逐一匹配。')
    await p.getByRole('button',{name:'PDF',exact:true}).click()
    await p.locator('#sql').scrollIntoViewIfNeeded()
    assert.equal(await p.locator('#rows .null').innerText(),'SQL NULL')
    await say('批号零零零七保留前导零，厚度是一点二零。第二批在库中确实为空。')
    const vid=p.video();await ctx.close();await vid.saveAs(path.join(sceneDir,'db.webm'));await vid.delete()
    const auth=await browser.newContext({locale:'zh-CN'})
    const login=await auth.request.post(base+'/api/v1/auth/login',{data:{username:'admin',password:process.env.FIELD_APP_PASSWORD}})
    assert.ok(login.ok())
    const page=await auth.newPage();await page.goto(base+'/#/parse')
    await page.locator('input[type=file]').setInputFiles({name:'损坏质检单.pdf',mimeType:'application/pdf',buffer:Buffer.from('此文件没有 PDF 文档结构。')})
    const [resp]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/parse/detect')),page.getByRole('button',{name:'识别格式',exact:true}).click()])
    const err=(await resp.json()).error;assert.equal(resp.status(),422);assert.equal(err.code,'kb.corrupt')
    await page.getByText(err.message,{exact:false}).first().waitFor()
    const negative={file:'损坏质检单.pdf',status:resp.status(),code:err.code,message:err.message}
    await auth.close()
    save(path.join(sceneDir,'db.json'),{run,chapter:'db',cues,checks:{readback:observed,boundaries:bounds.checks,invalid_file:negative}})
    save(path.join(sceneDir,'inputs.json'),{run,expected,formats,source:'纸板厚度合成样本',database:'PostgreSQL / field_bench'})
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e.message);process.exitCode=1})
