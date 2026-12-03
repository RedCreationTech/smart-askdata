// Both editor commands and the acceptance probe call the local product API.
const BASE = 'http://127.0.0.1:13111/api/v1'
async function post(route, data, cookie) {
  const response = await fetch(BASE + route, {method:'POST', redirect:'error',
    headers:{'Content-Type':'application/json', ...(cookie ? {Cookie:cookie} : {})},
    body:JSON.stringify(data), signal:AbortSignal.timeout(600000)})
  const result = await response.json()
  if (!response.ok) throw new Error(route+' HTTP '+response.status+' '+(result.error?.message || '请求失败'))
  return {result, headers:response.headers}
}
async function connect(username,password) {
  const {headers} = await post('/auth/login',{username,password})
  const cookie = headers.getSetCookie().map(value=>value.split(';')[0]).join('; ')
  if (!cookie) throw new Error('登录未取得会话')
  return async (path,data) => (await post(path,data,cookie)).result
}
async function generate(request,text,instruction,columns) {
  return request('/parse/codegen',{file_name:'sample.txt',text,instruction,columns})
}
async function preview(request,text,code) {
  return request('/parse/run',{file_name:'sample.txt',text,code})
}
module.exports = {connect,generate,preview}
