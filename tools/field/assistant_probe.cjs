// Run the exact installed extension client. Output never includes a session cookie.
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const {randomBytes,createHash} = require('node:crypto')
async function run(client,out) {
  const request=await client.connect('admin',process.env.FIELD_APP_PASSWORD)
  const id=randomBytes(4).toString('hex'), tables=[]
  for(const [i,sep,field] of [[0,'|','lot'],[1,';','batch']]){
    const columns=[field,'qty']
    const rows=[['A'+id,'12'],['B'+id,'7']]
    const text=rows.map(r=>r.join(sep)).join('\n')
    const instruction='每行两个字段，用字符 '+sep+' 分隔。按行拆分，去掉空行。两个值均保留为字符串。'
    const result=await client.generate(request,text,instruction,columns)
    assert.equal(result.model,'qwen2.5-coder-3b-field')
    const frame=await client.preview(request,text,result.code)
    assert.deepEqual(frame.columns,columns)
    assert.deepEqual(frame.rows,rows)
    const file=path.join(out,'parser-'+i+'.py');fs.writeFileSync(file,result.code)
    tables.push({text,instruction,columns,rows,model:result.model,attempts:result.attempts,
      code_file:path.basename(file),code_sha256:createHash('sha256').update(result.code).digest('hex')})
  }
  fs.writeFileSync(path.join(out,'assistant.json'),JSON.stringify({samples:tables},null,2))
}
if (require.main===module) run(require(path.resolve(process.argv[2])),process.argv[3]).catch(e=>{console.error(e);process.exitCode=1})
module.exports={run}
