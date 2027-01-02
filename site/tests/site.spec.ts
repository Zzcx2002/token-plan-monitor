import { readFileSync } from 'node:fs';
import { test, expect, type Page } from '@playwright/test';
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
] as const;

const heroTabs = ['bento', 'metered', 'island', 'tokens'] as const;
const viewports = [
  { width: 375, height: 812 },
  { width: 768, height: 1024 },
  { width: 1280, height: 800 },
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
] as const;

const BANNED_DOM_RE =
  /缓存写|缓存读\/写|cache_write|cache write|4-CLI|5\.84|5\.74|6,125,568|6,021,120|6c2e6c5|67 ClearType|67 场景|GDI 7|GDI 16|D-\d+|PLANNER_RESPONSE|api_key\/key_env|Agent 浮岛|四边缩放|\bOC\b|SwiftUI|\bAqua\b|R3-B|Wave R11|6 配色|6 套配色|6 optional palette|Bento Dashboard|b3206df|f4568bc|PrivWS|Golden Oracle|5-L1|Windows\s*灵动岛|双端灵动岛|\u2192/i;

function parseRgba(input: string): [number, number, number, number] {
  const m = input.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
  if (!m) throw new Error(`Cannot parse color: ${input}`);
  return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
}

function srgbToLin(c: number): number {
  const v = c / 255;
  return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
}

function relLum([r, g, b]: [number, number, number]): number {
  return 0.2126 * srgbToLin(r) + 0.7152 * srgbToLin(g) + 0.0722 * srgbToLin(b);
}

function blendOver(fg: [number, number, number, number], bg: [number, number, number]): [number, number, number] {
  const a = fg[3];
  return [
    fg[0] * a + bg[0] * (1 - a),
    fg[1] * a + bg[1] * (1 - a),
    fg[2] * a + bg[2] * (1 - a),
  ];
}

