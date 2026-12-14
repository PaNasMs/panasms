/** Keep a broken tab cycle from hanging the browser job. */
export async function tabTo(page, control, key = 'Tab') {
  await control.waitFor({ state: 'visible', timeout: 5000 })
  for (let step = 0; step < 48; step++) {
    await page.keyboard.press(key)
    if (await control.evaluate(el => el === document.activeElement)) return
  }
  throw Error(key + ' did not reach ' + control)
}
