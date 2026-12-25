import type { BrandIconName } from '../data/brandIcons';

export type Locale = 'zh-CN' | 'en';
export type IconName = 'gauge' | 'bell' | 'code' | 'shield' | 'database' | 'key' | 'chart';
export type ProviderCategory = 'all' | 'cloud' | 'local' | 'metered';
export type SemanticTone = 'accent' | 'success' | 'warning' | 'danger';

export interface FeatureItem {
  icon: IconName;
  title: string;
  description: string;
}

export interface AgentsWallItem {
  brand: BrandIconName;
  name: string;
  sourceBadge: string;
  tokenStats?: boolean;
  subagents?: boolean;
}

export interface HeroShowcase {
  tablistLabel: string;
  bento: {
    tabLabel: string;
    title: string;
    status: string;
    updated: string;
    lowestLabel: string;
    items: Array<{
      brand?: BrandIconName;
      provider: string;
      window: string;
      remaining: number;
      detail: string;
      tone: SemanticTone;
      lowest?: boolean;
    }>;
  };
  metered: {
    tabLabel: string;
    title: string;
    status: string;
    updated: string;
    summary: string;
    accounts: Array<{
      brand?: BrandIconName;
      name: string;
      track: string;
      balance: string;
      today: string;
      tone: SemanticTone;
    }>;
  };
  island: {
    tabLabel: string;
    title: string;
    status: string;
    updated: string;
    modeGroupLabel: string;
    expandedLabel: string;
    idleLabel: string;
    idleCapsuleText: string;
    idleHint: string;
    expandedHeader: string;
    pillHeadline: string;
    pillMeta: string;
    troughTotal: string;
    troughCacheHit: string;
    troughTopModels: string;
    sessions: Array<{
      brand?: BrandIconName;
      agent: string;
      detail: string;
      state: string;
      elapsed: string;
      tone: SemanticTone;
      subagents?: string;
      isBot?: boolean;
      botLabel?: string;
      pendingApproval?: boolean;
    }>;
  };
  tokens: {
    tabLabel: string;
    title: string;
    status: string;
    updated: string;
    totalLabel: string;
    totalValue: string;
    cacheLabel: string;
    cacheRate: number;
    dimensions: [
      { label: string; share: number; tone: SemanticTone; subNote?: string },
      { label: string; share: number; tone: SemanticTone; subNote?: string },
      { label: string; share: number; tone: SemanticTone; subNote?: string },
    ];
    models: Array<{ brand?: BrandIconName; name: string; tokens: string; cache: string }>;
  };
}

export interface LandingContent {
  locale: Locale;
  meta: {
    title: string;
    description: string;
    ogAlt: string;
    featureList: string[];
  };
  brandName: string;
  skipLink: string;
  nav: {
    ariaLabel: string;
    providers: string;
    agents: string;
    features: string;
    history: string;
    privacy: string;
    download: string;
    faq: string;
    github: string;
    language: string;
    languageLabel: string;
    mobileToggleLabel: string;
    mobileNavLabel: string;
    themeLabel: string;
    themeModes: {
      system: string;
      light: string;
      dark: string;
    };
  };
  hero: {
    eyebrow: string;
    titleLines: [string, string];
    description: string;
    primaryCta: string;
    secondaryCta: string;
    requirement: string;
    uiNote: string;
    previewCaption: string;
    previewAria: string;
  };
  heroShowcase: HeroShowcase;
  facts: Array<{ value: string; label: string }>;
  providers: {
    title: string;
    description: string;
    filterLabel: string;
    filters: Array<{ id: ProviderCategory; label: string }>;
    items: Array<{
      category: Exclude<ProviderCategory, 'all'>;
      brand?: BrandIconName;
      mark: string;
      name: string;
      plans: string;
      detail: string;
      columns?: { tier: string; price: string; quota: string };
      tiers: Array<{
        plan: string;
        entries: Array<{ name: string; price: string; quota: string; href?: string; linkLabel?: string }>;
      }>;
    }>;
    tierTable: { caption: string; tier: string; price: string; quota: string };
    pricingNote: string;
  };
  agentsWall: {
    title: string;
    description: string;
    tokenStatsLabel: string;
    subagentsLabel: string;
    footnote: string;
    orcaHighlight: {
      title: string;
      badge: string;
      description: string;
    };
    items: AgentsWallItem[];
  };
  features: {
    title: string;
    description: string;
    items: FeatureItem[];
  };
  history: {
    title: string;
    description: string;
    points: string[];
    imageAlt: string;
    caption: string;
  };
  privacy: {
    title: string;
    description: string;
    items: FeatureItem[];
    honesty: string;
    caveat: string;
    caveatLink: string;
  };
  download: {
    title: string;
    description: string;
    comingSoonBadge: string;
    verified: string;
    versionLag: string;
    mac: {
      badge: string;
      title: string;
      requirements: string;
      description: string;
      cta: string;
      checksum: string;
      detailsSummary: string;
      details: string;
    };
    windows: {
      badge: string;
      title: string;
      requirements: string;
      description: string;
      cta: string;
      checksum: string;
      source: string;
      detailsSummary: string;
      details: string;
    };
    uiNote: string;
  };
  faq: {
    title: string;
    description: string;
    items: Array<{ question: string; answer: string }>;
  };
  closing: {
    title: string;
    description: string;
    cta: string;
    secondary: string;
  };
  footer: {
    tagline: string;
    product: string;
    resources: string;
    legal: string;
    releases: string;
    issues: string;
    source: string;
    privacy: string;
    license: string;
    copyright: string;
    affiliation: string;
  };
}
