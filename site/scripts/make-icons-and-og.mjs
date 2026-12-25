import { mkdir, readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';

const iconPath = new URL('../src/assets/brand/app.png', import.meta.url);
const publicDir = new URL('../public/', import.meta.url);
const ogDir = new URL('../public/og/', import.meta.url);
await mkdir(ogDir, { recursive: true });

// 1. Crisp 32x32 shadow-free Obsidian Gauge favicon (preserves favicon-32.png filename)
const faviconSvg = `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024">
  <defs>
    <linearGradient id="bg" x1="0" y1="64" x2="0" y2="960" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#2E313A"/>
      <stop offset="100%" stop-color="#181A20"/>
    </linearGradient>
    <linearGradient id="arc" x1="330" y1="694" x2="758" y2="446" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#007AFF"/>
      <stop offset="100%" stop-color="#6BB6FF"/>
    </linearGradient>
    <linearGradient id="dot" x1="0" y1="716" x2="0" y2="808" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#30D158"/>
      <stop offset="100%" stop-color="#24B44B"/>
    </linearGradient>
  </defs>
  <path d="M 312 64 L 712 64 C 876 64 960 148 960 312 L 960 712 C 960 876 876 960 712 960 L 312 960 C 148 960 64 876 64 712 L 64 312 C 64 148 148 64 312 64 Z" fill="url(#bg)"/>
  <path d="M 318 82 L 706 82 C 860 82 942 164 942 318 L 942 706 C 942 860 860 942 706 942 L 318 942 C 164 942 82 860 82 706 L 82 318 C 82 164 164 82 318 82 Z" fill="none" stroke="#7E8799" stroke-width="26"/>
  <path d="M 326 698 A 262 262 0 1 1 698 698" fill="none" stroke="#353945" stroke-width="88" stroke-linecap="round"/>
  <path d="M 326 698 A 262 262 0 1 1 764 446" fill="none" stroke="url(#arc)" stroke-width="88" stroke-linecap="round"/>
  <rect x="378" y="380" width="268" height="82" rx="41" fill="#F8FAFC"/>
  <rect x="471" y="420" width="82" height="238" rx="41" fill="#F8FAFC"/>
  <circle cx="512" cy="762" r="46" fill="url(#dot)"/>
</svg>`;

await sharp(Buffer.from(faviconSvg))
  .resize(32, 32)
  .png({ compressionLevel: 9 })
  .toFile(fileURLToPath(new URL('favicon-32.png', publicDir)));

// 2. Full-bleed opaque 180x180 apple-touch-icon.png (all 4 corners alpha == 255, zero iOS black corners)
const appleTouchSvg = `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="180" height="180">
  <defs>
    <linearGradient id="fullBg" x1="0" y1="0" x2="0" y2="1024" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#2E313A"/>
      <stop offset="100%" stop-color="#181A20"/>
    </linearGradient>
    <linearGradient id="arcGrad" x1="345" y1="679" x2="740" y2="451" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#007AFF"/>
      <stop offset="100%" stop-color="#6BB6FF"/>
    </linearGradient>
    <linearGradient id="dotGrad" x1="0" y1="710" x2="0" y2="786" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#30D158"/>
      <stop offset="100%" stop-color="#24B44B"/>
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="1024" height="1024" fill="url(#fullBg)"/>
  <g transform="translate(512 512) scale(1.06) translate(-512 -512)">
    <path d="M 345.1 678.9 A 236 236 0 1 1 678.9 678.9" fill="none" stroke="#353945" stroke-width="76" stroke-linecap="round"/>
    <path d="M 345.1 678.9 A 236 236 0 1 1 740.0 450.9" fill="none" stroke="url(#arcGrad)" stroke-width="76" stroke-linecap="round"/>
    <rect x="398" y="396" width="228" height="68" rx="34" fill="#F8FAFC"/>
    <rect x="478" y="430" width="68" height="214" rx="34" fill="#F8FAFC"/>
    <circle cx="512" cy="748" r="38" fill="url(#dotGrad)"/>
  </g>
</svg>`;

const appleBuf = await sharp(Buffer.from(appleTouchSvg))
  .resize(180, 180)
  .flatten({ background: { r: 24, g: 26, b: 32 } })
  .ensureAlpha(1)
  .png({ compressionLevel: 9 })
  .toFile(fileURLToPath(new URL('apple-touch-icon.png', publicDir)));

// Verify alpha across all 4 corners
const appleRaw = await sharp(fileURLToPath(new URL('apple-touch-icon.png', publicDir)))
  .raw()
  .toBuffer({ resolveWithObject: true });
const { width: aw, height: ah, channels: ac } = appleRaw.info;
for (const [cx, cy] of [[0, 0], [aw - 1, 0], [0, ah - 1], [aw - 1, ah - 1]]) {
  const a = appleRaw.data[(cy * aw + cx) * ac + 3];
  if (a !== 255) throw new Error(`apple-touch-icon corner (${cx},${cy}) alpha=${a} !== 255`);
}

// 3. Localized 1200x630 Sequoia OG images (with Obsidian Gauge + #14161B Dynamic Island preview)
const icon = await readFile(iconPath);
const resizedIcon = await sharp(icon).resize(88, 88).png().toBuffer();

const pages = [
  {
    locale: 'zh',
    eyebrow: '开源 · 本地优先 · 零遥测',
    title: ['套餐余量，', '一眼看清。'],
    subtitle: '5 大套餐/配额 · 5 类按量 API · 3 分类 Token · 灵动岛与悬浮胶囊',
    font: 'Microsoft YaHei, PingFang SC, Hiragino Sans GB, sans-serif',
    titleSize: 64,
    islandTitle: 'Orca · 巡检协调',
    islandSub: '子代理 ×2 · 运行中',
    islandApproval: 'Codex CLI · 待审批',
    islandTotal: '今日 2.16M',
    islandHit: '命中 77.2%',
    islandLegend: '输入 21%  ·  输出 26%  ·  缓存读 53%',
  },
  {
    locale: 'en',
    eyebrow: 'Open source · Local first · Zero telemetry',
    title: ['Know what’s left,', 'at a glance.'],
    subtitle: '5 plan/quota sources · 5 metered APIs · 3-way tokens · Island &amp; Capsule',
    font: 'Segoe UI, -apple-system, Helvetica Neue, Arial, sans-serif',
    titleSize: 64,
    islandTitle: 'Orca · Watchdog',
    islandSub: 'Subagent ×2 · Running',
    islandApproval: 'Codex CLI · Awaiting',
    islandTotal: 'Today 2.16M',
    islandHit: '77.2% hit',
    islandLegend: 'Input 21%  ·  Output 26%  ·  Cache read 53%',
  },
];

for (const page of pages) {
  const svg = Buffer.from(`
    <svg width="1200" height="630" viewBox="0 0 1200 630" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="canvas" x1="0" y1="0" x2="0" y2="630" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#F2F2F5"/>
          <stop offset="100%" stop-color="#ECEEF2"/>
        </linearGradient>
        <linearGradient id="accentBar" x1="0" y1="0" x2="54" y2="0" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#007AFF"/>
          <stop offset="100%" stop-color="#6BB6FF"/>
        </linearGradient>
        <linearGradient id="approvalWash" x1="0" y1="0" x2="340" y2="0" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#F59E0B" stop-opacity="0.18"/>
          <stop offset="100%" stop-color="#F59E0B" stop-opacity="0.02"/>
        </linearGradient>
        <filter id="dither" x="0" y="0" width="100%" height="100%">
          <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="1" seed="7" result="noise"/>
          <feColorMatrix type="matrix" values="0 0 0 0 0.5  0 0 0 0 0.5  0 0 0 0 0.5  0 0 0 0.018 0"/>
          <feBlend in="SourceGraphic" mode="overlay"/>
        </filter>
      </defs>
      <rect width="1200" height="630" fill="url(#canvas)" filter="url(#dither)"/>
      <rect x="0.5" y="0.5" width="1199" height="629" fill="none" stroke="rgba(17,20,27,0.08)"/>

      <!-- Left brand & headline -->
      <text x="176" y="116" fill="#11141B" font-family="Segoe UI, -apple-system, Arial, sans-serif" font-size="28" font-weight="650">Token Plan Monitor</text>
      <text x="176" y="148" fill="#474D59" font-family="${page.font}" font-size="16" font-weight="500">${page.eyebrow}</text>

      <rect x="72" y="212" width="52" height="5" rx="2.5" fill="url(#accentBar)"/>
      <text x="72" y="298" fill="#11141B" font-family="${page.font}" font-size="${page.titleSize}" font-weight="700" letter-spacing="-1.5">${page.title[0]}</text>
      <text x="72" y="384" fill="#11141B" font-family="${page.font}" font-size="${page.titleSize}" font-weight="700" letter-spacing="-1.5">${page.title[1]}</text>
      <text x="72" y="470" fill="#2C303A" font-family="${page.font}" font-size="21" font-weight="500">${page.subtitle}</text>
      <text x="72" y="544" fill="#0058B8" font-family="Segoe UI, -apple-system, Arial, sans-serif" font-size="16" font-weight="600">macOS 14+ · Windows 10/11 · MIT</text>

      <!-- Right all-weather #14161B Dynamic Island showcase card -->
      <g transform="translate(760 156)">
        <rect x="0" y="0" width="380" height="316" rx="22" fill="#14161B" stroke="#2B303C" stroke-width="1.5"/>
        <line x1="22" y1="1.5" x2="358" y2="1.5" stroke="#FFFFFF" stroke-opacity="0.14" stroke-width="1"/>

        <!-- Top pill header -->
        <circle cx="28" cy="34" r="5" fill="#30D158"/>
        <text x="44" y="40" fill="#F8FAFC" font-family="Segoe UI, -apple-system, Arial, sans-serif" font-size="15" font-weight="650">Dynamic Island</text>
        <rect x="278" y="22" width="78" height="24" rx="12" fill="#13353B" stroke="#7CF0FF" stroke-opacity="0.34"/>
        <text x="317" y="38" text-anchor="middle" fill="#7CF0FF" font-family="Segoe UI, -apple-system, Arial, sans-serif" font-size="12" font-weight="700">Bot</text>

        <!-- Active Bot session row -->
        <rect x="20" y="66" width="340" height="62" rx="12" fill="#21252F" stroke="#343A48"/>
        <circle cx="42" cy="97" r="6" fill="#409CFF"/>
        <text x="60" y="92" fill="#F8FAFC" font-family="${page.font}" font-size="15" font-weight="650">${page.islandTitle}</text>
        <text x="60" y="114" fill="#B4BAC6" font-family="${page.font}" font-size="13">${page.islandSub}</text>
        <text x="342" y="102" text-anchor="end" fill="#85C2FF" font-family="ui-monospace, Consolas, monospace" font-size="13">01:42</text>

        <!-- Pending approval row -->
        <rect x="20" y="140" width="340" height="48" rx="10" fill="#2A2015"/>
        <rect x="20" y="140" width="340" height="48" rx="10" fill="url(#approvalWash)"/>
        <rect x="20" y="146" width="3.5" height="36" rx="1.75" fill="#F59E0B"/>
        <text x="38" y="169" fill="#FFC878" font-family="${page.font}" font-size="14" font-weight="600">${page.islandApproval}</text>

        <!-- L2 #0E1015 3-category Token trough -->
        <rect x="20" y="206" width="340" height="88" rx="12" fill="#0E1015" stroke="#FFFFFF" stroke-opacity="0.08"/>
        <text x="38" y="234" fill="#F8FAFC" font-family="${page.font}" font-size="16" font-weight="700">${page.islandTotal}</text>
        <text x="342" y="234" text-anchor="end" fill="#68E39A" font-family="${page.font}" font-size="13" font-weight="650">${page.islandHit}</text>

        <!-- 3-segment bar: Input 21%, Output 26%, Cache read 53% -->
        <rect x="38" y="248" width="62" height="8" rx="4" fill="#82C4FF"/>
        <rect x="104" y="248" width="76" height="8" rx="4" fill="#FFCA6E"/>
        <rect x="184" y="248" width="158" height="8" rx="4" fill="#68E39A"/>

        <text x="38" y="278" fill="#D5D9E2" font-family="${page.font}" font-size="12.5">${page.islandLegend}</text>
      </g>
    </svg>`);

  await sharp(svg)
    .composite([{ input: resizedIcon, left: 72, top: 72 }])
    .png({ compressionLevel: 9 })
    .toFile(fileURLToPath(new URL(`og-${page.locale}.png`, ogDir)));
}

console.log(`Generated favicons (apple-touch-icon ${appleBuf.width}x${appleBuf.height}, 4 corners alpha=255) and localized Sequoia OG images.`);
