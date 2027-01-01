import { mkdir, readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';

const iconPath = new URL('../src/assets/brand/app.png', import.meta.url);
const masterSvgPath = new URL('../../assets/brand/app_icon_master.svg', import.meta.url);
const publicDir = new URL('../public/', import.meta.url);
const ogDir = new URL('../public/og/', import.meta.url);
await mkdir(ogDir, { recursive: true });

// 1. 32x32 favicon rendered from canonical app_icon_master.svg
const masterSvg = await readFile(masterSvgPath);
await sharp(masterSvg)
  .resize(32, 32)
  .png({ compressionLevel: 9 })
  .toFile(fileURLToPath(new URL('favicon-32.png', publicDir)));

// 2. Full-bleed opaque 180x180 apple-touch-icon.png (all 4 corners alpha == 255)
const appleTouchSvg = `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="180" height="180">
  <defs>
    <linearGradient id="fullBg" x1="0" y1="0" x2="0" y2="1024" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#343A46"/>
      <stop offset="100%" stop-color="#1E222B"/>
    </linearGradient>
    <linearGradient id="arcGrad" x1="322.5" y1="701.5" x2="770.9" y2="442.6" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#1D7CF2"/>
      <stop offset="100%" stop-color="#63B3FF"/>
    </linearGradient>
    <linearGradient id="dotGrad" x1="0" y1="712" x2="0" y2="796" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#30D158"/>
      <stop offset="100%" stop-color="#24B44B"/>
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="1024" height="1024" fill="url(#fullBg)"/>
  <g transform="translate(512 512) scale(0.96) translate(-512 -512)">
    <path d="M 322.5 701.5 A 268 268 0 1 1 701.5 701.5" fill="none" stroke="#424A5C" stroke-width="82" stroke-linecap="round"/>
    <path d="M 322.5 701.5 A 268 268 0 1 1 770.9 442.6" fill="none" stroke="url(#arcGrad)" stroke-width="82" stroke-linecap="round"/>
    <rect x="386" y="380" width="252" height="74" rx="37" fill="#F8FAFC"/>
    <rect x="475" y="414" width="74" height="234" rx="37" fill="#F8FAFC"/>
    <circle cx="512" cy="754" r="42" fill="url(#dotGrad)"/>
  </g>
</svg>`;

const appleBuf = await sharp(Buffer.from(appleTouchSvg))
  .resize(180, 180)
  .flatten({ background: { r: 30, g: 34, b: 43 } })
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

// 3. Localized 1200x630 social preview cards (light canvas + #14161B floating capsule preview)
const icon = await readFile(iconPath);
const resizedIcon = await sharp(icon).resize(88, 88).png().toBuffer();

const pages = [
  {
    locale: 'zh',
    eyebrow: '开源 · 本地优先 · 零遥测',
    title: ['Agent 实时监控，', '套餐一键接入。'],
    subtitle: '实时状态与审批 · CLI 接入回滚 · 套餐余量 · 3 分类 Token',
    bottomBar: 'macOS 灵动岛 · Windows 悬浮胶囊 · 开源免费',
    font: 'Microsoft YaHei, PingFang SC, Hiragino Sans GB, sans-serif',
    titleSize: 62,
    subtitleSize: 18,
    bottomSize: 18,
    islandHeader: '灵动岛 / 悬浮胶囊',
    islandTitle: 'Orca · 巡检协调',
    islandSub: '子代理 ×2 · 运行中',
    islandApproval: 'Codex CLI · 待审批',
    islandTotal: '今日 2.16M',
    islandHit: '命中 77.2%',
    islandLegend: '输入 21% · 输出 26% · 缓存读 53%',
  },
  {
    locale: 'en',
    eyebrow: 'Open source · Local first · Zero telemetry',
    title: ['Live agent status,', '1-click CLI hookup.'],
    subtitle: 'Status &amp; approvals · Safe CLI hookup · Quotas · 3-way tokens',
    bottomBar: 'macOS Dynamic Island · Windows Floating Pill · Open source',
    font: 'Segoe UI, -apple-system, Helvetica Neue, Arial, sans-serif',
    titleSize: 58,
    subtitleSize: 18,
    bottomSize: 16,
    islandHeader: 'Dynamic Island / Pill',
    islandTitle: 'Orca · Watchdog',
    islandSub: 'Subagent ×2 · Running',
    islandApproval: 'Codex CLI · Awaiting',
    islandTotal: 'Today 2.16M',
    islandHit: '77.2% hit',
    islandLegend: 'Input 21% · Output 26% · Cache read 53%',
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
          <stop offset="0%" stop-color="#1D7CF2"/>
          <stop offset="100%" stop-color="#63B3FF"/>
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
      <text x="72" y="470" fill="#2C303A" font-family="${page.font}" font-size="${page.subtitleSize}" font-weight="500">${page.subtitle}</text>
      <text x="72" y="544" fill="#0058B8" font-family="${page.font}" font-size="${page.bottomSize}" font-weight="600">${page.bottomBar}</text>

      <!-- Right all-weather #14161B floating capsule showcase card -->
      <g transform="translate(748 156)">
        <rect x="0" y="0" width="380" height="316" rx="22" fill="#14161B" stroke="#2B303C" stroke-width="1.5"/>
        <line x1="22" y1="1.5" x2="358" y2="1.5" stroke="#FFFFFF" stroke-opacity="0.14" stroke-width="1"/>

        <!-- Top pill header with localized title and borderless tonal Bot pill -->
        <circle cx="28" cy="34" r="4.5" fill="#30D158"/>
        <text x="42" y="40" fill="#F8FAFC" font-family="${page.font}" font-size="15" font-weight="650">${page.islandHeader}</text>
        <rect x="306" y="22" width="54" height="24" rx="12" fill="#153438"/>
        <text x="333" y="38" text-anchor="middle" fill="#67E8F9" font-family="Segoe UI, -apple-system, Arial, sans-serif" font-size="12" font-weight="700">Bot</text>

        <!-- Active Bot session row with open-arc spinner silhouette and right-aligned elapsed time -->
        <rect x="20" y="66" width="340" height="62" rx="12" fill="#21252F" stroke="#343A48"/>
        <circle cx="41" cy="97" r="7" fill="none" stroke="#1E3A5F" stroke-width="2.2"/>
        <path d="M 41 90 A 7 7 0 0 1 48 97" fill="none" stroke="#60A5FA" stroke-width="2.2" stroke-linecap="round"/>
        <text x="60" y="92" fill="#F8FAFC" font-family="${page.font}" font-size="15" font-weight="650">${page.islandTitle}</text>
        <text x="60" y="114" fill="#B4BAC6" font-family="${page.font}" font-size="13">${page.islandSub}</text>
        <text x="342" y="102" text-anchor="end" fill="#85C2FF" font-family="ui-monospace, Consolas, monospace" font-size="13">01:42</text>

        <!-- Pending approval row with ring silhouette and right-aligned elapsed time -->
        <rect x="20" y="140" width="340" height="48" rx="10" fill="#2A2015"/>
        <rect x="20" y="140" width="340" height="48" rx="10" fill="url(#approvalWash)"/>
        <rect x="20" y="146" width="3.5" height="36" rx="1.75" fill="#F59E0B"/>
        <circle cx="41" cy="164" r="7" fill="none" stroke="#FBBF24" stroke-opacity="0.45" stroke-width="1.6"/>
        <circle cx="41" cy="164" r="3" fill="#FBBF24"/>
        <text x="60" y="169" fill="#FFC878" font-family="${page.font}" font-size="14" font-weight="600">${page.islandApproval}</text>
        <text x="342" y="169" text-anchor="end" fill="#FFCA6E" font-family="ui-monospace, Consolas, monospace" font-size="13">00:18</text>

        <!-- #0E1015 well with 3-category token breakdown -->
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
