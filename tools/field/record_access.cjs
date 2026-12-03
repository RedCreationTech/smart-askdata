// Exercise the same source wizard, catalog rows and pagination controls a judge uses.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const {chromium} = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR,'playwright-core')) : require('playwright')
const [base, fixture, out, code] = process.argv.slice(2)
const inputs = JSON.parse(fs.readFileSync(fixture))
const truth = inputs.sources[code]
const types = {eam:'PostgreSQL',wms:'MySQL',srm:'金仓 KingbaseES',lims_ddl:'达梦 DM8',kg:'Neo4j 图数据库'}
const names = {eam:'第一站，登记纸板质检的关系库。',wms:'接入仓储使用的 MySQL。',srm:'金仓连接返回了实际的产品版本。',lims_ddl:'达梦使用独立的检验数据库。',kg:'最后接入质检图库。'}
const id = 'qc_'+code+'_'+(process.env.ACCESS_TAKE || inputs.run)
assert.match(id,/^qc_[a-z_]+_[a-z0-9]{1,12}$/)
assert.ok(truth && types[code])
assert.equal(new URL(base).hostname,'127.0.0.1')
const cfg = JSON.parse(execFileSync(path.resolve(__dirname,'../../services/ai/.venv/bin/python'),
  ['-c','import json,sys;from access_sources import connection;print(json.dumps(connection(sys.argv[1])))',code],
  {cwd:__dirname,encoding:'utf8'}))
