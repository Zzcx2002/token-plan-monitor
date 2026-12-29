#!/usr/bin/env node
/**
 * Sync official brand icons from @lobehub/icons-static-svg (MIT) into:
 * 1) assets/brand_icons/*.png (64x64 RGBA offline assets for macOS & Windows)
 * 2) site/src/data/brandIcons.ts (inline SVG data for the Astro website)
 *
 * Usage: node scripts/sync_brand_icons.mjs
 */
import { createRequire } from 'node:module';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { gunzipSync } from 'node:zlib';

const require = createRequire(new URL('../site/package.json', import.meta.url));
const sharp = require('sharp');

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SVG_TARBALL =
  'https://registry.npmjs.org/@lobehub/icons-static-svg/-/icons-static-svg-1.107.0.tgz';
const PNG_TARBALL =
  'https://registry.npmjs.org/@lobehub/icons-static-png/-/icons-static-png-2.13.0.tgz';

const LIGHT_INK = '#181A20';
const DARK_INK = '#F5F7FA';

/** @type {Array<{ id: string; svg: string; adaptive: boolean }>} */
const BRAND_SPECS = [
  { id: 'volcengine', svg: 'volcengine-color.svg', adaptive: false },
  { id: 'bailian', svg: 'bailian-color.svg', adaptive: false },
  { id: 'antigravity', svg: 'antigravity-color.svg', adaptive: false },
  { id: 'xiaomi_mimo', svg: 'xiaomimimo.svg', adaptive: true },
  { id: 'codex', svg: 'codex-color.svg', adaptive: false },
  { id: 'deepseek', svg: 'deepseek-color.svg', adaptive: false },
  { id: 'claude_code', svg: 'claudecode-color.svg', adaptive: false },
  { id: 'cursor', svg: 'cursor.svg', adaptive: true },
  { id: 'opencode', svg: 'opencode.svg', adaptive: true },
  { id: 'gemini_cli', svg: 'geminicli-color.svg', adaptive: false },
  { id: 'claude', svg: 'claude-color.svg', adaptive: false },
  { id: 'openai', svg: 'openai.svg', adaptive: true },
  { id: 'gemini', svg: 'gemini-color.svg', adaptive: false },
  { id: 'qwen', svg: 'qwen-color.svg', adaptive: false },
  { id: 'doubao', svg: 'doubao-color.svg', adaptive: false },
  { id: 'kimi', svg: 'kimi-color.svg', adaptive: true },
  { id: 'glm', svg: 'chatglm-color.svg', adaptive: false },
  { id: 'minimax', svg: 'minimax-color.svg', adaptive: false },
  { id: 'hermes', svg: 'hermesagent.svg', adaptive: true },
  { id: 'trae', svg: 'trae-color.svg', adaptive: false },
  { id: 'qoder', svg: 'qoder-color.svg', adaptive: false },
  { id: 'openclaw', svg: 'openclaw-color.svg', adaptive: false },
  { id: 'windsurf', svg: 'windsurf.svg', adaptive: true },
  { id: 'kiro', svg: 'kiro-color.svg', adaptive: false },
];

const SITE_OS_SPECS = [
  { name: 'apple', svg: 'apple.svg' },
  { name: 'windows', svg: 'microsoft.svg' },
  { name: 'github', svg: 'github.svg' },
];

/** Custom local silhouettes appended to site/src/data/brandIcons.ts (24 LobeHub + 2 custom = 26 base icons). */
const CUSTOM_BRAND_ICONS = [
  {
    id: 'orca',
    comment: '// Added for P2 Site-R7 Orca Bot badge (derived from assets/brand_icons/orca.png silhouette)',
    viewBox: '0 0 24 24',
    inner: '<path d="M16.2 3.2c-1.5 1.1-3.3 2.5-5 4.3C7.9 10.9 5.5 13.9 3.6 16.5h4.9c1.2-1.8 2.8-3.8 4.4-5.4-.4 1.8-.3 3.6.3 5.4h6.8c-1.5-2.3-2.2-5.1-2-8.2.1-1.9-.1-3.7-1.8-5.1z"/><rect x="3" y="18.2" width="18" height="2.4" rx="1.2"/>',
    monochrome: true,
  },
  {
    id: 'zcode',
    comment: '// Added for P2 Site-R9 ZCode 9-CLI hookup icon (derived from assets/brand_icons/zcode_dark.png silhouette)',
    viewBox: '0 0 24 24',
    inner: '<path d="M3.5 4.5h9.2l-1.9 3H3.5zM14.3 4.5h6.2l-9.9 15H4.4zM13.2 16.5h7.3v3h-9.2z"/>',
    monochrome: true,
  },
];

