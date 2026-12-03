/* 从空白画布通过界面创建、连线并试算质量规则与去重。 */
const fs = require('fs'); const path = require('path')
const { chromium } = require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core'))
const base = process.env.CORE_BASE || 'http://127.0.0.1:13441'
const out = path.resolve(process.env.EVIDENCE_DIR || 'docs/acceptance/evidence/field-unseen-20261116/ui-canvas')
const sprint = process.env.FIELD_FLOW_RESULT ? JSON.parse(fs.readFileSync(process.env.FIELD_FLOW_RESULT)) : null
const expected = JSON.parse(fs.readFileSync(process.env.FIELD_EXPECTED || 'demo/field-exercise-20261116/expected.json'))
const result = { at: new Date().toISOString(), checks: [], scope: '独立项目真实页面；手工创建画布，合成数据' }
const check = (name, ok, detail={}) => { result.checks.push({name, ok:!!ok, detail}); console.log(`${ok?'PASS':'FAIL'} ${name}`); if (!ok) throw Error(name) }
async function main () {
  fs.mkdirSync(out, {recursive:true}); let phase='start'
  const browser = await chromium.launch({headless:true, channel:process.env.FIELD_BROWSER_CHANNEL || undefined})
  const page = await browser.newPage({viewport:{width:1800,height:1200},locale:'zh-CN'})
  try {
    await page.goto(base); await page.fill('#login-username','admin'); await page.fill('#login-password','demo123')
    await page.click('button:has-text("登录")'); await page.waitForSelector('.ant-layout-sider')
    await page.goto(base+'/#/pipelines'); await page.locator('.pl-side-head button', {hasText:'新建'}).click()
    await page.locator('.pl-name').fill('现场新数据手工治理')
    await page.locator('.pl-code').fill(sprint ? 'manual_' + Date.now() : 'field_unseen_manual')
    phase='add_nodes'
    const plane=page.locator('.pl-plane')
    for (const [label,x] of [['数据源',90],['质量规则',280],['去重',470],['输出',660]]) {
      await page.locator('.pl-palette-item', {hasText:label}).dragTo(plane,{targetPosition:{x,y:140}})
    }
    for (const type of ['source','quality','deduplicate','output']) await page.locator('.pl-node-'+type).waitFor()
    check('ui_nodes_added',true)
    phase='configure_source'
    await page.locator('.pl-node-source').click()
    await page.locator('.pl-inspector .ant-select').first().click()
    if (sprint) await page.locator('.pl-inspector input[role="combobox"]').first().fill('sprint_volume')
    await page.getByText(sprint ? '现场赛容量样本 · sprint_volume' : '现场新巡检源 · field_unseen_ro',{exact:true}).last().click()
    if (sprint) await page.getByPlaceholder('public / dbo / SYSDBA').fill('field_bench')
    await page.locator('.pl-inspector input[placeholder="表名, 如 sales_order"]').fill(sprint ? sprint.input_table : 'sensor_check')
    phase='configure_quality'
    await page.locator('.pl-node-quality').click()
    await page.locator('.pl-inspector textarea').fill(expected.quality_condition)
    phase='configure_dedup'
    await page.locator('.pl-node-deduplicate').click()
    await page.locator('.pl-inspector textarea[placeholder="person_id"]').fill(expected.deduplicate_key)
    await page.locator('.pl-inspector textarea[placeholder="updated_at DESC"]').fill(expected.retention_order)
    phase='connect_nodes'
    for (const [a,b] of [['source','quality'],['quality','deduplicate'],['deduplicate','output']]) {
      await page.locator(`.pl-node-${a} .pl-port-out`).click()
      await page.locator(`.pl-node-${b} .pl-port-in`).click()
    }
    await page.waitForFunction(() => document.querySelectorAll('.pl-edge').length === 3)
    check('ui_connected_three_edges', await page.locator('.pl-edge').count()===3)
    await page.screenshot({path:path.join(out,'manual-canvas.png'),fullPage:true})
    phase='preview'
    const pr=page.waitForResponse(r=>r.url().endsWith('/pipelines/0/preview')&&r.request().method()==='POST',{timeout:90000})
    await page.locator('.pl-toolbar button',{hasText:'试算'}).click(); const response=await pr; const value=await response.json()
    check('preview_http',response.status()===200,{http:response.status(),error:value.error})
    const names=value.columns.map(c=>c.name||c)
    const ids=value.rows.map(row=>row[names.indexOf('sample_id')]).sort((a,b)=>a-b)
    check('ui_preview_matches_frozen_expected',JSON.stringify(ids)===JSON.stringify(expected.published_ids || expected.deduplicated_ids)&&!value.truncated,{ids,warnings:value.warnings,truncated:value.truncated})
    await page.screenshot({path:path.join(out,'manual-preview.png'),fullPage:true})
    await page.getByRole('button',{name:'关闭',exact:true}).last().click()
    phase='save'
    const sr=page.waitForResponse(r=>r.url().endsWith('/api/v1/pipelines')&&r.request().method()==='POST')
    await page.locator('.pl-toolbar button',{hasText:'保存'}).click();const saved=await sr;const data=await saved.json()
    check('ui_save_pipeline',saved.status()===201,{http:saved.status(),id:data.id})
  } catch(error) {
    result.error={phase,message:error.message}; console.error('STOP',phase,error.message)
    await page.screenshot({path:path.join(out,'failure-'+phase+'.png'),fullPage:true}).catch(()=>{})
  } finally {
    result.passed=result.checks.filter(x=>x.ok).length;result.total=result.checks.length;result.completed=!result.error
    fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2)+'\n');await browser.close()
    if(result.error||result.checks.some(x=>!x.ok))process.exitCode=1
  }
}
main().catch(e=>{console.error(e);process.exitCode=1})
