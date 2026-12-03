// Runs in the real extension host with a disposable editor profile.
const fs=require('node:fs')
const path=require('node:path')
const vscode=require('vscode')
exports.run=async function(){
  const extension=vscode.extensions.getExtension('zhizhi.offline-parser')
  if(!extension || path.resolve(extension.extensionPath)!==path.resolve(process.env.FIELD_EXTENSION))
    throw Error('没有从本轮安装目录激活助手')
  const api=await extension.activate()
  await require('../assistant_probe.cjs').run(api,process.env.FIELD_PROOF)
  fs.writeFileSync(path.join(process.env.FIELD_PROOF,'extension-host.json'),JSON.stringify({
    id:extension.id,version:extension.packageJSON.version,activated:extension.isActive,editor:vscode.version}))
}