function parseTar(tarBuffer) {
  const entries = new Map();
  let offset = 0;
  while (offset + 512 <= tarBuffer.length) {
    const header = tarBuffer.subarray(offset, offset + 512);
    if (header.every((b) => b === 0)) break;
    const rawName = header.subarray(0, 100).toString('utf8').replace(/\0.*$/, '');
    const prefix = header.subarray(345, 500).toString('utf8').replace(/\0.*$/, '');
    const name = prefix ? `${prefix}/${rawName}` : rawName;
    const sizeOctal = header.subarray(124, 136).toString('utf8').replace(/\0.*$/, '').trim();
    const size = sizeOctal ? parseInt(sizeOctal, 8) : 0;
    const typeFlag = header[156];
    offset += 512;
    const data = tarBuffer.subarray(offset, offset + size);
    if (typeFlag === 0 || typeFlag === 48) {
      entries.set(name, Buffer.from(data));
    }
    offset += Math.ceil(size / 512) * 512;
  }
  return entries;
}

async function fetchTarEntries(url) {
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`Failed to download ${url}: HTTP ${res.status}`);
  }
  const gz = Buffer.from(await res.arrayBuffer());
  return parseTar(gunzipSync(gz));
}

function normalizeSvgForRaster(svgText, inkColor) {
  let out = svgText;
  if (inkColor) {
    out = out.replace(/currentColor/g, inkColor);
  }
  out = out.replace(/<svg\b([^>]*)>/i, (_m, attrs) => {
    const cleaned = attrs
      .replace(/\s+(?:width|height)="[^"]*"/gi, '')
      .replace(/\s+style="[^"]*"/gi, '');
    return `<svg${cleaned} width="256" height="256">`;
  });
  return out;
}

function extractSvgParts(svgText) {
  const vbMatch = svgText.match(/viewBox="([^"]+)"/i);
  const viewBox = vbMatch ? vbMatch[1] : '0 0 24 24';
  const openEnd = svgText.indexOf('>');
  const closeStart = svgText.lastIndexOf('</svg>');
  if (openEnd < 0 || closeStart <= openEnd) {
    throw new Error(`Malformed SVG: ${svgText.slice(0, 80)}`);
  }
  let inner = svgText.slice(openEnd + 1, closeStart).replace(/<title>[\s\S]*?<\/title>/gi, '').trim();
  const rootMatch = svgText.slice(0, openEnd + 1);
  const rootFillRule = rootMatch.match(/fill-rule="([^"]+)"/i);
  const rootFill = rootMatch.match(/fill="([^"]+)"/i);
  const monochrome =
    (rootFill && rootFill[1] === 'currentColor') ||
    (!inner.includes('fill=') && svgText.includes('currentColor'));
  if (rootFillRule && !inner.includes('fill-rule=')) {
    inner = `<g fill-rule="${rootFillRule[1]}">${inner}</g>`;
  }
  return { viewBox, inner, monochrome };
}

async function analyzePng(pngBuffer) {
  const { data, info } = await sharp(pngBuffer).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  const total = info.width * info.height;
  let visible = 0;
  let colorful = 0;
  for (let i = 0; i < data.length; i += 4) {
    const r = data[i];
    const g = data[i + 1];
    const b = data[i + 2];
    const a = data[i + 3];
    if (a > 16) {
      visible += 1;
      if (Math.max(r, g, b) - Math.min(r, g, b) > 20) {
        colorful += 1;
      }
    }
  }
  return {
    width: info.width,
    height: info.height,
    visibleRatio: visible / total,
    colorfulRatio: colorful / total,
  };
}

async function renderSvgToPng(svgText, inkColor) {
  const normalized = normalizeSvgForRaster(svgText, inkColor);
  return sharp(Buffer.from(normalized, 'utf8'), { density: 144 })
    .resize(64, 64, {
      fit: 'contain',
      background: { r: 0, g: 0, b: 0, alpha: 0 },
    })
    .png({ compressionLevel: 9 })
    .toBuffer();
}

