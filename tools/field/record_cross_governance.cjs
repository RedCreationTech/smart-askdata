// Real UI verification on the isolated release lab. Each chapter can be recorded independently.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const {chromium} = process.env.PLAYWRIGHT_DIR ? require(path.join(process.env.PLAYWRIGHT_DIR,'playwright-core')) : require('playwright')
const [base, fixture, out, chapter] = process.argv.slice(2)
const m = JSON.parse(fs.readFileSync(fixture))
const root = path.resolve(__dirname, '../..')
const batch = 'entity.inspectionbatch', station = 'entity.workstation'
const ref = 'ontrel.inspectionbatch__inspected_at__workstation'
const revised = '站点负责检验纸板批次'
const wait = ms => new Promise(r=>setTimeout(r,ms))
const viewName = '纸板来料合格数量 · '+m.run
const sorted = a => [...a].sort()
const log = {}
async function main() {
  assert.equal(new URL(base).hostname,'127.0.0.1')
  assert.equal(new URL(base).port,'3112', '发布和回滚仅限独立 Mac 评测工作区')
  assert.match(process.env.FIELD_META_DB || '',/^askdata_cross_[0-9a-f]{8}$/)
  fs.mkdirSync(out,{recursive:true})
  const browser = await chromium.launch({channel:'chrome'})
  const ctx=await browser.newContext({locale:'zh-CN',viewport:{width:1600,height:960},
    recordVideo:{dir:out,size:{width:1600,height:960}}})
  let page
  try {
    assert.ok((await ctx.request.post(base+'/api/v1/auth/login',{data:{username:'admin',password:process.env.FIELD_APP_PASSWORD}})).ok())
    const start=performance.now(), cues=[]
    page=await ctx.newPage()
    page.setDefaultTimeout(12000)
    const stage=async text=>{console.log(text);cues.push({ms:performance.now()-start,text});await wait(5600)}
    const go = route=> page.goto(base+'/#/'+route)
    const btn=(name,scope=page)=>scope.getByRole('button',{name,exact:true})
    const option=label=>page.locator('.ant-select-item-option').filter({hasText:label}).first()
    const seg=label=>page.locator('.gm-modes .ant-segmented-item').filter({hasText:label}).click()
    async function action(suffix, act,method='POST') {
      const [response]=await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith(suffix) &&
        r.request().method()===method,{timeout:100000}),act()])
      const body=await response.json()
      assert.ok(response.ok(),suffix+' '+JSON.stringify(body.error || body.errors || body.humanized || response.status()))
      return body
    }
    function probe(op){
      return JSON.parse(execFileSync(path.join(root,'services/ai/.venv/bin/python'),[path.join(__dirname,'cross_sources.py'),op,m.run],{timeout:75000,encoding:'utf8'}))
    }
    function active(){
      const sql="SELECT jsonb_build_object('label',r.version_label,'id',r.id,'relation',e) FROM askdata.tenant_active_release a JOIN askdata.model_release r ON r.id=a.release_id LEFT JOIN LATERAL (SELECT v AS e FROM jsonb_array_elements(r.snapshot->'entity_relationships') v WHERE v->>'ref'='"+ref+"') rel ON true WHERE a.tenant_id=1"
      return JSON.parse(execFileSync('docker',['exec','askdata-local-pg-1','psql','-XAt','-v','ON_ERROR_STOP=1','-U','postgres','-d',process.env.FIELD_META_DB,'-c',sql],{encoding:'utf8'}))
    }
    async function mine(){
      await go('graph-mine')
      await page.getByText('InspectionBatch 30',{exact:false}).first().waitFor()
    }
    async function search(name){
      const input=page.getByPlaceholder('按名称或属性搜索，例如质检批次')
      await input.fill(name)
      await action('/graphmine/search',()=>input.press('Enter'))
    }
    const rowFor=name=>page.locator('.gm-results .gm-node-row').filter({has:page.getByText(name,{exact:true})})
    async function published(label,from,to,cardinality){
      await page.goto(base+'/?readback='+Date.now()+'#/model/graph')
      const input=page.getByRole('combobox',{name:'聚焦对象'})
      await input.click()
      await input.fill('InspectionBatch')
      const opt=page.locator('.ant-select-item-option').filter({hasText:'业务实体'}).filter({hasText:'InspectionBatch'}).first()
      const x=await action('/semantic/graph',()=>opt.click(),'GET')
      const relation=x.edges.find(r=>r.ref===ref)
      assert.ok(relation,'关系未出现在下游图上')
      assert.equal(x.version_label,label)
      assert.deepEqual([relation.source,relation.target,relation.cardinality],[from,to,cardinality])
      const db=active()
      assert.equal(db.label,label);assert.equal(db.id,x.release_id)
      assert.deepEqual([db.relation.from,db.relation.to,db.relation.cardinality,db.relation.label],
        [from,to,cardinality,relation.rel])
      assert.equal(db.relation.provenance.edges,30)
      await page.locator('.graph-live-relations').getByText(relation.rel,{exact:true}).waitFor()
      return {release:db.id,label,relation,independent_snapshot:db.relation}
    }
    async function publish(label){
      await go('model/releases');await btn('新建发布').click()
      const dlg=page.getByRole('dialog')
      await dlg.getByText(/校验通过/).first().waitFor({timeout:80000})
      await dlg.locator('#publish-label').fill(label)
      const sw=dlg.getByRole('switch',{name:'发布前评测'})
      if(await sw.count() && await sw.getAttribute('aria-checked')==='true')await sw.click()
      await dlg.locator('#publish-notes').fill('纸板来料质检隔离验收')
      const x=await action('/releases',()=>btn('发布并生效',dlg).click())
      assert.equal(x.version_label,label);assert.ok(x.activated)
      return x.release_id
    }
    if(chapter==='federation'){
      await go('federation')
      let row=page.getByRole('row').filter({hasText:viewName})
      await btn('新建视图').waitFor()
      if(!await row.count()){
        await btn('新建视图').click()
        const ed=page.locator('.fed-editor')
        await ed.getByPlaceholder(/小写字母开头/).fill('carton_cross_'+m.run)
        await ed.getByPlaceholder('如 质量反馈 × 销售').fill(viewName)
        await ed.locator('textarea.fed-sql').fill(m.sql)
        const box=ed.locator('.ant-select-multiple')
        await box.click()
        for(const [code,text] of [['eam','设备与能源台账'],['wms','仓储物流'],['lims_ddl','检验实验室·建表账号']]){
          await box.getByRole('combobox').fill(code)
          await option(text).click()
        }
        await page.keyboard.press('Escape')
        const x=await action('/federation/preview',()=>btn('验证并预览',ed).click())
        assert.deepEqual(x.rows,m.baseline.result)
        await ed.locator('.fed-result').scrollIntoViewIfNeeded()
        await stage('三库按批号关联。只汇总质检分达到九十分的来料。')
        const saved=await action('/federation/views',()=>btn('保存',ed).click())
        log.saved_id=saved.id
      }
      await btn('查询',row).click()
      const dlg=page.getByRole('dialog'),run=()=>action('/query',()=>btn('执行',dlg).click())
      const before=await run()
      assert.deepEqual(before.rows,m.baseline.result)
      assert.deepEqual(sorted(before.sources.map(x=>x.code)),['eam','lims_ddl','wms'])
      log.before=before; await stage('首次查询，甲线合格数量为四，乙线为二。')
      try {
        log.independent_changed=probe('changed')
        log.changed=await run()
        assert.deepEqual(log.changed.rows,log.independent_changed.result)
        await dlg.getByText('同参数复查 · 新增 1 行，移出 1 行').waitFor()
        await stage('将甲线一笔入库数量从四改为六，复查显示了替换前后的两行。')
      }finally{log.independent_restored=probe('restore')}
      log.restored=await run();assert.deepEqual(log.restored.rows,m.baseline.result)
      await stage('恢复源记录，再次查询，甲线数量回到四。')
    }else if(chapter==='graph'){
      await mine()
      await page.getByRole('combobox',{name:'展开关系类型'}).click();await option('INSPECTED_AT').click()
      await search('质检批次 1')
      const neighbors=await action('/graphmine/neighbors',()=>btn('展开两跳',rowFor('质检批次 1')).click())
      const group=m.graph.edges.filter(e=>e.station==='检查站 1')
      assert.deepEqual(sorted(neighbors.edges.map(e=>e.id)),sorted(group.map(e=>e.edge)))
      for(const e of neighbors.edges){
        const truth=group.find(t=>t.edge===e.id)
        assert.deepEqual([e.source,e.target,e.type],[truth.source,truth.target,'INSPECTED_AT'])
      }
      assert.deepEqual(sorted(neighbors.nodes.map(n=>n.name)),m.graph.components['检查站 1'])
      assert.equal(neighbors.depth,2);assert.equal(neighbors.rel_type,'INSPECTED_AT')
      await page.locator('.gm-selected-head').getByText('质检批次 1',{exact:true}).waitFor()
      log.neighbors=neighbors
      await stage('从批次一沿检验关系展开两跳，可见同一检查站的十个批次。')
      await seg('最短路径')
      await search('质检批次 1');await btn('起点',rowFor('质检批次 1')).click()
      await search('质检批次 4');await btn('终点',rowFor('质检批次 4')).click()
      log.path=await action('/graphmine/shortest-path',()=>btn('查找最短路径').click())
      assert.equal(log.path.length,m.graph.shortest[0])
      assert.deepEqual(log.path.nodes.map(n=>n.name),['质检批次 1','检查站 1','质检批次 4'])
      await page.locator('.gm-path-chain').scrollIntoViewIfNeeded()
      await stage('批次一到批次四的最短路径经过检查站一，共两跳。箭头给出存储方向。')
      await search('质检批次 2');await btn('终点',rowFor('质检批次 2')).click()
      log.unreachable=await action('/graphmine/shortest-path',()=>btn('查找最短路径').click())
      assert.equal(log.unreachable.found,false);assert.equal(m.graph.shortest[1],null)
      await page.getByText(/在最大深度.*没有连通路径/).waitFor()
      assert.equal(await page.locator('.gm-path-chain').count(),0)
      await stage('改查批次二，两个批次不连通。上一次的路径已从画布清除。')
      await seg('社区发现')
      log.community=await action('/graphmine/communities',()=>btn('发现社区').click())
      const c=log.community
      assert.equal(c.seed,42);assert.equal(c.sampled,false);assert.equal(c.scanned_nodes,33);assert.equal(c.scanned_edges,30)
      assert.equal(c.communities.length,3)
      const sets=Object.values(Object.groupBy(c.nodes,n=>c.assignment[n.id])).map(ns=>sorted(ns.map(n=>n.name)).join('|')).sort()
      assert.deepEqual(sets, Object.values(m.graph.components).map(ns=>ns.join('|')).sort())
      await page.getByText('Louvain · 随机种子 42').waitFor()
      const colors=await page.locator('.gm-community-head .gm-node-dot').evaluateAll(es=>es.map(e=>getComputedStyle(e).backgroundColor))
      assert.equal(new Set(colors).size,3);log.colors=colors
      await stage('全图三十三个节点分成三个社区。各社区成员与数据库中的检查站分组逐一吻合。')
      await page.locator('.gm-canvas').scrollIntoViewIfNeeded()
      const points=await page.evaluate(colors=>colors.map(color=>{
        const rgb=color.match(/\d+/g).slice(0,3).map(Number)
        for(const canvas of document.querySelectorAll('.gm-canvas canvas')){
          const {width:w,height:h}=canvas
          const pixels=canvas.getContext('2d')?.getImageData(0,0,w,h).data
          if(!pixels)continue
          const hit=(x,y)=>{const p=(y*w+x)*4;return pixels[p+3]>240 && rgb.every((v,i)=>Math.abs(pixels[p+i]-v)<=2)}
          for(let y=2;y<h-2;y++)for(let x=2;x<w-2;x++){
            if(hit(x,y)&&hit(x-2,y)&&hit(x+2,y)&&hit(x,y-2)&&hit(x,y+2)){
              const r=canvas.getBoundingClientRect()
              return {x:r.left+x*r.width/w,y:r.top+y*r.height/h}
            }
          }
        }
      }),colors)
      assert.ok(points.every(Boolean),'画布应同时展示三个社区')
      await page.mouse.click(points[0].x,points[0].y)
      const selected=page.locator('.gm-selected')
      await selected.waitFor()
      const name=await selected.locator('.gm-selected-head b').innerText()
      const known=c.nodes.find(n=>n.name===name)
      assert.ok(known)
      const props=await selected.locator('.gm-prop').allTextContents()
      assert.ok(props.includes('name'+known.name) && props.includes('id'+known.props.id))
      log.clicked={name,properties:props}
      await selected.scrollIntoViewIfNeeded()
      await stage('点击画布中的节点，可以核对它的名称和库内编号。')
    }else if(chapter==='candidates'){
      await mine();await seg('模式回写')
      log.pattern=await action('/graphmine/patterns',()=>btn('发现关系模式').click())
      assert.equal(log.pattern.patterns[0].count,30)
      log.preview=await action('/graphmine/writeback',()=>btn('预览回写清单').click())
      if(log.preview.would_create.some(x=>x.ref===ref)){
        await stage('三十条检验关系推导出多对一模式。预览列出将写入的实体、关系和属性。')
        log.write=await action('/graphmine/writeback',()=>page.getByRole('button',{name:/确认写入.*个草稿/}).click())
        assert.equal(log.write.dry_run,false);assert.equal(log.write.reference_errors.length,0)
      }else{
        assert.ok([...log.preview.reused,...log.preview.skipped].some(x=>x.ref===ref))
        await stage('这个模式已写入过草稿，再次预览会标明已有对象。')
      }
      await go('model/ontology')
      await page.getByRole('textbox',{name:'检索本体对象'}).fill(ref)
      await page.getByRole('row').filter({hasText:ref}).getByText(/relationship_pattern/).waitFor()
      await stage('本体草稿保留了来源图库和推导规则，发布前可以复核。')
    }else if(chapter==='evolution'){
      const key=Date.now().toString(36)
      let first='纸板质检-'+key+'-v1'
      const second='纸板质检-'+key+'-v2'
      async function edit(label,from,to,cardinality){
        await go('model/ontology')
        await page.getByRole('textbox',{name:'检索本体对象'}).fill(ref)
        const row=page.getByRole('row').filter({hasText:ref})
        await btn('编辑',row).click()
        const dlg=page.getByRole('dialog'),inputs=dlg.locator('input.ant-input')
        await inputs.nth(1).fill(label);await inputs.nth(2).fill(from);await inputs.nth(3).fill(to)
        await dlg.getByRole('combobox').click();await option(cardinality).click()
        const r=await action('/semantic/objects/'+ref,()=>btn('保存草稿',dlg).click(),'PUT')
        await dlg.waitFor({state:'hidden'})
        return r
      }
      await edit('批次在站点受检',batch,station,'many_to_one')
      const baseline=active()
      let id
      if(baseline.relation?.label==='批次在站点受检' && baseline.relation?.from===batch && baseline.relation?.to===station){
        first=baseline.label;id=baseline.id
      }else{id=await publish(first)}
      log.first=await published(first,batch,station,'many_to_one')
      await stage('第一版发布后，下游查询显示批次指向站点，多个批次对应一个站点。')
      await edit(revised,station,batch,'one_to_many')
      log.while_draft=await published(first,batch,station,'many_to_one')
      await stage('工作区已调转关系方向。重新查询生效版，仍返回第一版的多对一关系。')
      await publish(second)
      log.second=await published(second,station,batch,'one_to_many')
      assert.equal(log.second.relation.rel,revised)
      await stage('发布第二版后，查询改为站点指向批次，一个站点负责多个批次。')
      await go('model/releases')
      let row=page.getByRole('row').filter({hasText:second})
      log.diff=await action('/diff',()=>row.locator('button').filter({hasText:/对\s*比/}).click(),'GET')
      assert.ok(log.diff.changed.some(x=>x.ref===ref))
      await stage('版本差异列出了这条业务关系的变更。')
      await page.locator('.ant-drawer-close').click()
      row=page.getByRole('row').filter({hasText:first})
      await row.locator('button').filter({hasText:'回滚到此版本'}).click()
      await action('/'+id+'/activate',()=>btn('确认切换').click())
      log.rollback=await published(first,batch,station,'many_to_one')
      assert.deepEqual(log.first,log.rollback)
      await stage('回滚到第一版，再查同一个实体，关系名称、方向和基数全部恢复。')
    }else{throw new Error('未知章节')}
    const video=page.video();await ctx.close()
    const dest=path.join(out,chapter+'.webm')
    await video.saveAs(dest);await video.delete()
    fs.writeFileSync(path.join(out,chapter+'.json'),JSON.stringify({chapter,run:m.run,cues,checks:log},null,2))
  }catch(e){
    if(page){console.error((await page.locator('body').innerText()).slice(-1300));await page.screenshot({path:path.join(out,chapter+'-error.png')}).catch(()=>{})}
    throw e
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
