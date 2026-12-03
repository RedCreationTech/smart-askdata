/* User-initiated full navigation. Only count a visible, usable business screen. */
(() => {
  const url = new URL(location.href)
  if (url.searchParams.get('screenTime') !== '1') return
  const screens = {
    '/sources': ['数据源列表', 'a.metric-link[href*="/sources/"]', '数据源记录可见'],
    '/parse': ['多模态解析', '.parse-source-bar button', '文件上传入口可用'],
    '/pipelines': ['治理编排', '.pl-side-item .pl-side-name', '已保存的编排可见'],
    '/graph-mine': ['图关系挖掘', '.gm-overview .ant-tag', '图库统计已返回'],
    '/assets': ['资产目录', '.ant-table-tbody .ant-table-row', '首条授权资产可见'],
    '/': ['登录', '#login-username', '登录表单可用']
  }
  const initialHash = location.hash
  const screen = screens[initialHash.replace(/^#/, '') || '/']
  if (!screen) return
  const panel = document.createElement('aside')
  panel.className = 'screen-timing'
  panel.setAttribute('aria-label', '首屏计时结果')
  const title = document.createElement('strong')
  title.textContent = screen[0] + ' · 首屏计时'
  const value = document.createElement('output')
  value.textContent = '等待业务内容'
  const detail = document.createElement('small')
  detail.textContent = '从本次整页导航开始计时'
  const close = document.createElement('button')
  close.textContent = '关闭'
  close.addEventListener('click', () => {
    panel.remove()
    url.searchParams.delete('screenTime')
    history.replaceState(history.state, '', url.pathname + url.search + location.hash)
  })
  panel.append(title, value, detail, close)
  document.body.append(panel)
  let done = false
  function interrupt(reason) {
    done = true
    value.textContent = '本次未计入'
    detail.textContent = reason
    delete value.dataset.ms
  }
  addEventListener('hashchange', () => { panel.remove(); done = true }, { once: true })
  document.addEventListener('visibilitychange', () => {
    if (!done && document.hidden) interrupt('页面转入后台，请在前台重新测量')
  })
  function visibleTarget() {
    const el = document.querySelector(screen[1])
    return el && el.getClientRects().length > 0 && !el.disabled
  }
  function check() {
    if (done || !panel.isConnected) return
    if (document.hidden) return interrupt('请在前台重新测量')
    if (visibleTarget()) {
      requestAnimationFrame(() => {
        if (done || !panel.isConnected) return
        if (!visibleTarget()) return requestAnimationFrame(check)
        done = true
        const ms = performance.now()
        value.dataset.ms = ms.toFixed(2)
        value.textContent = (ms / 1000).toFixed(3) + ' 秒'
        detail.textContent = screen[2] + ' · 当前浏览器缓存'
      })
    } else if (performance.now() >= 30000) {
      interrupt('30 秒内未出现目标内容，请检查权限、数据和服务')
    } else {
      requestAnimationFrame(check)
    }
  }
  requestAnimationFrame(check)
})()