const cleanType = type => type.toLowerCase().replace('character varying','varchar').replace(/^integer$/,'int')
const checks = {}
async function main(){
  fs.mkdirSync(out,{recursive:true})
  const browser=await chromium.launch({channel:'chrome'})
  const ctx=await browser.newContext({locale:'zh-CN',viewport:{width:1600,height:960},recordVideo:{dir:out,size:{width:1600,height:960}}})
  let page
  try{
    const login=await ctx.request.post(base+'/api/v1/auth/login',{data:{username:'admin',password:process.env.FIELD_APP_PASSWORD}})
    assert.ok(login.ok())
    const start=performance.now(), cues=[]
    page=await ctx.newPage()
    page.setDefaultTimeout(20000)
    const say=async text=>{console.log(text);cues.push({ms:performance.now()-start,text});await page.waitForTimeout(5400)}
    const btn=(name,scope=page)=>scope.getByRole('button',{name,exact:true})
    const dlg=page.getByRole('dialog')
    const api=async (suffix,act,method='GET')=>{
      const [res]=await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith(suffix)&&r.request().method()===method,{timeout:95000}),act()])
      assert.ok(res.ok(),'请求失败 '+suffix+' HTTP '+res.status())
      return res.json()
    }
    const checkVersion=v=>{
      const server=truth.server
      if(code==='kg'){assert.ok(v.includes(server.version)&&v.includes(server.name))}
      else if(code==='eam'){assert.ok(server[0][0].includes('PostgreSQL '+v.split(' ')[0]))}
      else {assert.equal(v,server[0][0])}
    }
    const list=await (await ctx.request.get(base+'/api/v1/datasources')).json()
    let saved=list.items.find(source=>source.code===id)
    if(saved){
      assert.deepEqual(saved.conn,cfg.conn)
      await page.goto(base+'/#/sources/'+saved.id)
      await say('重新打开已登记的数据源，复查连接和表结构。')
      checks.reused_registration=true
    }else{
      await page.goto(base+'/#/sources')
      await btn('新建数据源').click()
      await dlg.getByText(types[code],{exact:true}).click()
      for(const [key,value] of Object.entries({name:'纸板质检 · '+types[code]+' · '+id.slice(id.lastIndexOf('_')+1),code:id,...cfg.conn})){
        await dlg.locator('#ds-'+key).fill(String(value))
      }
      const test=async()=>api('/datasource-tests',()=>btn('测试连接',dlg).click(),'POST')
      // A single wrong credential and a locally unused port per synthetic connection.
      await dlg.locator('#ds-password').fill('invalid-local-fixture')
      await btn('下一步',dlg).click()
      const denied=await test()
      assert.equal(denied.ok,false);assert.ok(denied.error);assert.ok(await btn('下一步',dlg).isDisabled())
      checks.bad_password={ok:false,message_present:true,save_blocked:true}
      if(code==='eam') await say('口令错误时，页面显示连接失败，无法继续保存。')
      await btn('上一步',dlg).click()
      await dlg.locator('#ds-password').fill(cfg.password)
      await dlg.locator('#ds-port').fill('1')
      await btn('下一步',dlg).click()
      const refused=await test()
      assert.equal(refused.ok,false);assert.ok(refused.error);assert.ok(await btn('下一步',dlg).isDisabled())
      checks.bad_port={ok:false,message_present:true,save_blocked:true}
      await btn('上一步',dlg).click()
      await dlg.locator('#ds-port').fill(String(cfg.conn.port))
      if(code==='kg'){
        await dlg.locator('#ds-database').fill('missing_qc_database')
        await btn('下一步',dlg).click()
        const missing=await test()
        assert.equal(missing.ok,false);assert.ok(await btn('下一步',dlg).isDisabled())
        checks.unknown_database={ok:false,save_blocked:true}
        await btn('上一步',dlg).click()
        await dlg.locator('#ds-database').fill(cfg.conn.database)
      }
      await btn('下一步',dlg).click();const valid=await test()
      assert.ok(valid.ok);checkVersion(valid.version)
      await dlg.getByText(/^版本:/).waitFor()
      await say(names[code]);await btn('下一步',dlg).click()
      saved=await api('/datasources',()=>btn('保存并扫描',dlg).click(),'POST')
      assert.ok(saved.has_password && !('password' in saved.conn))
      assert.deepEqual(saved.conn,cfg.conn)
      await btn('查看表结构',dlg).click({timeout:180000})
      await page.waitForURL('**/#/sources/'+saved.id)
    }
    await page.reload()
    const tested=await api('/'+saved.id+'/test',()=>btn('测试连接').click(),'POST')
    assert.ok(tested.ok);checkVersion(tested.version)
    await page.getByText('版本: '+tested.version,{exact:true}).waitFor()
    checks.connection={id:saved.id,code:id,type:saved.type,database:saved.conn.database,user:saved.conn.user,version:tested.version,
      saved_and_reopened:true,latency_ms:tested.latency_ms}
    const pane=page.getByRole('tabpanel')
    async function select(table){
      await page.locator('#table-search').fill(table)
      const row=page.locator('.ds-tables tbody tr.ant-table-row').filter({has:page.getByText(table,{exact:true})})
      const matcher=r=>/\/tables\/\d+$/.test(new URL(r.url()).pathname)
      const [response]=await Promise.all([page.waitForResponse(matcher),row.click()])
      assert.ok(response.ok())
      const data=await response.json();assert.equal(data.table_name,table)
      return data
    }
    const tab=label=>page.getByRole('tab',{name:label}).click()
    const sample=async(fn)=>api('/sample',fn)
    const columnsTab=()=>tab(/^字段/)
    const domRows=()=>pane.locator('tbody tr.ant-table-row').evaluateAll(rows=>rows.map(row=>
      [...row.querySelectorAll('td')].map(td=>td.textContent)))
    const checkPage=async (data, rows)=>{
      assert.deepEqual(data.rows,rows)
      await pane.getByText('第 '+(1+Math.floor(data.offset/data.limit))+' 页 · '+rows.length+' 行').waitFor()
      const actual=await domRows()
      assert.deepEqual(actual,rows.map(row=>row.map(v=>v===null?'∅':v===''?'空字符串':String(v))))
    }
    if(code!=='kg'){
      const d=await select(truth.table)
      assert.equal(d.comment,truth.comment)
      assert.deepEqual(d.columns.map(c=>c.column_name),truth.columns)
      for(const [i,c] of d.columns.entries()){
        const [name,type,len,nullable,comment]=truth.catalog_fields[i]
        let expected=cleanType(type)
        if(expected==='varchar') expected+='('+len+')'
        assert.equal(cleanType(c.data_type),expected,'字段类型 '+name)
        assert.equal(c.nullable,['Y','YES'].includes(nullable))
        assert.equal(c.is_pk,truth.primary_key.includes(name))
        assert.equal(c.comment||null,comment||null)
      }
      const fk=d.columns.find(c=>c.column_name===truth.foreign_key[0])
      assert.equal(fk.fk_ref,truth.foreign_key.slice(1).join('.'))
      assert.equal(fk.profile.fk_source,'declared')
      await pane.getByText('声明外键 → '+fk.fk_ref,{exact:true}).waitFor()
      checks.metadata={comment:d.comment,columns:d.columns.map(({column_name,data_type,is_pk,nullable,comment,fk_ref,profile})=>
        ({column_name,data_type,is_pk,nullable,comment,fk_ref,fk_source:profile?.fk_source}))}
      await pane.scrollIntoViewIfNeeded()
      if(code==='srm')await say('金仓的五个字段已对照系统目录，逐列核验类型、可空性和键。')
      if(code==='lims_ddl')await say('在达梦的字段页核对复合主键、声明外键和中文注释。')
      const first=await sample(()=>tab('样例数据'))
      assert.deepEqual(first.columns,truth.columns)
      assert.deepEqual(first.sort_keys,truth.primary_key)
      await checkPage(first,truth.sorted_rows.slice(0,20));assert.ok(first.has_more)
      assert.ok(await pane.getByTitle('数据库空值 (NULL)').count())
      if(code==='eam')await say('批号保留前导零。灰底标出数据库空值，文本符号保留原样。')
      const second=await sample(()=>btn('下一页',pane).click())
      await checkPage(second,truth.sorted_rows.slice(20))
      assert.equal(second.has_more,false);assert.ok(await btn('下一页',pane).isDisabled())
      if(code==='wms')await say('按批号和件号翻到第二页。末页三条记录与数据库逐格一致。')
      const back=await sample(()=>btn('上一页',pane).click());await checkPage(back,truth.sorted_rows.slice(0,20))
      checks.preview={sort_keys:first.sort_keys,columns:first.columns,pages:[first.rows,second.rows],back_matched:true,dom_cells_checked:23*5}
      if(truth.keyless){
        await columnsTab()
        const no=await select(truth.keyless), inferred=no.columns.find(x=>x.column_name===truth.inferred.column)
        assert.equal(inferred.fk_ref,truth.inferred.target);assert.equal(inferred.profile.fk_source,'inferred')
        await pane.getByText('推断关联 → '+inferred.fk_ref).waitFor()
        await say('库内没有声明这条外键，页面把同名字段标为推断关联。')
        const preview=await sample(()=>tab('样例数据'))
        assert.equal(preview.pageable,false);assert.ok(await btn('下一页',pane).isDisabled())
        await pane.getByText('无可用排序键，仅显示首页').waitFor()
        checks.keyless={table:truth.keyless,declared_keys:[],inferred_target:inferred.fk_ref,pageable:false}
        await say('这张表没有主键。页面说明原因，只开放第一页。')
      }
    }else{
      await select(truth.station_label)
      const ed=await select('edge_'+truth.relationship)
      const edgeColumns=ed.columns.map(c=>c.column_name)
      assert.deepEqual(edgeColumns,['rel_id','start_id','end_id','start_label','end_label','inspector','score'])
      assert.equal(ed.columns.find(c=>c.column_name==='score').data_type,'Integer')
      assert.equal(ed.columns.find(c=>c.column_name==='inspector').data_type,'String')
      const edge=await sample(()=>tab('样例数据'))
      assert.deepEqual(edge.sort_keys,['rel_id'])
      await checkPage(edge,truth.edges.slice(0,20).map(e=>edge.columns.map(k=>e[k])))
      const edge2=await sample(()=>btn('下一页',pane).click())
      await checkPage(edge2,truth.edges.slice(20).map(e=>edge2.columns.map(k=>e[k])))
      await pane.locator('.ant-table-body').evaluate(el=>{el.scrollLeft=el.scrollWidth})
      await pane.scrollIntoViewIfNeeded();await say('每条检验关系都能核对起止节点、检验员和评分。')
      await columnsTab();const n=await select(truth.lot_label)
      assert.deepEqual(n.columns.map(c=>[c.column_name,c.data_type]),[['node_id','String'],['labels','List'],['id','Integer'],['name','String']])
      const first=await sample(()=>tab('样例数据'));assert.deepEqual(first.sort_keys,['node_id'])
      const expected=truth.nodes.map(row=>first.columns.map(k=>row[k]))
      await checkPage(first,expected.slice(0,20))
      const second=await sample(()=>btn('下一页',pane).click())
      await checkPage(second,expected.slice(20))
      assert.ok(await btn('下一页',pane).isDisabled())
      const nodeNames=await pane.locator('tbody tr.ant-table-row').allTextContents()
      assert.equal(nodeNames.length,10)
      for(const row of truth.nodes.slice(20))assert.ok(nodeNames.some(x=>x.includes(row.name)))
      await say('三十个批次，已按图库编号逐条核对。')
      checks.graph={dom_cells_checked:30*4+30*7,node_schema:n.columns.map(c=>[c.column_name,c.data_type]),edge_schema:edgeColumns,
        nodes:first.rows.concat(second.rows),node_columns:first.columns,edge_pages:[edge,edge2].map(p=>({rows:p.rows,columns:p.columns}))}
    }
    const video=page.video();await ctx.close()
    await video.saveAs(path.join(out,code+'.webm'));await video.delete()
    fs.writeFileSync(path.join(out,code+'.json'),JSON.stringify({run:inputs.run,chapter:code,cues,checks},null,2))
  }finally{await browser.close()}
}
main().catch(err=>{console.error(err.message,err.stack?.split('\n').slice(1,3).join('\n'));process.exitCode=1})
