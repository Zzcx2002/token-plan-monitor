import { readFileSync } from 'node:fs';
import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const release = JSON.parse(
  readFileSync(new URL('../src/data/release.json', import.meta.url), 'utf8'),
);
const macosPlatform = release.platforms.macos;
const windowsPlatform = release.platforms.windows;
const macosAsset = macosPlatform.status === 'available' ? macosPlatform.assetName : null;
const windowsAsset = windowsPlatform.status === 'available' ? windowsPlatform.assetName : null;

const pages = [
  { path: '', lang: 'zh-CN', name: 'zh' },
  { path: 'en/', lang: 'en', name: 'en' },
];

for (const item of pages) {
  test(`${item.name}: metadata, JSON-LD, release links, and language switch`, async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(item.path);
    await expect(page.locator('html')).toHaveAttribute('lang', item.lang);
    await expect(page.locator('h1')).toBeVisible();
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute('href', new RegExp(`/token-plan-monitor/${item.path}$`));
    await expect(page.locator('meta[name="twitter:image:alt"]')).toHaveAttribute('content', /.+/);

    const jsonLd = await page.locator('script[type="application/ld+json"]').textContent();
    expect(jsonLd).toBeTruthy();
    const schema = JSON.parse(jsonLd!);
    expect(schema.dateModified).toBe(release.verifiedAt);
    expect(typeof schema.screenshot).toBe('string');
    expect(Array.isArray(schema.featureList)).toBe(true);
    expect(schema.featureList.length).toBeGreaterThanOrEqual(4);

    if (macosAsset) {
      await expect(page.locator('a[data-download="macos"]').first()).toHaveAttribute('href', new RegExp(`${macosAsset.replace(/\./g, '\\.')}$`));
    }
    if (windowsAsset) {
      await expect(page.locator('a[data-download="windows"]').first()).toHaveAttribute('href', new RegExp(`${windowsAsset.replace(/\./g, '\\.')}$`));
    }
    await expect(page.locator('link[hreflang="x-default"]')).toHaveAttribute('href', 'https://zzcx2002.github.io/token-plan-monitor/');
    await page.locator('.language-link').click();
    await expect(page.locator('html')).toHaveAttribute('lang', item.lang === 'en' ? 'zh-CN' : 'en');
    expect(errors).toEqual([]);
  });

  test(`${item.name}: no serious or moderate accessibility violations`, async ({ page }) => {
    // Disable the hero reveal animation so axe never samples mid-fade contrast.
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(item.path);
    const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
    expect(results.violations.filter((issue) => ['moderate', 'serious', 'critical'].includes(issue.impact ?? ''))).toEqual([]);
  });

  test(`${item.name}: hero 4-tab showcase switches via click and keyboard`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(item.path);
    const tabs = page.locator('[data-hero-tablist] [role="tab"]');
    await expect(tabs).toHaveCount(4);

    // Click through all 4 tabs
    for (const [idx, id] of ['bento', 'metered', 'island', 'tokens'].entries()) {
      const tab = tabs.nth(idx);
      await tab.click();
      await expect(tab).toHaveAttribute('aria-selected', 'true');
      await expect(page.locator(`#hero-panel-${id}`)).toBeVisible();
    }

    // Keyboard ArrowRight wraps back to bento, ArrowLeft returns to tokens
    await tabs.nth(3).focus();
    await page.keyboard.press('ArrowRight');
    await expect(tabs.nth(0)).toHaveAttribute('aria-selected', 'true');
    await expect(tabs.nth(0)).toBeFocused();
    await page.keyboard.press('ArrowLeft');
    await expect(tabs.nth(3)).toHaveAttribute('aria-selected', 'true');
    await expect(tabs.nth(3)).toBeFocused();
  });

  test(`${item.name}: provider category filter filters cards accurately`, async ({ page }) => {
    await page.goto(item.path);
    const cards = page.locator('[data-provider-card]');
    await expect(cards).toHaveCount(6);
    await expect(page.locator('[data-provider-card]:visible')).toHaveCount(6);

    await page.locator('[data-filter-value="cloud"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(3);

    await page.locator('[data-filter-value="local"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(2);

    await page.locator('[data-filter-value="metered"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(1);

    await page.locator('[data-filter-value="all"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(6);
  });

  test(`${item.name}: theme toggle cycles and persists`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(item.path);
    const toggle = page.locator('[data-theme-toggle]');
    const html = page.locator('html');
    const darkSource = page.locator('#history-dark-source');
    const lightMeta = page.locator('#theme-color-light');
    const darkMeta = page.locator('#theme-color-dark');

    await expect(toggle).toHaveAttribute('data-mode', 'system');
    await expect(lightMeta).toHaveAttribute('media', '(prefers-color-scheme: light)');
    await expect(darkMeta).toHaveAttribute('media', '(prefers-color-scheme: dark)');
    // system -> light
    await toggle.click();
    await expect(html).toHaveAttribute('data-theme', 'light');
    await expect(darkSource).toHaveAttribute('media', 'not all');
    await expect(lightMeta).toHaveAttribute('media', 'all');
    await expect(darkMeta).toHaveAttribute('media', 'not all');

    // light -> dark
    await toggle.click();
    await expect(html).toHaveAttribute('data-theme', 'dark');
    await expect(darkSource).toHaveAttribute('media', 'all');
    await expect(lightMeta).toHaveAttribute('media', 'not all');
    await expect(darkMeta).toHaveAttribute('media', 'all');
    expect(await page.evaluate(() => localStorage.getItem('tpm-theme'))).toBe('dark');

    // Reload preserves dark theme + passes axe in forced dark
    await page.reload();
    await expect(html).toHaveAttribute('data-theme', 'dark');
    await expect(toggle).toHaveAttribute('data-mode', 'dark');
    await expect(lightMeta).toHaveAttribute('media', 'not all');
    await expect(darkMeta).toHaveAttribute('media', 'all');
    const darkAxe = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
    expect(darkAxe.violations.filter((issue) => ['moderate', 'serious', 'critical'].includes(issue.impact ?? ''))).toEqual([]);

    // dark -> system
    await toggle.click();
    await expect(html).not.toHaveAttribute('data-theme', /.+/);
    await expect(darkSource).toHaveAttribute('media', '(prefers-color-scheme: dark)');
    await expect(lightMeta).toHaveAttribute('media', '(prefers-color-scheme: light)');
    await expect(darkMeta).toHaveAttribute('media', '(prefers-color-scheme: dark)');
  });

  test(`${item.name}: mobile layout has no horizontal overflow`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(item.path);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    if (macosAsset) {
      await expect(page.locator('a[data-download="macos"]').first()).toBeVisible();
    }
    await page.locator('.history-figure img').scrollIntoViewIfNeeded();
    await page.waitForFunction(() => { const image = document.querySelector('.history-figure img'); return image instanceof HTMLImageElement && image.complete && image.naturalWidth > 0; });
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: test.info().outputPath(`${item.name}-mobile.png`), fullPage: true });
  });

  test(`${item.name}: desktop visual capture and reduced motion`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(item.path);
    await page.locator('.history-figure img').scrollIntoViewIfNeeded();
    await page.waitForFunction(() => { const image = document.querySelector('.history-figure img'); return image instanceof HTMLImageElement && image.complete && image.naturalWidth > 0; });
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: test.info().outputPath(`${item.name}-desktop.png`), fullPage: true });
    expect(await page.locator('.preview-wrap').evaluate((node) => parseFloat(getComputedStyle(node).animationDuration))).toBeLessThanOrEqual(0.001);
  });
}

