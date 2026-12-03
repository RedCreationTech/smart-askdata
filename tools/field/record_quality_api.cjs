// Four real Chrome recordings. The two Bearer credentials stay in a private scratch directory.
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const {execFileSync} = require('node:child_process')
const {chromium} = process.env.PLAYWRIGHT_DIR ? require(path.join(process.env.PLAYWRIGHT_DIR,'playwright-core')) : require('playwright')
const [base, dir, out, only] = process.argv.slice(2)
const read = n=>JSON.parse(fs.readFileSync(path.join(dir,n+'.json'),'utf8'))
const f = read('fixture'), size={width:1600,height:960}
const credential = path.join(__dirname,'../local/.run/qc-api-reader.password')
const delay = ms=>new Promise(r=>setTimeout(r,ms))
const key = name=>path.join(dir,'.'+name+'.secret')
const storeKey = (name,value)=>{assert(typeof value==='string' && value.length>20);fs.writeFileSync(key(name),value,{mode:0o600})}
const getKey = name=>fs.readFileSync(key(name),'utf8')
const source = '/api/v1/pipelines/'+f.pid
const callPath='/api/v1/published/'+f.slug+'/call'
async function capture(page,method,pathname,action) {
  const pending=page.waitForResponse(r=>new URL(r.url()).pathname===pathname && r.request().method()===method)
  await action()
  const r=await pending
  if(!r.ok())throw Error(method+' '+pathname+' HTTP '+r.status()+' '+(await r.text()).slice(0,250))
  return r.json()
}
function records(data) {
  assert.equal(data.truncated,false)
  assert.equal(data.row_count,data.rows.length)
  const columns=data.columns.map(c=>c.name)
  return data.rows.map(row=>Object.fromEntries(columns.map((c,i)=>[c,row[i]]))).sort((a,b)=>a.sample_id-b.sample_id)
}
async function search(page,term) {
  const search=page.getByRole('textbox',{name:'搜索资产'})
  await search.fill(term)
  return page.locator('.ant-table-row').filter({hasText:term})
}
async function chooseType(page,type) {
  await page.locator('.ant-select').first().click()
  await page.locator('.ant-select-item-option').filter({hasText:type}).last().click()
}
async function openCanvas(page) {
  await page.goto(base+'/#/assets')
  const row=await search(page,f.code)
  await row.getByRole('link',{name:f.name,exact:true}).click()
  await page.locator('.pl-node-output').waitFor()
  assert.equal(await page.locator('.pl-code').inputValue(),f.code)
}
async function catalog(page,say) {
  await page.goto(base+'/#/assets')
  const seen=[]
  for(const [type,term] of [['物理表',f.table],['原始文档',f.catalog_examples.document],['逻辑视图',f.catalog_examples.view],['治理编排',f.code]]) {
    await chooseType(page,type)
    const row=await search(page,term)
    await row.first().waitFor()
    assert.equal(await row.count(),1)
    seen.push({type,identifier:term,text:await row.innerText()})
    if(type==='物理表') await say('从资产目录按类型和标识检索，先找到上一轮的质检源表。')
    else if(type==='原始文档') await say('目录也能定位原始文档，显示负责人和原件入口。')
    else if(type==='逻辑视图') await say('切换到逻辑视图，可以查看来源并进入追溯。')
    else {
      await say('按编码找到同一份纸板来料质检编排，查看维护人和当前修订。')
      await row.getByRole('link',{name:f.name,exact:true}).click()
    }
  }
  await page.locator('.pl-node-output').waitFor()
  assert.equal(await page.locator('.pl-edge').count(),4)
  return {pipeline_id:f.pid,matched:seen,canvas:page.url()}
}
async function rotate(page,id) {
  const row=page.getByRole('row').filter({hasText:f.slug})
  await row.getByTitle('重置令牌').click()
  return capture(page,'POST','/api/v1/data-apis/'+id+'/token',()=>page.getByRole('button',{name:'重置',exact:true}).click())
}
async function publish(page,say) {
  await openCanvas(page)
  const initial=await (await page.request.get(base+source)).json()
  await page.locator('.pl-node-output').click()
  const condition=page.getByPlaceholder('thickness_mm >= $min_mm')
  await condition.waitFor()
  const predicate='thickness_mm >= $min_mm'
  await condition.fill(predicate)
  if(!await page.getByPlaceholder('参数名').count()) await page.getByRole('button',{name:'添加参数'}).click()
  await page.getByPlaceholder('参数名').fill('min_mm')
  const select=page.locator('.pl-param-row .ant-select')
  await select.click()
  await page.locator('.ant-select-item-option').filter({hasText:'数字'}).click()
  await page.getByPlaceholder('默认值').fill('0')
  await page.getByPlaceholder('说明',{exact:true}).fill('最小厚度（毫米，含边界）')
  await say('在去重后的输出上按最小厚度筛选。单位是毫米，默认取零。')
  const oldConfig=initial.graph.nodes.find(n=>n.type==='output').config
  const unchanged=oldConfig.condition===predicate && oldConfig.params?.length===1 &&
    oldConfig.params[0].name==='min_mm' && oldConfig.params[0].type==='number' &&
    String(oldConfig.params[0].default)==='0' && oldConfig.params[0].description==='最小厚度（毫米，含边界）'
  const saved=unchanged ? initial : await capture(page,'PATCH',source,()=>page.locator('.pl-toolbar button',{hasText:'保存'}).click())
  assert.equal(saved.revision,initial.revision+(unchanged?0:1))
  const cfg=saved.graph.nodes.find(n=>n.type==='output').config
  assert.equal(cfg.condition,predicate);assert.equal(cfg.params[0].type,'number')
  await page.locator('.pl-toolbar button',{hasText:'发布 API'}).click()
  const modal=page.getByRole('dialog')
  await modal.locator('#publish-slug').fill(f.slug)
  await modal.locator('#publish-name').fill(f.api_name)
  await modal.locator('textarea').fill('按最小厚度查询经质量校验与去重的来料批次，返回原始记录号和毫米值。')
  await say('保存修订后，从页面发布同一个接口，开放两种请求方法。')
  const released=await capture(page,'POST',source+'/publish',()=>modal.getByRole('button',{name:'发布',exact:true}).click())
  assert.equal(released.pipeline_id,f.pid);assert.equal(released.slug,f.slug);assert.equal(released.method,'both')
  await modal.getByText(new RegExp('已发布 v'+released.version)).waitFor()
  await say('发布成功。版本冻结了这次编排和参数，业务人员可以在目录中找到接口。')
  if(released.token)storeKey('old',released.token)
  else {
    const current=path.join(__dirname,'../local/.run',f.slug+'.token')
    if(fs.existsSync(current)) {
      const token=fs.readFileSync(current,'utf8').trim()
      const probe=await fetch(base+'/api/open/v1/'+f.slug+'?min_mm=2.01',{headers:{Authorization:'Bearer '+token}})
      assert.equal(probe.status,200)
      storeKey('old',token)
    } else {
      await modal.getByRole('button',{name:'在数据 API 中管理'}).click()
      storeKey('old',(await rotate(page,released.id)).token)
    }
  }
  return {id:released.id,slug:released.slug,version:released.version,pipeline_revision:saved.revision,
    from_revision:initial.revision,method:released.method,published_by:released.published_by_name,output_config:cfg}
}
async function business(page,say) {
  await page.goto(base+'/#/assets')
  await chooseType(page,'已发布 API')
  const row=await search(page,f.api_name)
  await row.getByRole('link',{name:'业务账号调试'}).click()
  await page.getByRole('heading',{name:f.api_name}).waitFor()
  const me=await (await page.request.get(base+'/api/v1/me')).json()
  assert.equal(me.username,f.reader);assert.deepEqual(me.permissions,['ask'])
  await page.getByText(new RegExp(f.reader)).waitFor()
  await say('当前登录的是来料质检业务员，只有查询权限。直接使用本人的会话调试。')
  const results={}
  for(const [method,value,caption] of [
    ['GET','0','默认门槛为零，五条合格记录全部返回。'],
    ['GET','1.25','门槛设为一点二五毫米。三条记录达标，等于门槛的记录也保留。'],
    ['POST','1.90','改用提交请求传入一点九毫米，返回十一号和十三号记录。'],
    ['POST','2.01','提高到二点零一毫米，调用成功，结果为零行。']]) {
    await page.locator('.try-method').selectOption(method)
    await page.locator('.try-param').fill(value==='0'?'':value)
    const result=await capture(page,method,callPath,()=>page.getByRole('button',{name:'调用 API'}).click())
    assert.equal(result.api.version,read('publish').checks.version)
    results[value]=records(result)
    assert.deepEqual(results[value].map(r=>r.sample_id),f.cases[value])
    const table=page.locator('.try-result')
    await table.getByText('HTTP 200 · 返回 '+result.row_count+' 行 · v'+result.api.version,{exact:true}).waitFor()
    assert.equal(await table.locator('tbody tr').count(),result.row_count)
    await table.scrollIntoViewIfNeeded()
    await say(caption,6000)
  }
  return {username:me.username,roles:me.roles,permissions:me.permissions,records:results}
}
async function denied(page,say) {
  await page.goto(base+'/#/assets')
  await chooseType(page,'已发布 API')
  await search(page,f.api_name)
  await page.getByText('0 项资产',{exact:true}).waitFor()
  const me=await (await page.request.get(base+'/api/v1/me')).json()
  assert.equal(me.username,'qa_wang')
  await say('换成没有该数据源授权的业务账号，同一接口在目录中不可见。')
  const docs=await page.goto(base+'/api/v1/published/'+f.slug+'/docs')
  assert.equal(docs.status(),404)
  const denied=await page.request.get(base+callPath+'?min_mm=1.25')
  assert.equal(denied.status(),404);await say('直接打开调试地址也会被拒绝。相同账号调用数据接口，同样返回四零四。')
  const actorCtx=await page.context().browser().newContext()
  try {
    await login(actorCtx,f.reader)
    const r=await actorCtx.request.post(base+source+'/publish',{data:{slug:f.slug}})
    assert.equal(r.status(),403)
    const anonymous=await fetch(base+callPath)
    assert.equal(anonymous.status,401)
    return {unauthorized_account:me.username,visible_matches:0,docs:docs.status(),invoke:denied.status(),
      authorized_reader_publish:r.status(),anonymous_session:anonymous.status}
  } finally {await actorCtx.close()}
}
async function lineage(page,say) {
  const released=read('publish').checks
  await page.goto(base+'/#/assets')
  const row=await search(page,f.api_name)
  await row.getByRole('link',{name:'上下游'}).click()
  const heading=page.locator('.lt-heading h3')
  await heading.filter({hasText:f.api_name}).waitFor()
  const calls=page.locator('.lt-calls')
  await calls.getByText(/来料质检业务员.*POST/).first().waitFor()
  const trail=await calls.innerText()
  assert(trail.includes('GET') && trail.includes('POST'))
  await calls.scrollIntoViewIfNeeded()
  await say('发布版本的调用记录显示了业务账号、请求方法、返回行数和耗时。')
  async function edge(pattern) {
    const link=page.locator('a.lt-edge').filter({hasText:pattern}).first()
    await link.click()
    await page.waitForFunction(()=>Boolean(document.querySelector('.lt-heading h3')))
  }
  await edge('当前生效')
  await page.getByText('编排修订 r'+released.pipeline_revision,{exact:true}).waitFor()
  const releaseUrl=page.url()
  const versionId=Number(releaseUrl.split('/').pop())
  await page.getByRole('textbox',{name:'min_mm',exact:true}).fill('1.25')
  const cfg=await (await page.request.get(base+source)).json()
  const step=cfg.graph.nodes.find(n=>n.type==='output').id
  const replay=await capture(page,'POST','/api/v1/assets/lineage/release/'+versionId+'/records',()=>page.getByRole('button',{name:'查看记录 '+step,exact:true}).click())
  const reread=records(replay)
  assert.deepEqual(reread,read('business').checks.records['1.25'])
  await page.locator('.lt-result').scrollIntoViewIfNeeded()
  await say('从生效版本按一点二五毫米复算，逐字段得到与业务调用相同的三条记录。')
  await edge(f.table)
  await heading.filter({hasText:f.table}).waitFor()
  const tableUrl=page.url()
  await say('逆向找到真实质检源表，再从源表顺向进入原编排和发布版本。')
  await edge(f.name)
  await heading.filter({hasText:f.name}).waitFor()
  await page.locator('a.lt-edge[href="'+new URL(releaseUrl).hash+'"]').click()
  await page.getByText('编排修订 r'+released.pipeline_revision,{exact:true}).waitFor()
  await edge('当前生效')
  await heading.filter({hasText:f.api_name}).waitFor()
  await say('从发布版本回到同一个数据接口，上游和下游都能走通。')
  return {version_id:versionId,version:released.version,pipeline_revision:released.pipeline_revision,
    api_id:released.id,table_url:tableUrl,return_url:page.url(),calls:trail,replayed_rows:reread}
}
async function rotation(page,say) {
  const id=read('publish').checks.id
  await openCanvas(page)
  await page.getByText('数据 API',{exact:true}).last().click()
  const row=page.getByRole('row').filter({hasText:f.slug})
  await row.waitFor()
  const previous=getKey('old')
  const before=await fetch(base+'/api/open/v1/'+f.slug+'?min_mm=1.25',{headers:{Authorization:'Bearer '+previous}})
  assert.equal(before.status,200);assert.deepEqual(records(await before.json()),read('business').checks.records['1.25'])
  await say('外部客户端使用发布令牌。先确认旧令牌能查询，再从管理页重置。')
  const changed=await rotate(page,id)
  assert(changed.token!==previous)
  storeKey('new',changed.token)
  fs.writeFileSync(path.join(__dirname,'../local/.run',f.slug+'.token'),changed.token,{mode:0o600})
  const options=token=>({headers:{Authorization:'Bearer '+token}})
  const url=base+'/api/open/v1/'+f.slug+'?min_mm=1.25'
  const [oldResult,newResult]=await Promise.all([fetch(url,options(previous)),fetch(url,options(changed.token))])
  assert.equal(oldResult.status,401);assert.equal(newResult.status,200)
  assert.deepEqual(records(await newResult.json()),read('business').checks.records['1.25'])
  await say('轮换后，旧令牌失效。新令牌查询同一门槛，仍返回三条。')
  return {before:before.status,old_after:oldResult.status,new_after:newResult.status,matched_ids:f.cases['1.25']}
}
async function login(ctx,user) {
  const pwd=user===f.reader?fs.readFileSync(credential,'utf8').trim():process.env.FIELD_APP_PASSWORD
  const r=await ctx.request.post(base+'/api/v1/auth/login',{data:{username:user,password:pwd}})
  assert.equal(r.status(),200)
}
async function main() {
  const browser=await chromium.launch({channel:process.env.FIELD_BROWSER_CHANNEL || 'chrome'})
  try {
    for(const [chapter,user,record] of [['catalog','admin',catalog],['publish','admin',publish],['business',f.reader,business],['denied','qa_wang',denied],['lineage','admin',lineage],['rotation','admin',rotation]]) {
      if(only && only!==chapter)continue
      const ctx=await browser.newContext({viewport:size,locale:'zh-CN',recordVideo:{dir,size}})
      await login(ctx,user)
      // Redact the two one-time secrets before the first application paint, including any token-bearing curl sample.
      await ctx.addInitScript(()=>document.addEventListener('DOMContentLoaded',()=>{
        const style=document.createElement('style')
        style.textContent='.pl-token-text{color:transparent!important;background:#384556;border-radius:3px;user-select:none}.pl-published pre.sql{visibility:hidden}'
        document.head.appendChild(style)
      },{once:true}))
      const start=performance.now(), cues=[]
      const page=await ctx.newPage()
      try {
        const checks=await record(page,async(text,ms=6400)=>{cues.push({ms:Math.round(performance.now()-start),text});await delay(ms)})
        const video=page.video()
        await ctx.close()
        await video.saveAs(path.join(dir,chapter+'.webm'));await video.delete()
        fs.writeFileSync(path.join(dir,chapter+'.json'),JSON.stringify({run:f.run,chapter,cues,checks},null,2)+'\n')
        console.log(chapter+' 通过')
      } catch(e) { console.error(chapter,page.url());throw e }
    }
  } finally {await browser.close()}
  if(!only || only==='rotation') {
    execFileSync(process.env.PYTHON||'python3',[path.join(__dirname,'check_quality_api.py'),'verify',dir,out,'--base',base],
      {input:JSON.stringify({old:getKey('old'),new:getKey('new')}),stdio:['pipe','inherit','inherit']})
    for(const name of ['old','new']) fs.unlinkSync(key(name))
  }
}
main().catch(e=>{console.error(e);process.exitCode=1})
