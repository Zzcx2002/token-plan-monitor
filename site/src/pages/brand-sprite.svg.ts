import type { APIRoute } from 'astro';
import { BRAND_ICONS } from '../data/brandIcons';
import { compactBrandInner, hasSvgDefs } from '../utils/compactSvgPath';

export const GET: APIRoute = () => {
  const symbols: string[] = [];
  for (const [name, entry] of Object.entries(BRAND_ICONS)) {
    if (hasSvgDefs(entry.inner)) continue;
    const body = compactBrandInner(entry.inner, entry.inner.length > 1000);
    symbols.push(`<symbol id="brand-icon-${name}" viewBox="${entry.viewBox}">${body}</symbol>`);
  }
  const svg = `<svg xmlns="http://www.w3.org/2000/svg">${symbols.join('')}</svg>`;
  return new Response(svg, {
    headers: { 'Content-Type': 'image/svg+xml; charset=utf-8' },
  });
};