for (const item of pages) {
  test(`${item.name}: dark mode remains readable and overflow-free`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
    await page.goto(item.path);
    await page.locator('.history-figure img').scrollIntoViewIfNeeded();
    await page.waitForFunction(() => { const image = document.querySelector('.history-figure img'); return image instanceof HTMLImageElement && image.complete && image.naturalWidth > 0; });
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: test.info().outputPath(`${item.name}-dark-desktop.png`), fullPage: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
    expect(results.violations.filter((issue) => ['moderate', 'serious', 'critical'].includes(issue.impact ?? ''))).toEqual([]);
  });
}

test('mobile nav closes on Escape, outside click, and link click, and launch-details toggles', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('');
  const mobileNav = page.locator('details.mobile-nav');

  // Escape
  await mobileNav.locator('summary').click();
  await expect(mobileNav).toHaveAttribute('open', '');
  await expect(mobileNav.locator('.mobile-nav-menu')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(mobileNav).not.toHaveAttribute('open', '');

  // Outside click
  await mobileNav.locator('summary').click();
  await expect(mobileNav).toHaveAttribute('open', '');
  await page.locator('h1').click();
  await expect(mobileNav).not.toHaveAttribute('open', '');

  // Link click
  await mobileNav.locator('summary').click();
  await expect(mobileNav).toHaveAttribute('open', '');
  await mobileNav.locator('.mobile-nav-menu a[href="#providers"]').click();
  await expect(mobileNav).not.toHaveAttribute('open', '');

  const launchDetails = page.locator('details.launch-details').first();
  if (await launchDetails.count() > 0) {
    await launchDetails.locator('summary').click();
    await expect(launchDetails).toHaveAttribute('open', '');
    await expect(launchDetails.locator('p')).toBeVisible();
  }
});

test('OG images and favicons return HTTP 200', async ({ request }) => {
  for (const asset of ['favicon-32.png', 'apple-touch-icon.png', 'og/og-zh.png', 'og/og-en.png']) {
    const response = await request.get(asset);
    expect(response.status(), asset).toBe(200);
    expect(response.headers()['content-type']).toContain('image/png');
  }
});

for (const width of [320, 768, 1024]) {
  test(`both locales reflow without overflow at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    for (const path of ['', 'en/']) {
      await page.goto(path);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      for (const anchor of await page.locator('a[href^="#"]').evaluateAll((nodes) => nodes.map((node) => node.getAttribute('href')))) {
        expect(anchor).not.toBe('#');
        expect(await page.locator(anchor!).count()).toBeGreaterThan(0);
      }
    }
  });
}

test('page is complete with JavaScript disabled', async ({ browser }) => {
  const context = await browser.newContext({ javaScriptEnabled: false, baseURL: 'http://127.0.0.1:4321/token-plan-monitor/' });
  const page = await context.newPage();
  await page.goto('');
  await expect(page.locator('h1')).toContainText('套餐余量');
  await expect(page.locator('.history-figure img')).toBeVisible();
  await expect(page.locator('#hero-panel-bento')).toBeVisible();
  await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(6);
  await context.close();
});
