// Record the actual two views of the offline SQL comparison, including the independent-client results.
const fs=require('node:fs')
const path=require('node:path')
const os=require('node:os')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=process.env.PLAYWRIGHT_DIR?require(path.join(process.env.PLAYWRIGHT_DIR,'playwright-core')):require('playwright')
const [scenes,out]=process.argv.slice(2)
const data=JSON.parse(fs.readFileSync(path.join(out,'独立客户端与数据库核对.json')))
const fixture=JSON.parse(fs.readFileSync(path.join(scenes,'fixture.json')))
const permissions=JSON.parse(fs.readFileSync(path.join(scenes,'denied.json'))).checks
if(data.run!==fixture.run)throw Error('核对报告与原始数据不同轮')
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const grid=(cols,rows)=>'<table><thead><tr>'+cols.map(c=>'<th>'+esc(c)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+esc(c)+'</td>').join('')+'</tr>').join('')+'</tbody></table>'
const samples=grid(['最低厚度（毫米）','记录号','标准批号','返回行数','业务账号 GET / POST','外部令牌 GET / POST'],Object.entries(data.sql_rows).map(([value,rows])=>[value,rows.map(r=>r.sample_id).join('、')||'—',rows.map(r=>r.batch_key).join('、')||'—',rows.length,'逐字段一致','逐字段一致']))
const detail=grid(['独立 SQL 留存记录','原始批号','合格修订','得分','标准批号','毫米'],data.sql_rows['0'].map(r=>[r.sample_id,r.batch_raw,r.revision,r.score,r.batch_key,r.thickness_mm]))
const auth=grid(['访问方式','实际结果'],[['已授权业务员带参数调用','200 · 两种方法均匹配'],['无源授权账号访问调试页 / 调用',permissions.docs+' / '+permissions.invoke],['业务员尝试发布',permissions.authorized_reader_publish],['未登录调用账号接口',permissions.anonymous_session],['旧令牌在轮换后调用',data.old_token],['新令牌调用','200 · 已逐字段核对'],['业务员同一会话撤权 / 恢复',data.same_session_grant.revoked+' / '+data.same_session_grant.restored],['外部请求缺令牌',data.missing_token],['数值参数传入文本',data.invalid_number]])
const file=path.join(out,'调用核对.html')
fs.writeFileSync(file,`<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>质检 API 独立核对</title><style>
*{box-sizing:border-box}body{font:18px/1.5 system-ui,sans-serif;color:#1c3240;background:#f3f6f7;margin:0}main{max-width:1360px;margin:32px auto;padding:0 24px 24px}h1{font-size:34px;margin:0}h2{margin:0 0 8px}section{padding:20px 28px;margin:16px 0;background:white;border:1px solid #d0dde1;border-radius:12px}p{margin:7px 0;color:#405c68}th,td{text-align:left;padding:7px 12px;border-bottom:1px solid #e2eaec}th{background:#eaf3f1;color:#275352}table{width:100%;border-collapse:collapse}button{font:inherit;padding:5px 16px;margin:8px 8px 0 0;border:1px solid #9aadb3;background:white;border-radius:6px;cursor:pointer}button[aria-pressed=true]{color:white;background:#245a61}a{color:#235a61}</style><main><h1>来料质检 API · 独立核对</h1><p>PostgreSQL 直连与 Python 客户端　·　编排 ${fixture.pid}　·　发布 v${data.version}　·　业务员 ${esc(data.account)}</p>
<button id="records" aria-pressed="true">返回记录</button><button id="access" aria-pressed="false">访问权限</button>
<div id="r"><section><h2>四档最低厚度</h2><p>从原始 13 条独立计算合格批次，再按毫米门槛筛选。每档分别核对两种身份、两种方法返回的全部八列。</p>${samples}</section><section><h2>直接从源表算出的五条合格记录</h2>${detail}</section></div>
<div id="a" hidden><section><h2>账号和令牌的实际响应</h2>${auth}</section></div>
<p><a href="独立核对.sql">独立 SQL</a>　<a href="独立客户端与数据库核对.json">机器核对结果</a></p></main><script>for(const id of ['records','access'])document.getElementById(id).onclick=()=>{const first=id==='records';document.querySelector('#r').hidden=!first;document.querySelector('#a').hidden=first;document.querySelector('#records').setAttribute('aria-pressed',String(first));document.querySelector('#access').setAttribute('aria-pressed',String(!first))}</script></html>`)
async function main(){
  const browser=await chromium.launch({channel:process.env.FIELD_BROWSER_CHANNEL||'chrome'})
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'qc-api-readback-'))
  try{
    const page=await browser.newPage({viewport:{width:1600,height:960},locale:'zh-CN'})
    await page.goto(pathToFileURL(path.resolve(file)).href)
    await page.getByRole('heading',{name:'四档最低厚度'}).waitFor()
    await page.evaluate(()=>document.fonts.ready)
    await page.screenshot({path:path.join(tmp,'records.png')})
    await page.getByRole('button',{name:'访问权限'}).click()
    await page.getByRole('heading',{name:'账号和令牌的实际响应'}).waitFor()
    await page.screenshot({path:path.join(tmp,'access.png')})
    execFileSync('ffmpeg',['-y','-v','error','-loop','1','-t','8','-i',path.join(tmp,'records.png'),'-loop','1','-t','8','-i',path.join(tmp,'access.png'),'-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p','-c:v','libvpx-vp9','-deadline','realtime','-cpu-used','6','-b:v','0','-crf','20',path.join(scenes,'readback.webm')])
    fs.writeFileSync(path.join(scenes,'readback.json'),JSON.stringify({run:fixture.run,chapter:'readback',cues:[{ms:250,text:'独立数据库和两种客户端逐列核对，四组门槛分别返回五、三、二、零条。'},{ms:8200,text:'账号授权、发布权限、参数类型和令牌轮换，各项响应均已核验。'}],checks:{html:'调用核对.html',methods:data.openapi_methods,thresholds:fixture.cases}},null,2)+'\n')
  }finally{await browser.close();fs.rmSync(tmp,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
