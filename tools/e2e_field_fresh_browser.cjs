/* 新合成样本的隔离现场流程：界面操作与独立 PostgreSQL 直连对照。 */
const fs = require('fs')
const path = require('path')
const { execFileSync } = require('child_process')
const moduleDir = process.env.PLAYWRIGHT_DIR || path.resolve('apps/core/node_modules')
const { chromium } = require(path.join(moduleDir, 'playwright'))
const base = process.env.CORE_BASE || 'http://127.0.0.1:13441'
const fixture = path.resolve('demo/field-exercise-20261116')
const out = path.resolve(process.env.EVIDENCE_DIR || 'docs/acceptance/evidence/field-unseen-20261116')
const expected = JSON.parse(fs.readFileSync(path.join(fixture, 'expected.json')))
const checks = []
const evidence = { at: new Date().toISOString(), environment: '独立 Compose 项目；真实 PostgreSQL，源库与靶库是同一实例的不同数据库',
  sample_scope: '本次新建的合成样本；编写者自行标注，非第三方独立盲测', checks, observations: [] }
function check (name, ok, detail = {}) {
  checks.push({ name, ok: !!ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}: ${JSON.stringify(detail)}`)
  if (!ok) throw Error(name)
}
function direct (db, sql) {
  const safe = `'${sql.replace(/'/g, "'\\''")}'`
  const command = `docker exec field-unseen-20261116-pg-1 psql -X -v ON_ERROR_STOP=1 -U postgres -d ${db} -Atqc ${safe}`
  return execFileSync('ssh', ['-o', 'BatchMode=yes', 'gpu', command], { encoding: 'utf8', timeout: 30000 }).trim()
}
function idset (value) { return [...value].sort((a, b) => a - b) }
function same (a, b) { return JSON.stringify(a) === JSON.stringify(b) }
async function main () {
  fs.mkdirSync(out, { recursive: true })
  const raw = JSON.parse(direct('field_source', "SELECT json_agg(row_to_json(t) ORDER BY sample_id) FROM (SELECT sample_id, asset_code, revision, inspection_state, temperature, note FROM public.sensor_check) t"))
  check('independent_source_baseline', raw.length === expected.source_row_count, { rows: raw.length, ids: raw.map(x => x.sample_id) })
  let readonlyDenied = false; let permissionError = ''
  try {
    execFileSync('ssh', ['gpu', "docker exec -e PGPASSWORD=ephemeral_read_only field-unseen-20261116-pg-1 psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -U field_ro -d field_source -c 'BEGIN; DELETE FROM public.sensor_check WHERE sample_id=101; ROLLBACK'"], { encoding: 'utf8', timeout: 30000, stdio: ['ignore', 'pipe', 'pipe'] })
  } catch (error) {
    permissionError = String(error.stderr || '').trim().split('\n')[0]
    readonlyDenied = /permission denied|read.only transaction/i.test(permissionError)
  }
  const sourceWriteGrant = direct('field_source', "SELECT has_table_privilege('field_ro','public.sensor_check','DELETE')")
  check('source_readonly_write_denied', readonlyDenied && sourceWriteGrant === 'f', { error: permissionError, delete_granted: sourceWriteGrant })
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1100 }, locale: 'zh-CN' })
  const shot = name => page.screenshot({ path: path.join(out, name + '.png'), fullPage: true })
  let currentPhase = 'login'
  try {
    await page.goto(base, { waitUntil: 'domcontentloaded' })
    await page.fill('#login-username', 'admin')
    await page.fill('#login-password', 'demo123')
    await page.click('button:has-text("登录")')
    await page.waitForSelector('.ant-layout-sider', { timeout: 60000 })
    check('ui_login', true)
    async function createSource (name, code, database, user, password, wantReadonly) {
      await page.goto(base + '/#/sources')
      const listResponse = await page.request.get(base + '/api/v1/datasources')
      const existing = ((await listResponse.json()).items || []).find(x => x.code === code)
      if (existing) {
        check('existing_identity_' + code, existing.type === 'postgresql' && existing.conn?.host === 'pg' &&
          existing.conn?.database === database && existing.conn?.user === user, { id: existing.id, reused: true })
        await page.locator('.ant-table-tbody tr', { hasText: name }).first().click()
        await page.waitForURL(/#\/sources\/\d+/, { timeout: 30000 })
        const savedTest = page.waitForResponse(r => r.url().endsWith(`/datasources/${existing.id}/test`) && r.request().method() === 'POST')
        await page.getByRole('button', { name: '测试连接', exact: true }).click()
        const res = await savedTest; const data = await res.json()
        check('connection_' + code, res.status() === 200 && data.ok && data.readonly === wantReadonly,
          { http: res.status(), readonly: data.readonly, version: data.version, reused: true })
        return existing.id
      }
      await page.getByRole('button', { name: '新建数据源' }).click()
      await page.fill('#ds-name', name); await page.fill('#ds-code', code)
      await page.fill('#ds-host', 'pg'); await page.fill('#ds-database', database)
      await page.fill('#ds-user', user); await page.fill('#ds-password', password)
      await page.getByRole('button', { name: '下一步' }).click()
      const test = page.waitForResponse(r => r.url().endsWith('/datasource-tests') && r.request().method() === 'POST')
      await page.getByRole('button', { name: '测试连接', exact: true }).click()
      const resp = await test; const info = await resp.json()
      check('connection_' + code, resp.status() === 200 && info.ok && info.readonly === wantReadonly,
        { http: resp.status(), readonly: info.readonly, version: info.version })
      await page.getByRole('button', { name: '下一步' }).click()
      const created = page.waitForResponse(r => r.url().endsWith('/datasources') && r.request().method() === 'POST')
      await page.getByRole('button', { name: '保存并扫描' }).click()
      const cr = await created; const body = await cr.json()
      check('saved_' + code, cr.status() === 201 && body.code === code, { http: cr.status(), id: body.id })
      await page.getByText('已接入 ' + name, { exact: false }).waitFor({ timeout: 90000 })
      await page.getByRole('button', { name: '查看表结构' }).click()
      await page.waitForURL(/#\/sources\/\d+/, { timeout: 30000 })
      return body.id
    }
    currentPhase = 'source_wizard'
    const sourceId = await createSource('现场新巡检源', 'field_unseen_ro', 'field_source', 'field_ro', 'ephemeral_read_only', true)
    const tableResp = await page.request.get(base + `/api/v1/datasources/${sourceId}/tables`)
    const tables = await tableResp.json()
    const sensor = (tables.items || []).find(t => t.table_name === 'sensor_check')
    check('metadata_tables', !!sensor && (tables.items || []).length === 2, { table_names: (tables.items || []).map(t => t.table_name) })
    const detailResp = await page.request.get(base + `/api/v1/tables/${sensor.id}`)
    const detail = await detailResp.json()
    const cols = Object.fromEntries((detail.columns || []).map(c => [c.column_name, c]))
    check('metadata_columns_keys_comments', Object.keys(cols).length === 6 && cols.sample_id?.is_pk &&
      cols.asset_code?.fk_ref === 'public.workshop_asset.asset_code' && cols.asset_code?.comment === '设备编码',
    { columns: Object.keys(cols), pk: cols.sample_id?.is_pk, fk: cols.asset_code?.fk_ref, comment: cols.asset_code?.comment })
    await page.fill('#table-search', 'sensor_check')
    await page.locator('.ds-tables .ant-table-tbody tr', { hasText: 'sensor_check' }).first().click()
    const sampleResponse = page.waitForResponse(r => r.url().includes(`/tables/${sensor.id}/sample?`))
    await page.locator('.ant-tabs-tab', { hasText: '样例数据' }).click()
    const sample = await (await sampleResponse).json()
    const sampleRecords = sample.rows.map(row => Object.fromEntries(sample.columns.map((c, i) => [c, row[i]])))
    check('ui_preview_all_values', same(sampleRecords, raw), { rows: sample.rows.length, pageable: sample.pageable, has_more: sample.has_more })
    await shot('01-source-preview')
    const profileResponse = page.waitForResponse(r => r.url().includes(`/tables/${sensor.id}/profile`) && r.request().method() === 'POST', { timeout: 90000 })
    await page.locator('.ant-tabs-tab', { hasText: '全量数据画像' }).click()
    const prof = await (await profileResponse).json()
    const ptemp = (prof.columns || []).find(c => c.name === 'temperature')
    check('ui_full_profile_matches_baseline', prof.row_count === 9 && ptemp?.null_count === 1,
      { rows: prof.row_count, temperature_null_count: ptemp?.null_count, temperature_distinct: ptemp?.distinct_count })
    await shot('02-full-profile')
    currentPhase = 'target_wizard'
    const targetId = await createSource('现场隔离写入靶库', 'field_unseen_write', 'field_target', 'field_writer', 'ephemeral_target_write', false)
    currentPhase = 'file_parse'
    await page.goto(base + '/#/parse')
    await page.locator('input[type="file"]').setInputFiles(path.join(fixture, 'inspection_offline.csv'))
    const detected = page.waitForResponse(r => r.url().endsWith('/parse/detect') && r.request().method() === 'POST')
    await page.getByRole('button', { name: '识别格式' }).click()
    const dr = await detected; const parsed = await dr.json()
    check('ui_file_detect_and_exact_cells', dr.status() === 200 && parsed.detect?.format === expected.offline_format &&
      same(parsed.parse?.columns, expected.offline_columns) && same(parsed.parse?.rows, expected.offline_rows),
    { http: dr.status(), format: parsed.detect?.format, columns: parsed.parse?.columns, rows: parsed.parse?.rows, expected_rows: expected.offline_rows })
    const multiline = page.locator('.parse-frame .ant-table-tbody tr', { hasText: '0013' }).first().locator('td').nth(2)
    const multilineText = await multiline.innerText()
    const whitespace = await multiline.evaluate(el => getComputedStyle(el).whiteSpace)
    check('ui_multiline_visible', multilineText === '第一行\n第二行' && whitespace === 'pre-wrap', { text: multilineText, white_space: whitespace })
    await shot('03-file-parse')
    const downloadEvent = page.waitForEvent('download', { timeout: 30000 })
    await page.getByRole('button', { name: '导出全量 JSON' }).click()
    const download = await downloadEvent; const downloaded = path.join(out, 'offline-export.json')
    await download.saveAs(downloaded)
    const exported = JSON.parse(fs.readFileSync(downloaded, 'utf8'))
    check('ui_full_export', same(exported, expected.offline_rows.map(r => Object.fromEntries(expected.offline_columns.map((c, i) => [c, r[i]])))),
      { exported_rows: Array.isArray(exported) ? exported.length : null })
    const priorTargetCount = Number(direct('field_target', 'SELECT COUNT(*) FROM public.imported_inspection'))
    if (priorTargetCount === 0) {
      await page.locator('.parse-fields .ant-select').click()
      await page.getByText('现场隔离写入靶库 · PostgreSQL', { exact: true }).last().click()
      await page.locator('input[placeholder="public"]').fill('public')
      await page.locator('input[placeholder="如 trial_report_parsed"]').fill('imported_inspection')
      const toggle = page.locator('.parse-load-bar .ant-switch')
      if (await toggle.getAttribute('aria-checked') === 'true') await toggle.click()
      const loaded = page.waitForResponse(r => r.url().includes(`/datasources/${targetId}/parse/load`) && r.request().method() === 'POST', { timeout: 90000 })
      await page.getByRole('button', { name: '写入数据源' }).click()
      const lr = await loaded; const lbody = await lr.json()
      check('ui_write_target', lr.status() === 200 && lbody.inserted === 5 && lbody.total_rows === 5,
        { http: lr.status(), inserted: lbody.inserted, total_rows: lbody.total_rows })
      await shot('04-target-load')
    } else {
      check('target_existing_prior_write', priorTargetCount === 5, { rows: priorTargetCount, note: '此前修复后页面已写入；本轮避免重复追加' })
    }
    const readback = JSON.parse(direct('field_target', 'SELECT json_agg(json_build_array(record_no,asset_code,remark,reading) ORDER BY record_no) FROM public.imported_inspection'))
    check('target_direct_readback_all_cells', same(readback, expected.offline_rows), { rows: readback, expected_rows: expected.offline_rows })
    currentPhase = 'quality_pipeline'
    const graph = { nodes: [
      { id: 's', type: 'source', x: 30, y: 60, config: { datasource: 'field_unseen_ro', schema_name: 'public', table: 'sensor_check' } },
      { id: 'q', type: 'quality', x: 230, y: 60, config: { condition: expected.quality_condition } },
      { id: 'd', type: 'deduplicate', x: 430, y: 60, config: { keys: expected.deduplicate_key, order_by: expected.retention_order } },
      { id: 'o', type: 'output', x: 630, y: 60, config: { params: [] } }
    ], edges: [{ id: 'e1', source: 's', target: 'q' }, { id: 'e2', source: 'q', target: 'd' }, { id: 'e3', source: 'd', target: 'o' }] }
    // 建立画布草稿通过 API，随后在页面查看和试算；不将此步骤冒充全程拖拽。
    const pipelineList = await (await page.request.get(base + '/api/v1/pipelines')).json()
    let pipeline = (pipelineList.items || []).find(x => x.code === 'field_unseen_quality')
    if (!pipeline) {
      const cp = await page.request.post(base + '/api/v1/pipelines', { data: { code: 'field_unseen_quality', name: '新样本质量治理链', graph } })
      pipeline = await cp.json()
      check('pipeline_created_via_api', cp.status() === 201, { http: cp.status(), id: pipeline.id })
    } else {
      check('pipeline_reused_prior_creation', true, { id: pipeline.id, code: pipeline.code })
    }
    await page.goto(base + '/#/pipelines')
    await page.locator('.pl-side-item', { hasText: '新样本质量治理链' }).click({ timeout: 30000 })
    await page.waitForSelector('.pl-node-quality')
    check('ui_quality_and_dedup_nodes_visible', await page.locator('.pl-node-quality').count() === 1 && await page.locator('.pl-node-deduplicate').count() === 1)
    await shot('05-quality-pipeline')
    const previewResponse = page.waitForResponse(r => r.url().endsWith('/pipelines/0/preview') && r.request().method() === 'POST', { timeout: 90000 })
    await page.locator('.pl-toolbar button', { hasText: '试算' }).click()
    const pv = await previewResponse; const preview = await pv.json()
    const names = preview.columns.map(c => c.name || c)
    const finalIds = idset(preview.rows.map(r => r[names.indexOf('sample_id')]))
    const outputRows = preview.rows.map(row => Object.fromEntries(names.map((name, i) => [name, row[i]]))).sort((a, b) => a.sample_id - b.sample_id)
    const expectedRows = raw.filter(row => expected.deduplicated_ids.includes(row.sample_id))
    check('ui_quality_dedup_final_exact', pv.status() === 200 && !preview.truncated && same(finalIds, expected.deduplicated_ids) && same(outputRows, expectedRows),
      { http: pv.status(), actual_ids: finalIds, expected_ids: expected.deduplicated_ids, warnings: preview.warnings, truncated: preview.truncated })
    await shot('06-quality-result')
    // 单独执行仅质量规则链，检查被排除集合，而非靠最终行数猜测。
    const qualityGraph = { nodes: [graph.nodes[0], graph.nodes[1], graph.nodes[3]], edges: [graph.edges[0], { id: 'eq', source: 'q', target: 'o' }] }
    const qr = await page.request.post(base + `/api/v1/pipelines/${pipeline.id}/preview`, { data: { graph: qualityGraph, limit: 100 } })
    const qbody = await qr.json(); const qnames = qbody.columns.map(c => c.name || c)
    const qualityIds = idset(qbody.rows.map(r => r[qnames.indexOf('sample_id')]))
    const rawIds = raw.map(x => x.sample_id)
    const excluded = rawIds.filter(x => !qualityIds.includes(x))
    const duplicates = qualityIds.filter(x => !finalIds.includes(x))
    check('quality_stage_and_exclusions', qr.status() === 200 && !qbody.truncated && same(qualityIds, expected.quality_kept_ids) && same(excluded, expected.quality_excluded_ids),
      { before: rawIds.length, after_quality: qualityIds.length, quality_kept: qualityIds, excluded, expected_excluded: expected.quality_excluded_ids })
    check('dedup_discarded_exact', same(duplicates, expected.deduplicated_out_ids), { after_dedup: finalIds.length, discarded: duplicates })
    const directExpected = JSON.parse(direct('field_source', "SELECT json_agg(sample_id ORDER BY sample_id) FROM (SELECT DISTINCT ON (asset_code) sample_id FROM public.sensor_check WHERE inspection_state = 'PASS' AND temperature IS NOT NULL AND temperature >= 0 AND temperature <= 40 ORDER BY asset_code, revision DESC, sample_id DESC) t"))
    check('direct_database_independent_quality_baseline', same(directExpected, finalIds), { direct_ids: directExpected, platform_ids: finalIds })
    const rawAfter = JSON.parse(direct('field_source', "SELECT json_agg(row_to_json(t) ORDER BY sample_id) FROM (SELECT sample_id, asset_code, revision, inspection_state, temperature, note FROM public.sensor_check) t"))
    check('source_unchanged_full_values', same(rawAfter, raw), { before_count: raw.length, after_count: rawAfter.length })
    evidence.observations.push('CSV 规则解析；未配置模型，未验证模型生成解析代码。', '编排画布通过 API 初始化，再在 UI 查看及试算；未验证从零拖拽建图。')
  } catch (e) {
    evidence.error = { phase: currentPhase, message: e.message }
    console.error('STOP', currentPhase, e.message)
    await shot('failure-' + currentPhase).catch(() => {})
  } finally {
    await browser.close()
    evidence.passed = checks.filter(c => c.ok).length
    evidence.total = checks.length
    evidence.completed = !evidence.error
    fs.writeFileSync(path.join(out, 'result.json'), JSON.stringify(evidence, null, 2) + '\n')
    if (evidence.error || checks.some(c => !c.ok)) process.exitCode = 1
  }
}
main().catch(e => { console.error(e); process.exitCode = 1 })