async function main() {
  const outPngDir = path.join(ROOT, 'assets', 'brand_icons');
  const outSiteData = path.join(ROOT, 'site', 'src', 'data', 'brandIcons.ts');
  await mkdir(outPngDir, { recursive: true });
  await mkdir(path.dirname(outSiteData), { recursive: true });

  console.log(`Downloading ${SVG_TARBALL}...`);
  const svgEntries = await fetchTarEntries(SVG_TARBALL);
  let pngEntries = null;

  const siteRecord = {};

  for (const spec of BRAND_SPECS) {
    const entry = svgEntries.get(`package/icons/${spec.svg}`);
    if (!entry) {
      throw new Error(`Missing package/icons/${spec.svg} in tarball`);
    }
    const svgText = entry.toString('utf8');
    siteRecord[spec.id] = extractSvgParts(svgText);

    if (spec.adaptive) {
      const lightPng = await renderSvgToPng(svgText, LIGHT_INK);
      const darkPng = await renderSvgToPng(svgText, DARK_INK);
      const lightStats = await analyzePng(lightPng);
      const darkStats = await analyzePng(darkPng);
      if (lightStats.visibleRatio < 0.05 || darkStats.visibleRatio < 0.05) {
        throw new Error(`Adaptive icon ${spec.id} rendered nearly blank`);
      }
      await writeFile(path.join(outPngDir, `${spec.id}.png`), lightPng);
      await writeFile(path.join(outPngDir, `${spec.id}_dark.png`), darkPng);
      console.log(
        `  [adaptive] ${spec.id}: light=${(lightStats.visibleRatio * 100).toFixed(1)}% dark=${(darkStats.visibleRatio * 100).toFixed(1)}%`,
      );
    } else {
      let png = await renderSvgToPng(svgText, null);
      let stats = await analyzePng(png);
      if (spec.id === 'antigravity' && (stats.visibleRatio < 0.05 || stats.colorfulRatio < 0.03)) {
        console.warn('  [fallback] antigravity-color.svg filter rasterization weak; pulling @lobehub/icons-static-png');
        if (!pngEntries) {
          pngEntries = await fetchTarEntries(PNG_TARBALL);
        }
        const candidates = [
          'package/light/antigravity-color.png',
          'package/dark/antigravity-color.png',
          'package/icons/antigravity-color.png',
        ];
        const hit = candidates.map((c) => pngEntries.get(c)).find(Boolean);
        if (!hit) {
          throw new Error('Could not locate antigravity-color.png in @lobehub/icons-static-png');
        }
        png = await sharp(hit)
          .resize(64, 64, { fit: 'contain', background: { r: 0, g: 0, b: 0, alpha: 0 } })
          .png({ compressionLevel: 9 })
          .toBuffer();
        stats = await analyzePng(png);
      }
      if (stats.visibleRatio < 0.05) {
        throw new Error(`Color icon ${spec.id} rendered nearly blank`);
      }
      await writeFile(path.join(outPngDir, `${spec.id}.png`), png);
      console.log(
        `  [color]    ${spec.id}: visible=${(stats.visibleRatio * 100).toFixed(1)}% colorful=${(stats.colorfulRatio * 100).toFixed(1)}%`,
      );
    }
  }

  const tsLines = [
    '// Auto-generated by scripts/sync_brand_icons.mjs from @lobehub/icons-static-svg@1.107.0 (MIT).',
    '// Do not hand-edit.',
    '',
    'export type BrandIconName =',
    ...BRAND_SPECS.map((s) => `  | '${s.id}'`),
    ...CUSTOM_BRAND_ICONS.map((c) => `  | '${c.id}'`),
    ';',
    '',
    'export interface BrandIconEntry {',
    '  viewBox: string;',
    '  inner: string;',
    '  monochrome: boolean;',
    '}',
    '',
    'export const BRAND_ICONS: Record<BrandIconName, BrandIconEntry> = {',
  ];
  for (const spec of BRAND_SPECS) {
    const val = siteRecord[spec.id];
    tsLines.push(
      `  ${spec.id}: { viewBox: ${JSON.stringify(val.viewBox)}, inner: ${JSON.stringify(val.inner)}, monochrome: ${val.monochrome} },`,
    );
  }
  for (const custom of CUSTOM_BRAND_ICONS) {
    tsLines.push(
      `  ${custom.comment}`,
      `  ${custom.id}: { viewBox: ${JSON.stringify(custom.viewBox)}, inner: ${JSON.stringify(custom.inner)}, monochrome: ${custom.monochrome} },`,
    );
  }
  tsLines.push('};', '');
  await writeFile(outSiteData, tsLines.join('\n'), 'utf8');
  console.log(`Wrote ${outSiteData}`);

  console.log('\nOS / platform icons for site/src/components/Icon.astro:');
  for (const osSpec of SITE_OS_SPECS) {
    const entry = svgEntries.get(`package/icons/${osSpec.svg}`);
    if (!entry) throw new Error(`Missing ${osSpec.svg}`);
    const parts = extractSvgParts(entry.toString('utf8'));
    console.log(`  ${osSpec.name} (${parts.viewBox}): ${parts.inner}`);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