function contrastRatio(c1: [number, number, number], c2: [number, number, number]): number {
  const l1 = relLum(c1);
  const l2 = relLum(c2);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function trackExternalRequests(page: Page): string[] {
  const blocked: string[] = [];
  page.route('**/*', (route) => {
    const url = route.request().url();
    if (url.startsWith('http://127.0.0.1:4321/') || url.startsWith('data:') || url.startsWith('blob:')) {
      return route.continue();
    }
    blocked.push(url);
    return route.abort();
  });
  return blocked;
}

async function scrollAndWaitImages(page: Page) {
  await page.evaluate(async () => {
    const step = Math.max(400, window.innerHeight);
    for (let y = 0; y <= document.body.scrollHeight; y += step) {
      window.scrollTo(0, y);
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    }
    window.scrollTo(0, 0);
  });
  await page.waitForFunction(() => {
    const imgs = Array.from(document.querySelectorAll('img'));
    return imgs.every((img) => img.complete && img.naturalWidth > 0);
  });
}

async function checkAxeAllTabs(page: Page) {
  for (const id of heroTabs) {
    await page.locator(`#hero-tab-${id}`).click();
    await expect(page.locator(`#hero-panel-${id}`)).toBeVisible();
    const results = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
      .analyze();
    const serious = results.violations.filter((issue) =>
      ['moderate', 'serious', 'critical'].includes(issue.impact ?? ''),
    );
    expect(serious, `axe violations on tab ${id}`).toEqual([]);
  }
  await page.locator('#hero-tab-bento').click();
}

for (const item of pages) {
  test(`${item.name}: metadata, JSON-LD, release links, zero external requests, and language switch`, async ({ page }) => {
    const errors: string[] = [];
    const blocked = trackExternalRequests(page);
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });

    await page.goto(item.path);
    await expect(page.locator('html')).toHaveAttribute('lang', item.lang);
    await expect(page.locator('h1')).toBeVisible();
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute('href', new RegExp(`/token-plan-monitor/${item.path}$`));
    await expect(page.locator('meta[name="twitter:image:alt"]')).toHaveAttribute('content', /.+/);
    await expect(page.locator('#theme-color-light')).toHaveAttribute('content', '#F2F2F5');
    await expect(page.locator('#theme-color-dark')).toHaveAttribute('content', '#1C1C1E');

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
    expect(blocked).toEqual([]);
    expect(errors).toEqual([]);
  });

  test(`${item.name}: axe WCAG 2.1 AA passes across all 4 Hero tabs in Light, System-Dark, and Forced-Dark`, async ({ page }) => {
    trackExternalRequests(page);
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.goto(item.path);
    await checkAxeAllTabs(page);

    // System Dark
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' });
    await checkAxeAllTabs(page);

    // Forced Dark via theme toggle + reload
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.locator('[data-theme-toggle]').click(); // -> light
    await page.locator('[data-theme-toggle]').click(); // -> dark
    await page.reload();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await checkAxeAllTabs(page);
  });

  test(`${item.name}: 5 viewports x Light/Dark zero overflow, zero truncation, valid SVGs/images`, async ({ page }) => {
    const errors: string[] = [];
    const badStatus: string[] = [];
    trackExternalRequests(page);
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });
    page.on('response', (res) => {
      if (res.status() >= 400) badStatus.push(`${res.status()} ${res.url()}`);
    });

    for (const vp of viewports) {
      await page.setViewportSize(vp);
      for (const scheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
        await page.goto(item.path);
        await scrollAndWaitImages(page);

        const overflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
        expect(overflow, `${item.name} ${vp.width}x${vp.height} ${scheme} horizontal overflow`).toBe(true);

        // Verify all local and external brand-sprite <use> refs exist with non-empty symbols; zero empty visible SVGs
        const extSpriteResp = await page.request.get('brand-sprite.svg');
        expect(extSpriteResp.status(), 'brand-sprite.svg HTTP 200').toBe(200);
        expect(extSpriteResp.headers()['content-type']).toContain('image/svg+xml');
        const extSpriteText = await extSpriteResp.text();
        const svgReport = await page.evaluate((spriteXml) => {
          const parsed = new DOMParser().parseFromString(spriteXml, 'image/svg+xml');
          const brokenUses: string[] = [];
          const emptySvgs: string[] = [];
          for (const svg of Array.from(document.querySelectorAll('svg'))) {
            if (svg.hasAttribute('data-brand-sprite')) continue;
            const rect = svg.getBoundingClientRect();
            if (rect.width === 0 || rect.height === 0) continue;
            const use = svg.querySelector('use');
            if (use) {
              const href = use.getAttribute('href') || '';
              if (href.startsWith('#')) {
                const sym = document.getElementById(href.slice(1));
                if (!sym || sym.innerHTML.trim().length === 0) brokenUses.push(href);
              } else if (href.includes('brand-sprite.svg#')) {
                const id = href.split('#')[1] || '';
                const sym = parsed.getElementById(id);
                if (!sym || sym.innerHTML.trim().length === 0) brokenUses.push(href);
              } else {
                brokenUses.push(href);
              }
            } else if (svg.innerHTML.trim().length === 0) {
              emptySvgs.push(svg.getAttribute('class') || 'svg');
            }
          }
          return { brokenUses, emptySvgs };
        }, extSpriteText);
        expect(svgReport.brokenUses, `${item.name} broken sprite uses`).toEqual([]);
        expect(svgReport.emptySvgs, `${item.name} empty SVGs`).toEqual([]);

        // Verify zero text truncation across ALL 4 Hero tabs
        for (const id of heroTabs) {
          await page.locator(`#hero-tab-${id}`).click();
          const truncations = await page.evaluate(() => {
            const selectors = ['h1', 'h2', 'h3', '.bento-name', '.bento-name > span', '.bento-sub', '.metered-name', '.island-row-head', '.tokens-legend', '.showcase-tab'];
            const bad: string[] = [];
            for (const sel of selectors) {
              for (const el of Array.from(document.querySelectorAll<HTMLElement>(sel))) {
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                if (el.scrollWidth > el.clientWidth + 2) {
                  bad.push(`${sel}: "${el.innerText.trim().slice(0, 40)}" (${el.scrollWidth}>${el.clientWidth})`);
                }
              }
            }
            return bad;
          });
          expect(truncations, `${item.name} ${vp.width}x${vp.height} ${scheme} tab=${id} truncations`).toEqual([]);
        }
      }
    }
    expect(badStatus).toEqual([]);
    expect(errors).toEqual([]);
  });

  test(`${item.name}: hero 4-tab keyboard loop, obsidian island lock, openclaw backing, 3-way tokens, FAQ, and banned-term scan`, async ({ page }) => {
    trackExternalRequests(page);
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.goto(item.path);

    const tabs = page.locator('[data-hero-tablist] [role="tab"]');
    await expect(tabs).toHaveCount(4);

    // Keyboard wrap + Home/End
    await tabs.nth(3).focus();
    await page.keyboard.press('ArrowRight');
    await expect(tabs.nth(0)).toHaveAttribute('aria-selected', 'true');
    await expect(tabs.nth(0)).toBeFocused();
    await page.keyboard.press('ArrowLeft');
    await expect(tabs.nth(3)).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('Home');
    await expect(tabs.nth(0)).toHaveAttribute('aria-selected', 'true');
    await expect(tabs.nth(0)).toBeFocused();
    await page.keyboard.press('End');
    await expect(tabs.nth(3)).toHaveAttribute('aria-selected', 'true');
    await expect(tabs.nth(3)).toBeFocused();

    // Token Stats: strictly 3 segments
    await expect(page.locator('[data-token-segment]')).toHaveCount(3);

    // Dynamic Island: check #14161B in Light, System-Dark, and Forced-Dark + Idle <-> Expanded toggle + >=44px touch targets
    await page.locator('#hero-tab-island').click();
    const islandSurface = page.locator('.island-capsule-demo[data-island-surface]');
    await expect(islandSurface).toBeVisible();
    await expect(islandSurface).toContainText('Bot');
    await expect(islandSurface).toHaveCSS('background-color', 'rgb(20, 22, 27)');
    for (const modeBtn of await page.locator('.island-mode-btn').all()) {
      const box = await modeBtn.boundingBox();
      expect(box && box.height, '.island-mode-btn height >= 44').toBeGreaterThanOrEqual(44);
    }

    await page.locator('[data-island-mode="idle"]').click();
    const idleCapsule = page.locator('.island-idle-capsule[data-island-surface]');
    await expect(idleCapsule).toBeVisible();
    await expect(idleCapsule).toContainText('2.16M');
    await expect(idleCapsule).toHaveCSS('background-color', 'rgb(20, 22, 27)');
    await idleCapsule.click();
    await expect(islandSurface).toBeVisible();

    // System Dark: island stays rgb(20, 22, 27), dark regular card has box-shadow: none, openclaw backing CR >= 3.0:1
    await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
    await expect(islandSurface).toHaveCSS('background-color', 'rgb(20, 22, 27)');
    const cardShadow = await page.locator('.provider-card').first().evaluate((el) => getComputedStyle(el).boxShadow);
    expect(cardShadow).toBe('none');

    const openclawColors = await page.evaluate(() => {
      const backing = document.querySelector('.agent-badge-icon[data-brand-backing="openclaw"]') as HTMLElement;
      const card = backing.closest('.agent-badge-card') as HTMLElement;
      const islandSlot = document.querySelector('.island-brand-slot[data-brand-backing="openclaw"]') as HTMLElement;
      const islandShell = islandSlot.closest('.island-capsule-demo') as HTMLElement;
      return {
        wallBacking: getComputedStyle(backing).backgroundColor,
        wallCard: getComputedStyle(card).backgroundColor,
        islandBacking: getComputedStyle(islandSlot).backgroundColor,
        islandBg: getComputedStyle(islandShell).backgroundColor,
      };
    });
    const wallBg = parseRgba(openclawColors.wallCard).slice(0, 3) as [number, number, number];
    const wallEff = blendOver(parseRgba(openclawColors.wallBacking), wallBg);
    expect(contrastRatio(wallEff, wallBg)).toBeGreaterThanOrEqual(3.0);

    const islBg = parseRgba(openclawColors.islandBg).slice(0, 3) as [number, number, number];
    const islEff = blendOver(parseRgba(openclawColors.islandBacking), islBg);
    expect(contrastRatio(islEff, islBg)).toBeGreaterThanOrEqual(3.0);

    // Forced Dark check
    await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' });
    await page.locator('[data-theme-toggle]').click(); // -> light
    await page.locator('[data-theme-toggle]').click(); // -> dark
    await expect(islandSurface).toHaveCSS('background-color', 'rgb(20, 22, 27)');

    // FAQ <details> toggles cleanly
    const firstFaq = page.locator('details.faq-item').first();
    await firstFaq.locator('summary').click();
    await expect(firstFaq).toHaveAttribute('open', '');
    await expect(firstFaq.locator('.faq-answer')).toBeVisible();

    // Full DOM banned-term & locale hygiene scan across all 4 tabs
    for (const id of heroTabs) {
      await page.locator(`#hero-tab-${id}`).click();
      const bodyText = await page.evaluate(() => document.body.innerText);
      expect(bodyText, `banned term on ${item.name} tab=${id}`).not.toMatch(BANNED_DOM_RE);
      if (item.name === 'zh') {
        expect(bodyText, 'English Subagent × leak on zh').not.toMatch(/Subagent\s*×/);
      } else {
        const textNoLangBtn = await page.evaluate(() => {
          const clone = document.body.cloneNode(true) as HTMLElement;
          for (const el of Array.from(clone.querySelectorAll('.language-link'))) el.remove();
          return clone.innerText;
        });
        expect(textNoLangBtn, 'CJK leak on en page').not.toMatch(/[\u4e00-\u9fff]/);
      }
    }
  });

  test(`${item.name}: provider category filter filters cards accurately`, async ({ page }) => {
    trackExternalRequests(page);
    await page.goto(item.path);
    await expect(page.locator('[data-provider-card]')).toHaveCount(6);
    await page.locator('[data-filter-value="cloud"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(3);
    await page.locator('[data-filter-value="local"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(2);
    await page.locator('[data-filter-value="metered"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(1);
    await page.locator('[data-filter-value="all"]').click();
    await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(6);
  });

  test(`${item.name}: theme toggle cycles, persists, and syncs history picture + theme-color`, async ({ page }) => {
    trackExternalRequests(page);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(item.path);
    const toggle = page.locator('[data-theme-toggle]');
    const html = page.locator('html');
    const darkSource = page.locator('#history-dark-source');
    const lightMeta = page.locator('#theme-color-light');
    const darkMeta = page.locator('#theme-color-dark');

    await expect(toggle).toHaveAttribute('data-mode', 'system');
    await toggle.click();
    await expect(html).toHaveAttribute('data-theme', 'light');
    await expect(darkSource).toHaveAttribute('media', 'not all');
    await expect(lightMeta).toHaveAttribute('media', 'all');
    await expect(darkMeta).toHaveAttribute('media', 'not all');

    await toggle.click();
    await expect(html).toHaveAttribute('data-theme', 'dark');
    await expect(darkSource).toHaveAttribute('media', 'all');
    await expect(lightMeta).toHaveAttribute('media', 'not all');
    await expect(darkMeta).toHaveAttribute('media', 'all');
    expect(await page.evaluate(() => localStorage.getItem('tpm-theme'))).toBe('dark');

    await page.reload();
    await expect(html).toHaveAttribute('data-theme', 'dark');
    await expect(toggle).toHaveAttribute('data-mode', 'dark');

    await toggle.click();
    await expect(html).not.toHaveAttribute('data-theme', /.+/);
    await expect(darkSource).toHaveAttribute('media', '(prefers-color-scheme: dark)');
  });

  test(`${item.name}: prefers-reduced-motion disables animations/transforms while keeping 80ms color feedback`, async ({ page }) => {
    trackExternalRequests(page);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(item.path);
    const rm = await page.evaluate(() => {
      const btn = document.querySelector('.button-primary')!;
      const wrap = document.querySelector('.preview-wrap')!;
      return {
        scrollBehavior: getComputedStyle(document.documentElement).scrollBehavior,
        animDur: parseFloat(getComputedStyle(wrap).animationDuration),
        transform: getComputedStyle(btn).transform,
        transProp: getComputedStyle(btn).transitionProperty,
        transDur: parseFloat(getComputedStyle(btn).transitionDuration),
      };
    });
    expect(rm.scrollBehavior).toBe('auto');
    expect(rm.animDur).toBeLessThanOrEqual(0.001);
    expect(rm.transform).toBe('none');
    expect(rm.transProp).toContain('color');
    expect(rm.transDur).toBeCloseTo(0.08, 2);
    // Regression guard: hover under reduced motion must keep 80ms color transition and transform: none
    const primaryBtn = page.locator('.button-primary').first();
    await primaryBtn.hover();
    const rmHover = await primaryBtn.evaluate((btn) => ({
      transform: getComputedStyle(btn).transform,
      transDur: parseFloat(getComputedStyle(btn).transitionDuration),
    }));
    expect(rmHover.transform).toBe('none');
    expect(rmHover.transDur).toBeCloseTo(0.08, 2);
    // Regression guard: skip-link must remain offscreen until focused even under reduced motion
    const skipBottom = await page.locator('.skip-link').evaluate((el) => el.getBoundingClientRect().bottom);
    expect(skipBottom).toBeLessThanOrEqual(0);
  });
}

test('375x812 mobile nav does not cover h1 center, Escape refocuses summary, outside/link click closes', async ({ page }) => {
  trackExternalRequests(page);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto('');
  const mobileNav = page.locator('details.mobile-nav');
  const summary = mobileNav.locator('summary');

  await summary.click();
  await expect(mobileNav).toHaveAttribute('open', '');
  const menuBox = await mobileNav.locator('.mobile-nav-menu').boundingBox();
  const h1Box = await page.locator('h1').boundingBox();
  expect(menuBox && h1Box).toBeTruthy();
  const h1CenterY = h1Box!.y + h1Box!.height / 2;
  expect(menuBox!.y + menuBox!.height).toBeLessThanOrEqual(h1CenterY);

  await page.keyboard.press('Escape');
  await expect(mobileNav).not.toHaveAttribute('open', '');
  await expect(summary).toBeFocused();

  await summary.click();
  await page.locator('h1').click();
  await expect(mobileNav).not.toHaveAttribute('open', '');

  await summary.click();
  await mobileNav.locator('.mobile-nav-menu a[href="#faq"]').click();
  await expect(mobileNav).not.toHaveAttribute('open', '');

  const launchDetails = page.locator('details.launch-details').first();
  await launchDetails.locator('summary').click();
  await expect(launchDetails).toHaveAttribute('open', '');
});

test('all in-page anchors resolve on both locales', async ({ page }) => {
  trackExternalRequests(page);
  for (const path of ['', 'en/']) {
    await page.goto(path);
    const anchors = await page.locator('a[href^="#"]').evaluateAll((nodes) =>
      nodes.map((node) => node.getAttribute('href')),
    );
    expect(anchors).toContain('#agents');
    expect(anchors).toContain('#faq');
    for (const anchor of anchors) {
      expect(anchor).not.toBe('#');
      expect(await page.locator(anchor!).count(), `${path} missing ${anchor}`).toBeGreaterThan(0);
    }
  }
});

test('OG images, favicons, and external brand sprite return HTTP 200', async ({ request }) => {
  for (const asset of ['favicon-32.png', 'apple-touch-icon.png', 'og/og-zh.png', 'og/og-en.png']) {
    const response = await request.get(asset);
    expect(response.status(), asset).toBe(200);
    expect(response.headers()['content-type']).toContain('image/png');
  }
  const sprite = await request.get('brand-sprite.svg');
  expect(sprite.status(), 'brand-sprite.svg').toBe(200);
  expect(sprite.headers()['content-type']).toContain('image/svg+xml');
});

test('page is complete and readable with JavaScript disabled', async ({ browser }) => {
  const context = await browser.newContext({
    javaScriptEnabled: false,
    baseURL: 'http://127.0.0.1:4321/token-plan-monitor/',
  });
  const page = await context.newPage();
  await page.goto('');
  await expect(page.locator('h1')).toContainText('Agent 实时监控');
  await expect(page.locator('.history-figure img')).toBeVisible();
  await expect(page.locator('#hero-panel-bento')).toBeVisible();
  await expect(page.locator('[data-provider-card]:not([hidden])')).toHaveCount(6);
  const faq = page.locator('details.faq-item').first();
  await faq.locator('summary').click();
  await expect(faq).toHaveAttribute('open', '');
  await context.close();
});

const fiveNavHrefs = ['#features', '#providers', '#privacy', '#download', '#faq'];

for (const item of pages) {
  test(`${item.name}: 6-screen main, 5-item nav, #interface slot, unique IDs, and DOM hygiene`, async ({ page }) => {
    const blocked = trackExternalRequests(page);
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.goto(item.path);

    const mainTags = await page.locator('main#main').evaluate((main) =>
      Array.from(main.children).map((el) => el.tagName),
    );
    expect(mainTags).toEqual(['SECTION', 'SECTION', 'SECTION', 'SECTION', 'SECTION', 'SECTION']);
    await expect(page.locator('main#main > section')).toHaveCount(6);

    const navHrefs = await page.locator('.nav-links a').evaluateAll((els) =>
      els.map((el) => el.getAttribute('href')),
    );
    expect(navHrefs).toEqual(fiveNavHrefs);
    const mobileHrefs = await page.locator('.mobile-nav-menu a').evaluateAll((els) =>
      els.map((el) => el.getAttribute('href')),
    );
    expect(mobileHrefs).toEqual(fiveNavHrefs);

    await expect(page.locator('.footer-grid > *')).toHaveCount(3);
    const footerProductHrefs = await page.locator('.footer-grid .footer-column').first().locator('a').evaluateAll((els) =>
      els.map((el) => el.getAttribute('href')),
    );
    expect(footerProductHrefs).toEqual(fiveNavHrefs);
    await expect(page.locator('.footer-grid .footer-column').nth(1).locator('a')).toHaveCount(6);

    await expect(page.locator('#interface')).toHaveCount(1);
    await expect(page.locator('#history')).toHaveCount(0);
    await expect(page.locator('#agents')).toHaveCount(1);
    await expect(page.locator('#providers')).toHaveCount(1);
    await expect(page.locator('#privacy')).toHaveCount(1);
    await expect(page.locator('#download')).toHaveCount(1);
    await expect(page.locator('#faq')).toHaveCount(1);
    await expect(page.locator('#interface-title')).toHaveText(item.name === 'zh' ? '真实桌面界面' : 'Real Desktop Interface');
    await expect(page.locator('#interface figcaption')).toContainText(
      item.name === 'zh'
        ? 'Windows 主窗概览预览（示例数据）'
        : 'Windows Main Window Overview preview (sample data)',
    );

    const uniqueIds = await page.evaluate(() => {
      const ids = Array.from(document.querySelectorAll('[id]')).map((el) => el.id);
      return new Set(ids).size === ids.length;
    });
    expect(uniqueIds).toBe(true);

    const bodyText = await page.evaluate(() => document.body.innerText);
    expect(bodyText).not.toContain('_');
    expect(bodyText).not.toContain('\u2192');
    expect(bodyText).not.toMatch(BANNED_DOM_RE);
    if (item.name === 'zh') {
      expect(bodyText).toContain('macOS 灵动岛');
      expect(bodyText).toContain('Windows 悬浮胶囊');
    } else {
      expect(bodyText).toContain('macOS Dynamic Island');
      expect(bodyText).toContain('Windows Floating Pill');
    }
    expect(blocked).toEqual([]);
  });

  test(`${item.name}: 3 user-outcome cards, removed blocks absent, 4 filter pills, and 5 closed FAQs`, async ({ page }) => {
    trackExternalRequests(page);
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(item.path);

    await expect(page.locator('.feature-item')).toHaveCount(3);
    const rowBoxes = await page.locator('.feature-item').evaluateAll((els) =>
      els.map((el) => {
        const r = el.getBoundingClientRect();
        return { top: r.top, width: r.width };
      }),
    );
    expect(Math.abs(rowBoxes[0].top - rowBoxes[1].top)).toBeLessThanOrEqual(1);
    expect(Math.abs(rowBoxes[1].top - rowBoxes[2].top)).toBeLessThanOrEqual(1);
    expect(Math.abs(rowBoxes[0].width - rowBoxes[1].width)).toBeLessThanOrEqual(1);
    expect(Math.abs(rowBoxes[1].width - rowBoxes[2].width)).toBeLessThanOrEqual(1);

    await page.setViewportSize({ width: 800, height: 1000 });
    const stackedTops = await page.locator('.feature-item').evaluateAll((els) =>
      els.map((el) => el.getBoundingClientRect().top),
    );
    expect(stackedTops[1]).toBeGreaterThan(stackedTops[0]);
    expect(stackedTops[2]).toBeGreaterThan(stackedTops[1]);

    await expect(page.locator('.facts-strip, .facts-section, .provider-tiers, .tier-table, .orca-highlight, [data-orca-highlight], .version-lag')).toHaveCount(0);
    await expect(page.locator('[data-provider-card]')).toHaveCount(6);
    await expect(page.locator('[data-filter-value]')).toHaveCount(4);

    const faqs = page.locator('details.faq-item');
    await expect(faqs).toHaveCount(5);
    for (let i = 0; i < 5; i += 1) {
      await expect(faqs.nth(i)).not.toHaveAttribute('open', '');
    }
  });

  test(`${item.name}: download cards equal height, 0px CTA top offset, and unconditional v0.5.0 parity banner`, async ({ page }) => {
    trackExternalRequests(page);
    const downloadViewports = [
      { width: 768, height: 1024 },
      { width: 1280, height: 800 },
      { width: 1440, height: 900 },
      { width: 1920, height: 1080 },
    ] as const;

    for (const vp of downloadViewports) {
      await page.setViewportSize(vp);
      for (const scheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
        await page.goto(item.path);
        await page.evaluate(() => {
          document.querySelectorAll('details.launch-details').forEach((d) => d.removeAttribute('open'));
        });

        const metrics = await page.evaluate(() => {
          const grid = document.querySelector('.download-grid') as HTMLElement;
          const banner = document.querySelector('.download-diff-banner') as HTMLElement;
          const cards = Array.from(document.querySelectorAll('.platform-card')) as HTMLElement[];
          const buttons = Array.from(document.querySelectorAll('.platform-actions a[data-download]')) as HTMLElement[];
          const actions = Array.from(document.querySelectorAll('.platform-actions')) as HTMLElement[];
          const bannerStyle = getComputedStyle(banner);
          return {
            alignItems: getComputedStyle(grid).alignItems,
            bannerCount: document.querySelectorAll('.download-diff-banner').length,
            bannerBg: bannerStyle.backgroundColor,
            bannerShadow: bannerStyle.boxShadow,
            bannerBorder: bannerStyle.borderTopWidth,
            bannerText: banner.innerText,
            bannerRect: banner.getBoundingClientRect().toJSON(),
            cardHeights: cards.map((c) => c.offsetHeight),
            cardShadows: cards.map((c) => getComputedStyle(c).boxShadow),
            cardRects: cards.map((c) => c.getBoundingClientRect().toJSON()),
            buttonTops: buttons.map((b) => b.getBoundingClientRect().top),
            actionsBottomGaps: cards.map((c, i) => c.getBoundingClientRect().bottom - actions[i].getBoundingClientRect().bottom),
          };
        });

        expect(metrics.alignItems).toBe('stretch');
        expect(metrics.bannerCount).toBe(1);
        expect(metrics.cardHeights).toHaveLength(2);
        expect(metrics.cardHeights[0]).toBe(metrics.cardHeights[1]);
        expect(metrics.buttonTops).toHaveLength(2);
        expect(Math.abs(metrics.buttonTops[0] - metrics.buttonTops[1])).toBeLessThan(0.01);
        if (scheme === 'dark') {
          expect(metrics.cardShadows).toEqual(['none', 'none']);
        }
        expect(metrics.actionsBottomGaps[0]).toBeCloseTo(metrics.actionsBottomGaps[1], 2);

        const expectedRgba = scheme === 'light' ? [0, 88, 184, 0.08] : [112, 190, 255, 0.12];
        const actualRgba = parseRgba(metrics.bannerBg);
        for (let i = 0; i < 4; i += 1) {
          expect(actualRgba[i]).toBeCloseTo(expectedRgba[i], 4);
        }
        expect(metrics.bannerShadow).toBe('none');
        expect(metrics.bannerBorder).toBe('0px');
        expect(metrics.bannerText).toContain('v0.5.0');
        expect(metrics.bannerText).not.toMatch(BANNED_DOM_RE);
        expect(metrics.bannerRect.left).toBeLessThanOrEqual(metrics.cardRects[0].left + 1);
        expect(metrics.bannerRect.right).toBeGreaterThanOrEqual(metrics.cardRects[1].right - 1);
        expect(metrics.bannerRect.bottom).toBeLessThanOrEqual(metrics.cardRects[0].top + 1);
      }
    }

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' });
    await page.goto(item.path);
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));
    const forcedDarkBg = await page.locator('.download-diff-banner').evaluate((el) => getComputedStyle(el).backgroundColor);
    const forcedCardShadows = await page.locator('.platform-card').evaluateAll((els) =>
      els.map((el) => getComputedStyle(el).boxShadow),
    );
    expect(forcedCardShadows).toEqual(['none', 'none']);
    const forcedDarkRgba = parseRgba(forcedDarkBg);
    for (const [i, v] of [112, 190, 255, 0.12].entries()) {
      expect(forcedDarkRgba[i]).toBeCloseTo(v, 4);
    }
  });
}

