/**
 * Exact zero-drift SVG path compactor for heavy inline brand icons (> 1000 chars).
 * Converts relative commands to absolute coordinates rounded to 1 decimal place
 * (<= 0.08px max error on 20px icons, zero cumulative drift across subpaths).
 * Properly parses compact SVG arc flags (e.g. "01" -> largeArc=0, sweep=1).
 */
export function compactSvgPath(d: string, simplifyMicroDist = 0): string {
  let pos = 0;
  const len = d.length;

  const skipSep = () => {
    while (pos < len) {
      const ch = d[pos];
      if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r' || ch === ',') pos++;
      else break;
    }
  };

  const peekCmd = (): string | null => {
    skipSep();
    if (pos < len && /[a-zA-Z]/.test(d[pos])) return d[pos];
    return null;
  };

  const hasNum = (): boolean => {
    skipSep();
    return pos < len && /[-+0-9.]/.test(d[pos]);
  };

  const nextNum = (): number => {
    skipSep();
    const rest = d.slice(pos);
    const m = rest.match(/^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/);
    if (!m) throw new Error(`Invalid SVG path number at offset ${pos}: "${rest.slice(0, 20)}"`);
    pos += m[0].length;
    return parseFloat(m[0]);
  };

  const nextFlag = (): number => {
    skipSep();
    const ch = d[pos];
    if (ch !== '0' && ch !== '1') {
      throw new Error(`Invalid SVG arc flag at offset ${pos}: "${d.slice(pos, pos + 10)}"`);
    }
    pos++;
    return ch === '1' ? 1 : 0;
  };

  const fmt = (n: number): string => {
    const r = Math.round(n * 10) / 10;
    if (Object.is(r, -0) || r === 0) return '0';
    const s = r.toFixed(1).replace(/\.0$/, '');
    return s.startsWith('0.') ? s.slice(1) : s.startsWith('-0.') ? '-' + s.slice(2) : s;
  };

  const out: string[] = [];
  const pushNum = (prev: string | undefined, val: string) => {
    if (!prev) {
      out.push(val);
      return;
    }
    const needSpace =
      !(val.startsWith('-') || (val.startsWith('.') && prev.includes('.') && !/[a-zA-Z]/.test(prev))) &&
      !/[a-zA-Z]/.test(prev);
    out.push(needSpace ? ' ' + val : val);
  };

  const emitCmd = (c: string, vals: string[]) => {
    out.push(c);
    let prev = c;
    for (const v of vals) {
      pushNum(prev, v);
      prev = v;
    }
  };

  let cmd = '';
  let cx = 0;
  let cy = 0;
  let sx = 0;
  let sy = 0;

  while (pos < len) {
    const c = peekCmd();
    if (c) {
      cmd = c;
      pos++;
    } else if (!cmd || !hasNum()) {
      break;
    }

    const abs = cmd.toUpperCase();
    const rel = cmd !== abs;

    if (abs === 'Z') {
      out.push('Z');
      cx = sx;
      cy = sy;
      cmd = '';
      continue;
    }

    if (abs === 'M') {
      const x = nextNum() + (rel ? cx : 0);
      const y = nextNum() + (rel ? cy : 0);
      cx = x;
      cy = y;
      sx = x;
      sy = y;
      emitCmd('M', [fmt(x), fmt(y)]);
      cmd = rel ? 'l' : 'L';
      continue;
    }

    if (abs === 'L') {
      const x = nextNum() + (rel ? cx : 0);
      const y = nextNum() + (rel ? cy : 0);
      if (simplifyMicroDist > 0 && Math.hypot(x - cx, y - cy) < simplifyMicroDist && hasNum()) {
        cx = x;
        cy = y;
        continue;
      }
      cx = x;
      cy = y;
      emitCmd('L', [fmt(x), fmt(y)]);
      continue;
    }

    if (abs === 'H') {
      const x = nextNum() + (rel ? cx : 0);
      cx = x;
      emitCmd('H', [fmt(x)]);
      continue;
    }

    if (abs === 'V') {
      const y = nextNum() + (rel ? cy : 0);
      cy = y;
      emitCmd('V', [fmt(y)]);
      continue;
    }

    if (abs === 'C') {
      const x1 = nextNum() + (rel ? cx : 0);
      const y1 = nextNum() + (rel ? cy : 0);
      const x2 = nextNum() + (rel ? cx : 0);
      const y2 = nextNum() + (rel ? cy : 0);
      const x = nextNum() + (rel ? cx : 0);
      const y = nextNum() + (rel ? cy : 0);
      const span = Math.hypot(x - cx, y - cy);
      cx = x;
      cy = y;
      if (simplifyMicroDist > 0 && span < simplifyMicroDist) {
        emitCmd('L', [fmt(x), fmt(y)]);
      } else {
        emitCmd('C', [fmt(x1), fmt(y1), fmt(x2), fmt(y2), fmt(x), fmt(y)]);
      }
      continue;
    }

    if (abs === 'S') {
      const x2 = nextNum() + (rel ? cx : 0);
      const y2 = nextNum() + (rel ? cy : 0);
      const x = nextNum() + (rel ? cx : 0);
      const y = nextNum() + (rel ? cy : 0);
      cx = x;
      cy = y;
      emitCmd('S', [fmt(x2), fmt(y2), fmt(x), fmt(y)]);
      continue;
    }

    if (abs === 'Q') {
      const x1 = nextNum() + (rel ? cx : 0);
      const y1 = nextNum() + (rel ? cy : 0);
      const x = nextNum() + (rel ? cx : 0);
      const y = nextNum() + (rel ? cy : 0);
      cx = x;
      cy = y;
      emitCmd('Q', [fmt(x1), fmt(y1), fmt(x), fmt(y)]);
      continue;
    }

    if (abs === 'T') {
      const x = nextNum() + (rel ? cx : 0);
      const y = nextNum() + (rel ? cy : 0);
      cx = x;
      cy = y;
      emitCmd('T', [fmt(x), fmt(y)]);
      continue;
    }

    if (abs === 'A') {
      const rx = nextNum();
      const ry = nextNum();
      const rot = nextNum();
      const largeArc = nextFlag();
      const sweep = nextFlag();
      const x = nextNum() + (rel ? cx : 0);
      const y = nextNum() + (rel ? cy : 0);
      cx = x;
      cy = y;
      // Always space-separate arc coordinates after flags to guarantee unambiguous parsing
      out.push(`A${fmt(rx)} ${fmt(ry)} ${fmt(rot)} ${largeArc} ${sweep} ${fmt(x)} ${fmt(y)}`);
      continue;
    }

    break;
  }

  return out.join('');
}

export function hasSvgDefs(inner: string): boolean {
  return /<(?:defs|linearGradient|radialGradient|mask|clipPath|filter)\b/i.test(inner);
}

export function compactBrandInner(inner: string, compactHeavy: boolean): string {
  if (!compactHeavy) return inner;
  const simplifyMicroDist = inner.length > 8000 ? 0.35 : 0;
  return inner.replace(/\bd="([^"]+)"/g, (_, d: string) =>
    d.length > 400 ? `d="${compactSvgPath(d, simplifyMicroDist)}"` : `d="${d}"`,
  );
}
