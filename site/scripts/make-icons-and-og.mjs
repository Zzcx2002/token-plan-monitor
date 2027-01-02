import { mkdir, readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';

const iconPath = new URL('../src/assets/brand/app.png', import.meta.url);
const optical16SvgPath = new URL('../../assets/brand/app_icon_optical_16.svg', import.meta.url);
const masterSvgPath = new URL('../../assets/brand/app_icon_master.svg', import.meta.url);
const publicDir = new URL('../public/', import.meta.url);
const ogDir = new URL('../public/og/', import.meta.url);
await mkdir(ogDir, { recursive: true });

// 1. 32x32 favicon rendered from canonical E-Glass optical-16 SVG (8x supersampled)
let faviconSource;
try {
  faviconSource = await readFile(optical16SvgPath, 'utf8');
} catch {
  faviconSource = await readFile(masterSvgPath, 'utf8');
}
const scaledFaviconSvg = faviconSource.replace(
  /<svg\b([^>]*)>/i,
  (_m, attrs) => `<svg${attrs.replace(/\s+(?:width|height)="[^"]*"/gi, '')} width="256" height="256">`,
);
await sharp(Buffer.from(scaledFaviconSvg, 'utf8'))
  .resize(32, 32)
  .png({ compressionLevel: 9 })
  .toFile(fileURLToPath(new URL('favicon-32.png', publicDir)));

// 2. Full-bleed opaque 180x180 apple-touch-icon.png (E-Glass Clear / Light, 4 corners alpha == 255)
const appleTouchSvg = `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="180" height="180">
  <defs>
    <linearGradient id="egc_base" x1="0" y1="0" x2="0" y2="1024" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#2080C9"/>
      <stop offset="100%" stop-color="#1577B0"/>
    </linearGradient>
    <linearGradient id="egc_dome" x1="0" y1="0" x2="0" y2="495" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#D4F3FF" stop-opacity="0.13"/>
      <stop offset="100%" stop-color="#D4F3FF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_lens" x1="0" y1="0" x2="0" y2="420" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#E4F8FF" stop-opacity="0.24"/>
      <stop offset="100%" stop-color="#E4F8FF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_diag" x1="0" y1="0" x2="540" y2="520" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#A8ECFF" stop-opacity="0.11"/>
      <stop offset="100%" stop-color="#A8ECFF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_caustic" x1="0" y1="1024" x2="0" y2="680" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#88EEFF" stop-opacity="0.21"/>
      <stop offset="100%" stop-color="#88EEFF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_softsheen" x1="0" y1="18" x2="0" y2="120" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.18"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_spec" x1="0" y1="0" x2="0" y2="72" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.56"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_botcore" x1="0" y1="1024" x2="0" y2="930" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#D2FCFF" stop-opacity="0.46"/>
      <stop offset="100%" stop-color="#D2FCFF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_tbody" x1="512" y1="289" x2="512" y2="744" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#F2F9FF"/>
      <stop offset="100%" stop-color="#DFF2FF"/>
    </linearGradient>
    <linearGradient id="egc_tinner" x1="512" y1="308" x2="512" y2="726" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#A6DCFF" stop-opacity="0.30"/>
      <stop offset="100%" stop-color="#A6DCFF" stop-opacity="0.08"/>
    </linearGradient>
    <linearGradient id="egc_tcrown" x1="512" y1="300" x2="512" y2="360" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.94"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.08"/>
    </linearGradient>
    <linearGradient id="egc_tstem" x1="512" y1="436" x2="512" y2="694" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.64"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="egc_tfoot" x1="512" y1="726" x2="512" y2="688" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.72"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="1024" height="1024" fill="url(#egc_base)"/>
  <path d="M 0 495 L 0 0 L 1024 0 L 1024 495 C 790 444, 234 444, 0 495 Z" fill="url(#egc_dome)"/>
  <path d="M 1024 680 L 1024 1024 L 0 1024 L 0 680 C 234 736, 790 736, 1024 680 Z" fill="url(#egc_caustic)"/>
  <path d="M 0 420 L 0 0 L 1024 0 L 1024 420 C 780 370, 244 370, 0 420 Z" fill="url(#egc_lens)"/>
  <path d="M 0 560 L 0 0 L 680 0 C 570 250, 340 445, 0 560 Z" fill="url(#egc_diag)"/>
  <path d="M 0 120 C 220 64, 368 48, 512 48 C 656 48, 804 64, 1024 120 L 1024 18 L 0 18 Z" fill="url(#egc_softsheen)"/>
  <path d="M 0 72 C 210 26, 360 18, 512 18 C 664 18, 814 26, 1024 72 L 1024 0 L 0 0 Z" fill="url(#egc_spec)"/>
  <path d="M 120 976 C 250 1006, 380 1014, 512 1014 C 644 1014, 774 1006, 904 976 C 780 950, 644 934, 512 934 C 380 934, 244 950, 120 976 Z" fill="url(#egc_botcore)"/>
  <path d="M 512.00 289.52 C 599.84 289.52, 668.16 299.28, 714.52 317.82 C 743.80 329.54, 756.00 351.01, 756.00 378.34 C 756.00 409.57, 737.46 430.06, 705.25 430.06 L 649.62 430.06 C 606.67 430.06, 589.10 455.44, 589.10 500.34 L 586.18 666.26 C 585.20 712.13, 557.87 744.34, 512.00 744.34 C 466.13 744.34, 438.80 712.13, 437.82 666.26 L 434.90 500.34 C 434.90 455.44, 417.33 430.06, 374.38 430.06 L 318.75 430.06 C 286.54 430.06, 268.00 409.57, 268.00 378.34 C 268.00 351.01, 280.20 329.54, 309.48 317.82 C 355.84 299.28, 424.16 289.52, 512.00 289.52 Z" fill="#074575" fill-opacity="0.10" transform="translate(0, 22)"/>
  <path d="M 512.00 289.52 C 599.84 289.52, 668.16 299.28, 714.52 317.82 C 743.80 329.54, 756.00 351.01, 756.00 378.34 C 756.00 409.57, 737.46 430.06, 705.25 430.06 L 649.62 430.06 C 606.67 430.06, 589.10 455.44, 589.10 500.34 L 586.18 666.26 C 585.20 712.13, 557.87 744.34, 512.00 744.34 C 466.13 744.34, 438.80 712.13, 437.82 666.26 L 434.90 500.34 C 434.90 455.44, 417.33 430.06, 374.38 430.06 L 318.75 430.06 C 286.54 430.06, 268.00 409.57, 268.00 378.34 C 268.00 351.01, 280.20 329.54, 309.48 317.82 C 355.84 299.28, 424.16 289.52, 512.00 289.52 Z" fill="#074575" fill-opacity="0.16" transform="translate(0, 11)"/>
  <path d="M 512.00 289.52 C 599.84 289.52, 668.16 299.28, 714.52 317.82 C 743.80 329.54, 756.00 351.01, 756.00 378.34 C 756.00 409.57, 737.46 430.06, 705.25 430.06 L 649.62 430.06 C 606.67 430.06, 589.10 455.44, 589.10 500.34 L 586.18 666.26 C 585.20 712.13, 557.87 744.34, 512.00 744.34 C 466.13 744.34, 438.80 712.13, 437.82 666.26 L 434.90 500.34 C 434.90 455.44, 417.33 430.06, 374.38 430.06 L 318.75 430.06 C 286.54 430.06, 268.00 409.57, 268.00 378.34 C 268.00 351.01, 280.20 329.54, 309.48 317.82 C 355.84 299.28, 424.16 289.52, 512.00 289.52 Z" fill="url(#egc_tbody)"/>
  <path d="M 512.00 307.50 C 593.50 307.50, 656.50 316.40, 699.20 333.40 C 724.60 343.60, 738.00 359.40, 738.00 378.34 C 738.00 400.80, 722.40 412.00, 696.00 412.00 L 643.50 412.00 C 594.00 412.00, 571.00 443.00, 571.00 496.00 L 568.20 662.00 C 567.30 700.20, 546.50 726.00, 512.00 726.00 C 477.50 726.00, 456.70 700.20, 455.80 662.00 L 453.00 496.00 C 453.00 443.00, 430.00 412.00, 380.50 412.00 L 328.00 412.00 C 301.60 412.00, 286.00 400.80, 286.00 378.34 C 286.00 359.40, 299.40 343.60, 324.80 333.40 C 367.50 316.40, 430.50 307.50, 512.00 307.50 Z" fill="url(#egc_tinner)"/>
  <path d="M 320.00 330.00 C 378.00 308.00, 440.00 300.00, 512.00 300.00 C 584.00 300.00, 646.00 308.00, 704.00 330.00 C 718.00 336.00, 720.00 355.00, 702.00 359.00 C 641.00 344.00, 580.00 338.00, 512.00 338.00 C 444.00 338.00, 383.00 344.00, 322.00 359.00 C 304.00 355.00, 306.00 336.00, 320.00 330.00 Z" fill="url(#egc_tcrown)"/>
  <path d="M 512.00 436.00 C 530.00 436.00, 542.00 449.00, 542.00 468.00 L 539.00 658.00 C 538.00 679.00, 527.00 694.00, 512.00 694.00 C 497.00 694.00, 486.00 679.00, 485.00 658.00 L 482.00 468.00 C 482.00 449.00, 494.00 436.00, 512.00 436.00 Z" fill="url(#egc_tstem)"/>
  <path d="M 466.00 688.00 C 478.00 712.00, 494.00 726.00, 512.00 726.00 C 530.00 726.00, 546.00 712.00, 558.00 688.00 C 544.00 702.00, 529.00 709.00, 512.00 709.00 C 495.00 709.00, 480.00 702.00, 466.00 688.00 Z" fill="url(#egc_tfoot)"/>
</svg>`;

const appleBuf = await sharp(Buffer.from(appleTouchSvg))
  .resize(180, 180)
  .flatten({ background: { r: 21, g: 119, b: 176 } })
  .ensureAlpha(1)
  .png({ compressionLevel: 9 })
  .toFile(fileURLToPath(new URL('apple-touch-icon.png', publicDir)));

// Verify alpha across all 4 corners and zero all-black rows
const appleRaw = await sharp(fileURLToPath(new URL('apple-touch-icon.png', publicDir)))
  .raw()
  .toBuffer({ resolveWithObject: true });
const { width: aw, height: ah, channels: ac } = appleRaw.info;
for (const [cx, cy] of [[0, 0], [aw - 1, 0], [0, ah - 1], [aw - 1, ah - 1]]) {
  const a = appleRaw.data[(cy * aw + cx) * ac + 3];
  if (a !== 255) throw new Error(`apple-touch-icon corner (${cx},${cy}) alpha=${a} !== 255`);
}
for (let y = 0; y < ah; y += 1) {
  let rowSum = 0;
  for (let x = 0; x < aw; x += 1) {
    const idx = (y * aw + x) * ac;
    rowSum += appleRaw.data[idx] + appleRaw.data[idx + 1] + appleRaw.data[idx + 2];
  }
  if (rowSum === 0) throw new Error(`apple-touch-icon row ${y} is completely black`);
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
    islandWaiting: '待机',
    islandTitle: 'Orca · 巡检协调',
    islandSub: '子代理 ×2 · 运行中',
    islandApproval: 'Codex CLI · 待审批',
    islandTotal: '今日 2.16M',
    islandHit: '命中 71.6%',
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
    islandWaiting: 'Idle',
    islandTitle: 'Orca · Watchdog',
    islandSub: 'Subagent ×2 · Running',
    islandApproval: 'Codex CLI · Awaiting',
    islandTotal: 'Today 2.16M',
    islandHit: '71.6% hit',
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

        <!-- Top pill header: Done cutout check (#6EE79C), neutral slate Waiting capsule (#9AA3B5), and Bot pill -->
        <circle cx="28" cy="34" r="6.5" fill="#6EE79C"/>
        <path d="M 24.8 34.2 L 27.1 36.5 L 31.4 31.8" fill="none" stroke="#14161B" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        <text x="42" y="39.5" fill="#F1F5F9" font-family="${page.font}" font-size="14.5" font-weight="650">${page.islandHeader}</text>
        <rect x="234" y="22" width="64" height="24" rx="12" fill="#222630" stroke="#343B4B" stroke-width="1"/>
        <circle cx="247" cy="34" r="1.5" fill="#9AA3B5"/>
        <circle cx="252" cy="34" r="1.5" fill="#9AA3B5"/>
        <circle cx="257" cy="34" r="1.5" fill="#9AA3B5"/>
        <text x="265" y="38" fill="#9AA3B5" font-family="${page.font}" font-size="11.5" font-weight="600">${page.islandWaiting}</text>
        <rect x="306" y="22" width="54" height="24" rx="12" fill="#153438"/>
        <text x="333" y="38" text-anchor="middle" fill="#67E8F9" font-family="Segoe UI, -apple-system, Arial, sans-serif" font-size="12" font-weight="700">Bot</text>

        <!-- Active Bot session row with 6-spoke rounded chrysanthemum spinner (#60A5FA) -->
        <rect x="20" y="66" width="340" height="62" rx="12" fill="#21252F" stroke="#343A48"/>
        <line x1="41" y1="94.4" x2="41" y2="90.2" stroke="#60A5FA" stroke-opacity="0.69" stroke-width="2" stroke-linecap="round"/>
        <line x1="43.25" y1="95.7" x2="46.89" y2="93.6" stroke="#60A5FA" stroke-opacity="0.89" stroke-width="2" stroke-linecap="round"/>
        <line x1="43.25" y1="98.3" x2="46.89" y2="100.4" stroke="#60A5FA" stroke-opacity="0.30" stroke-width="2" stroke-linecap="round"/>
        <line x1="41" y1="99.6" x2="41" y2="103.8" stroke="#60A5FA" stroke-opacity="0.34" stroke-width="2" stroke-linecap="round"/>
        <line x1="38.75" y1="98.3" x2="35.11" y2="100.4" stroke="#60A5FA" stroke-opacity="0.42" stroke-width="2" stroke-linecap="round"/>
        <line x1="38.75" y1="95.7" x2="35.11" y2="93.6" stroke="#60A5FA" stroke-opacity="0.54" stroke-width="2" stroke-linecap="round"/>
        <text x="60" y="92" fill="#F1F5F9" font-family="${page.font}" font-size="15" font-weight="650">${page.islandTitle}</text>
        <text x="60" y="114" fill="#ABB6C9" font-family="${page.font}" font-size="13">${page.islandSub}</text>
        <text x="342" y="102" text-anchor="end" fill="#85C2FF" font-family="ui-monospace, Consolas, monospace" font-size="13">01:42</text>

        <!-- Pending approval row with rounded triangle exclamation + sonar ring (#FBBF24) -->
        <rect x="20" y="140" width="340" height="48" rx="10" fill="#2A2015"/>
        <rect x="20" y="140" width="340" height="48" rx="10" fill="url(#approvalWash)"/>
        <rect x="20" y="146" width="3.5" height="36" rx="1.75" fill="#F59E0B"/>
        <polygon points="41,154.0 51.2,171.6 30.8,171.6" fill="none" stroke="#FBBF24" stroke-opacity="0.34" stroke-width="1.3" stroke-linejoin="round"/>
        <polygon points="41,157.5 48.2,169.8 33.8,169.8" fill="#FBBF24" stroke="#FBBF24" stroke-width="2.2" stroke-linejoin="round"/>
        <line x1="41" y1="161.2" x2="41" y2="165.4" stroke="#14161B" stroke-width="2" stroke-linecap="round"/>
        <circle cx="41" cy="168.0" r="1.15" fill="#14161B"/>
        <text x="60" y="169" fill="#FFC878" font-family="${page.font}" font-size="14" font-weight="600">${page.islandApproval}</text>
        <text x="342" y="169" text-anchor="end" fill="#FFCA6E" font-family="ui-monospace, Consolas, monospace" font-size="13">00:18</text>

        <!-- #0E1015 well with 3-category token breakdown -->
        <rect x="20" y="206" width="340" height="88" rx="12" fill="#0E1015" stroke="#FFFFFF" stroke-opacity="0.08"/>
        <text x="38" y="234" fill="#F1F5F9" font-family="${page.font}" font-size="16" font-weight="700">${page.islandTotal}</text>
        <text x="342" y="234" text-anchor="end" fill="#6EE79C" font-family="${page.font}" font-size="13" font-weight="650">${page.islandHit}</text>

        <!-- 3-segment bar: Input 21%, Output 26%, Cache read 53% -->
        <rect x="38" y="248" width="62" height="8" rx="4" fill="#82C4FF"/>
        <rect x="104" y="248" width="76" height="8" rx="4" fill="#FFCA6E"/>
        <rect x="184" y="248" width="158" height="8" rx="4" fill="#6EE79C"/>

        <text x="38" y="278" fill="#ABB6C9" font-family="${page.font}" font-size="12.5">${page.islandLegend}</text>
      </g>
    </svg>`);

  await sharp(svg)
    .composite([{ input: resizedIcon, left: 72, top: 72 }])
    .flatten({ background: { r: 242, g: 242, b: 245 } })
    .ensureAlpha(1)
    .png({ compressionLevel: 9 })
    .toFile(fileURLToPath(new URL(`og-${page.locale}.png`, ogDir)));
}

console.log(`Generated E-Glass favicons (apple-touch-icon ${appleBuf.width}x${appleBuf.height}, 4 corners alpha=255) and localized v0.5.0 OG images (71.6% hit).`);
