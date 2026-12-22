/*
 * Mobile and tablet layout audit.
 *
 * Checks the one thing that matters most and is easiest to regress: whether any element
 * sticks out past the viewport. Horizontal scrolling on a phone is the defect people
 * actually notice, and it is invisible on a desktop screen, so it needs a machine to
 * catch it.
 *
 * Needs the app running locally. See docs/MOBILE_TESTING.md.
 *
 *   node scripts/mobile-audit.mjs
 *
 * Screenshots land in /tmp/shots for a human to look at: no automated check can tell you
 * that a screen is merely ugly rather than broken.
 */
import { chromium } from '@playwright/test'
import fs from 'node:fs'

const BASE = 'http://127.0.0.1:4173'
const API = 'http://127.0.0.1:8000'
const OUT = '/tmp/shots'
fs.mkdirSync(OUT, { recursive: true })

const DEVICES = [
  { name: 'iphone-375', width: 375, height: 812, scale: 2, mobile: true },
  { name: 'ipad-768', width: 768, height: 1024, scale: 2, mobile: true },
]

// Seed one interview so the list screens have something in them.
async function seed() {
  const login = await fetch(`${API}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: 'admin@dps.edu.pk', password: 'PreviewPassword123!' }),
  })
  const { access_token } = await login.json()
  const h = { 'Content-Type': 'application/json', Authorization: `Bearer ${access_token}` }
  for (const [name, grade] of [
    ['Ayesha Rahman Siddiqui', 'Grade 3'],
    ['Muhammad Bilal Ahmed Khan', 'Grade 5'],
  ]) {
    const c = await fetch(`${API}/api/v1/candidates`, { method: 'POST', headers: h, body: JSON.stringify({ name, grade }) })
    const candidate = await c.json()
    await fetch(`${API}/api/v1/interviews`, { method: 'POST', headers: h, body: JSON.stringify({ candidate_id: candidate.id }) })
  }
}

await seed()

const results = []

for (const device of DEVICES) {
  const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox'] })
  const context = await browser.newContext({
    viewport: { width: device.width, height: device.height },
    deviceScaleFactor: device.scale,
    isMobile: device.mobile,
    hasTouch: true,
  })
  const page = await context.newPage()

  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' })
  await page.getByRole('heading', { name: 'Sign in' }).waitFor({ timeout: 20000 })
  await page.getByLabel('Email').fill('admin@dps.edu.pk')
  await page.getByLabel('Password', { exact: true }).fill('PreviewPassword123!')
  await page.screenshot({ path: `${OUT}/${device.name}-login.png` })
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.waitForURL(/\/(dashboard)?$|\/interviews/, { timeout: 15000 }).catch(() => {})
  await page.waitForTimeout(2500)

  const screens = [
    ['dashboard', '/'],
    ['interviews', '/interviews'],
    ['candidates', '/candidates'],
    ['notifications', '/notifications'],
  ]

  for (const [label, path] of screens) {
    await page.goto(`${BASE}${path}`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(1200)

    // The definitive mobile check: does anything stick out past the viewport?
    const overflow = await page.evaluate(() => {
      const doc = document.documentElement
      const widest = []
      for (const el of document.querySelectorAll('*')) {
        const r = el.getBoundingClientRect()
        if (r.width > 0 && r.right > doc.clientWidth + 1) {
          widest.push({
            tag: el.tagName.toLowerCase(),
            cls: (el.className?.baseVal ?? el.className ?? '').toString().slice(0, 70),
            right: Math.round(r.right),
          })
        }
      }
      return {
        scrollWidth: doc.scrollWidth,
        clientWidth: doc.clientWidth,
        offenders: widest.slice(0, 4),
      }
    })

    results.push({ device: device.name, screen: label, ...overflow })
    await page.screenshot({ path: `${OUT}/${device.name}-${label}.png`, fullPage: false })
  }

  await browser.close()
}

console.log(JSON.stringify(results, null, 1))
