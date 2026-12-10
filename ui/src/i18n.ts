export type Lang = "zh" | "en";

const STORAGE_KEY = "hs_lang";

const MESSAGES = {
  zh: {
    selectDeck: "选择演示文稿",
    loadingDeck: "正在加载演示文稿…",
    renderingDeck: "正在渲染与对齐演示文稿…",
    cancelledOp: "已取消当前操作",
    deckMetaSuffix: "页",
    gridBack: "鸟瞰",
    cols1: "1列",
    cols2: "2列",
    cols3: "3列",
    cols4: "4列",
    onlyChanged: "仅改动",
    vsInit: "vs 初版",
    vsPrev: "vs 上轮",
    acceptAll: "确认全部",
    acceptAllTitle: "确认所有 AI 已修改项验收通过",
    submitNotes: "提交",
    submitNotesTitle: "将待修改批注发送给 AI 执行修改",
    notes: "批注",
    notesTitle: "开启 OOXML 元素智能吸附与框选批注",
    flash: "闪切",
    curtain: "卷帘",
    stack: "并排",
    heatmap: "差异",
    fitWidth: "适应宽度",
    fitPage: "适应整页",
    fitActual: "1:1",
    zoomTitle: "1:1 高清精审",
    zoomActual: "1:1 原图",
    zoomClose: "关闭 (Esc)",
    deckPathPlaceholder: "粘贴本地 .pptx 文件完整路径（自动去除引号）…",
    open: "打开",
    refreshTitle: "刷新列表",
    closeTitle: "收起",
    workspaceDecks: "当前目录 / 工作区 .pptx",
    recentDecks: "最近打开",
    noWorkspaceDecks: "当前目录未发现 .pptx（可直接在上方粘贴完整路径打开）",
    noRecentDecks: "暂无最近打开记录",
    listDecksFail: "获取文稿列表失败：",
    loadDeckNotFound: "未能加载该 .pptx，请检查路径是否存在。",
    loadDeckFail: "打开失败：",
    emptyDeckHint: "在上方打开或选择 .pptx 即可开始审片与批注（也可在对话中让 AI 生成并发布文稿）。",
    emptyFiltered: "当前过滤条件下无幻灯片。",
    removedSection: "已删除页面",
    statusModified: "已改",
    statusAdded: "新增",
    statusRemoved: "已删",
    statusMoved: "调序",
    hiddenSlide: "隐藏",
    loadingSlide: "加载",
    noThumb: "无缩略图",
    renderMissing: "该页暂无渲染图",
    beforeLabel: "改前基线",
    beforePrevLabel: "上一轮",
    afterLabel: "修改后",
    flashAfterTag: "改后 · 点/空格闪切",
    flashBeforeTag: "改前 · 点/空格闪切",
    curtainTag: "改前 / 改后 卷帘",
    curtainAxisX: "左右",
    curtainAxisY: "上下",
    heatmapTag: "像素差异热力图",
    hmTol: "容差",
    hmAlpha: "强度",
    annPlaceholder: "输入修改意见，回车保存…",
    rejectPlaceholder: "可选：补充打回原因（直接回车保留原批注并打回）…",
    save: "保存",
    cancel: "取消",
    confirmReject: "确认打回",
    edit: "改",
    pass: "通过",
    reject: "打回",
    reopen: "重开",
    del: "删",
    statusOpen: "待修改",
    statusRejected: "已打回",
    statusAddressed: "待验收",
    statusResolved: "已通过",
    resolvedSection: "已通过",
    previewResolvedTitle: "点击在画布临时定位，再点取消",
    notesHeading: "本页批注",
    annotateModeHint: "点击吸附元素 · 拖拽任意框选",
    notesEmptyHint: "批注模式已开：点击元素或拖拽框选添加批注",
    freeCoord: "自由坐标",
    freeBox: "自由框选",
    rejectPrefix: "打回",
    toastRejectedPrefix: "已打回至待修改队列（共 ",
    toastRejectedSuffix: " 条待提交）",
    toastSendNow: "立即提交",
    toastUndo: "撤销",
    toastUndone: "已恢复为待验收",
    presetManageTitle: "自定义快捷批注短语",
    presetAddPlaceholder: "输入自定义短语，回车添加…",
    presetAdd: "添加",
    presetReset: "重置",
    presetDeleteTitle: "删除此快捷短语",
    annSyncFailed: "批注同步失败，已恢复原状态",
    filmShow: "展开胶片条",
    filmHideTitle: "收起胶片条",
    extWarnPrefix: "检测到磁盘 .pptx 存在外部修改（",
    extWarnSuffix: "），请确认后再同步或覆盖。",
    fontWarnPrefix: "本机缺少文稿字体（",
    fontWarnMore: " 等",
    fontWarnItemUnit: "项",
    fontWarnSuffix: "），渲染可能出现自动替字与折行漂移风险。",
    langSwitchLabel: "EN",
    catMoved: "位移",
    catResized: "缩放",
    catText: "文本",
    catStyle: "样式",
    catAdded: "新增",
    catRemoved: "删除",
  },
  en: {
    selectDeck: "Select Deck",
    loadingDeck: "Loading presentation…",
    renderingDeck: "Rendering & aligning slides…",
    cancelledOp: "Operation cancelled",
    deckMetaSuffix: "p",
    gridBack: "Grid",
    cols1: "1c",
    cols2: "2c",
    cols3: "3c",
    cols4: "4c",
    onlyChanged: "Changed",
    vsInit: "vs Init",
    vsPrev: "vs Prev",
    acceptAll: "Pass All",
    acceptAllTitle: "Mark all AI-addressed items as resolved",
    submitNotes: "Send",
    submitNotesTitle: "Send open review notes to AI",
    notes: "Notes",
    notesTitle: "Toggle OOXML shape snap & box annotations",
    flash: "Flash",
    curtain: "Split",
    stack: "Stack",
    heatmap: "Diff",
    fitWidth: "Fit W",
    fitPage: "Fit Page",
    fitActual: "1:1",
    zoomTitle: "1:1 Zoom Inspection",
    zoomActual: "1:1 Actual",
    zoomClose: "Close (Esc)",
    deckPathPlaceholder: "Paste local .pptx path (quotes auto-trimmed)…",
    open: "Open",
    refreshTitle: "Refresh list",
    closeTitle: "Close",
    workspaceDecks: "Workspace .pptx",
    recentDecks: "Recent Decks",
    noWorkspaceDecks: "No .pptx found in workspace (paste full path above)",
    noRecentDecks: "No recent decks",
    listDecksFail: "Failed to list decks: ",
    loadDeckNotFound: "Could not load .pptx; verify the file path exists.",
    loadDeckFail: "Open failed: ",
    emptyDeckHint: "Pick or paste a .pptx path above to inspect slides, or ask the AI to publish a deck.",
    emptyFiltered: "No slides match current filter.",
    removedSection: "Removed Slides",
    statusModified: "Mod",
    statusAdded: "New",
    statusRemoved: "Del",
    statusMoved: "Moved",
    hiddenSlide: "Hidden",
    loadingSlide: "Loading",
    noThumb: "No preview",
    renderMissing: "No rendered frame for this slide",
    beforeLabel: "Before",
    beforePrevLabel: "Prev",
    afterLabel: "After",
    flashAfterTag: "After · Click/Space",
    flashBeforeTag: "Before · Click/Space",
    curtainTag: "Before / After Split",
    curtainAxisX: "H",
    curtainAxisY: "V",
    heatmapTag: "Pixel Diff Heatmap",
    hmTol: "Tol",
    hmAlpha: "Alpha",
    annPlaceholder: "Enter feedback, press Enter to save…",
    rejectPlaceholder: "Optional rejection reason (Enter keeps note & reopens)…",
    save: "Save",
    cancel: "Cancel",
    confirmReject: "Reject",
    edit: "Edit",
    pass: "Pass",
    reject: "Redo",
    reopen: "Reopen",
    del: "Del",
    statusOpen: "Open",
    statusRejected: "Rejected",
    statusAddressed: "Verify",
    statusResolved: "Passed",
    resolvedSection: "Passed",
    previewResolvedTitle: "Click to highlight on slide; click again to hide",
    notesHeading: "Notes",
    annotateModeHint: "Click to snap · Drag to box anywhere",
    notesEmptyHint: "Annotate ON: click a shape or drag a box to comment",
    freeCoord: "Free pin",
    freeBox: "Free box",
    rejectPrefix: "Redo",
    toastRejectedPrefix: "Sent back to queue (",
    toastRejectedSuffix: " ready to send)",
    toastSendNow: "Send now",
    toastUndo: "Undo",
    toastUndone: "Restored to verify",
    presetManageTitle: "Customize quick presets",
    presetAddPlaceholder: "Add custom phrase, press Enter…",
    presetAdd: "Add",
    presetReset: "Reset",
    presetDeleteTitle: "Remove preset",
    annSyncFailed: "Failed to sync note; reverted",
    filmShow: "Show strip",
    filmHideTitle: "Hide filmstrip",
    extWarnPrefix: "External disk edit detected (",
    extWarnSuffix: ") — confirm before overwriting.",
    fontWarnPrefix: "Missing host font(s) (",
    fontWarnMore: " +",
    fontWarnItemUnit: "",
    fontWarnSuffix: ") — layout line-wrap may drift.",
    langSwitchLabel: "中",
    catMoved: "moved",
    catResized: "resized",
    catText: "text",
    catStyle: "style",
    catAdded: "added",
    catRemoved: "removed",
  },
} as const;

