export const SITE_ORIGIN = 'https://zzcx2002.github.io';
export const REPOSITORY = 'https://github.com/Zzcx2002/token-plan-monitor';

const base = import.meta.env.BASE_URL.endsWith('/')
  ? import.meta.env.BASE_URL
  : `${import.meta.env.BASE_URL}/`;

export function withBase(path = ''): string {
  return `${base}${String(path).replace(/^\/+/, '')}`;
}

export function absoluteUrl(path = ''): string {
  return new URL(withBase(path), SITE_ORIGIN).href;
}

export const links = {
  repository: REPOSITORY,
  releases: `${REPOSITORY}/releases`,
  issues: `${REPOSITORY}/issues`,
  license: `${REPOSITORY}/blob/main/LICENSE`,
  privacyZh: `${REPOSITORY}/blob/main/README.md#隐私与安全边界`,
  privacyEn: `${REPOSITORY}/blob/main/README.en.md#privacy-and-security-boundaries`,
  windowsZh: `${REPOSITORY}/blob/main/docs/development.md#windows从源码运行与快捷方式`,
  windowsEn: `${REPOSITORY}/blob/main/docs/development.md#windows从源码运行与快捷方式`,
  userGuide: `${REPOSITORY}/blob/main/docs/user-guide.md`,
  cliHookup: `${REPOSITORY}/blob/main/docs/cli-hookup.md`,
  dataUninstall: `${REPOSITORY}/blob/main/docs/data-and-uninstall.md`,
  providersPricing: `${REPOSITORY}/blob/main/docs/providers-and-pricing.md`,
  glossary: `${REPOSITORY}/blob/main/docs/glossary-zh-en.md`,
  development: `${REPOSITORY}/blob/main/docs/development.md`,
  thirdPartyNotices: `${REPOSITORY}/blob/main/THIRD_PARTY_NOTICES.md`,
};
