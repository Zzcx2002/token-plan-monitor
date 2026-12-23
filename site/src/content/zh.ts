import type { LandingContent } from './types';

export const zh = {
  locale: 'zh-CN',
  meta: {
    title: 'Token Plan 用量监控 — 套餐余量，一眼看清',
    description:
      'Windows 托盘与 macOS 菜单栏用量工具，集中查看火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0 与 Codex 多套餐余量、按量 API 多余额双轨监控、分模型 Token 统计与 Agent Island 本机活动。无遥测，不上传用量。',
    ogAlt: 'Token Plan 用量监控：套餐余量，一眼看清。',
    featureList: [
      '火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0 与 Codex 五大套餐/配额来源集中监控',
      '五类按量 API 双轨计量与 D-22 无标题栏悬浮卡（无最小化/最大化/关闭键，4 种布局：条形/环形/堆叠套餐/堆叠按量）',
      '分模型 Token 用量统计（7 项只读本地日志）与 14 个内置 Agent 的 Agent Island 实时联动',
      '4-CLI 一键接入（Claude Code、Codex CLI、Hermes、OpenClaw），逐项确认、隐私合并、时间戳备份与原子回滚',
    ],
  },
  brandName: 'Token Plan',
  skipLink: '跳到主要内容',
  nav: {
    ariaLabel: '主导航',
    providers: '支持范围',
    features: '功能',
    history: '历史',
    privacy: '隐私',
    download: '下载',
    github: 'GitHub',
    language: 'English',
    languageLabel: 'Switch to English',
    mobileToggleLabel: '打开导航菜单',
    mobileNavLabel: '移动端导航',
    themeLabel: '切换外观主题',
    themeModes: {
      system: '跟随系统',
      light: '浅色',
      dark: '深色',
    },
  },
  hero: {
    eyebrow: '开源 · 本地优先',
    titleLines: ['套餐余量，', '一眼看清。'],
    description:
      '在 Windows 托盘与 macOS 菜单栏随时查看火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0 与 Codex 配额，并集成按量多余额卡片、分模型 Token 统计与 Agent Island 实时活动。',
    primaryCta: '立即下载',
    secondaryCta: '查看 GitHub',
    requirement: 'macOS 14+ (Apple Silicon) {macVersion} · Windows 10 / 11 (64 位) {winVersion}',
    uiNote: '应用界面目前为中文；Windows 原生 Rust 单文件版 v0.4.0（5.74 MiB / 6,021,120 B，0 GPU / VCRUNTIME140 DLL）已在 main 合入，当前公开 Release 仍为 v0.3.0。',
    previewCaption: '产品界面预览 · 示例数据（切换标签查看四类视图）',
    previewAria: '产品桌面与浮岛预览面板',
  },
  heroShowcase: {
    tablistLabel: '产品视图预览切换',
    bento: {
      tabLabel: '多套餐环形',
      title: '多套餐 Bento 环形',
      status: '数据正常',
      updated: '更新于 23:12',
      lowestLabel: '最低',
      items: [
        { brand: 'volcengine', provider: '火山方舟 · Agent', window: '5 小时剩余', remaining: 72, detail: '36,000 / 50,000 AFP', tone: 'success' },
        { brand: 'volcengine', provider: '火山方舟 · 每月', window: '每月剩余', remaining: 14, detail: '最低窗口', tone: 'danger', lowest: true },
        { brand: 'bailian', provider: '阿里云百炼', window: '订阅剩余', remaining: 42, detail: '重置于 04:00', tone: 'warning' },
        { brand: 'xiaomi_mimo', provider: '小米 MiMo', window: 'Credits 剩余', remaining: 68, detail: 'cn · tp-…', tone: 'accent' },
        { brand: 'codex', provider: 'Codex · 本机', window: '5 小时剩余', remaining: 91, detail: '周剩 74%', tone: 'success' },
        { brand: 'antigravity', provider: 'Antigravity', window: '本地配额', remaining: 84, detail: '127.0.0.1', tone: 'accent' },
      ],
    },
    metered: {
      tabLabel: '按量多余额',
      title: '按量多余额桌面卡片',
      status: '双轨运行中',
      updated: '4 账户在线',
      summary: '今日合计 ¥18.64 · 代理 127.0.0.1',
      accounts: [
        { brand: 'deepseek', name: 'DeepSeek', track: '官方余额 + 代理', balance: '¥142.80', today: '今日 ¥6.40', tone: 'success' },
        { brand: 'xiaomi_mimo', name: '小米 MiMo API', track: '日账单对账', balance: '¥64.20', today: '今日 ¥4.15', tone: 'accent' },
        { brand: 'volcengine', name: '火山方舟按量', track: '代理 + 官方账单', balance: '¥318.00', today: '今日 ¥5.82', tone: 'accent' },
        { brand: 'claude', name: '自定义 Anthropic', track: '本地代理计量', balance: '$11.40', today: '今日 $0.32', tone: 'warning' },
      ],
    },
    island: {
      tabLabel: 'Agent 浮岛',
      title: 'Agent Island 实时浮岛',
      status: '4 活跃会话',
      updated: 'Hook · SQLite · JSONL · 进程',
      pillHeadline: 'Claude Code · Hermes 子代理运行中',
      pillMeta: 'OpenClaw 活跃 · Codex 待审批',
      sessions: [
        { brand: 'claude_code', agent: 'Claude Code', detail: '执行测试套件 · 子代理 2', state: '运行中', elapsed: '01:42', tone: 'accent', subagents: 'Subagent ×2' },
        { brand: 'hermes', agent: 'Hermes', detail: 'SQLite state.db 增量追踪 · 委托任务', state: '运行中', elapsed: '00:54', tone: 'accent', subagents: 'Subagent ×1' },
        { brand: 'codex', agent: 'Codex CLI', detail: '等待工具权限确认', state: '待审批', elapsed: '00:18', tone: 'warning' },
        { brand: 'openclaw', agent: 'OpenClaw', detail: 'sessions/*.jsonl 实时解析完成', state: '已完成', elapsed: '00:04', tone: 'success' },
      ],
    },
    tokens: {
      tabLabel: 'Token 统计',
      title: '分模型 Token 统计',
      status: '今日视图 · 7 本机源',
      updated: '含 Hermes / OpenClaw · 联动浮岛 +Δ',
      totalLabel: '总 Token',
      totalValue: '2.16M',
      cacheLabel: '缓存命中',
      cacheRate: 77.2,
      dimensions: [
        { label: '缓存读', share: 53, tone: 'success' },
        { label: '输入', share: 21, tone: 'accent' },
        { label: '输出', share: 18, tone: 'warning' },
        { label: '思考', share: 8, tone: 'danger' },
      ],
      models: [
        { brand: 'claude', name: 'claude-sonnet-4', tokens: '980K', cache: '命中 81.6%' },
        { brand: 'xiaomi_mimo', name: 'mimo-v2.6-pro', tokens: '640K', cache: '命中 74.8%' },
        { brand: 'deepseek', name: 'deepseek-reasoner', tokens: '540K', cache: '命中 70.1%' },
      ],
    },
  },
  facts: [
    { value: '5', label: '套餐 / 配额来源' },
    { value: '5', label: '类按量 API' },
    { value: '14', label: '内置本机 Agent' },
    { value: '0', label: '遥测与用量上传' },
  ],
  providers: {
    title: '多套餐、本机配额与按量双轨，放在一起看。',
    description:
      '支持火山方舟、阿里云百炼、小米 MiMo 三大云端套餐，Antigravity 2.0 与 Codex 两类本机无密钥配额，以及五类按量计费 API 与 Agent Island。',
    filterLabel: '按接入类别筛选服务商',
    filters: [
      { id: 'all', label: '全部 (6)' },
      { id: 'cloud', label: '云端套餐' },
      { id: 'local', label: '本机配额' },
      { id: 'metered', label: '按量 API' },
    ],
    items: [
      {
        category: 'cloud',
        brand: 'volcengine',
        mark: '火',
        name: '火山方舟',
        plans: 'Agent Plan · Coding Plan',
        detail: '查看 5 小时、每周与每月窗口；接口提供时同时显示 AFP 或额度，并支持 Claude Code、Codex CLI、Hermes 与 OpenClaw 4-CLI 接入。',
        tiers: [
          {
            plan: 'Agent Plan 个人版',
            entries: [
              { name: 'Small', price: '¥40/月', quota: '20,000 AFP' },
              { name: 'Medium', price: '¥200/月', quota: '100,000 AFP' },
              { name: 'Large', price: '¥500/月', quota: '250,000 AFP' },
              { name: 'Max', price: '¥1000/月', quota: '500,000 AFP' },
            ],
          },
          {
            plan: 'Coding Plan 个人版',
            entries: [
              { name: 'Lite', price: '¥40/月', quota: '按请求次数计量' },
              { name: 'Pro', price: '¥200/月', quota: '按请求次数计量' },
            ],
          },
        ],
      },
      {
        category: 'cloud',
        brand: 'bailian',
        mark: '百',
        name: '阿里云百炼',
        plans: 'Token Plan 个人版 · Coding Plan',
        detail: '按接口能力展示剩余比例与重置时间，不虚构绝对数字；Region 严格限定 cn-beijing，兼容 4-CLI（Claude / Codex / Hermes / OpenClaw）接入。',
        tiers: [
          {
            plan: 'Token Plan 个人版',
            entries: [
              { name: 'Lite', price: '¥39/月', quota: '20,000 Credits' },
              { name: 'Essential', price: '¥79/月', quota: '45,000 Credits' },
              { name: 'Standard', price: '¥139/月', quota: '80,000 Credits' },
              { name: 'Pro', price: '¥312/月', quota: '200,000 Credits' },
            ],
          },
          {
            plan: 'Coding Plan（旧版）',
            entries: [
              { name: 'Pro', price: '¥200/月', quota: '90,000 次请求' },
              { name: 'Lite（已停售）', price: '¥40/月', quota: '18,000 次请求' },
            ],
          },
        ],
      },
      {
        category: 'cloud',
        brand: 'xiaomi_mimo',
        mark: '米',
        name: '小米 MiMo',
        plans: 'Token Plan（tp-… / ttp-…）',
        detail: '支持个人版 tp-… 与团队版 ttp-… 专属 Key（区分按量 sk-… Key），覆盖 cn / sgp / ams 三地域与 Credits 周期余量。',
        columns: { tier: '档位 / 集群', price: 'Key / 地域', quota: '计量能力' },
        tiers: [
          {
            plan: 'Token Plan 个人版 / 团队版',
            entries: [
              { name: 'Lite / Pro / Max / Ultra', price: 'tp-… / ttp-…', quota: 'Credits 总量、已用与周期重置' },
              { name: '多集群支持', price: 'cn · sgp · ams', quota: '对应区域网关直连与 Claude / Codex 接入' },
            ],
          },
        ],
      },
      {
        category: 'local',
        brand: 'antigravity',
        mark: 'AG',
        name: 'Antigravity 2.0',
        plans: '本地配额 · Agent Island',
        detail: '仅通过本机 127.0.0.1 回环端口与只读日志追踪模型配额与 AI Agent / 子代理活动，不读取 Google OAuth 凭据。',
        columns: { tier: '方式', price: '通道', quota: '能力' },
        tiers: [
          {
            plan: '本地配额监测',
            entries: [
              { name: 'Language Server', price: '127.0.0.1 回环', quota: '实时模型余量与重置时间' },
              { name: '本地日志解析', price: '只读增量', quota: 'PLANNER_RESPONSE Token 计数' },
            ],
          },
          {
            plan: 'Agent Island',
            entries: [
              {
                name: '14 个内置 Agent + 自定义关键词',
                price: '进程 · Hook · 日志',
                quota: '覆盖 7 项免代理 Token 统计与 5 项子代理追踪。',
                href: '#agents',
                linkLabel: '查看 14 个内置 Agent',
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
        plans: '无密钥本地探测 · 5 小时与每周',
        detail: '无需任何 Key：优先通过本机 codex app-server 实时查询 5 小时与每周剩余百分比，离线时回退只读 ~/.codex/sessions/；绝不读取 auth.json。',
        columns: { tier: '层级', price: '通道', quota: '能力' },
        tiers: [
          {
            plan: '本地订阅配额',
            entries: [
              { name: 'Tier 1 实时 RPC', price: 'codex app-server', quota: 'account/rateLimits/read 5 小时 & 每周余量' },
              { name: 'Tier 2 离线回退', price: '~/.codex/sessions/', quota: '只读解析最新会话限流快照，绝不触碰 auth.json' },
            ],
          },
        ],
      },
      {
        category: 'metered',
        mark: 'API',
        name: '按量计费 API',
        plans: '本地代理 · 官方对账 · 多余额卡片',
        detail: '覆盖火山方舟、阿里云百炼、DeepSeek、Xiaomi MiMo 与 OpenAI / Anthropic 兼容端点，支持堆叠多余额卡片与分模型 Token 统计。',
        columns: { tier: '方式', price: '通道', quota: '能力' },
        tiers: [
          {
            plan: '双轨计量与统计',
            entries: [
              { name: '本地代理', price: '127.0.0.1', quota: '精确统计请求 Token（输入/缓存/输出/思考）与费用' },
              { name: '免代理本机日志', price: '7 项只读数据源', quota: 'Claude Code / Codex / Antigravity / MiMo Code / OpenCode / Hermes state.db / OpenClaw sessions/*.jsonl' },
              { name: '官方账单 / 余额', price: '火山 · 百炼 · DeepSeek · MiMo', quota: '官方 HTTPS 对账与账户余额查询' },
              { name: '自定义端点', price: 'OpenAI / Anthropic 兼容', quota: '用户配置的 HTTPS Base URL' },
            ],
          },
        ],
      },
    ],
    tierTable: { caption: '档位与价格', tier: '档位', price: '目录价', quota: '月额度' },
    pricingNote: '火山方舟与阿里云百炼目录价（原价）核实于 2026-11-19，限时优惠以各服务商官方活动页为准；小米 MiMo 与 Codex 按实际接口返回或本机配额展示。',
  },
  agentsWall: {
    title: '14 个内置本机 AI Agent，开箱识别。',
    description:
      '自动组合 Hook、SQLite 只读查询、JSONL 增量尾读与本机进程探测，覆盖 7 项免代理 Token / 费用统计与 5 项子代理层级追踪，并支持自定义进程关键词与 Orca 工作区关联。',
    tokenStatsLabel: 'Token 统计',
    subagentsLabel: '子代理',
    footnote: '以上 7 项 Token 统计与 14 项活动识别均为本机只读，绝不读取对话正文、系统提示词或任何凭证文件。',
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
      { brand: 'cursor', name: 'Cursor', sourceBadge: '进程' },
      { brand: 'gemini_cli', name: 'Gemini CLI', sourceBadge: '进程' },
      { brand: 'windsurf', name: 'Windsurf', sourceBadge: '进程' },
      { brand: 'kiro', name: 'Kiro', sourceBadge: '进程' },
      { brand: 'qwen', name: 'Qwen Code', sourceBadge: '进程' },
    ],
  },
  features: {
    title: '少一点打扰，多一点确定。',
    description: 'Windows 原生 Rust 单文件 v0.4.0 实测 5.74 MiB（精确 5.7422 MiB / 6,021,120 B · PrivWS 6.83–8.40 MiB · GDI 7 / USER 10 · 空闲 CPU 0.00–0.60% · agent-hook 8.13–8.92 ms，热态 7.41 ms · 0 GPU / VCRUNTIME140 DLL）。',
    items: [
      {
        icon: 'gauge',
        title: 'D-22 悬浮卡（4 布局）与 5 页签渐进设置',
        description:
          '桌面悬浮卡无最小化/最大化/关闭按钮，保留拖动、刷新、四边缩放与主题切换，支持条形、环形、堆叠套餐与堆叠按量 4 种布局；设置中心采用 5 页签渐进披露（账号 / 按量 / 偏好 / Agent 监控 / Agent 接入）。',
      },
      {
        icon: 'chart',
        title: '分模型 Token 统计与浮岛联动',
        description:
          '独立「Token 统计」视图聚合 7 类本机只读日志（含 Hermes state.db 与 OpenClaw sessions/*.jsonl）与本地代理计数，按模型拆分输入、缓存读/写、输出与思考 Token，并与 Agent 浮岛实时脉冲联动。',
      },
      {
        icon: 'bell',
        title: 'Agent Island 与耗尽预警',
        description:
          '实时追踪 14 个内置 Agent 及自定义进程关键词与子代理进度，低于阈值即发送系统提醒；Windows 原生 agent-hook 单次触发 8.13–8.92 ms（热态 7.41 ms）。',
      },
      {
        icon: 'code',
        title: '4-CLI 一键接入与安全合并',
        description:
          '在「Agent 接入」页签选择服务商、模型与档位，逐项确认并保留时间戳备份后，安全合并写入 Claude Code、Codex CLI、Hermes 或 OpenClaw 本地配置，支持权限收紧与回滚。',
      },
    ],
  },
  history: {
    title: '不只看现在，也看见接下来的趋势。',
    description: '每次成功查询都会成为本机历史的一部分。用量如何变化、哪里发生重置、哪个窗口更紧张，都有迹可循。',
    points: [
      '24 小时、7 天、30 天与 90 天视图，支持套餐与按量双视图切换',
      '重置处断开，不用折线掩盖周期变化，告警线标注剩余阈值',
      '预计耗尽早于重置时给出提醒；样本不足就如实说明',
    ],
    imageAlt: '用量历史窗口，展示 5 小时剩余% 曲线、周期重置断点、当前剩余 KPI 与告警阈值线',
    caption: '离线界面预览，数值为示例数据；随系统/页面主题自动切换浅色与深色截图。',
  },
  privacy: {
    title: '只显示真实数据，也只留在本机。',
    description:
      '你的用量不需要成为另一个云端账号的数据。应用只访问官方 HTTPS 地址（火山方舟、阿里云百炼、DeepSeek、Xiaomi MiMo）、用户配置的 OpenAI / Anthropic 兼容 HTTPS 端点与本机 127.0.0.1 / CLI 通道，不上传任何用量到第三方。',
    items: [
      {
        icon: 'shield',
        title: '无遥测，边界清晰',
        description:
          '只访问官方 HTTPS（火山方舟、百炼、DeepSeek、Xiaomi MiMo 及用户配置的兼容端点）与本机 127.0.0.1 / codex app-server；绝不读取 Google OAuth 或 ~/.codex/auth.json 凭据，也不请求 cloudcode-pa.googleapis.com。',
      },
      {
        icon: 'key',
        title: '系统级凭据存储',
        description: '控制面与按量凭据保存在 macOS 钥匙串或 Windows 凭据管理器，不写进历史记录或配置文件。',
      },
      {
        icon: 'database',
        title: '不虚构 token 数字',
        description: '不把 AFP 或 Credits 换算成 token；只读解析 ~/.codex/sessions/、Hermes state.db（仅计数表）、OpenClaw sessions/*.jsonl（跳过 trajectory 与正文）或代理计数，绝不落盘对话正文与密钥。',
      },
    ],
    honesty: '历史仅保存在本机，默认保留 90 天；所有趋势与耗尽时刻都是基于本地记录的估算。',
    caveat:
      '例外说明：界面监控与日志扫描均为只读；仅在您主动启用「Agent 接入」或 Agent Hook 时，才会在逐项确认并带时间戳备份后合并写入 ~/.claude/settings.json 与 ~/.claude.json、~/.codex/config.toml（默认直写 token / bearer 模式写入明文，可选 env_key 不写 token；绝不触碰 auth.json）、~/.hermes/config.yaml（仅改 model.{base_url,api_key/key_env,api_mode}，绝不读写 .env）、~/.openclaw/ 下 openclaw.json / auth-profiles.json / 按需 models.json（绝不修改 OAuth profile 或无关服务商，多文件逆序原子回滚），或 ~/.gemini/config/hooks.json。',
    caveatLink: '查看完整安全说明',
  },
  download: {
    title: '把额度，放在伸手可见的地方。',
    description: '免费、MIT 开源，不需要注册。macOS 与 Windows 均提供公开发行包。',
    comingSoonBadge: '即将发布',
    verified: '发布信息核对日期：{date}',
    versionLag: '注：当前公开 Windows 发行包（{windowsVersion}）暂滞后于 macOS（{macVersion}）；Rust 原生 Windows 单文件 v0.4.0（5.74 MiB / 6,021,120 B）已在 main 合入，等待正式 Release 发版。',
    mac: {
      badge: '可下载',
      title: 'macOS',
      requirements: 'macOS 14+ · Apple Silicon (arm64) · {version}',
      description: '下载 DMG 后，将 TokenPlanMonitor 拖入“应用程序”即可，无需另外安装 Python。',
      cta: '下载 DMG',
      checksum: 'SHA-256 校验文件',
      detailsSummary: '首次打开与 Gatekeeper',
      details: '当前安装包为 ad-hoc 签名，未经过 Apple 公证。确认来源与校验值后，可在“系统设置 → 隐私与安全性”选择“仍要打开”。无需也不应关闭系统安全保护。',
    },
    windows: {
      badge: '可下载',
      title: 'Windows',
      requirements: 'Windows 10 / 11 · 64 位 · {version}',
      description: '下载便携 ZIP 并校验完整性，解压到当前用户可写的目录后运行 TokenPlanMonitor.exe，无需安装 Python。',
      cta: '下载便携 ZIP',
      checksum: 'SHA-256 校验文件',
      source: '也可以从源码运行',
      detailsSummary: '首次运行与 SmartScreen',
      details: '当前 exe 未购买代码签名证书，首次运行可能出现 SmartScreen。确认下载来自本仓库 Release 且 SHA-256 校验通过后，再选择“更多信息 → 仍要运行”。',
    },
    uiNote: '应用界面目前为中文。英文网站与英文 README 不影响应用内语言。',
  },
  closing: {
    title: '让额度看得见，让 coding 更安心。',
    description: '多套餐余量、按量多余额、分模型 Token 统计与 Agent 活动，一处看清。',
    cta: '立即下载',
    secondary: '在 GitHub 上查看源码',
  },
  footer: {
    tagline: '安静驻留在菜单栏与托盘里的套餐用量工具。',
    product: '产品',
    resources: '资源',
    legal: '开源与隐私',
    releases: '版本发布',
    issues: '问题反馈',
    source: '源代码',
    privacy: '隐私说明',
    license: 'MIT 许可证',
    copyright: '© 2026 Token Plan Monitor',
    affiliation: '非火山引擎、阿里云、小米 MiMo、DeepSeek、OpenAI、Anthropic 或 Antigravity 官方产品。',
  },
} satisfies LandingContent;