export type MessageKey = keyof typeof MESSAGES.zh;

let currentLang: Lang = "zh";

function normalizeLocale(raw: unknown): Lang | null {
  if (typeof raw !== "string" || !raw.trim()) return null;
  const lower = raw.trim().toLowerCase();
  if (lower.startsWith("zh")) return "zh";
  return "en";
}

export function initLang(hostLocale?: string): Lang {
  try {
    const saved = window.localStorage?.getItem(STORAGE_KEY);
    if (saved === "zh" || saved === "en") {
      currentLang = saved;
      return currentLang;
    }
  } catch {
    // ignore storage errors inside sandboxed iframes
  }
  const fromHost = normalizeLocale(hostLocale);
  if (fromHost) {
    currentLang = fromHost;
    return currentLang;
  }
  const nav = typeof navigator !== "undefined" ? navigator.language : "zh";
  currentLang = normalizeLocale(nav) ?? "zh";
  return currentLang;
}

export function getLang(): Lang {
  return currentLang;
}

export function setLang(next: Lang): void {
  currentLang = next;
  try {
    window.localStorage?.setItem(STORAGE_KEY, next);
  } catch {
    // ignore
  }
}

export function t(key: MessageKey): string {
  return MESSAGES[currentLang][key] ?? MESSAGES.zh[key];
}

const DEFAULT_PRESETS: Record<Lang, readonly string[]> = {
  zh: ["精简文本", "对齐修正", "优化排版", "删除此元素"],
  en: ["Shorten text", "Fix alignment", "Refine layout", "Delete element"],
};

export function getDefaultPresets(lang?: Lang): string[] {
  return [...DEFAULT_PRESETS[lang ?? currentLang]];
}