test('dist size, gzip budgets, WebFont zero, SVG hygiene, and CSS red-lines', async () => {
  const { readFileSync, readdirSync, statSync } = await import('node:fs');
  const { gzipSync } = await import('node:zlib');
  const { fileURLToPath } = await import('node:url');
  const { join } = await import('node:path');

  const distDir = fileURLToPath(new URL('../dist/', import.meta.url));
  const allFiles: string[] = [];
  const walk = (dir: string) => {
    for (const entry of readdirSync(dir)) {
      const full = join(dir, entry);
      if (statSync(full).isDirectory()) walk(full);
      else allFiles.push(full);
    }
  };
  walk(distDir);

  const totalBytes = allFiles.reduce((sum, f) => sum + statSync(f).size, 0);
  expect(totalBytes).toBeLessThanOrEqual(1_572_864);

  const jsFiles = allFiles.filter((f) => f.endsWith('.js'));
  const cssFiles = allFiles.filter((f) => f.endsWith('.css'));
  const jsGz = jsFiles.reduce((sum, f) => sum + gzipSync(readFileSync(f)).length, 0);
  const cssGz = cssFiles.reduce((sum, f) => sum + gzipSync(readFileSync(f)).length, 0);
  expect(jsGz).toBeLessThanOrEqual(3_072);
  expect(cssGz).toBeLessThanOrEqual(12_288);

  const zhHtmlGz = gzipSync(readFileSync(join(distDir, 'index.html'))).length;
  const enHtmlGz = gzipSync(readFileSync(join(distDir, 'en', 'index.html'))).length;
  expect(zhHtmlGz).toBeLessThanOrEqual(20_480);
  expect(enHtmlGz).toBeLessThanOrEqual(20_480);

  const webFonts = allFiles.filter((f) => /\.(woff2?|ttf|otf|eot)$/i.test(f));
  expect(webFonts).toEqual([]);
  for (const f of cssFiles) {
    const css = readFileSync(f, 'utf8');
    expect(css).not.toContain('@font-face');
    expect(css).not.toMatch(/transition\s*:\s*all\b/i);
    expect(css).not.toContain('light-dark(');
    expect(css).not.toContain('@supports');
    expect(css).not.toContain('hero-reveal');
  }

  const checkSvgDefs = (svgText: string, label: string) => {
    expect(svgText, `${label} NaN`).not.toContain('NaN');
    expect(svgText, `${label} Infinity`).not.toContain('Infinity');
    let defsDepth = 0;
    const tagRe = /<\s*(\/?)\s*(defs|svg|symbol)\b[^>]*?(\/?)>/g;
    let m: RegExpExecArray | null;
    while ((m = tagRe.exec(svgText)) !== null) {
      if (m[2] === 'defs') {
        if (m[1] === '/') defsDepth = Math.max(0, defsDepth - 1);
        else if (m[3] !== '/') {
          defsDepth += 1;
          expect(defsDepth, `${label} nested <defs>`).toBe(1);
        }
      }
    }
  };

  for (const f of allFiles.filter((f) => f.endsWith('.svg'))) {
    checkSvgDefs(readFileSync(f, 'utf8'), f);
  }
  for (const htmlPath of [join(distDir, 'index.html'), join(distDir, 'en', 'index.html')]) {
    checkSvgDefs(readFileSync(htmlPath, 'utf8'), htmlPath);
  }

  for (const name of ['global.css', 'tokens.css', 'showcase.css']) {
    const src = readFileSync(new URL(`../src/styles/${name}`, import.meta.url), 'utf8');
    expect(src, `${name} transition: all`).not.toMatch(/transition\s*:\s*all\b/i);
    expect(src, `${name} light-dark()`).not.toContain('light-dark(');
    expect(src, `${name} @supports`).not.toContain('@supports');
    expect(src, `${name} hero-reveal`).not.toContain('hero-reveal');
  }
});
