// Boundary checks use the live browser and a real in-flight model request. No DDL is applied.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = process.env.PLAYWRIGHT_DIR
  ? require(path.join(process.env.PLAYWRIGHT_DIR, 'playwright-core')) : require('playwright')

async function main() {
  const [base, output] = process.argv.slice(2)
  assert.ok(base && output && process.env.FIELD_APP_PASSWORD, '需要 Core 地址、输出 JSON 和 FIELD_APP_PASSWORD')
  const browser = await chromium.launch({channel: 'chrome'})
  const passed = []
  try {
    const ctx = await browser.newContext()
    const login = await ctx.request.post(base + '/api/v1/auth/login', {data: {
      username: 'admin', password: process.env.FIELD_APP_PASSWORD }})
    assert.ok(login.ok())
    const page = await ctx.newPage()
    await page.goto(base + '/#/ddl')
    await page.locator('.ant-select').first().click()
    await page.locator('.ant-select-item-option').filter({hasText: '设备与能源台账'}).click()
    const draft = page.getByRole('button', {name: '生成建表语句'})
    await page.getByLabel('建表需求').fill('纸板质检批号作为主键，存储检验日期。')
    const response = page.waitForResponse(r => r.url().endsWith('/ddl/draft'), {timeout: 190000})
    const request = page.waitForRequest(r => r.url().endsWith('/ddl/draft'))
    await draft.click()
    await request
    await page.getByPlaceholder('batch_release', {exact: true}).fill('qc_new_input')
    assert.ok((await response).ok())
    await page.waitForTimeout(250)
    assert.equal(await page.locator('.ddl-statements').count(), 0)
    passed.push('真实模型请求进行中修改目标，旧响应到达后未显示或启用过期草案')

    await page.locator('.ant-segmented-item').filter({hasText:'数据样本'}).click()
    const file = page.getByLabel('选择样本文件')
    for (const [name, buffer, error] of [
      ['a.csv', Buffer.from('a,b\n1,2,3'), '样本每行字段数必须与表头一致'],
      ['a.csv', Buffer.from([0xff, 0xff]), '无法读取样本，请使用 UTF-8 编码'],
      ['a.json', Buffer.from('{"a":1}'), 'JSON 样本必须是非空对象数组'],
      ['a.csv', Buffer.alloc(1048577), '请选择 1 MiB 以内的 UTF-8 样本文件']
    ]) {
      await file.setInputFiles({name, mimeType: 'application/octet-stream', buffer})
      await page.getByText(error, {exact:true}).first().waitFor()
      assert.equal(await page.locator('.ddl-statements').count(), 0)
      passed.push(error)
    }
    const raw = '[{"seq_id":1,"code":"0007","wide":9007199254740993,"fee":0.0750}]'
    await file.setInputFiles({name:'precise.json', mimeType:'application/json', buffer:Buffer.from(raw)})
    const pending = page.waitForResponse(r => r.url().endsWith('/ddl/draft'))
    await draft.click()
    const reply = await pending
    assert.ok(reply.ok())
    assert.deepEqual(reply.request().postDataJSON().sample.rows[0], ['1','0007','9007199254740993','0.0750'])
    passed.push('JSON 的前导零、超出 JavaScript 安全整数范围的 ID、小数尾零按原始字面量送达建模服务')
    fs.writeFileSync(output, JSON.stringify({at:new Date().toISOString(), passed}, null, 2))
    console.log(passed.length + ' 项通过')
  } finally { await browser.close() }
}
main().catch(err => { console.error(err); process.exitCode = 1 })
