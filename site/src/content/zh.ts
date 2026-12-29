import type { LandingContent } from './types';

export const zh = {
  locale: 'zh-CN',
  meta: {
    title: 'Token Plan 用量监控 — 套餐余量，一眼看清',
    description:
      'macOS 与 Windows 双端灵动岛及配额监控工具，集中查看火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0 与 Codex 多套餐余量、按量 API 多余额双轨监控、3 分类分模型 Token 统计与 14 个本机 Agent 活动。零遥测，不上传用量。',
    ogAlt: 'Token Plan 用量监控：套餐余量，一眼看清。',
    featureList: [
      '火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0 与 Codex 五大套餐/配额来源集中监控',
      '五类按量 API 双轨计量与无控制键桌面卡片（4 种布局：条形 / 环形 / 堆叠套餐 / 堆叠按量，支持八方向缩放）',
      '3 分类分模型 Token 统计（输入 / 输出 / 缓存读，含推理附注）与双端灵动岛实时联动',
      '9-CLI 一键接入（Claude Code、Codex CLI、Hermes、OpenClaw、OpenCode、Kimi Code、ZCode、MiniMax Code、Qwen Code），统一计划预览、时间戳备份与逆序回滚',
    ],
  },
  brandName: 'Token Plan',
  skipLink: '跳到主要内容',
  nav: {
    ariaLabel: '主导航',
    providers: '支持范围',
    agents: 'Agent 生态',
    features: '功能',
    history: '界面',
    privacy: '隐私',
    download: '下载',
    faq: '常见问题',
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
    eyebrow: '开源 · 本地优先 · 零遥测',
    titleLines: ['套餐余量，', '一眼看清。'],
    description:
      '在 macOS 与 Windows 灵动岛随时查看火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0 与 Codex 配额，并集成按量多余额卡片、3 分类 Token 统计与本机 Agent 实时状态。',
    primaryCta: '立即下载',
    secondaryCta: '查看 GitHub',
    requirement: 'macOS 14+ (Apple Silicon) {macVersion} · Windows 10 / 11 (64 位) {winVersion}',
    uiNote: '应用界面目前为中文；Windows 原生 Rust 单文件版 v0.4.0（4.777 MiB / 5,008,896 B，FileVersion 0.4.0.0）已在本机打包验收待公开挂载，当前线上公开 Release 仍为 v0.3.0。',
    previewCaption: '产品界面预览 · 示例数据（切换标签探索四类视图，灵动岛支持待机与展开切换）',
    previewAria: '产品桌面与灵动岛交互预览',
  },
  heroShowcase: {
    tablistLabel: '产品视图预览切换',
    bento: {
      tabLabel: '多套餐环形',
      title: '多套餐环形概览',
      status: '数据正常',
      updated: '更新于 23:12',
      lowestLabel: '最低',
      items: [
        { brand: 'volcengine', provider: '火山方舟 · Agent', window: '5 小时', remaining: 72, detail: '36K/50K AFP', tone: 'success' },
        { brand: 'volcengine', provider: '火山方舟 · 每月', window: '每月', remaining: 14, detail: '最低窗口', tone: 'danger', lowest: true },
        { brand: 'bailian', provider: '阿里云百炼', window: '订阅', remaining: 42, detail: '04:00 重置', tone: 'warning' },
        { brand: 'xiaomi_mimo', provider: '小米 MiMo', window: '额度', remaining: 68, detail: 'cn · tp-…', tone: 'accent' },
        { brand: 'codex', provider: 'Codex · 本机', window: '5 小时', remaining: 91, detail: '周剩 74%', tone: 'success' },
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
      tabLabel: '灵动岛',
      title: '曜石黑灵动岛（全天候深底）',
      status: '4 活跃会话',
      updated: 'Hook · SQLite · JSONL · 进程',
      modeGroupLabel: '切换灵动岛形态',
      expandedLabel: '展开活跃态',
      idleLabel: '待机微胶囊',
      idleCapsuleText: '等待中 · 今日 2.16M',
      idleHint: '点击切换为展开态，查看 Orca Bot、待审批提醒与 3 分类 Token 凹槽。',
      expandedHeader: 'macOS 与 Windows 灵动岛',
      pillHeadline: 'Orca Bot · 子代理运行中',
      pillMeta: 'Codex 待审批 · 今日 2.16M',
      troughTotal: '今日 2.16M',
      troughCacheHit: '命中 77.2%',
      troughTopModels: 'claude-sonnet-4 · mimo-v2.6-pro · deepseek-reasoner',
      sessions: [
        { brand: 'orca', agent: 'Orca · 巡检协调', detail: '多仓巡检 · 活跃协调会话', state: '运行中', elapsed: '01:42', tone: 'accent', subagents: '子代理 ×2', isBot: true, botLabel: 'Bot' },
        { brand: 'codex', agent: 'Codex CLI', detail: '等待工具权限确认', state: '待审批', elapsed: '00:18', tone: 'warning', pendingApproval: true },
        { brand: 'openclaw', agent: 'OpenClaw', detail: 'sessions/*.jsonl 增量解析完成', state: '已完成', elapsed: '00:04', tone: 'success' },
        { brand: 'hermes', agent: 'Hermes', detail: 'state.db 计数追踪 · 委托任务', state: '运行中', elapsed: '00:54', tone: 'accent', subagents: '子代理 ×1' },
      ],
    },
    tokens: {
      tabLabel: 'Token 统计',
      title: '分模型 Token 统计',
      status: '今日视图 · 7 本机源',
      updated: '含 Hermes / OpenClaw · 联动胶囊 +Δ',
      totalLabel: '总 Token',
      totalValue: '2.16M',
      cacheLabel: '缓存命中',
      cacheRate: 77.2,
      dimensions: [
        { label: '输入', share: 21, tone: 'accent' },
        { label: '输出', share: 26, tone: 'warning', subNote: '含推理 8%' },
        { label: '缓存读', share: 53, tone: 'success' },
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
      '支持火山方舟、阿里云百炼、小米 MiMo 三大云端套餐，Antigravity 2.0 与 Codex 两类本机无密钥配额，以及五类按量计费 API 与 14 个内置 Agent。',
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
        detail: '查看 5 小时、每周与每月窗口；接口提供时同时显示 AFP 或额度，并支持 9-CLI 统一接入。',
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
        detail: '按接口能力展示剩余比例与重置时间，不虚构绝对数字；地域限定北京集群（cn-beijing），兼容 9-CLI 接入。',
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
        detail: '支持个人版 tp-… 与团队版 ttp-… 专属密钥（区分按量 sk-… 密钥），覆盖 cn / sgp / ams 三地域与 Credits 周期余量。',
        columns: { tier: '档位 / 集群', price: '密钥 / 地域', quota: '计量能力' },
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
        plans: '本地配额 · 灵动岛实时状态',
        detail: '仅通过本机 127.0.0.1 回环端口与只读日志追踪模型配额与 Agent / 子代理活动，不读取 Google OAuth 凭据。',
        columns: { tier: '方式', price: '通道', quota: '能力' },
        tiers: [
          {
            plan: '本地配额监测',
            entries: [
              { name: 'Language Server', price: '127.0.0.1 回环', quota: '实时模型余量与重置时间' },
              { name: '本地日志解析', price: '只读增量', quota: '仅统计本地规划响应计数' },
            ],
          },
          {
            plan: '本机 Agent 联动',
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
        detail: '无需任何密钥：优先通过本机 codex app-server 实时查询 5 小时与每周剩余比例，离线时回退只读会话日志；绝不读取 auth.json。',
        columns: { tier: '层级', price: '通道', quota: '能力' },
        tiers: [
          {
            plan: '本地订阅配额',
            entries: [
              { name: '实时 RPC', price: 'codex app-server', quota: '5 小时与每周剩余比例' },
              { name: '离线回退', price: '~/.codex/sessions/', quota: '只读解析限流快照，绝不触碰 auth.json' },
            ],
          },
        ],
      },
      {
        category: 'metered',
        mark: 'API',
        name: '按量计费 API',
        plans: '本地代理 · 官方对账 · 多余额卡片',
        detail: '覆盖火山方舟、阿里云百炼、DeepSeek、Xiaomi MiMo 与 OpenAI / Anthropic 兼容端点，支持堆叠多余额卡片与 3 分类分模型 Token 统计。',
        columns: { tier: '方式', price: '通道', quota: '能力' },
        tiers: [
          {
            plan: '双轨计量与统计',
            entries: [
              { name: '本地代理', price: '127.0.0.1', quota: '精确统计输入 / 输出（含推理附注）/ 缓存读与费用' },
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
    orcaHighlight: {
      title: 'Orca 宿主与 Bot 联动',
      badge: 'Bot',
      description: '自动识别活跃 Orca Bot 协调会话并标注青色高对比无描边 Bot 徽章，休眠 Bot 自动静默隐藏；桌面端内置 16 对透明深色自适应图标，网页矢量预览在深色模式下为 OpenClaw 保留高对比亮底托。',
    },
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
    description: 'Windows 原生 Rust 单文件 v0.4.0 已在 b3206df 实测签收：4.777 MiB（5,008,896 B · FileVersion 0.4.0.0 · PrivWS 13.12–17.09 MiB · GDI 16 / USER 14 · 0 GPU / VCRUNTIME140 / winmm DLL · 123 个 ClearType 场景 · 184/184 Oracle 0 diff）。',
    items: [
      {
        icon: 'gauge',
        title: '5-L1 全高侧栏与 4 子页签设置',
        description:
          'Windows 桌面端采用 5 项全高侧栏（概览 / Token 统计 / 用量历史 / Agent 接入 / 设置），支持折叠窄轨与不透明 L3 浮层；设置中心收敛为 4 子页签（套餐 / 按量 / 偏好 / Agent 监控），桌面卡片支持 4 种布局与八方向缩放。',
      },
      {
        icon: 'chart',
        title: '3 分类 Token 统计与诚实离线缓存',
        description:
          '聚合 7 类本机只读日志与本地代理计数，按模型展示输入 / 输出 / 缓存读 3 类构成（推理 Token 作为输出行内附注，底层账本无损留存）；断网或未确认重置时显示“缓存”与“重置待确认”徽章，不虚构实时值。',
      },
      {
        icon: 'bell',
        title: '双端灵动岛、对齐会话树与相位动效',
        description:
          'macOS（原生 AppKit / PyObjC）与 Windows（全天候曜石黑 #14161B）灵动岛均实时跟踪 14 个内置 Agent、对齐子代理树与无描边 Bot 徽章，配备单调相位状态图标与减弱动效瞬间切换，低额度及时发送系统通知。',
      },
      {
        icon: 'code',
        title: '9-CLI 计划优先接入与运行锁保护',
        description:
          '在「Agent 接入」集中管理 Claude Code、Codex CLI、Hermes、OpenClaw、OpenCode、Kimi Code、ZCode（含运行中写入保护）、MiniMax Code 与 Qwen Code，统一预览、凭据掩码清除、时间戳备份与逆序回滚；闭源 IDE 仅提供只读复制指引。',
      },
    ],
  },
  history: {
    title: '原生分组桌面主窗，双主题一目了然。',
    description: '右侧为 b3206df 实拍的 Windows 桌面主窗概览界面（浅/深双主题同尺寸 920×640），展示 5-L1 全高侧栏、柔和微棱曜石仪表盘标题栏图标与 Inset Grouped 分组卡片；切换到「用量历史」还可查看 24 小时至 90 天趋势与重置断点。',
    points: [
      '左侧 5 项全高侧栏将「Agent 接入」独立成页，支持折叠窄轨与高对比焦点环',
      '柔和微棱曜石仪表盘图标随主窗标题栏、系统托盘与官网资产全线统一',
      '「用量历史」支持 24 小时、7 天、30 天、90 天视图，重置处断开不连线',
    ],
    imageAlt: 'Windows 桌面主窗概览实拍图（920×640），展示 5-L1 全高侧栏、柔和微棱曜石仪表盘标题栏图标、套餐余量卡与 Inset Grouped 会话区域',
    caption: 'b3206df 离线实拍预览（示例数据，920×640）；随系统或页面主题自动切换浅色与深色截图。',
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
          '只访问官方 HTTPS 与本机 127.0.0.1 / codex app-server；绝不读取 Google OAuth 或 ~/.codex/auth.json 凭据，也不请求 cloudcode-pa.googleapis.com。',
      },
      {
        icon: 'key',
        title: '系统级凭据存储',
        description: '控制面与按量凭据保存在 macOS 钥匙串或 Windows 凭据管理器，不写进历史记录或配置文件。',
      },
      {
        icon: 'database',
        title: '不虚构 token 数字',
        description: '不把 AFP 或 Credits 换算成 token；只读解析 ~/.codex/sessions/、Hermes state.db（仅计数表）、OpenClaw sessions/*.jsonl（跳过正文与轨迹）或代理计数，绝不落盘对话正文与密钥。',
      },
    ],
    honesty: '历史仅保存在本机，默认保留 90 天；所有趋势与耗尽时刻都是基于本地记录的估算。',
    caveat:
      '例外说明：界面监控与日志扫描均为只读；仅在您主动启用 9-CLI「Agent 接入」或 Agent Hook 时，才会在统一计划确认并带时间戳备份后按需合并写入 ~/.claude/settings.json 与 ~/.claude.json、~/.codex/config.toml（可选环境变量引用，绝不触碰 auth.json）、~/.hermes/config.yaml（写入具名 providers.tpm-* 与 model.{provider,default}，剥离旧 model 连接键，绝不读写 .env）、~/.openclaw/ 下 openclaw.json / auth-profiles.json / models.json（绝不修改 OAuth 配置）、~/.config/opencode/opencode.json、~/.kimi-code/config.toml、~/.zcode/v2/ 下的供应商配置文件（运行中禁止写入）、~/.minimax/config.yaml、~/.qwen/settings.json 或 ~/.gemini/config/hooks.json，失败时按逆序原子回滚。',
    caveatLink: '查看完整安全说明',
  },
  download: {
    title: '把额度，放在伸手可见的地方。',
    description: '免费、MIT 开源，不需要注册。macOS 与 Windows 均提供公开发行包。',
    comingSoonBadge: '即将发布',
    verified: '发布信息核对日期：{date}',
    versionLag: '注：当前线上公开 Windows 发行包（{windowsVersion}）暂滞后于 macOS（{macVersion}）；原生 Rust 单文件 v0.4.0（4.777 MiB / 5,008,896 B，FileVersion 0.4.0.0）已从 b3206df 完成本地打包验收，待确认后挂载至 Release。',
    mac: {
      badge: '可下载',
      title: 'macOS',
      requirements: 'macOS 14+ · Apple Silicon (arm64) · {version}',
      description: '原生 AppKit / PyObjC 菜单栏与刘海灵动岛应用；下载 DMG 后拖入“应用程序”即可，无需另外安装 Python。',
      cta: '下载 DMG',
      checksum: 'SHA-256 校验文件',
      detailsSummary: '首次打开与 Gatekeeper',
      details: '当前安装包为 ad-hoc 签名，未经过 Apple 公证。确认来源与校验值后，可在“系统设置 > 隐私与安全性”选择“仍要打开”。无需也不应关闭系统安全保护。',
    },
    windows: {
      badge: '可下载',
      title: 'Windows',
      requirements: 'Windows 10 / 11 · 64 位 · {version}',
      description: '当前公开包为 v0.3.0 便携 ZIP（pystray 托盘提示点击受限仅限于 v0.3.0 / Python 旧版）；原生 Rust 单文件 v0.4.0（4.777 MiB，0 GPU / VCRUNTIME140 / winmm DLL）已从 b3206df 验收完毕，待公开挂载。',
      cta: '下载便携 ZIP',
      checksum: 'SHA-256 校验文件',
      source: '也可以从源码运行',
      detailsSummary: '首次运行与 SmartScreen',
      details: '当前可执行文件未购买商业代码签名证书，首次运行可能出现 SmartScreen。确认下载来自本仓库 Release 且 SHA-256 校验通过后，再选择“更多信息 > 仍要运行”。',
    },
    uiNote: '应用界面目前为中文。英文网站与英文 README 不影响应用内语言。',
  },
  faq: {
    title: '常见问题',
    description: '关于系统签名、隐私边界、双端技术路线与配置合并的诚实说明。',
    items: [
      {
        question: '为什么首次打开 macOS 或 Windows 安装包会有安全提示？',
        answer: '本项目为个人维护的 MIT 开源工具，尚未购买商业代码签名证书或 Apple 公证（macOS DMG 为 ad-hoc 签名，Windows 可执行文件未签名）。请从本仓库 GitHub Releases 下载并核对同页 SHA-256 校验文件后，再按系统引导选择“仍要打开 / 仍要运行”，不要关闭系统安全保护。',
      },
      {
        question: '应用会上传我的对话内容、密钥或用量记录吗？',
        answer: '不会。应用零遥测、无云端账号，仅访问您主动配置的官方 HTTPS 配额/账单接口与本机 127.0.0.1 / CLI 通道。API 密钥存储在 macOS 钥匙串或 Windows 凭据管理器中；本地日志扫描严格只读且仅统计计数字段，绝不读取对话正文、系统提示词、Google OAuth 或 ~/.codex/auth.json。',
      },
      {
        question: 'macOS 与 Windows 分别采用什么技术实现？Windows Rust v0.4.0 何时可下载？',
        answer: 'macOS 版目前为原生 AppKit / PyObjC 菜单栏与刘海灵动岛应用，公开 Release 为 v0.4.0 DMG。Windows 线上公开 Release 目前仍为 v0.3.0 便携 ZIP（pystray 气泡点击限制仅适用 v0.3.0 / Python 旧版）；原生 Rust 单文件 v0.4.0（4.777 MiB / 5,008,896 B，FileVersion 0.4.0.0，PrivWS 13.12–17.09 MiB，GDI 16 / USER 14，123 个 ClearType 场景，184/184 Oracle 0 diff）已从 b3206df 完成本地打包验收，待确认后挂载至 v0.4.0 Release。',
      },
      {
        question: 'Token 统计为什么只分“输入 / 输出 / 缓存读”3 类？',
        answer: '为了避免跨服务商口径混乱与界面视觉过载，界面统一收敛为“输入 / 输出 / 缓存读”3 类核心分段条，并将推理 Token 作为“输出”行的内联附注展示，同时总量与百分比严格守恒。底层 SQLite 账本依然无损保留原始字段，且绝不会把 AFP 或 Credits 虚构换算为 Token。',
      },
      {
        question: '一键“Agent 接入”会覆盖我原有的 Hermes 或 CLI 配置吗？如何回滚？',
        answer: '不会盲目覆盖。9-CLI 统一计划预览会在写入前逐项列出变更并自动生成带时间戳备份：Hermes 采用具名 providers.tpm-* 与 model.{provider,default} 合并写入并主动剥离旧 model 连接键（绝不读写 .env）；ZCode 运行中自动阻止写入避免损坏；全部 9 个 CLI 目标均支持最小范围合并与逆序原子回滚，绝不触碰 OAuth 配置或 auth.json。',
      },
      {
        question: '应用有英文界面吗？开源协议是什么？',
        answer: '应用内界面目前仅提供中文，英文官网与英文 README 仅用于介绍项目能力，不会切换应用语言。项目全部源码以 MIT 许可证开源，免费使用，无需注册账号。',
      },
    ],
  },
  closing: {
    title: '让额度看得见，让开发更安心。',
    description: '多套餐余量、按量多余额、3 分类 Token 统计与灵动岛状态，一处看清。',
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
