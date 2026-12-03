// Ant Select renders a moving window. Scroll the open dropdown as a user would.
async function selectVisibleOption(page, label) {
  const dropdown = page.locator('.ant-select-dropdown:visible').last()
  const option = dropdown.locator('.ant-select-item-option').filter({hasText:label}).first()
  await dropdown.waitFor()
  const holderSelector = await dropdown.evaluate(el => {
    const parent=Array.from(el.querySelectorAll('*')).find(n => n.scrollHeight>n.clientHeight+2 && n.clientHeight>0
      && n.querySelector('.ant-select-item-option') && ['auto','scroll','hidden'].includes(getComputedStyle(n).overflowY))
    if(parent) parent.dataset.qaScrollList='true'
    return Boolean(parent)
  })
  if(!holderSelector) return option.click()
  const scroll = dropdown.locator('[data-qa-scroll-list="true"]').first()
  await scroll.evaluate(el => { el.scrollTop = 0 })
  for (let step = 0; step < 80; step++) {
    if (await option.count()) {
      const visible = await option.evaluate(el => {
        const rect = el.getBoundingClientRect(), x = rect.x + rect.width/2, y = rect.y + rect.height/2
        return el.contains(document.elementFromPoint(x,y))
      })
      if (visible) return option.click({timeout:2500})
    }
    const moved = await scroll.evaluate(el => {
      const top=el.scrollTop
      el.scrollBy(0,Math.max(48,el.clientHeight/2))
      return top!==el.scrollTop
    })
    if (!moved) break
    await page.waitForTimeout(75)
  }
  throw new Error('数据源选项不可见 '+label)
}
module.exports = {selectVisibleOption}
