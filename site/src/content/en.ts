import type { LandingContent } from './types';

export const en = {
  locale: 'en',
  meta: {
    title: 'Token Plan Quota Monitor — Know what’s left, at a glance',
    description:
      'macOS and Windows Dynamic Island quota utility for Volcengine Ark, Alibaba Cloud Model Studio, Xiaomi MiMo, Antigravity 2.0, and Codex quotas, metered API multi-balance dual-track monitoring, 3-category per-model token stats, and 14 built-in local Agents. Zero telemetry.',
    ogAlt: 'Token Plan Quota Monitor: Know what’s left, at a glance.',
    featureList: [
      'Five plan and local quota sources: Volcengine Ark, Alibaba Cloud Model Studio, Xiaomi MiMo, Antigravity 2.0, and Codex',
      'Five metered APIs with dual-track metering and minimal desktop card (4 layouts: bar / ring / stacked plans / stacked metered, 8-direction resize)',
      '3-category per-model Token Usage Statistics (Input / Output / Cache read, reasoning inline note) with dual-platform Dynamic Island',
      '9-CLI one-click setup (Claude Code, Codex CLI, Hermes, OpenClaw, OpenCode, Kimi Code, ZCode, MiniMax Code, Qwen Code) with Plan-First preview, timestamped backups, and reverse-order rollback',
    ],
  },
  brandName: 'Token Plan',
  skipLink: 'Skip to main content',
  nav: {
    ariaLabel: 'Primary',
    providers: 'Providers',
    agents: 'Agents',
    features: 'Features',
    history: 'Interface',
    privacy: 'Privacy',
    download: 'Download',
    faq: 'FAQ',
    github: 'GitHub',
    language: '中文',
    languageLabel: '切换到中文',
    mobileToggleLabel: 'Open navigation menu',
    mobileNavLabel: 'Mobile navigation',
    themeLabel: 'Switch color theme',
    themeModes: {
      system: 'System',
      light: 'Light',
      dark: 'Dark',
    },
  },
  hero: {
    eyebrow: 'Open source · Local first · Zero telemetry',
    titleLines: ['Know what’s left,', 'at a glance.'],
    description:
      'Monitor Volcengine Ark, Alibaba Cloud Model Studio, Xiaomi MiMo, Antigravity 2.0, and Codex quotas alongside stacked metered balances, 3-category token stats, and live Agent activity from the macOS or Windows Dynamic Island.',
    primaryCta: 'Download',
    secondaryCta: 'View on GitHub',
    requirement: 'macOS 14+ (Apple Silicon) {macVersion} · Windows 10 / 11 (64-bit) {winVersion}',
    uiNote: 'The app interface is currently Chinese-only. Native Rust Windows single-file v0.4.0 (4.777 MiB / 5,008,896 B, FileVersion 0.4.0.0) is packaged and verified locally pending public upload; the published Release ZIP is still v0.3.0.',
    previewCaption: 'Product UI preview · Sample data (switch tabs to explore views; toggle Dynamic Island idle/expanded)',
    previewAria: 'Interactive desktop and Dynamic Island preview',
  },
  heroShowcase: {
    tablistLabel: 'Product view showcase tabs',
    bento: {
      tabLabel: 'Plan Rings',
      title: 'Multi-Plan Ring Overview',
      status: 'Data OK',
      updated: 'Updated 23:12',
      lowestLabel: 'Lowest',
      items: [
        { brand: 'volcengine', provider: 'Ark · Agent', window: '5h', remaining: 72, detail: '36K/50K AFP', tone: 'success' },
        { brand: 'volcengine', provider: 'Ark · Monthly', window: 'Monthly', remaining: 14, detail: 'Lowest window', tone: 'danger', lowest: true },
        { brand: 'bailian', provider: 'Model Studio', window: 'Plan', remaining: 42, detail: 'Resets 04:00', tone: 'warning' },
        { brand: 'xiaomi_mimo', provider: 'Xiaomi MiMo', window: 'Credits', remaining: 68, detail: 'cn · tp-…', tone: 'accent' },
        { brand: 'codex', provider: 'Codex · Local', window: '5h', remaining: 91, detail: '74% weekly', tone: 'success' },
        { brand: 'antigravity', provider: 'Antigravity', window: 'Local', remaining: 84, detail: '127.0.0.1', tone: 'accent' },
      ],
    },
    metered: {
      tabLabel: 'Metered Card',
      title: 'Metered Multi-Balance Card',
      status: 'Dual-track active',
      updated: '4 accounts online',
      summary: 'Today ¥18.64 · Proxy 127.0.0.1',
      accounts: [
        { brand: 'deepseek', name: 'DeepSeek', track: 'Official balance + proxy', balance: '¥142.80', today: 'Today ¥6.40', tone: 'success' },
        { brand: 'xiaomi_mimo', name: 'Xiaomi MiMo API', track: 'Daily bill sync', balance: '¥64.20', today: 'Today ¥4.15', tone: 'accent' },
        { brand: 'volcengine', name: 'Volcengine Metered', track: 'Proxy + official bill', balance: '¥318.00', today: 'Today ¥5.82', tone: 'accent' },
        { brand: 'claude', name: 'Custom Anthropic', track: 'Local proxy', balance: '$11.40', today: 'Today $0.32', tone: 'warning' },
      ],
    },
    island: {
      tabLabel: 'Dynamic Island',
      title: 'Obsidian Dynamic Island (Always Dark)',
      status: '4 active',
      updated: 'Hook · SQLite · JSONL · Process',
      modeGroupLabel: 'Switch Dynamic Island state',
      expandedLabel: 'Expanded active',
      idleLabel: 'Idle pill',
      idleCapsuleText: 'Idle · Today 2.16M',
      idleHint: 'Click to expand and inspect Orca Bot, pending approval highlight, and the 3-category token trough.',
      expandedHeader: 'macOS & Windows Dynamic Island',
      pillHeadline: 'Orca Bot · Subagents active',
      pillMeta: 'Codex awaiting · Today 2.16M',
      troughTotal: 'Today 2.16M',
      troughCacheHit: '77.2% hit',
      troughTopModels: 'claude-sonnet-4 · mimo-v2.6-pro · deepseek-reasoner',
      sessions: [
        { brand: 'orca', agent: 'Orca · Watchdog', detail: 'Multi-repo patrol · active coordinator', state: 'Running', elapsed: '01:42', tone: 'accent', subagents: 'Subagent ×2', isBot: true, botLabel: 'Bot' },
        { brand: 'codex', agent: 'Codex CLI', detail: 'Waiting for tool approval', state: 'Awaiting', elapsed: '00:18', tone: 'warning', pendingApproval: true },
        { brand: 'openclaw', agent: 'OpenClaw', detail: 'sessions/*.jsonl delta parsed', state: 'Done', elapsed: '00:04', tone: 'success' },
        { brand: 'hermes', agent: 'Hermes', detail: 'state.db counters · delegated task', state: 'Running', elapsed: '00:54', tone: 'accent', subagents: 'Subagent ×1' },
      ],
    },
    tokens: {
      tabLabel: 'Token Stats',
      title: 'Per-Model Token Stats',
      status: 'Today · 7 local sources',
      updated: 'Incl. Hermes & OpenClaw · Live +Δ',
      totalLabel: 'Total tokens',
      totalValue: '2.16M',
      cacheLabel: 'Cache hit',
      cacheRate: 77.2,
      dimensions: [
        { label: 'Input', share: 21, tone: 'accent' },
        { label: 'Output', share: 26, tone: 'warning', subNote: 'incl. 8% reasoning' },
        { label: 'Cache read', share: 53, tone: 'success' },
      ],
      models: [
        { brand: 'claude', name: 'claude-sonnet-4', tokens: '980K', cache: '81.6% hit' },
        { brand: 'xiaomi_mimo', name: 'mimo-v2.6-pro', tokens: '640K', cache: '74.8% hit' },
        { brand: 'deepseek', name: 'deepseek-reasoner', tokens: '540K', cache: '70.1% hit' },
      ],
    },
  },
  facts: [
    { value: '5', label: 'plan & quota sources' },
    { value: '5', label: 'metered APIs' },
    { value: '14', label: 'built-in local Agents' },
    { value: '0', label: 'telemetry or uploads' },
  ],
  providers: {
    title: 'Multi-plan, local quotas, and metered APIs together.',
    description:
      'Monitor Volcengine Ark, Alibaba Cloud Model Studio, and Xiaomi MiMo cloud plans alongside keyless Antigravity 2.0 and Codex local quotas, plus five metered APIs and 14 built-in Agents.',
    filterLabel: 'Filter providers by category',
    filters: [
      { id: 'all', label: 'All (6)' },
      { id: 'cloud', label: 'Cloud Plans' },
      { id: 'local', label: 'Local Quotas' },
      { id: 'metered', label: 'Metered APIs' },
    ],
    items: [
      {
        category: 'cloud',
        brand: 'volcengine',
        mark: 'Ark',
        name: 'Volcengine Ark',
        plans: 'Agent Plan · Coding Plan',
        detail: 'See 5-hour, weekly, and monthly windows, plus AFP or quota units when reported; supports unified 9-CLI setup.',
        tiers: [
          {
            plan: 'Agent Plan (Individual)',
            entries: [
              { name: 'Small', price: '¥40/mo', quota: '20,000 AFP' },
              { name: 'Medium', price: '¥200/mo', quota: '100,000 AFP' },
              { name: 'Large', price: '¥500/mo', quota: '250,000 AFP' },
              { name: 'Max', price: '¥1000/mo', quota: '500,000 AFP' },
            ],
          },
          {
            plan: 'Coding Plan (Individual)',
            entries: [
              { name: 'Lite', price: '¥40/mo', quota: 'Metered by requests' },
              { name: 'Pro', price: '¥200/mo', quota: 'Metered by requests' },
            ],
          },
        ],
      },
      {
        category: 'cloud',
        brand: 'bailian',
        mark: 'MS',
        name: 'Alibaba Cloud Model Studio',
        plans: 'Token Plan (Individual) · Coding Plan',
        detail: 'Shows remaining ratio and reset time without inventing absolute amounts; Region is locked to cn-beijing, with 9-CLI setup.',
        tiers: [
          {
            plan: 'Token Plan (Individual)',
            entries: [
              { name: 'Lite', price: '¥39/mo', quota: '20,000 Credits' },
              { name: 'Essential', price: '¥79/mo', quota: '45,000 Credits' },
              { name: 'Standard', price: '¥139/mo', quota: '80,000 Credits' },
              { name: 'Pro', price: '¥312/mo', quota: '200,000 Credits' },
            ],
          },
          {
            plan: 'Coding Plan (legacy)',
            entries: [
              { name: 'Pro', price: '¥200/mo', quota: '90,000 requests' },
              { name: 'Lite (discontinued)', price: '¥40/mo', quota: '18,000 requests' },
            ],
          },
        ],
      },
      {
        category: 'cloud',
        brand: 'xiaomi_mimo',
        mark: 'Mi',
        name: 'Xiaomi MiMo',
        plans: 'Token Plan (tp-… / ttp-…)',
        detail: 'Uses dedicated personal tp-… or team ttp-… Token Plan keys (distinct from metered sk-… keys) across cn, sgp, and ams clusters with Credits tracking.',
        columns: { tier: 'Scope / Cluster', price: 'Key / Region', quota: 'Capability' },
        tiers: [
          {
            plan: 'Token Plan (Personal & Team)',
            entries: [
              { name: 'Lite / Pro / Max / Ultra', price: 'tp-… / ttp-…', quota: 'Total, used & remaining Credits with cycle reset' },
              { name: 'Multi-region gateways', price: 'cn · sgp · ams', quota: 'Cluster-matched quota + Claude / Codex setup' },
            ],
          },
        ],
      },
      {
        category: 'local',
        brand: 'antigravity',
        mark: 'AG',
        name: 'Antigravity 2.0',
        plans: 'Local Quotas · Dynamic Island',
        detail: 'Tracks model quotas and AI Agent / subagent activity via local 127.0.0.1 loopback and read-only logs, without touching Google OAuth credentials.',
        columns: { tier: 'Channel', price: 'Mode', quota: 'Capability' },
        tiers: [
          {
            plan: 'Local Quota Tracking',
            entries: [
              { name: 'Language Server', price: '127.0.0.1 loopback', quota: 'Real-time model quotas & reset time' },
              { name: 'Local Log Parser', price: 'Read-only', quota: 'Planner response token counts only' },
            ],
          },
          {
            plan: 'Local Agent Linkage',
            entries: [
              {
                name: '14 Built-in Agents + Custom Keywords',
                price: 'Process · Hook · Logs',
                quota: 'Covers 7 proxy-free token sources and 5 subagent trackers.',
                href: '#agents',
                linkLabel: 'See all 14 built-in Agents',
              },
            ],
          },
        ],
      },
      {
        category: 'local',
        brand: 'codex',
        mark: 'CX',
        name: 'Codex',
        plans: 'Keyless Local Probe · 5h & Weekly',
        detail: 'Zero API keys required: queries local codex app-server live for 5-hour and weekly windows, falling back to read-only session logs without reading auth.json.',
        columns: { tier: 'Tier', price: 'Channel', quota: 'Capability' },
        tiers: [
          {
            plan: 'Local Subscription Quotas',
            entries: [
              { name: 'Live RPC', price: 'codex app-server', quota: '5h & weekly remaining percentage' },
              { name: 'Log Fallback', price: '~/.codex/sessions/', quota: 'Read-only session rate-limit snapshot; ignores auth.json' },
            ],
          },
        ],
      },
      {
        category: 'metered',
        mark: 'API',
        name: 'Metered APIs',
        plans: 'Local Proxy · Official Reconciliation · Multi-Balance',
        detail: 'Covers Volcengine Ark, Model Studio, DeepSeek, Xiaomi MiMo, and OpenAI / Anthropic-compatible endpoints with stacked multi-balance cards and 3-category per-model token stats.',
        columns: { tier: 'Channel', price: 'Mode', quota: 'Capability' },
        tiers: [
          {
            plan: 'Dual-Track Metering & Stats',
            entries: [
              { name: 'Local Proxy', price: '127.0.0.1', quota: 'Exact Input / Output (incl. reasoning note) / Cache read metering' },
              { name: 'Proxy-free Local Logs', price: '7 read-only sources', quota: 'Claude Code, Codex, Antigravity, MiMo Code, OpenCode, Hermes state.db & OpenClaw sessions/*.jsonl' },
              { name: 'Official Billing / Balance', price: 'Ark · Model Studio · DeepSeek · MiMo', quota: 'Official HTTPS reconciliation & balance checks' },
              { name: 'Custom Endpoints', price: 'OpenAI / Anthropic-compatible', quota: 'User-configured HTTPS Base URL' },
            ],
          },
        ],
      },
    ],
    tierTable: { caption: 'tiers and list prices', tier: 'Tier', price: 'List price', quota: 'Monthly allowance' },
    pricingNote: 'Volcengine Ark and Model Studio list prices (CNY) verified on 2026-11-19; Xiaomi MiMo and Codex reflect live API or local quota data without fabricated figures.',
  },
  agentsWall: {
    title: '14 built-in local AI Agents, recognized out of the box.',
    description:
      'Combines Hooks, read-only SQLite queries, incremental JSONL tailing, and local process detection — with 7 proxy-free token/cost sources, 5 subagent hierarchy trackers, custom process keywords, and Orca workspace tagging.',
    tokenStatsLabel: 'Token stats',
    subagentsLabel: 'Subagents',
    orcaHighlight: {
      title: 'Orca Host & Bot Linkage',
      badge: 'Bot',
      description: 'Automatically surfaces active Orca Bot coordinators with a borderless high-contrast cyan Bot badge while hiding idle bots silently; desktop builds bundle 16 transparent dark-adapted icon pairs, while the website SVG preview retains a high-contrast backing for dark marks such as OpenClaw.',
    },
    footnote: 'All 7 token log sources and 14 live trackers are strictly read-only and never inspect prompts, message bodies, or credentials.',
    items: [
      { brand: 'claude_code', name: 'Claude Code', sourceBadge: 'Hook', tokenStats: true, subagents: true },
      { brand: 'codex', name: 'Codex', sourceBadge: 'JSONL', tokenStats: true, subagents: true },
      { brand: 'antigravity', name: 'Antigravity', sourceBadge: 'Hook', tokenStats: true, subagents: true },
      { brand: 'xiaomi_mimo', name: 'MiMo Code', sourceBadge: 'SQLite', tokenStats: true },
      { brand: 'opencode', name: 'OpenCode', sourceBadge: 'SQLite', tokenStats: true },
      { brand: 'hermes', name: 'Hermes', sourceBadge: 'SQLite', tokenStats: true, subagents: true },
      { brand: 'openclaw', name: 'OpenClaw', sourceBadge: 'JSONL', tokenStats: true },
      { brand: 'trae', name: 'Trae', sourceBadge: 'SQLite', subagents: true },
      { brand: 'qoder', name: 'Qoder', sourceBadge: 'JSONL' },
      { brand: 'cursor', name: 'Cursor', sourceBadge: 'Process' },
      { brand: 'gemini_cli', name: 'Gemini CLI', sourceBadge: 'Process' },
      { brand: 'windsurf', name: 'Windsurf', sourceBadge: 'Process' },
      { brand: 'kiro', name: 'Kiro', sourceBadge: 'Process' },
      { brand: 'qwen', name: 'Qwen Code', sourceBadge: 'Process' },
    ],
  },
  features: {
    title: 'Less interruption. More certainty.',
    description: 'Native Rust Windows single-file v0.4.0 is verified at b3206df: 4.777 MiB (5,008,896 B · FileVersion 0.4.0.0 · PrivWS 13.12–17.09 MiB · GDI 16 / USER 14 · 0 GPU / VCRUNTIME140 / winmm DLL · 123 ClearType scenes · 184/184 Oracle 0 diff).',
    items: [
      {
        icon: 'gauge',
        title: '5-L1 full-height sidebar & 4-subtab Settings',
        description:
          'Windows uses a 5-item full-height sidebar (Overview / Token Stats / History / Agent Hookup / Settings) with collapsible rail and opaque L3 overlays, paired with 4 sticky Settings subtabs (Plans / Metered / Preferences / Agent Monitoring) and a 4-layout 8-direction-resizable desktop card.',
      },
      {
        icon: 'chart',
        title: '3-category token stats & honest offline cache',
        description:
          'Aggregates 7 read-only local log sources plus local proxy metering into Input / Output / Cache read segments (reasoning shown inline under Output; raw ledger lossless). When offline or past an unconfirmed reset, explicit cached and reset-pending pills replace guesswork.',
      },
      {
        icon: 'bell',
        title: 'Dual-platform Dynamic Island, aligned tree & phase motion',
        description:
          'macOS (native AppKit / PyObjC) and Windows (always-dark obsidian #14161B) Dynamic Islands track 14 built-in Agents, aligned subagent trees, and borderless Bot badges with monotonic phase icons, instant reduced-motion snapping, and early depletion alerts.',
      },
      {
        icon: 'code',
        title: '9-CLI Plan-First setup & running-lock guard',
        description:
          'Manage Claude Code, Codex CLI, Hermes, OpenClaw, OpenCode, Kimi Code, ZCode (with running-process lock guard), MiniMax Code, and Qwen Code with Plan-First previews, saved-key masking/clear, timestamped backups, reverse-order rollback, and read-only IDE copy guidance.',
      },
    ],
  },
  history: {
    title: 'Inset Grouped desktop window, clear in both themes.',
    description: 'Captured directly from b3206df, the Windows Main Window Overview (matched 920×640 light & dark shots) showcases the 5-L1 full-height sidebar, Soft-Bevel Obsidian Gauge titlebar icon, and Inset Grouped layout; switch to the History tab in-app for 24h–90d trends and reset breaks.',
    points: [
      '5-item full-height sidebar promotes Agent Hookup to top level with collapsible rail and crisp focus ring',
      'Shared Soft-Bevel Obsidian Gauge unifies titlebar, system tray, and website brand marks',
      'In-app History tab tracks 24h, 7d, 30d, and 90d curves with clean breaks at quota resets',
    ],
    imageAlt: 'Windows Main Window Overview capture (920×640) showing 5-L1 full-height sidebar, Soft-Bevel Obsidian Gauge titlebar icon, quota cards, and Inset Grouped sections',
    caption: 'Offline capture from b3206df (sample data, 920×640); adapts automatically to light and dark appearance. App UI is Chinese-only.',
  },
  privacy: {
    title: 'Real data. Kept on your machine.',
    description:
      'Your usage does not need to become data in another cloud account. The app only contacts official HTTPS endpoints (Volcengine Ark, Model Studio, DeepSeek, Xiaomi MiMo), user-configured OpenAI / Anthropic-compatible HTTPS endpoints, and local 127.0.0.1 / CLI channels, never uploading usage data.',
    items: [
      {
        icon: 'shield',
        title: 'No telemetry, strict boundaries',
        description:
          'Only official HTTPS endpoints and local 127.0.0.1 / codex app-server. Never reads Google OAuth or ~/.codex/auth.json credentials, and never contacts cloudcode-pa.googleapis.com.',
      },
      {
        icon: 'key',
        title: 'OS credential storage',
        description: 'Control-plane and metered credentials stay in macOS Keychain or Windows Credential Manager, never in usage history or JSON config.',
      },
      {
        icon: 'database',
        title: 'No invented token counts',
        description: 'AFP and Credits are never converted into tokens; read-only ~/.codex/sessions/, Hermes state.db (counter tables only), OpenClaw sessions/*.jsonl (skipping trajectories & bodies), and proxy parsers record counts only without storing prompts or secrets.',
      },
    ],
    honesty: 'History stays on your machine for up to 90 days by default. Every trend and exhaustion time is explicitly an estimate based on local records.',
    caveat:
      'One exception: monitoring and log scanning are read-only; external writes happen only when you explicitly enable 9-CLI Agent Hookup or Hooks, merging after Plan-First review and timestamped backups into ~/.claude/settings.json and ~/.claude.json, ~/.codex/config.toml (optional env-var mode omits the token; auth.json is never touched), ~/.hermes/config.yaml (named providers.tpm-* and model.{provider,default}, strips legacy model connection keys, never reads or writes .env), ~/.openclaw/ openclaw.json / auth-profiles.json / models.json (never modifies OAuth profiles), ~/.config/opencode/opencode.json, ~/.kimi-code/config.toml, provider config under ~/.zcode/v2/ (blocked while ZCode is running), ~/.minimax/config.yaml, ~/.qwen/settings.json, or ~/.gemini/config/hooks.json, with reverse-order atomic rollback on failure.',
    caveatLink: 'Read the full security notes',
  },
  download: {
    title: 'Keep capacity within reach.',
    description: 'Free, MIT licensed, and no registration. Public downloads are available for both macOS and Windows.',
    comingSoonBadge: 'Coming soon',
    verified: 'Release information checked {date}',
    versionLag: 'Note: The published Windows release ZIP ({windowsVersion}) currently trails macOS ({macVersion}); native Rust single-file v0.4.0 (4.777 MiB / 5,008,896 B, FileVersion 0.4.0.0) is packaged and verified locally from b3206df pending Release upload.',
    mac: {
      badge: 'Available',
      title: 'macOS',
      requirements: 'macOS 14+ · Apple Silicon (arm64) · {version}',
      description: 'Native AppKit / PyObjC menu bar and notch Dynamic Island app. Open the DMG and drag TokenPlanMonitor into Applications — no separate Python installation needed.',
      cta: 'Download DMG',
      checksum: 'SHA-256 checksum',
      detailsSummary: 'First launch and Gatekeeper',
      details: 'This build has an ad-hoc signature and is not notarized by Apple. After verifying its source and checksum, choose Open Anyway under System Settings > Privacy & Security. Do not disable system security protections.',
    },
    windows: {
      badge: 'Available',
      title: 'Windows',
      requirements: 'Windows 10 / 11 · 64-bit · {version}',
      description: 'Published package is the v0.3.0 portable ZIP (pystray bubble-click limitation applies only to v0.3.0 / legacy Python). Native Rust single-file v0.4.0 (4.777 MiB, 0 GPU / VCRUNTIME140 / winmm DLL) is verified locally from b3206df pending public upload.',
      cta: 'Download portable ZIP',
      checksum: 'SHA-256 checksum',
      source: 'Or run from source',
      detailsSummary: 'First launch and SmartScreen',
      details: 'The executable is not commercially code-signed, so SmartScreen may appear. After confirming the release source and SHA-256 checksum, choose More info > Run anyway.',
    },
    uiNote: 'The app interface is currently Chinese-only. The English website and README do not change the in-app language.',
  },
  faq: {
    title: 'Frequently asked questions',
    description: 'Honest notes on signing, privacy boundaries, platform stacks, and safe config merging.',
    items: [
      {
        question: 'Why do macOS or Windows show a security prompt on first launch?',
        answer: 'This is an independent MIT-licensed utility without commercial code signing or Apple notarization (the macOS DMG uses an ad-hoc signature; the Windows executable is unsigned). Download exclusively from this repository’s GitHub Releases, verify the SHA-256 checksum file, then choose Open Anyway or Run anyway without disabling OS protections.',
      },
      {
        question: 'Does the app upload prompts, API keys, or usage history?',
        answer: 'No. Zero telemetry, no cloud account. It only contacts official HTTPS endpoints you configure and local 127.0.0.1 / CLI channels. Credentials stay in macOS Keychain or Windows Credential Manager; local log scanners are strictly read-only and never read prompts, system instructions, Google OAuth tokens, or ~/.codex/auth.json.',
      },
      {
        question: 'What stack powers each platform, and when will Windows Rust v0.4.0 ship?',
        answer: 'macOS is currently a native AppKit / PyObjC menu bar and notch Dynamic Island app, published as v0.4.0 DMG. The published Windows release is still the v0.3.0 portable ZIP (pystray bubble-click limit applies only to v0.3.0 / legacy Python), while native Rust single-file v0.4.0 (4.777 MiB / 5,008,896 B, FileVersion 0.4.0.0, PrivWS 13.12–17.09 MiB, GDI 16 / USER 14, 123 ClearType scenes, 184/184 Oracle 0 diff) is packaged and verified locally from b3206df pending upload to the v0.4.0 Release.',
      },
      {
        question: 'Why are Token Stats grouped into 3 categories (Input / Output / Cache read)?',
        answer: 'To keep cross-provider reporting consistent and scannable, the UI uses strictly 3 segments — Input, Output, and Cache read — with reasoning tokens shown inline under Output and totals conserved. The underlying SQLite ledger keeps raw fields lossless, and AFP/Credits are never converted into fabricated token counts.',
      },
      {
        question: 'Will one-click Agent Hookup overwrite my Hermes or CLI configs? Can I roll back?',
        answer: 'No blind overwrites. 9-CLI Plan-First preview itemizes every change and creates timestamped backups before writing: Hermes merges named providers.tpm-* entries and model.{provider,default} while stripping legacy model connection keys (never reads or writes .env); ZCode blocks writes while running to prevent corruption. All 9 CLI targets apply minimal scoped merges with reverse-order atomic rollback without touching OAuth profiles or auth.json.',
      },
      {
        question: 'Is there an English in-app UI, and what license does it use?',
        answer: 'The in-app interface is currently Chinese-only; the English website and README explain the tool without changing the app language. All source code is free and open source under the MIT License with no account registration required.',
      },
    ],
  },
  closing: {
    title: 'Keep capacity visible. Code with fewer surprises.',
    description: 'Multi-plan quotas, stacked metered balances, 3-category token stats, and Dynamic Island status in one place.',
    cta: 'Download',
    secondary: 'Explore the source on GitHub',
  },
  footer: {
    tagline: 'A quiet plan-quota utility for your menu bar and system tray.',
    product: 'Product',
    resources: 'Resources',
    legal: 'Open source & privacy',
    releases: 'Releases',
    issues: 'Issues',
    source: 'Source code',
    privacy: 'Privacy notes',
    license: 'MIT License',
    copyright: '© 2026 Token Plan Monitor',
    affiliation: 'Not affiliated with Volcengine, Alibaba Cloud, Xiaomi MiMo, DeepSeek, OpenAI, Anthropic, or Antigravity.',
  },
} satisfies LandingContent;
