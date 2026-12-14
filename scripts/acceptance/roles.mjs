/** Run from ci.py against the packaged core or the synthetic frontend. */
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'

import { tabTo } from './keyboard.mjs'

const root = resolve(process.argv[2] ?? 'frontend')
const require = createRequire(resolve(root, 'package.json'))
const { chromium, expect } = require('@playwright/test')

function luminance(color) {
  const match = /^rgb\((\d+), (\d+), (\d+)\)$/.exec(color)
  assert.ok(match, 'Expected opaque sRGB, received ' + color)
  const [r, g, b] = match.slice(1).map(value => {
    const v = Number(value) / 255
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

async function check(browser, role, language, theme) {
  const page = await browser.newPage({ viewport: { width: 320, height: 800 }, reducedMotion: 'reduce' })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.routeWebSocket('**/api/v1/events', () => {})
  const responses = {
    session: { username: 'operator', role },
    preferences: { language, theme, taskbar: [], taskbarMobile: [] },
    profile: { groups: [], keys: [], name: 'Operator' },
    modules: { installed: [] },
    notifications: [], jobs: [], avatar: {}, wallpaper: {},
  }
  await page.route('**/api/v1/**', route => {
    const url = new URL(route.request().url())
    const key = url.searchParams.get('view') ?? url.pathname.split('/').pop()
    return Object.hasOwn(responses, key)
      ? route.fulfill({ json: responses[key] })
      : route.fulfill({ status: 503, json: { error: 'Unavailable in fixture' } })
  })
  assert.match(process.env.FRONTEND_TEST_URL, /^http:\/\/127\.0\.0\.1:\d+$/)
  await page.goto(process.env.FRONTEND_TEST_URL + '/profile/appearance')
  const html = page.locator('html')
  await expect(html).toHaveAttribute('lang', language)
  await expect(html).toHaveAttribute('data-theme', theme.split('-')[0])
  await expect(html).toHaveAttribute('data-surface', theme.endsWith('glass') ? 'glass' : 'solid')
  const skip = page.locator('.skip-link')
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 800 })
    await expect(page.locator('.phone-dock')).toHaveCount(width < 640 ? 1 : 0)
    await expect(skip).toHaveAccessibleName(/\S/)
    await tabTo(page, skip, 'Shift+Tab')
    await expect(skip).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('main')).toBeFocused()
    const trigger = page.locator('.app-launcher:visible')
    const menu = page.locator('.app-launcher-menu:visible')
    await expect(trigger).toHaveAccessibleName(/\S/)
    await tabTo(page, trigger, width < 640 ? 'Tab' : 'Shift+Tab')
    await expect(trigger).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(menu).toBeVisible()
    await expect(menu.locator('a[href="/users"]')).toHaveCount(role === 'admin' ? 1 : 0)
    await expect(menu.getByRole('heading')).toHaveAccessibleName(/\S/)
    const [fg, bg] = await menu.evaluate(el => {
      const title = getComputedStyle(el.querySelector('h2'))
      const panel = getComputedStyle(el)
      if (title.backgroundColor !== 'rgba(0, 0, 0, 0)' || panel.backgroundImage !== 'none' || title.backgroundImage !== 'none' || title.opacity !== '1' || panel.opacity !== '1')
        throw Error('Inspect the new heading backdrop before measuring contrast')
      return [title.color, panel.backgroundColor]
    })
    const [a, b] = [fg, bg].map(luminance)
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
    assert.ok(ratio >= 4.5, 'Sections heading contrast ' + ratio)
    await expect.poll(() => menu.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await page.keyboard.press('Escape')
    await expect(menu).toBeHidden()
    await expect(trigger).toBeFocused()
    await expect(trigger).toBeInViewport({ ratio: 1 })
    await expect(page.locator('.profile-settings .button:visible').first()).toHaveCSS('transition-duration', '0s')
    console.log(JSON.stringify({ role, language, theme, width, ratio }))
  }
  assert.deepEqual(errors, [])
  await page.close()
}

async function checkAccount(browser, username, password, role) {
  const baseURL = process.env.PANASMS_E2E_URL
  assert.match(baseURL, /^http:\/\/127\.0\.0\.1:\d+$/)
  const context = await browser.newContext({ baseURL })
  try {
    const page = await context.newPage()
    await page.goto('/')
    await page.locator('input[autocomplete="username"]').fill(username)
    await page.locator('input[autocomplete="current-password"]').fill(password)
    const response = page.waitForResponse(r => r.url() === baseURL + '/api/v1/login')
    await page.locator('form.login-form .login-submit').click()
    assert.ok((await response).ok(), role + ' sign-in failed')
    await page.goto('/profile/appearance')
    await expect(page.getByRole('radiogroup').first()).toBeVisible()
    await page.reload()
    await expect(page.getByRole('radiogroup').first()).toBeVisible()
    const session = await context.request.get('/api/v1/session')
    assert.ok(session.ok())
    const identity = await session.json()
    assert.equal(identity.username, username)
    assert.equal(identity.role, role)
    const settings = await context.request.get('/api/v1/notification-settings')
    assert.equal(settings.status(), role === 'admin' ? 200 : 403)
    await page.goto('/users/accounts')
    await expect(page).toHaveURL(baseURL + (role === 'admin' ? '/users/accounts' : '/'))
    await expect(page.getByRole('main')).toBeVisible()
    const logout = await context.request.post('/api/v1/logout', {
      headers: { Origin: baseURL, 'X-PaNasMs-Request': '1' },
    })
    assert.ok(logout.ok())
    assert.equal((await context.request.get('/api/v1/session')).status(), 401)
    console.log('PASS PAM', role)
  } finally {
    await context.close()
  }
}

const { PANASMS_E2E_PASSWORD: admin, PANASMS_MEMBER_PASSWORD: member, ...env } = process.env
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH, headless: true, env })
try {
  if (process.argv[3] === 'pam') {
    await checkAccount(browser, 'acceptance', admin, 'admin')
    await checkAccount(browser, 'member', member, 'user')
  } else {
    assert.equal(process.argv[3], 'fixture')
    for (const role of ['user', 'admin'])
      for (const language of ['en', 'ru', 'uk'])
        for (const theme of ['light', 'dark', 'light-glass', 'dark-glass'])
          await check(browser, role, language, theme)
  }
} finally {
  await browser.close()
}
