const themeOrder = ['system', 'light', 'dark'] as const;
type ThemeMode = (typeof themeOrder)[number];

function syncHistoryPicture(mode: ThemeMode) {
  const darkSource = document.getElementById('history-dark-source');
  if (darkSource instanceof HTMLSourceElement) {
    if (mode === 'dark') darkSource.media = 'all';
    else if (mode === 'light') darkSource.media = 'not all';
    else darkSource.media = '(prefers-color-scheme: dark)';
  }
}

function syncThemeMeta(mode: ThemeMode) {
  const lightMeta = document.getElementById('theme-color-light');
  const darkMeta = document.getElementById('theme-color-dark');
  if (lightMeta instanceof HTMLMetaElement && darkMeta instanceof HTMLMetaElement) {
    if (mode === 'light') {
      lightMeta.media = 'all';
      darkMeta.media = 'not all';
    } else if (mode === 'dark') {
      lightMeta.media = 'not all';
      darkMeta.media = 'all';
    } else {
      lightMeta.media = '(prefers-color-scheme: light)';
      darkMeta.media = '(prefers-color-scheme: dark)';
    }
  }
}

export function initTheme() {
  const themeBtn = document.querySelector<HTMLButtonElement>('[data-theme-toggle]');
  const rootEl = document.documentElement;

  const applyTheme = (mode: ThemeMode, suppressTransition: boolean) => {
    if (suppressTransition) {
      rootEl.setAttribute('data-theme-switching', '');
    }
    if (mode === 'light' || mode === 'dark') {
      rootEl.setAttribute('data-theme', mode);
      try { localStorage.setItem('tpm-theme', mode); } catch (_) {}
    } else {
      rootEl.removeAttribute('data-theme');
      try { localStorage.removeItem('tpm-theme'); } catch (_) {}
    }
    syncHistoryPicture(mode);
    syncThemeMeta(mode);
    if (themeBtn) {
      themeBtn.dataset.mode = mode;
      const base = themeBtn.dataset.labelBase || 'Theme';
      const labelMap: Record<ThemeMode, string> = {
        system: themeBtn.dataset.labelSystem || 'System',
        light: themeBtn.dataset.labelLight || 'Light',
        dark: themeBtn.dataset.labelDark || 'Dark',
      };
      const textEl = themeBtn.querySelector('.theme-text');
      if (textEl) textEl.textContent = labelMap[mode];
      themeBtn.setAttribute('aria-label', `${base}: ${labelMap[mode]}`);
    }
    if (suppressTransition) {
      void document.body.offsetHeight;
      requestAnimationFrame(() => rootEl.removeAttribute('data-theme-switching'));
    }
  };

  const savedTheme: ThemeMode = (() => {
    try {
      const value = localStorage.getItem('tpm-theme');
      return value === 'light' || value === 'dark' ? value : 'system';
    } catch (_) {
      return 'system';
    }
  })();
  applyTheme(savedTheme, false);

  themeBtn?.addEventListener('click', () => {
    const current = (themeBtn.dataset.mode || 'system') as ThemeMode;
    const idx = themeOrder.indexOf(current);
    const next = themeOrder[(idx + 1) % themeOrder.length];
    applyTheme(next, true);
  });
}
