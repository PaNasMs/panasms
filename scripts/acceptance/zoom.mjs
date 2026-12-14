/** Run against full Chromium. The headless shell can ignore profile preferences. */
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

import { tabTo } from './keyboard.mjs'

const root = resolve(process.argv[2] ?? 'frontend')
const require = createRequire(resolve(root, 'package.json'))
const { chromium, expect } = require('@playwright/test')
const { createServer } = await import(pathToFileURL(require.resolve('vite')).href)
const server = await createServer({ root, server: { host: '127.0.0.1', port: 0 } })

async function exercise(zoom, textSize) {
  const profile = await mkdtemp(join(tmpdir(), 'panasms-zoom-'))
  let context
  try {
    await mkdir(join(profile, 'Default'))
    const preferences = { partition: { default_zoom_level: { x: Math.log(zoom) / Math.log(1.2) } } }
    await writeFile(join(profile, 'Default', 'Preferences'), JSON.stringify(preferences))
    context = await chromium.launchPersistentContext(profile, {
      ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chromium' }),
      headless: true,
      viewport: { width: 1280, height: 1000 },
    })
    const page = await context.newPage()
    await page.route('**/api/v1/**', route => route.fulfill({ json: [] }))
    await page.goto('http://127.0.0.1:' + server.httpServer.address().port + '/tests/dialogs.html')
    const open = page.getByRole('button', { name: 'Open form' })
    await expect(open).toBeVisible()
    assert.deepEqual(await page.evaluate(() => [innerWidth, devicePixelRatio]), [1280 / zoom, zoom])
    if (textSize === 2) await page.addStyleTag({ content: 'html { font-size: 32px !important }' })
    await expect(page.locator('html')).toHaveCSS('font-size', 16 * textSize + 'px')
    await tabTo(page, open)
    await expect(open).toBeFocused()
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('dialog', { name: 'Example settings' })
    await expect(dialog).toBeVisible()
    const field = dialog.getByRole('textbox', { name: 'Name' })
    for (const control of [
      field,
      dialog.getByRole('button', { name: 'Cancel' }),
      dialog.getByRole('button', { name: 'Save' }),
      dialog.locator('.close-icon'),
    ]) {
      await tabTo(page, control)
      await expect(control).toBeFocused()
      await expect(control).toBeInViewport({ ratio: 1 })
    }
    assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
    await page.keyboard.press('Escape')
    await expect(open).toBeFocused()
    console.log('PASS dialog at browser zoom', zoom, 'and root font factor', textSize)
  } finally {
    await context?.close()
    await rm(profile, { recursive: true, force: true })
  }
}

try {
  await server.listen()
  await exercise(4, 1)
  await exercise(1, 2)
} finally {
  await server.close()
}
