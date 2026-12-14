import type { LandingContent } from './types';

export const zh = {
  locale: 'zh-CN',
  meta: {
    title: 'Token Plan 用量监控 — 套餐余量，一眼看清',
    description: 'Windows 托盘与 macOS 菜单栏用量工具，集中查看火山方舟、阿里云百炼与 Antigravity 2.0 多套餐余量、按量 API 双轨监控与 Agent Island 本机活动。无遥测，不上传用量。',
    ogAlt: 'Token Plan 用量监控：套餐余量，一眼看清。',
  },
  brandName: 'Token Plan',
  skipLink: '跳到主要内容',
  nav: {
    ariaLabel: '主导航',
    providers: '支持范围', features: '功能', history: '历史', privacy: '隐私', download: '下载',
    github: 'GitHub', language: 'English', languageLabel: 'Switch to English',
    mobileToggleLabel: '打开导航菜单', mobileNavLabel: '移动端导航',
  },
  hero: {
    eyebrow: '开源 · 本地优先',
    titleLines: ['套餐余量，', '一眼看清。'],
    description: '在 Windows 托盘与 macOS 菜单栏随时查看火山方舟、阿里云百炼与 Antigravity 2.0 多套餐余量，并支持按量 API 双轨计费监控与 Agent Island 本机 Agent/子代理状态。',
    primaryCta: '立即下载', secondaryCta: '查看 GitHub',
    requirement: 'macOS 14+ (Apple Silicon) {macVersion} · Windows 10 / 11 (64 位) {winVersion}',
    uiNote: '应用界面目前为中文；macOS 与 Windows 均提供发行包，也可从源码运行最新开发版。',
    previewCaption: '产品界面预览 · 示例数据',
    previewAria: '桌面卡片显示火山方舟三个额度窗口的剩余百分比示例',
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
    { value: '3', label: '套监控维度（套餐 / 按量 / Agent）' },
    { value: '3', label: '个额度窗口' },
    { value: '0', label: '遥测与用量上传' },
  ],
  providers: {
    eyebrow: '支持范围', title: '多套餐与本地监测，放在一起看。',
    description: '支持火山方舟、阿里云百炼多套餐配置与 Antigravity 2.0 本地配额监测，并支持按量 API 双轨监控与本机 Agent Island 活动识别。',
    items: [
      {
        mark: '火', name: '火山方舟', plans: 'Agent Plan · Coding Plan', detail: '查看 5 小时、每周与每月窗口；接口提供时同时显示 AFP 或额度。',
        tiers: [
          { plan: 'Agent Plan 个人版', entries: [
            { name: 'Small', price: '¥40/月', quota: '20,000 AFP' },
            { name: 'Medium', price: '¥200/月', quota: '100,000 AFP' },
            { name: 'Large', price: '¥500/月', quota: '250,000 AFP' },
            { name: 'Max', price: '¥1000/月', quota: '500,000 AFP' },
          ] },
          { plan: 'Coding Plan 个人版', entries: [
            { name: 'Lite', price: '¥40/月', quota: '按请求次数计量' },
            { name: 'Pro', price: '¥200/月', quota: '按请求次数计量' },
          ] },
        ],
      },
      {
        mark: '百', name: '阿里云百炼', plans: 'Token Plan 个人版 · Coding Plan', detail: '按接口能力展示剩余比例与重置时间，不显示并不存在的绝对数字。',
        tiers: [
          { plan: 'Token Plan 个人版', entries: [
            { name: 'Lite', price: '¥39/月', quota: '20,000 Credits' },
            { name: 'Essential', price: '¥79/月', quota: '45,000 Credits' },
            { name: 'Standard', price: '¥139/月', quota: '80,000 Credits' },
            { name: 'Pro', price: '¥312/月', quota: '200,000 Credits' },
          ] },
          { plan: 'Coding Plan（旧版）', entries: [
            { name: 'Pro', price: '¥200/月', quota: '90,000 次请求' },
            { name: 'Lite（已停售）', price: '¥40/月', quota: '18,000 次请求' },
          ] },
        ],
      },
      {
        mark: 'AG', name: 'Antigravity 2.0', plans: '本地配额 · Agent Island', detail: '仅通过本机回环端口与只读日志追踪模型配额与 AI Agent / 子代理活动，不读取 OAuth 凭据。',
        columns: { tier: '方式', price: '通道', quota: '能力' },
        tiers: [
          { plan: '本地配额监测', entries: [
            { name: 'Language Server', price: '127.0.0.1 回环', quota: '实时模型余量与重置时间' },
            { name: '本地日志解析', price: '只读增量', quota: 'PLANNER_RESPONSE Token 计数' },
          ] },
          { plan: 'Agent Island', entries: [
            { name: '6 个内置 Agent + 自定义关键词', price: '进程 · Hook · 日志', quota: 'Claude Code、Codex、Antigravity、Cursor、OpenCode、Gemini CLI 与自定义进程关键词' },
          ] },
        ],
      },
      {
        mark: 'API', name: '按量计费 API', plans: '本地代理 · 官方对账', detail: '支持火山方舟、阿里云百炼、DeepSeek、Xiaomi MiMo 与 OpenAI / Anthropic 兼容端点，结合本地代理与账单/日志双轨计量。',
        columns: { tier: '方式', price: '通道', quota: '能力' },
        tiers: [
          { plan: '双轨计量', entries: [
            { name: '本地代理', price: '127.0.0.1', quota: '精确统计请求 Token 与费用估算' },
            { name: '官方账单 / 用量', price: '火山 · 百炼 · DeepSeek · MiMo', quota: '官方 HTTPS 对账与余额查询' },
            { name: '自定义端点', price: 'OpenAI / Anthropic 兼容', quota: '用户配置的 HTTPS Base URL' },
          ] },
        ],
      },
    ],
    tierTable: { caption: '档位与价格', tier: '档位', price: '目录价', quota: '月额度' },
    pricingNote: '以上为 2026-11-19 核实的目录价（原价），限时优惠以各服务商官方活动页为准。',
  },
  features: {
    eyebrow: '核心能力', title: '少一点打扰，多一点确定。',
    description: '不接管你的工作流，只在需要的时候，把额度和趋势放到眼前。',
    items: [
      { icon: 'gauge', title: '多套餐与按量双轨监控', description: '集中展示火山方舟、阿里云百炼与 Antigravity 2.0 多套餐余量；支持火山方舟、百炼、DeepSeek、Xiaomi MiMo 与 OpenAI / Anthropic 兼容端点的本地代理与账单/日志双轨计量。' },
      { icon: 'bell', title: 'Agent Island 与耗尽预警', description: '实时识别 Claude Code、Codex、Antigravity、Cursor、OpenCode、Gemini CLI 及自定义进程关键词的运行状态与子代理进度，并在低于阈值时发送系统提醒。' },
      { icon: 'code', title: '顺手接入 Claude Code', description: '选择服务商和模型后合并写入本地配置，先列出变更并确认，同时保留时间戳备份。' },
    ],
  },
  history: {
    eyebrow: '本地历史', title: '不只看现在，也看见接下来的趋势。',
    description: '每次成功查询都会成为本机历史的一部分。用量如何变化、哪里发生重置、哪个窗口更紧张，都有迹可循。',
    points: ['24 小时、7 天、30 天与 90 天视图', '重置处断开，不用折线掩盖周期变化', '预计耗尽早于重置时给出提醒；样本不足就如实说明'],
    imageAlt: '用量历史窗口，展示 5 小时与每周额度的剩余%曲线、周期重置断点和告警阈值线',
    caption: '离线界面预览，数值为示例数据；实际界面以真机为准。',
  },
  privacy: {
    eyebrow: '隐私与真实数据', title: '只显示真实数据，也只留在本机。',
    description: '你的用量不需要成为另一个云端账号的数据。应用只访问官方 HTTPS 地址（火山方舟、阿里云百炼、DeepSeek、Xiaomi MiMo）、用户配置的 OpenAI / Anthropic 兼容 HTTPS 端点与本机 127.0.0.1 回环端口，不上传任何用量到第三方。',
    items: [
      { icon: 'shield', title: '无遥测，边界清晰', description: '只访问官方 HTTPS（火山方舟、百炼、DeepSeek、Xiaomi MiMo 及用户配置的 OpenAI / Anthropic 兼容端点）与本机 127.0.0.1（Antigravity 与按量本地代理）；绝不读取 Google OAuth 凭据或请求 cloudcode-pa.googleapis.com。' },
      { icon: 'key', title: '系统级凭据存储', description: '控制面凭据保存在 macOS 钥匙串或 Windows 凭据管理器，不写进历史记录。' },
      { icon: 'database', title: '不虚构 token 数字', description: '不把 AFP 或额度换算成 token；只读解析本机日志或代理计数，绝不落盘对话正文与代码。' },
    ],
    honesty: '历史仅保存在本机，默认保留 90 天；所有趋势与耗尽时刻都是基于本地记录的估算。',
    caveat: '例外说明：界面监控本身只读不写；仅在您主动启用 Claude Code 接入或 Agent Hook 时，才会在逐项确认并备份后写入 ~/.claude/settings.json（含明文推理 Key 或 Claude Code Hook，依靠文件权限或 ACL 保护）或 ~/.gemini/config/hooks.json（Antigravity Hook）。',
    caveatLink: '查看完整安全说明',
  },
  download: {
    eyebrow: '下载', title: '把额度，放在伸手可见的地方。',
    description: '免费、MIT 开源，不需要注册。macOS 与 Windows 均提供公开发行包。',
    comingSoonBadge: '即将发布',
    verified: '发布信息核对日期：{date}',
    versionLag: '注：当前 Windows 发行包（{windowsVersion}）暂滞后于 macOS（{macVersion}）；如需最新功能可从源码运行。',
    mac: {
      badge: '可下载', title: 'macOS', requirements: 'macOS 14+ · Apple Silicon (arm64) · {version}',
      description: '下载 DMG 后，将 TokenPlanMonitor 拖入“应用程序”即可，无需另外安装 Python。',
      cta: '下载 DMG', checksum: 'SHA-256 校验文件',
      detailsSummary: '首次打开与 Gatekeeper',
      details: '当前安装包为 ad-hoc 签名，未经过 Apple 公证。确认来源与校验值后，可在“系统设置 → 隐私与安全性”选择“仍要打开”。无需也不应关闭系统安全保护。',
    },
    windows: {
      badge: '可下载', title: 'Windows', requirements: 'Windows 10 / 11 · 64 位 · {version}',
      description: '下载便携 ZIP 并校验完整性，解压到当前用户可写的目录后运行 TokenPlanMonitor.exe，无需安装 Python。',
      cta: '下载便携 ZIP', checksum: 'SHA-256 校验文件', source: '也可以从源码运行',
      detailsSummary: '首次运行与 SmartScreen',
      details: '当前 exe 未购买代码签名证书，首次运行可能出现 SmartScreen。确认下载来自本仓库 Release 且 SHA-256 校验通过后，再选择“更多信息 → 仍要运行”。',
    },
    uiNote: '应用界面目前为中文。英文网站与英文 README 不影响应用内语言。',
  },
  closing: {
    title: '让额度看得见，让 coding 更安心。',
    description: '多套餐余量、按量双轨与 Agent 活动，一处看清。',
    cta: '立即下载', secondary: '在 GitHub 上查看源码',
  },
  footer: {
    tagline: '安静驻留在菜单栏与托盘里的套餐用量工具。',
    product: '产品', resources: '资源', legal: '开源与隐私', releases: '版本发布', issues: '问题反馈', source: '源代码', privacy: '隐私说明', license: 'MIT 许可证',
    copyright: '© 2026 Token Plan Monitor', affiliation: '非火山引擎、阿里云、DeepSeek、Xiaomi MiMo 或 Antigravity 官方产品。',
  },
} satisfies LandingContent;
