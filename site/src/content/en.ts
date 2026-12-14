import type { LandingContent } from './types';

export const en = {
  locale: 'en',
  meta: {
    title: 'Token Plan Quota Monitor — Know what’s left, at a glance',
    description: 'A Windows tray and macOS menu bar utility for Volcengine Ark, Alibaba Cloud Model Studio, and local Antigravity 2.0 multi-plan quotas, metered API dual-track monitoring, and Agent Island activity. Local-first, with no telemetry or usage uploads.',
    ogAlt: 'Token Plan Quota Monitor: Know what’s left, at a glance.',
  },
  brandName: 'Token Plan',
  skipLink: 'Skip to main content',
  nav: {
    ariaLabel: 'Primary',
    providers: 'Providers', features: 'Features', history: 'History', privacy: 'Privacy', download: 'Download',
    github: 'GitHub', language: '中文', languageLabel: '切换到中文',
    mobileToggleLabel: 'Open navigation menu', mobileNavLabel: 'Mobile navigation',
  },
  hero: {
    eyebrow: 'Open source · Local first',
    titleLines: ['Know what’s left,', 'at a glance.'],
    description: 'Monitor multi-plan quotas (Volcengine Ark, Alibaba Cloud Model Studio, and local Antigravity 2.0), metered API dual-track usage, and Agent Island subagent activity from your Windows tray or macOS menu bar.',
    primaryCta: 'Download', secondaryCta: 'View on GitHub',
    requirement: 'macOS 14+ (Apple Silicon) {macVersion} · Windows 10 / 11 (64-bit) {winVersion}',
    uiNote: 'The app interface is currently Chinese-only. Both macOS and Windows offer release packages, or you can run the latest version from source.',
    previewCaption: 'Product UI preview · Sample data',
    previewAria: 'Desktop card showing sample remaining percentages for three Volcengine Ark quota windows',
  },
  quotaPreview: {
    provider: '火山方舟', status: '数据正常',
    windows: [
      { label: '5 小时剩余', value: 72 },
      { label: '每周剩余', value: 36 },
      { label: '每月剩余', value: 19, lowest: true },
    ],
    lowest: '最低', updated: '更新于 23:12',
  },
  facts: [
    { value: '3', label: 'tracking pillars (Plans / Metered / Agents)' },
    { value: '3', label: 'quota windows' },
    { value: '0', label: 'telemetry or usage uploads' },
  ],
  providers: {
    eyebrow: 'Supported plans', title: 'Multi-plan quotas and local tracking, together.',
    description: 'Supports Volcengine Ark, Alibaba Cloud Model Studio multi-plan setups, local Antigravity 2.0 quota tracking, metered API dual-track monitoring, and Agent Island activity.',
    items: [
      {
        mark: '火', name: 'Volcengine Ark', plans: 'Agent Plan · Coding Plan', detail: 'See 5-hour, weekly, and monthly windows, plus AFP or quota units when the API reports them.',
        tiers: [
          { plan: 'Agent Plan (Individual)', entries: [
            { name: 'Small', price: '¥40/mo', quota: '20,000 AFP' },
            { name: 'Medium', price: '¥200/mo', quota: '100,000 AFP' },
            { name: 'Large', price: '¥500/mo', quota: '250,000 AFP' },
            { name: 'Max', price: '¥1000/mo', quota: '500,000 AFP' },
          ] },
          { plan: 'Coding Plan (Individual)', entries: [
            { name: 'Lite', price: '¥40/mo', quota: 'Metered by requests' },
            { name: 'Pro', price: '¥200/mo', quota: 'Metered by requests' },
          ] },
        ],
      },
      {
        mark: '百', name: 'Alibaba Cloud Model Studio', plans: 'Token Plan (Individual) · Coding Plan', detail: 'See the remaining ratio and reset time supported by the API, without inventing absolute amounts.',
        tiers: [
          { plan: 'Token Plan (Individual)', entries: [
            { name: 'Lite', price: '¥39/mo', quota: '20,000 Credits' },
            { name: 'Essential', price: '¥79/mo', quota: '45,000 Credits' },
            { name: 'Standard', price: '¥139/mo', quota: '80,000 Credits' },
            { name: 'Pro', price: '¥312/mo', quota: '200,000 Credits' },
          ] },
          { plan: 'Coding Plan (legacy)', entries: [
            { name: 'Pro', price: '¥200/mo', quota: '90,000 requests' },
            { name: 'Lite (discontinued)', price: '¥40/mo', quota: '18,000 requests' },
          ] },
        ],
      },
      {
        mark: 'AG', name: 'Antigravity 2.0', plans: 'Local Quotas · Agent Island', detail: 'Tracks model quotas and AI Agent / subagent activity via local loopback and read-only logs, without touching OAuth credentials.',
        columns: { tier: 'Channel', price: 'Mode', quota: 'Capability' },
        tiers: [
          { plan: 'Local Quota Tracking', entries: [
            { name: 'Language Server', price: '127.0.0.1 loopback', quota: 'Real-time model quotas & reset time' },
            { name: 'Local Log Parser', price: 'Read-only', quota: 'PLANNER_RESPONSE token counts' },
          ] },
          { plan: 'Agent Island', entries: [
            { name: '6 Built-in Agents + Custom Keywords', price: 'Process · Hook · Logs', quota: 'Claude Code, Codex, Antigravity, Cursor, OpenCode, Gemini CLI & custom process keywords' },
          ] },
        ],
      },
      {
        mark: 'API', name: 'Metered APIs', plans: 'Local Proxy · Official Reconciliation', detail: 'Supports Volcengine Ark, Alibaba Cloud Model Studio, DeepSeek, Xiaomi MiMo, and OpenAI / Anthropic-compatible endpoints with dual-track local proxy and billing/log metering.',
        columns: { tier: 'Channel', price: 'Mode', quota: 'Capability' },
        tiers: [
          { plan: 'Dual-Track Metering', entries: [
            { name: 'Local Proxy', price: '127.0.0.1', quota: 'Exact request token & cost metering' },
            { name: 'Official Billing / Usage', price: 'Ark · Model Studio · DeepSeek · MiMo', quota: 'Official HTTPS reconciliation & balance' },
            { name: 'Custom Endpoints', price: 'OpenAI / Anthropic-compatible', quota: 'User-configured HTTPS Base URL' },
          ] },
        ],
      },
    ],
    tierTable: { caption: 'tiers and list prices', tier: 'Tier', price: 'List price', quota: 'Monthly allowance' },
    pricingNote: 'List prices (CNY) verified on 2026-11-19; limited-time promotions are subject to each provider’s official campaign pages.',
  },
  features: {
    eyebrow: 'Core features', title: 'Less interruption. More certainty.',
    description: 'It stays out of your workflow until you need a clear view of capacity or what comes next.',
    items: [
      { icon: 'gauge', title: 'Multi-plan & metered dual-track', description: 'Track Volcengine Ark, Model Studio, and Antigravity 2.0 plans together, plus Volcengine Ark, Model Studio, DeepSeek, Xiaomi MiMo, and OpenAI / Anthropic-compatible metered APIs via local proxy and log/billing reconciliation.' },
      { icon: 'bell', title: 'Agent Island & early alerts', description: 'Surface Claude Code, Codex, Antigravity, Cursor, OpenCode, Gemini CLI, and custom-keyword agent/subagent activity in real time, and get system notifications before a quota window runs out.' },
      { icon: 'code', title: 'A simpler Claude Code setup', description: 'Merge provider and model settings into your local config after an itemized confirmation, with a timestamped backup.' },
    ],
  },
  history: {
    eyebrow: 'Local history', title: 'See the trend, not just the current number.',
    description: 'Every successful query contributes to local history. See consumption over time, where resets happen, and which window needs attention.',
    points: ['24-hour, 7-day, 30-day, and 90-day views', 'Breaks at resets instead of connecting separate quota periods', 'Warnings when estimated exhaustion comes before reset; honest copy when samples are insufficient'],
    imageAlt: 'Chinese usage-history window showing sample remaining percentage (剩余%) curves, reset breaks, and alert thresholds for 5-hour and weekly windows',
    caption: 'Offline UI preview with sample values. The app interface is currently Chinese-only.',
  },
  privacy: {
    eyebrow: 'Privacy and honest data', title: 'Real data. Kept on your machine.',
    description: 'Your usage does not need to become data in another cloud account. The app only contacts official HTTPS endpoints (Volcengine Ark, Alibaba Cloud Model Studio, DeepSeek, Xiaomi MiMo), user-configured OpenAI / Anthropic-compatible HTTPS endpoints, and local 127.0.0.1 loopback ports, never uploading usage data.',
    items: [
      { icon: 'shield', title: 'No telemetry, strict boundaries', description: 'Only official HTTPS endpoints (Volcengine Ark, Model Studio, DeepSeek, Xiaomi MiMo, and user-configured OpenAI / Anthropic-compatible endpoints) and local 127.0.0.1 (Antigravity & metered proxy). Never reads Google OAuth credentials or calls cloudcode-pa.googleapis.com.' },
      { icon: 'key', title: 'OS credential storage', description: 'Control-plane credentials stay in macOS Keychain or Windows Credential Manager, never in usage history.' },
      { icon: 'database', title: 'No invented token counts', description: 'AFP and quota units are never converted into tokens; local log/proxy parsers read token counts only and never store prompts or code.' },
    ],
    honesty: 'History stays on your machine for up to 90 days by default. Every trend and exhaustion time is explicitly an estimate based on local records.',
    caveat: 'One exception: monitoring itself is read-only; external writes happen only when you explicitly enable Claude Code setup or Agent Hooks, merging into ~/.claude/settings.json (plaintext inference key or Claude Code Hook, protected by file permissions or ACLs) or ~/.gemini/config/hooks.json (Antigravity Hook) after itemized confirmation and backup.',
    caveatLink: 'Read the full security notes',
  },
  download: {
    eyebrow: 'Download', title: 'Keep capacity within reach.',
    description: 'Free, MIT licensed, and no registration. Public downloads are available for both macOS and Windows.',
    comingSoonBadge: 'Coming soon',
    verified: 'Release information checked {date}',
    versionLag: 'Note: The Windows release ({windowsVersion}) currently trails macOS ({macVersion}); run from source if you need the latest features.',
    mac: {
      badge: 'Available', title: 'macOS', requirements: 'macOS 14+ · Apple Silicon (arm64) · {version}',
      description: 'Open the DMG and drag TokenPlanMonitor into Applications. No separate Python installation is needed.',
      cta: 'Download DMG', checksum: 'SHA-256 checksum',
      detailsSummary: 'First launch and Gatekeeper',
      details: 'This build has an ad-hoc signature and is not notarized by Apple. After verifying its source and checksum, choose Open Anyway under System Settings → Privacy & Security. Do not disable system security protections.',
    },
    windows: {
      badge: 'Available', title: 'Windows', requirements: 'Windows 10 / 11 · 64-bit · {version}',
      description: 'Download and verify the portable ZIP, extract it to a user-writable folder, then run TokenPlanMonitor.exe. No Python installation is needed.',
      cta: 'Download portable ZIP', checksum: 'SHA-256 checksum', source: 'Or run from source',
      detailsSummary: 'First launch and SmartScreen',
      details: 'The executable is not commercially code-signed, so SmartScreen may appear. After confirming the release source and SHA-256 checksum, choose More info → Run anyway.',
    },
    uiNote: 'The app interface is currently Chinese-only. The English website and README do not change the in-app language.',
  },
  closing: {
    title: 'Keep capacity visible. Code with fewer surprises.',
    description: 'Multi-plan quotas, metered dual-track, and local Agent activity in one place.',
    cta: 'Download', secondary: 'Explore the source on GitHub',
  },
  footer: {
    tagline: 'A quiet plan-quota utility for your menu bar and system tray.',
    product: 'Product', resources: 'Resources', legal: 'Open source & privacy', releases: 'Releases', issues: 'Issues', source: 'Source code', privacy: 'Privacy notes', license: 'MIT License',
    copyright: '© 2026 Token Plan Monitor', affiliation: 'Not affiliated with Volcengine, Alibaba Cloud, DeepSeek, Xiaomi MiMo, or Antigravity.',
  },
} satisfies LandingContent;
