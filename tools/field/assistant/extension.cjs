const vscode = require('vscode')
const {connect, generate, preview} = require('./client.cjs')
function activate(context) {
  const samples = new Map()
  const log = vscode.window.createOutputChannel('智治 · 本地模型')
  const command = (name,action) => context.subscriptions.push(vscode.commands.registerCommand(name,async () => {
    try { return await action() } catch(e) { vscode.window.showErrorMessage(e.message) }
  }))
  command('zhizhi.generateParser',async () => {
    const editor = vscode.window.activeTextEditor
    if (!editor) throw new Error('先打开或新建一份文本样本。')
    const text = editor.document.getText(editor.selection.isEmpty ? undefined : editor.selection)
    if (!text.trim()) throw new Error('样本为空。')
    const input = await vscode.window.showInputBox({prompt:'输出字段，按顺序用逗号分隔',ignoreFocusOut:true})
    if (!input?.trim()) return
    const columns = input.split(/[,，]/).map(x=>x.trim())
    const instruction = await vscode.window.showInputBox({prompt:'样本格式和提取要求',ignoreFocusOut:true})
    if (instruction===undefined) return
    const username=await vscode.window.showInputBox({prompt:'本机智治引擎账号',value:'admin',ignoreFocusOut:true})
    if (!username) return
    const password=await vscode.window.showInputBox({prompt:'账号口令',password:true,ignoreFocusOut:true})
    if (!password) return
    const request=await connect(username,password)
    const result=await vscode.window.withProgress({location:vscode.ProgressLocation.Notification,title:'本地模型正在生成解析代码'},
      ()=>generate(request,text,instruction,columns))
    const doc=await vscode.workspace.openTextDocument({language:'python',content:result.code})
    samples.set(doc.uri.toString(),{text,request})
    await vscode.window.showTextDocument(doc)
    log.appendLine('模型 '+result.model+'，生成尝试 '+result.attempts+'，预览记录 '+result.preview.row_count)
    vscode.window.showInformationMessage('可编辑代码，再运行「智治：对当前代码执行沙箱试跑」。')
  })
  command('zhizhi.runParser',async () => {
    const doc=vscode.window.activeTextEditor?.document
    const sample=doc && samples.get(doc.uri.toString())
    if (!sample) throw new Error('请打开本次生成的代码编辑页。')
    const result=await preview(sample.request,sample.text,doc.getText())
    log.appendLine(JSON.stringify({columns:result.columns,rows:result.rows},null,2))
    log.show(true)
  })
  context.subscriptions.push(log,vscode.workspace.onDidCloseTextDocument(doc=>samples.delete(doc.uri.toString())))
  return {connect,generate,preview}
}
module.exports={activate}
