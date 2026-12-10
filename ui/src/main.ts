import {
  App,
  applyDocumentTheme,
} from "@modelcontextprotocol/ext-apps";
import { AnnotationSvgLayer, type DraftAnnotationPayload } from "./annotations";
import { createHeatmapRenderer, type HeatmapRenderer } from "./heatmap";
import { getDefaultPresets, getLang, initLang, setLang, t } from "./i18n";
import { iconSvg } from "./icons";
import type {
  AnnotationItem,
  AvailableDecksResponse,
  CompareMode,
  DeckCandidate,
  FitMode,
  ShapeHit,
  SlideItem,
  WorkbenchPayload,
} from "./types";

interface ImageCacheEntry {
  uri: string;
  width: number;
  height: number;
}

const app = new App({ name: "harness-slide", version: "0.2.0" });

const GRID_COLS_STORAGE_KEY = "hs_grid_cols";
const PRESETS_STORAGE_KEY = "hs_ann_presets_v1";

let payload: WorkbenchPayload | null = null;
let viewMode: "grid" | "detail" = "grid";
let selectedSlideId: string | null = null;
let compareMode: CompareMode = "flash";
let fitMode: FitMode = "fit-width";
let baselineMode: "baseline" | "prev" = "baseline";
let curtainAxis: "x" | "y" = "x";
let curtainPct = 50;
let flashShowBefore = false;
let onlyChanged = false;
let gridCols = 2;
let userPickedGridCols = false;
let lastGridThumbTier: "medium" | "thumb" = "thumb";
let annotating = false;
let filmCollapsed = false;
let pickerOpen = false;
let selectedAnnId: string | null = null;
let resolvedExpanded = false;
let previewedResolvedId: string | null = null;
let draftAnn: DraftAnnotationPayload | null = null;
let editingAnnId: string | null = null;
let editorMode: "create" | "edit" | "reject" = "create";
let rejectBaseNote = "";
let customPresets: string[] | null = null;
let presetMgrOpen = false;
const recentlyRejectedIds = new Set<string>();
let lastRejectedFlashId: string | null = null;
let rejectFlashTimer: number | null = null;
let submitPulseTimer: number | null = null;
let toastTimer: number | null = null;
let heatmapTolerance = 6;
let heatmapOpacity = 0.8;
let annMutationTail: Promise<void> = Promise.resolve();
let flashToggleInPlace: (() => void) | null = null;

const imageCache = new Map<string, ImageCacheEntry>();
const pendingImageLoads = new Map<string, Promise<ImageCacheEntry | null>>();
const shapesCache = new Map<string, ShapeHit[]>();
const pendingShapesLoads = new Map<string, Promise<ShapeHit[]>>();
let currentDetailShapes: ShapeHit[] = [];
let activeFetchCount = 0;
const fetchQueue: Array<() => void> = [];
const MAX_CONCURRENT_FETCHES = 6;

let activeSvgLayer: AnnotationSvgLayer | null = null;
let gridObserver: IntersectionObserver | null = null;
let renderSeq = 0;
let activeHeatmap: HeatmapRenderer | null = null;
let heatmapRafId: number | null = null;
let currentRevision = 0;
let liveSyncGen = 0;
let liveSyncActive = false;

function disposeActiveHeatmap(): void {
  if (heatmapRafId !== null) {
    cancelAnimationFrame(heatmapRafId);
    heatmapRafId = null;
  }
  if (activeHeatmap) {
    activeHeatmap.dispose();
    activeHeatmap = null;
  }
}

function scheduleHeatmapRedraw(): void {
  if (compareMode !== "heatmap" || !activeHeatmap) return;
  if (heatmapRafId !== null) return;
  heatmapRafId = requestAnimationFrame(() => {
    heatmapRafId = null;
    activeHeatmap?.render(heatmapTolerance, heatmapOpacity);
  });
}

// DOM refs
const elTopbarGridLeft = document.getElementById("topbar-grid-left")!;
const elTopbarDetailLeft = document.getElementById("topbar-detail-left")!;
const elDeckSwitcher = document.getElementById("btn-deck-switcher")!;
const elDeckMeta = document.getElementById("deck-meta")!;
const elColSwitch = document.getElementById("col-switch")!;
const elOnlyChanged = document.getElementById("btn-only-changed")!;
const elOnlyChangedLabel = document.getElementById("only-changed-label")!;
const elChangedCount = document.getElementById("changed-count")!;

const elBackGrid = document.getElementById("btn-back-grid")!;
const elBackLabel = document.getElementById("back-label")!;
const elDetailNum = document.getElementById("detail-num")!;
const elDetailTitle = document.getElementById("detail-title")!;
const elDetailBadge = document.getElementById("detail-badge")!;

const elAnnotateBtn = document.getElementById("btn-annotate-mode")!;
const elAnnotateLabel = document.getElementById("annotate-label")!;
const elSlideAnnCount = document.getElementById("slide-ann-count")!;
const elAcceptAddressed = document.getElementById("btn-accept-addressed")!;
const elAcceptAllLabel = document.getElementById("accept-all-label")!;
const elAddressedNotesCount = document.getElementById("addressed-notes-count")!;
const elSubmitNotes = document.getElementById("btn-submit-notes")!;
const elSubmitLabel = document.getElementById("submit-label")!;
const elOpenNotesCount = document.getElementById("open-notes-count")!;
const elLangToggle = document.getElementById("btn-lang-toggle")!;

const elDeckPicker = document.getElementById("deck-picker")!;
const elDeckPathInput = document.getElementById("deck-path-input") as HTMLInputElement;
const elLoadPathBtn = document.getElementById("btn-load-path")!;
const elRefreshDecksBtn = document.getElementById("btn-refresh-decks")!;
const elClosePickerBtn = document.getElementById("btn-close-picker")!;
const elDeckPickerMsg = document.getElementById("deck-picker-msg")!;
const elWorkspaceHeading = document.getElementById("workspace-heading")!;
const elRecentHeading = document.getElementById("recent-heading")!;
const elWorkspaceDeckList = document.getElementById("workspace-deck-list")!;
const elRecentDeckList = document.getElementById("recent-deck-list")!;

const elExtWarn = document.getElementById("external-warn")!;
const elFontWarn = document.getElementById("font-warn")!;

const elGridView = document.getElementById("grid-view")!;
const elEmptyState = document.getElementById("empty-state")!;
const elContactGrid = document.getElementById("contact-grid")!;
const elRemovedSection = document.getElementById("removed-section")!;
const elRemovedSummary = document.getElementById("removed-summary")!;
const elRemovedGrid = document.getElementById("removed-grid")!;

const elDetailView = document.getElementById("detail-view")!;
const elDetailSubbar = document.getElementById("detail-subbar")!;
const elCmpSwitch = document.getElementById("cmp-switch")!;
const elBaselineSwitch = document.getElementById("baseline-switch")!;
const elFitModeBtn = document.getElementById("btn-fit-mode")!;
const elFitModeLabel = document.getElementById("fit-mode-label")!;
const elDetailZoomBtn = document.getElementById("btn-detail-zoom")!;

const elHmControls = document.getElementById("heatmap-controls")!;
const elHmTolLabel = document.getElementById("hm-tol-label")!;
const elHmTol = document.getElementById("hm-tol") as HTMLInputElement;
const elHmTolVal = document.getElementById("hm-tol-val")!;
const elHmAlphaLabel = document.getElementById("hm-alpha-label")!;
const elHmAlpha = document.getElementById("hm-alpha") as HTMLInputElement;
const elHmAlphaVal = document.getElementById("hm-alpha-val")!;
const elHmEngine = document.getElementById("hm-engine")!;

const elStageCard = document.getElementById("stage-card")!;
const elAnnTray = document.getElementById("ann-tray")!;
const elAnnHead = document.getElementById("ann-head")!;
const elAnnHeadLabel = document.getElementById("ann-head-label")!;
const elAnnHeadHint = document.getElementById("ann-head-hint")!;
const elAnnHeadCount = document.getElementById("ann-head-count")!;
const elAnnEditor = document.getElementById("ann-editor")!;
const elAnnDraftTarget = document.getElementById("ann-draft-target")!;
const elAnnInput = document.getElementById("ann-input") as HTMLInputElement;
const elAnnSave = document.getElementById("ann-save-btn")!;
const elAnnCancel = document.getElementById("ann-cancel-btn")!;
const elAnnPresetsBar = document.getElementById("ann-presets-bar")!;
const elAnnPresetsList = document.getElementById("ann-presets-list")!;
const elPresetManageBtn = document.getElementById("btn-preset-manage")!;
const elPresetMgr = document.getElementById("ann-preset-mgr")!;
const elPresetNewInput = document.getElementById("ann-preset-new") as HTMLInputElement;
const elPresetAddBtn = document.getElementById("btn-preset-add")!;
const elPresetResetBtn = document.getElementById("btn-preset-reset")!;
const elAnnEmptyHint = document.getElementById("ann-empty-hint")!;
const elAnnList = document.getElementById("ann-list")!;
const elAnnResolvedSection = document.getElementById("ann-resolved-section")!;
const elAnnResolvedToggle = document.getElementById("ann-resolved-toggle")!;
const elAnnResolvedList = document.getElementById("ann-resolved-list")!;

const elFilmstripBar = document.getElementById("filmstrip-bar")!;
const elFilmToggle = document.getElementById("btn-film-toggle")!;
const elFilmstripList = document.getElementById("filmstrip-list")!;
const elFilmCollapsedLabel = document.getElementById("filmstrip-collapsed-label")!;

const elLightbox = document.getElementById("lightbox")!;
const elLbTitle = document.getElementById("lb-title")!;
const elLbWrap = document.getElementById("lb-img-wrap")!;
const elLbImg = document.getElementById("lb-img") as HTMLImageElement;
const elLbToggle1to1 = document.getElementById("lb-toggle-1to1")!;
const elLbClose = document.getElementById("lb-close")!;
const elToast = document.getElementById("hs-toast")!;

function applyHostContext(ctx: ReturnType<App["getHostContext"]> | undefined): void {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  const hostLocale = (ctx as { locale?: string }).locale;
  if (hostLocale) {
    initLang(hostLocale);
    syncStaticLocaleLabels();
  }
}

function getFitLabel(mode: FitMode): string {
  if (mode === "fit-page") return t("fitPage");
  if (mode === "actual") return t("fitActual");
  return t("fitWidth");
}

function syncStaticLocaleLabels(): void {
  document.documentElement.lang = getLang() === "zh" ? "zh-CN" : "en";
  elLangToggle.textContent = t("langSwitchLabel");
  elOnlyChangedLabel.textContent = t("onlyChanged");
  elBackLabel.textContent = t("gridBack");
  elAnnotateLabel.textContent = t("notes");
  elAnnotateBtn.title = t("notesTitle");
  elAcceptAllLabel.textContent = t("acceptAll");
  elAcceptAddressed.title = t("acceptAllTitle");
  elSubmitLabel.textContent = t("submitNotes");
  elSubmitNotes.title = t("submitNotesTitle");

  elDeckPathInput.placeholder = t("deckPathPlaceholder");
  elLoadPathBtn.textContent = t("open");
  elRefreshDecksBtn.title = t("refreshTitle");
  elClosePickerBtn.title = t("closeTitle");
  elWorkspaceHeading.textContent = t("workspaceDecks");
  elRecentHeading.textContent = t("recentDecks");

  for (const btn of elColSwitch.querySelectorAll("button")) {
    const c = btn.getAttribute("data-cols");
    if (c === "1") btn.textContent = t("cols1");
    else if (c === "2") btn.textContent = t("cols2");
    else if (c === "3") btn.textContent = t("cols3");
    else if (c === "4") btn.textContent = t("cols4");
  }
  for (const btn of elCmpSwitch.querySelectorAll("button")) {
    const m = btn.getAttribute("data-cmp") as CompareMode | null;
    if (m === "flash") btn.textContent = t("flash");
    else if (m === "slider") btn.textContent = t("curtain");
    else if (m === "stack") btn.textContent = t("stack");
    else if (m === "heatmap") btn.textContent = t("heatmap");
  }
  for (const btn of elBaselineSwitch.querySelectorAll("button")) {
    const b = btn.getAttribute("data-base");
    if (b === "baseline") btn.textContent = t("vsInit");
    else if (b === "prev") btn.textContent = t("vsPrev");
  }

  elFitModeLabel.textContent = getFitLabel(fitMode);
  elHmTolLabel.textContent = t("hmTol");
  elHmAlphaLabel.textContent = t("hmAlpha");
  elAnnHeadLabel.textContent = t("notesHeading");
  elAnnHeadHint.textContent = t("annotateModeHint");
  elAnnEmptyHint.textContent = t("notesEmptyHint");
  elAnnCancel.textContent = t("cancel");
  elPresetManageBtn.title = t("presetManageTitle");
  elPresetNewInput.placeholder = t("presetAddPlaceholder");
  elPresetAddBtn.textContent = t("presetAdd");
  elPresetResetBtn.textContent = t("presetReset");
  renderPresetChips();
  elLbTitle.textContent = t("zoomTitle");
  elLbToggle1to1.textContent = t("zoomActual");
  elLbClose.textContent = t("zoomClose");
}

function runInFetchPool<T>(task: () => Promise<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    const exec = () => {
      activeFetchCount++;
      task()
        .then(resolve, reject)
        .finally(() => {
          activeFetchCount--;
          const next = fetchQueue.shift();
          if (next) next();
        });
    };
    if (activeFetchCount < MAX_CONCURRENT_FETCHES) {
      exec();
    } else {
      fetchQueue.push(exec);
    }
  });
}

async function fetchSlideImage(
  slideIndex: number | null,
  version: "before" | "after" | "prev",
  qualityTier: "lossless" | "medium" | "thumb",
): Promise<ImageCacheEntry | null> {
  if (!payload || !payload.deckKey || slideIndex === null) return null;
  const cacheKey = `${payload.deckKey}:${version}:${slideIndex}:${qualityTier}`;
  const hit = imageCache.get(cacheKey);
  if (hit) return hit;

  const inflight = pendingImageLoads.get(cacheKey);
  if (inflight) return inflight;

  const promise = runInFetchPool(async () => {
    try {
      const res = await app.callServerTool({
        name: "get_slide_image",
        arguments: {
          deck_key: payload!.deckKey,
          slide_index: slideIndex,
          version,
          quality_tier: qualityTier,
        },
      });
      const sc = (res.structuredContent ?? {}) as Record<string, unknown>;
      const uri = typeof sc.dataUri === "string" ? sc.dataUri : "";
      if (!uri) return null;
      const entry: ImageCacheEntry = {
        uri,
        width: Number(sc.width || 1920),
        height: Number(sc.height || 1080),
      };
      imageCache.set(cacheKey, entry);
      return entry;
    } catch {
      return null;
    } finally {
      pendingImageLoads.delete(cacheKey);
    }
  });

  pendingImageLoads.set(cacheKey, promise);
  return promise;
}

async function fetchSlideShapes(slide: SlideItem): Promise<ShapeHit[]> {
  if (Array.isArray(slide.shapes)) return slide.shapes;
  if (!payload || !payload.deckKey) return [];
  const cacheKey = `${payload.deckKey}:${slide.id}`;
  const hit = shapesCache.get(cacheKey);
  if (hit) return hit;

  const inflight = pendingShapesLoads.get(cacheKey);
  if (inflight) return inflight;

  const promise = runInFetchPool(async () => {
    try {
      const res = await app.callServerTool({
        name: "get_slide_shapes",
        arguments: {
          deck_key: payload!.deckKey,
          slide_id: slide.id,
        },
      });
      const sc = (res.structuredContent ?? {}) as { shapes?: unknown };
      const shapes = Array.isArray(sc.shapes) ? (sc.shapes as ShapeHit[]) : [];
      shapesCache.set(cacheKey, shapes);
      return shapes;
    } catch {
      return [];
    } finally {
      pendingShapesLoads.delete(cacheKey);
    }
  });

  pendingShapesLoads.set(cacheKey, promise);
  return promise;
}

function getSlideBeforeIndex(s: SlideItem): number | null {
  if (baselineMode === "prev" && payload?.hasPrevBaseline) {
    return s.prevIndex ?? null;
  }
  return s.beforeIndex;
}

function getSlideBeforeVersion(): "before" | "prev" {
  return baselineMode === "prev" && payload?.hasPrevBaseline ? "prev" : "before";
}

function isSlideChangedInMode(s: SlideItem): boolean {
  if (baselineMode === "prev" && payload?.hasPrevBaseline) {
    return Boolean(s.prevChanged) || s.status === "added";
  }
  return s.changed;
}

function formatSlideStatusText(s: SlideItem): { label: string; cls: string } | null {
  if (s.status === "added") return { label: t("statusAdded"), cls: "is-added" };
  if (s.status === "removed") return { label: t("statusRemoved"), cls: "is-removed" };
  if (s.moved) return { label: t("statusMoved"), cls: "is-moved" };
  if (isSlideChangedInMode(s)) return { label: t("statusModified"), cls: "is-modified" };
  return null;
}

function getActiveSlides(): SlideItem[] {
  if (!payload) return [];
  return payload.slides.filter((s) => s.status !== "removed" && (!onlyChanged || isSlideChangedInMode(s)));
}

function getRemovedSlides(): SlideItem[] {
  if (!payload) return [];
  return payload.slides.filter((s) => s.status === "removed");
}

function findSlideById(id: string | null): SlideItem | null {
  if (!payload || !id) return null;
  return payload.slides.find((s) => s.id === id) ?? null;
}

function getDetailNavigationList(): SlideItem[] {
  const current = findSlideById(selectedSlideId);
  if (current && current.status === "removed") {
    return getRemovedSlides();
  }
  return getActiveSlides();
}

function getSlideTargetIndex(s: SlideItem): number {
  return s.afterIndex ?? s.beforeIndex ?? 1;
}

function getAnnotationsForSlide(s: SlideItem): AnnotationItem[] {
  if (!payload) return [];
  if (s.slideId !== null && s.slideId !== undefined) {
    const bySlideId = payload.annotations.filter((a) => a.slide_id !== null && a.slide_id === s.slideId);
    if (bySlideId.length > 0) return bySlideId;
  }
  const idx = getSlideTargetIndex(s);
  return payload.annotations.filter((a) => a.slide_id === null && a.slide_index === idx);
}

function getActiveAnnotationsForSlide(s: SlideItem): AnnotationItem[] {
  return getAnnotationsForSlide(s).filter((a) => a.status !== "resolved");
}

function getResolvedAnnotationsForSlide(s: SlideItem): AnnotationItem[] {
  return getAnnotationsForSlide(s).filter((a) => a.status === "resolved");
}

function getPreviewedResolvedAnnotation(s: SlideItem): AnnotationItem | null {
  if (!resolvedExpanded || !previewedResolvedId) return null;
  return getResolvedAnnotationsForSlide(s).find((a) => a.id === previewedResolvedId) ?? null;
}

function resetSlideAnnUiState(): void {
  resolvedExpanded = false;
  previewedResolvedId = null;
  selectedAnnId = null;
}

function syncSvgLayerState(slide: SlideItem): void {
  if (!activeSvgLayer) return;
  activeSvgLayer.setState({
    shapes: currentDetailShapes,
    annotations: getActiveAnnotationsForSlide(slide),
    draft: editorMode === "create" ? draftAnn : null,
    previewResolved: getPreviewedResolvedAnnotation(slide),
    selectedId: selectedAnnId,
    annotating,
  });
}

function getPaneWidth(): number {
  return document.body.clientWidth || window.innerWidth || 0;
}

function initGridCols(): void {
  try {
    const saved = window.localStorage?.getItem(GRID_COLS_STORAGE_KEY);
    if (saved === "1" || saved === "2" || saved === "3" || saved === "4") {
      gridCols = Number(saved);
      userPickedGridCols = true;
      return;
    }
  } catch {
    // ignore storage errors inside sandboxed iframes
  }
  const w = getPaneWidth();
  gridCols = w > 0 && w <= 420 ? 1 : 2;
}

function parseRejectNote(note: string): { base: string; reasons: string[] } {
  const reasons: string[] = [];
  const regex = /\s*\[(?:打回|Redo):\s*([^\]]+)\]/g;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(note)) !== null) {
    const reason = match[1].trim();
    if (reason) reasons.push(reason);
  }
  const base = note.replace(regex, "").trim();
  return {
    base: base || note.trim(),
    reasons,
  };
}

function hideToast(): void {
  if (toastTimer !== null) {
    window.clearTimeout(toastTimer);
    toastTimer = null;
  }
  elToast.classList.add("hidden");
  elToast.innerHTML = "";
}

function showToast(opts: {
  message: string;
  actions?: Array<{ label: string; primary?: boolean; onClick: () => void }>;
  durationMs?: number;
}): void {
  hideToast();
  const msgSpan = document.createElement("span");
  msgSpan.className = "hs-toast-msg";
  msgSpan.textContent = opts.message;
  elToast.appendChild(msgSpan);

  if (opts.actions && opts.actions.length > 0) {
    const actWrap = document.createElement("div");
    actWrap.className = "hs-toast-actions";
    for (const act of opts.actions) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `hs-toast-btn${act.primary ? " is-primary" : ""}`;
      btn.textContent = act.label;
      btn.addEventListener("click", act.onClick);
      actWrap.appendChild(btn);
    }
    elToast.appendChild(actWrap);
  }

  elToast.classList.remove("hidden");
  toastTimer = window.setTimeout(() => {
    hideToast();
  }, opts.durationMs ?? 5200);
}

function getOpenAnnotations(): AnnotationItem[] {
  if (!payload) return [];
  return payload.annotations.filter((a) => a.status === "open");
}

function getAddressedAnnotations(): AnnotationItem[] {
  if (!payload) return [];
  return payload.annotations.filter((a) => a.status === "addressed");
}

function enqueueAnnMutation<T>(fn: () => Promise<T>): Promise<T> {
  const run = annMutationTail.then(fn, fn);
  annMutationTail = run.then(
    () => undefined,
    () => undefined,
  );
  return run;
}

function snapshotAnnotations(): AnnotationItem[] {
  if (!payload) return [];
  return payload.annotations.map((a) => ({ ...a }));
}

function refreshAnnotationsUi(slide?: SlideItem | null): void {
  updateTopbarControls();
  const activeSlide =
    slide ?? getDetailNavigationList().find((s) => s.id === selectedSlideId) ?? null;
  if (viewMode === "detail" && activeSlide) {
    syncSvgLayerState(activeSlide);
    renderAnnotationTray(activeSlide);
    renderFilmstrip(activeSlide);
  } else if (viewMode === "grid") {
    renderGridView();
  }
  void syncModelContextPills();
}

function preloadImage(uri: string | null): Promise<void> {
  if (!uri) return Promise.resolve();
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      if (typeof img.decode === "function") {
        void img.decode().catch(() => undefined).finally(resolve);
      } else {
        resolve();
      }
    };
    img.onerror = () => resolve();
    img.src = uri;
  });
}

function initPresets(): void {
  try {
    const raw = window.localStorage?.getItem(PRESETS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as unknown;
      if (Array.isArray(parsed)) {
        const cleaned = parsed
          .map((item) => (typeof item === "string" ? item.trim() : ""))
          .filter(Boolean)
          .slice(0, 12);
        customPresets = cleaned;
        return;
      }
    }
  } catch {
    // ignore storage errors
  }
  customPresets = null;
}

function getActivePresets(): string[] {
  return customPresets !== null ? customPresets : getDefaultPresets();
}

function saveCustomPresets(next: string[] | null): void {
  customPresets = next;
  try {
    if (next === null) {
      window.localStorage?.removeItem(PRESETS_STORAGE_KEY);
    } else {
      window.localStorage?.setItem(PRESETS_STORAGE_KEY, JSON.stringify(next));
    }
  } catch {
    // ignore storage errors
  }
  renderPresetChips();
}

function renderPresetChips(): void {
  if (!elAnnPresetsList) return;
  elAnnPresetsList.innerHTML = "";
  const list = getActivePresets();
  list.forEach((phrase, idx) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "ann-preset-chip";
    const label = document.createElement("span");
    label.textContent = phrase;
    chip.appendChild(label);

    if (presetMgrOpen) {
      const rm = document.createElement("span");
      rm.className = "preset-rm";
      rm.textContent = "×";
      rm.title = t("presetDeleteTitle");
      rm.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const cur = [...getActivePresets()];
        cur.splice(idx, 1);
        saveCustomPresets(cur);
      });
      chip.appendChild(rm);
    }

    chip.addEventListener("click", () => {
      const cur = elAnnInput.value.trim();
      elAnnInput.value = cur ? `${cur}；${phrase}` : phrase;
      elAnnInput.focus();
    });
    elAnnPresetsList.appendChild(chip);
  });
  elPresetManageBtn.classList.toggle("active", presetMgrOpen);
  elPresetMgr.classList.toggle("hidden", !presetMgrOpen);
}

function resetAnnEditor(): void {
  draftAnn = null;
  editingAnnId = null;
  editorMode = "create";
  rejectBaseNote = "";
  presetMgrOpen = false;
  elAnnInput.value = "";
  elPresetNewInput.value = "";
  elAnnPresetsBar.classList.remove("hidden");
  elPresetMgr.classList.add("hidden");
  elPresetManageBtn.classList.remove("active");
  elAnnEditor.classList.add("hidden");
}

function formatAnnotationLine(a: AnnotationItem): string {
  const slideTag = `P${String(a.slide_index).padStart(2, "0")}`;
  const targetTag = a.shape_name
    ? `${a.shape_name}${a.shape_id !== null ? ` (#${a.shape_id})` : ""}`
    : `${a.kind}(${a.x.toFixed(3)},${a.y.toFixed(3)})`;
  return `- [${slideTag}] [${a.status.toUpperCase()}] [${targetTag}] ${a.note}`;
}

async function syncModelContextPills(): Promise<void> {
  const caps = app.getHostCapabilities();
  if (!caps?.updateModelContext) return;
  const hasDeck = Boolean(payload && payload.mode !== "empty");
  const open = getOpenAnnotations();
  const addressed = getAddressedAnnotations();

  if (!hasDeck && open.length === 0 && addressed.length === 0) {
    try {
      await app.updateModelContext({ content: [] });
    } catch {
      // ignore if unsupported on surface
    }
    return;
  }

  const sections: string[] = [];
  if (hasDeck && payload) {
    sections.push(`Active Slide Review Deck: ${payload.deckPath}`);
  }
  if (open.length > 0) {
    sections.push(
      `Pending Slide Review Annotations (open / 待修改, ${open.length}):\n` +
        open.map(formatAnnotationLine).join("\n"),
    );
  }
  if (addressed.length > 0) {
    sections.push(
      `Addressed Annotations Awaiting Human Verification (addressed / 待验收, ${addressed.length}):\n` +
        addressed.map(formatAnnotationLine).join("\n"),
    );
  }

  const label =
    open.length > 0
      ? `PPT 批注 (${open.length} 待改)`
      : addressed.length > 0
        ? `PPT 批注 (${addressed.length} 待验收)`
        : `${payload?.deckName ?? "Slide Review"}`;

  try {
    await app.updateModelContext({
      content: [
        {
          type: "text",
          text: sections.join("\n\n"),
          _meta: {
            "com.google.antigravity/ui": { label },
          },
        } as never,
      ],
    });
  } catch {
    // ignore
  }
}

async function submitOpenAnnotations(): Promise<void> {
  const open = getOpenAnnotations();
  if (!open.length || !payload) return;
  const caps = app.getHostCapabilities();
  if (!caps?.message) return;

  const lines = open.map((a, idx) => {
    const shapeTag = a.shape_name
      ? ` | shape: \`${a.shape_name}\`${a.shape_id !== null ? ` (shape_id=${a.shape_id})` : ""}`
      : "";
    const excerpt = a.text_preview ? ` | text: "${a.text_preview}"` : "";
    const coord =
      a.kind === "box"
        ? `box(x=${a.x.toFixed(3)}, y=${a.y.toFixed(3)}, w=${a.w.toFixed(3)}, h=${a.h.toFixed(3)})`
        : `point(x=${a.x.toFixed(3)}, y=${a.y.toFixed(3)})`;
    return `${idx + 1}. **[P${String(a.slide_index).padStart(2, "0")}]** (${coord}${shapeTag}${excerpt}) — ${a.note}`;
  });

  const resolved = payload.annotations.filter((a) => a.status === "resolved");
  const hasRejected = open.some(
    (a) => parseRejectNote(a.note).reasons.length > 0 || recentlyRejectedIds.has(a.id),
  );
  const extraSections: string[] = [];
  if (resolved.length > 0 || hasRejected) {
    const uniqueSlides: string[] = [];
    for (const r of resolved) {
      const tag = `P${String(r.slide_index).padStart(2, "0")}`;
      if (!uniqueSlides.includes(tag)) uniqueSlides.push(tag);
    }
    const shownSlides = uniqueSlides.slice(0, 12).join(", ");
    const slideMore = uniqueSlides.length > 12 ? " ..." : "";
    if (getLang() === "zh") {
      const parts: string[] = [];
      if (uniqueSlides.length > 0) {
        parts.push(`已验收通过页面（${shownSlides}${slideMore}，共 ${resolved.length} 项）请保持定稿内容与样式，勿误改无关页`);
      }
      if (hasRejected) {
        parts.push("带 [打回: ...] 的批注请严格按补充意见重改，切勿复现已否决的问题");
      }
      extraSections.push("", `> **保护约束**：${parts.join("；")}。`);
    } else {
      const parts: string[] = [];
      if (uniqueSlides.length > 0) {
        parts.push(`Preserve accepted edits on ${shownSlides}${slideMore} (${resolved.length} passed item(s)) and avoid touching unrelated pages`);
      }
      if (hasRejected) {
        parts.push("address [Redo: ...] feedback directly without reintroducing previously rejected issues");
      }
      extraSections.push("", `> **Preservation Constraints**: ${parts.join("; ")}.`);
    }
  }

  const header =
    getLang() === "zh"
      ? `请根据以下 ${open.length} 条 PPT 审片批注修改 \`${payload.deckPath || payload.deckName}\`：`
      : `Please update \`${payload.deckPath || payload.deckName}\` based on these ${open.length} slide review annotation(s):`;

  await app.sendMessage({
    role: "user",
    content: [{ type: "text", text: [header, "", ...lines, ...extraSections].join("\n") }],
  });
}

async function acceptAllAddressedAnnotations(): Promise<void> {
  const addressed = getAddressedAnnotations();
  if (!addressed.length || !payload) return;
  const targetDeckKey = payload.deckKey;
  const targetIds = addressed.map((a) => a.id);
  const idSet = new Set(targetIds);
  const snap = snapshotAnnotations();

  payload.annotations = payload.annotations.map((a) =>
    idSet.has(a.id) ? { ...a, status: "resolved" } : a,
  );
  for (const id of targetIds) recentlyRejectedIds.delete(id);
  selectedAnnId = null;
  previewedResolvedId = null;
  refreshAnnotationsUi();

  try {
    const res = await enqueueAnnMutation(() =>
      app.callServerTool({
        name: "resolve_annotations",
        arguments: {
          deck_key: targetDeckKey,
          annotation_ids: targetIds,
          status: "resolved",
        },
      }),
    );
    const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
    if (sc.annotations && payload && payload.deckKey === targetDeckKey) {
      payload.annotations = sc.annotations;
      refreshAnnotationsUi();
    }
  } catch {
    if (payload && payload.deckKey === targetDeckKey) {
      payload.annotations = snap;
      refreshAnnotationsUi();
    }
    showToast({ message: t("annSyncFailed"), durationMs: 3200 });
  }
}

function updateTopbarControls(): void {
  syncStaticLocaleLabels();
  const caps = app.getHostCapabilities();
  const hasDeck = Boolean(payload && payload.mode !== "empty");

  document.documentElement.style.setProperty(
    "--slide-aspect",
    String(payload?.aspectRatio || 1.7778),
  );

  elTopbarGridLeft.classList.toggle("hidden", viewMode !== "grid");
  elTopbarDetailLeft.classList.toggle("hidden", viewMode !== "detail");
  elAnnotateBtn.classList.toggle("hidden", viewMode !== "detail" || !hasDeck);

  for (const btn of elColSwitch.querySelectorAll("button")) {
    btn.classList.toggle("active", Number(btn.getAttribute("data-cols")) === gridCols);
  }
  elContactGrid.style.setProperty("--grid-cols", String(gridCols));
  elContactGrid.dataset.cols = String(gridCols);
  elRemovedGrid.style.setProperty("--grid-cols", String(gridCols));
  elRemovedGrid.dataset.cols = String(gridCols);

  if (!payload || !hasDeck) {
    elDeckMeta.textContent = t("selectDeck");
    elOnlyChanged.classList.add("hidden");
    elBaselineSwitch.classList.add("hidden");
    elAcceptAddressed.classList.add("hidden");
    elSubmitNotes.classList.add("hidden");
    elExtWarn.classList.add("hidden");
    elFontWarn.classList.add("hidden");
    elDeckPicker.classList.toggle("hidden", !pickerOpen);
    return;
  }

  const totalSlots = payload.slides.filter((s) => s.status !== "removed").length;
  elDeckMeta.textContent = `${payload.deckName} · ${totalSlots}${t("deckMetaSuffix")}`;
  elDeckPicker.classList.toggle("hidden", !pickerOpen || viewMode !== "grid");

  const changedTotal = payload.slides.filter((s) => s.status !== "removed" && isSlideChangedInMode(s)).length;
  elChangedCount.textContent = String(changedTotal);
  elOnlyChanged.classList.toggle("hidden", payload.mode === "preview");
  elOnlyChanged.classList.toggle("active", onlyChanged);

  elBaselineSwitch.classList.toggle("hidden", !payload.hasPrevBaseline);
  for (const btn of elBaselineSwitch.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.getAttribute("data-base") === baselineMode);
  }

  const openCount = getOpenAnnotations().length;
  const addressedCount = getAddressedAnnotations().length;
  elAddressedNotesCount.textContent = String(addressedCount);
  elAcceptAddressed.classList.toggle("hidden", addressedCount === 0);
  elOpenNotesCount.textContent = String(openCount);
  const canSend = Boolean(caps?.message);
  elSubmitNotes.classList.toggle("hidden", !canSend || openCount === 0);

  if (payload.externalEdits?.detected) {
    elExtWarn.innerHTML = `${iconSvg("warn", 13)}<span>${t("extWarnPrefix")}${payload.externalEdits.reason}${t("extWarnSuffix")}</span>`;
    elExtWarn.classList.remove("hidden");
  } else {
    elExtWarn.classList.add("hidden");
  }

  const missingFonts = Array.isArray(payload.missingFonts) ? payload.missingFonts : [];
  if (missingFonts.length > 0) {
    const shown = missingFonts.slice(0, 4).join(", ");
    const extra =
      missingFonts.length > 4
        ? `${t("fontWarnMore")}${missingFonts.length}${t("fontWarnItemUnit")}`
        : "";
    elFontWarn.innerHTML = `${iconSvg("warn", 13)}<span>${t("fontWarnPrefix")}${shown}${extra}${t("fontWarnSuffix")}</span>`;
    elFontWarn.classList.remove("hidden");
  } else {
    elFontWarn.classList.add("hidden");
  }
}

function buildSlideCard(s: SlideItem): HTMLElement {
  const card = document.createElement("article");
  card.className = `slide-card${s.status === "removed" ? " is-removed" : ""}`;

  const wrap = document.createElement("div");
  wrap.className = "thumb-wrap";

  const placeholder = document.createElement("span");
  placeholder.className = "thumb-placeholder";
  placeholder.textContent = `${t("loadingSlide")} ${s.id}…`;
  wrap.appendChild(placeholder);

  const img = document.createElement("img");
  img.alt = s.title;
  img.className = "hidden";
  wrap.appendChild(img);

  // Clean single-row footer below unobstructed 16:9 thumbnail
  const foot = document.createElement("div");
  foot.className = "card-foot";

  const footLeft = document.createElement("div");
  footLeft.className = "card-foot-left";

  const numEl = document.createElement("span");
  numEl.className = "card-num";
  numEl.textContent = s.id.replace(/^P/i, "");

  const titleEl = document.createElement("span");
  titleEl.className = "card-title";
  titleEl.textContent = s.title + (s.hidden ? ` (${t("hiddenSlide")})` : "");

  footLeft.appendChild(numEl);
  footLeft.appendChild(titleEl);

  const footMeta = document.createElement("div");
  footMeta.className = "card-foot-meta";

  const stInfo = payload?.mode === "diff" ? formatSlideStatusText(s) : null;
  if (stInfo) {
    const dot = document.createElement("span");
    dot.className = `card-dot ${stInfo.cls}`;
    dot.title = stInfo.label;
    footMeta.appendChild(dot);

    const statusBadge = document.createElement("span");
    statusBadge.className = `card-status-label ${stInfo.cls}`;
    statusBadge.textContent = stInfo.label;
    footMeta.appendChild(statusBadge);
  }

  const slideAnns = getAnnotationsForSlide(s);
  const openN = slideAnns.filter((a) => a.status === "open").length;
  const addrN = slideAnns.filter((a) => a.status === "addressed").length;
  if (openN > 0) {
    const badge = document.createElement("span");
    badge.className = "card-ann-badge is-open";
    badge.textContent = String(openN);
    footMeta.appendChild(badge);
  } else if (addrN > 0) {
    const badge = document.createElement("span");
    badge.className = "card-ann-badge is-addressed";
    badge.textContent = String(addrN);
    footMeta.appendChild(badge);
  }

  foot.appendChild(footLeft);
  foot.appendChild(footMeta);

  card.appendChild(wrap);
  card.appendChild(foot);

  card.addEventListener("click", () => {
    selectedSlideId = s.id;
    viewMode = "detail";
    render();
  });

  // Lazy load via IntersectionObserver
  const ver: "before" | "after" | "prev" = s.status === "removed" ? getSlideBeforeVersion() : "after";
  const idx = s.status === "removed" ? getSlideBeforeIndex(s) : s.afterIndex;
  if (idx !== null && gridObserver) {
    (wrap as HTMLElement).dataset.slideIndex = String(idx);
    (wrap as HTMLElement).dataset.version = ver;
    (wrap as HTMLElement).dataset.loaded = "0";
    gridObserver.observe(wrap);
  }

  return card;
}

function getGridThumbTier(): "medium" | "thumb" {
  const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
  return gridCols === 1 && (getPaneWidth() > 440 || dpr >= 1.5) ? "medium" : "thumb";
}

function renderGridView(): void {
  renderSeq++;
  disposeActiveHeatmap();
  const thumbTier = getGridThumbTier();
  lastGridThumbTier = thumbTier;
  if (gridObserver) gridObserver.disconnect();
  gridObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const el = entry.target as HTMLElement;
        if (el.dataset.loaded === "1") continue;
        el.dataset.loaded = "1";
        gridObserver?.unobserve(el);
        const sIdx = Number(el.dataset.slideIndex || 0);
        const ver = (el.dataset.version as "before" | "after" | "prev") || "after";
        void fetchSlideImage(sIdx, ver, thumbTier).then((res) => {
          const img = el.querySelector("img");
          const ph = el.querySelector(".thumb-placeholder");
          if (res && img) {
            img.src = res.uri;
            img.classList.remove("hidden");
            ph?.classList.add("hidden");
          } else if (ph) {
            ph.textContent = t("noThumb");
          }
        });
      }
    },
    { rootMargin: "160px" },
  );

  elContactGrid.innerHTML = "";
  elRemovedGrid.innerHTML = "";

  if (!payload || payload.mode === "empty" || payload.slides.length === 0) {
    elEmptyState.textContent = t("emptyDeckHint");
    elEmptyState.classList.remove("hidden");
    elRemovedSection.classList.add("hidden");
    return;
  }
  elEmptyState.classList.add("hidden");

  const active = getActiveSlides();
  if (active.length === 0) {
    elEmptyState.textContent = t("emptyFiltered");
    elEmptyState.classList.remove("hidden");
  } else {
    for (const s of active) {
      elContactGrid.appendChild(buildSlideCard(s));
    }
  }

  const removed = getRemovedSlides();
  if (removed.length > 0 && !onlyChanged) {
    elRemovedSummary.textContent = `${t("removedSection")} (${removed.length})`;
    for (const s of removed) {
      elRemovedGrid.appendChild(buildSlideCard(s));
    }
    elRemovedSection.classList.remove("hidden");
  } else {
    elRemovedSection.classList.add("hidden");
  }
}

function openLightbox(title: string, uri: string): void {
  elLbTitle.textContent = title;
  elLbImg.src = uri;
  elLbWrap.classList.remove("actual-size");
  elLightbox.classList.add("open");
}

function attachSvgOverlay(frame: HTMLElement, slide: SlideItem, shapes: ShapeHit[]): void {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 1000 1000");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.classList.add("ann-svg");

  const tooltip = document.createElement("div");
  tooltip.className = "snap-tooltip hidden";
  frame.appendChild(svg);
  frame.appendChild(tooltip);

  activeSvgLayer = new AnnotationSvgLayer(svg, tooltip, {
    onCreateDraft: (draft) => {
      draftAnn = draft;
      editingAnnId = null;
      editorMode = "create";
      rejectBaseNote = "";
      const fallbackTag = draft.kind === "box" ? t("freeBox") : t("freeCoord");
      const shapeTag = draft.shape_name
        ? `${draft.shape_name}${draft.shape_id !== null ? ` (#${draft.shape_id})` : ""}`
        : `${fallbackTag} (${Math.round(draft.x * 100)}%, ${Math.round(draft.y * 100)}%)`;
      elAnnDraftTarget.textContent = shapeTag;
      elAnnInput.value = "";
      elAnnInput.placeholder = t("annPlaceholder");
      elAnnSave.textContent = t("save");
      elAnnTray.classList.remove("hidden");
      elAnnHead.classList.remove("hidden");
      elAnnEmptyHint.classList.add("hidden");
      elAnnPresetsBar.classList.remove("hidden");
      elAnnEditor.classList.remove("hidden");
      renderPresetChips();
      syncSvgLayerState(slide);
      renderAnnotationTray(slide);
      elAnnInput.focus();
    },
    onSelectAnnotation: (id) => {
      selectedAnnId = id;
      previewedResolvedId = null;
      syncSvgLayerState(slide);
      for (const node of elAnnResolvedList.querySelectorAll(".ann-item.is-previewing")) {
        node.classList.remove("is-previewing");
      }
    },
    onUpdateGeometry: (updated) => {
      if (!payload) return;
      const targetDeckKey = payload.deckKey;
      const snap = snapshotAnnotations();
      payload.annotations = payload.annotations.map((a) =>
        a.id === updated.id ? { ...updated } : a,
      );
      refreshAnnotationsUi(slide);
      void enqueueAnnMutation(() =>
        app.callServerTool({
          name: "save_annotation",
          arguments: {
            deck_key: targetDeckKey,
            annotation_id: updated.id,
            slide_index: getSlideTargetIndex(slide),
            slide_id: slide.slideId ?? updated.slide_id,
            status: updated.status,
            note: updated.note,
            kind: updated.kind,
            x: updated.x,
            y: updated.y,
            w: updated.w,
            h: updated.h,
            shape_id: updated.shape_id,
            shape_name: updated.shape_name,
            text_preview: updated.text_preview,
          },
        }),
      )
        .then((res) => {
          const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
          if (sc.annotations && payload && payload.deckKey === targetDeckKey) {
            payload.annotations = sc.annotations;
            refreshAnnotationsUi(slide);
          }
        })
        .catch(() => {
          if (payload && payload.deckKey === targetDeckKey) {
            payload.annotations = snap;
            refreshAnnotationsUi(slide);
          }
          showToast({ message: t("annSyncFailed"), durationMs: 3200 });
        });
    },
  });

  syncSvgLayerState(slide);
}

function setAnnotationStatus(slide: SlideItem, annId: string, nextStatus: "open" | "resolved"): void {
  if (!payload) return;
  const targetDeckKey = payload.deckKey;
  const snap = snapshotAnnotations();

  payload.annotations = payload.annotations.map((a) =>
    a.id === annId ? { ...a, status: nextStatus } : a,
  );
  if (nextStatus !== "open") recentlyRejectedIds.delete(annId);
  if (selectedAnnId === annId) selectedAnnId = null;
  if (previewedResolvedId === annId) previewedResolvedId = null;
  refreshAnnotationsUi(slide);

  void enqueueAnnMutation(() =>
    app.callServerTool({
      name: "resolve_annotations",
      arguments: {
        deck_key: targetDeckKey,
        annotation_ids: [annId],
        status: nextStatus,
      },
    }),
  )
    .then((res) => {
      const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
      if (sc.annotations && payload && payload.deckKey === targetDeckKey) {
        payload.annotations = sc.annotations;
        refreshAnnotationsUi(slide);
      }
    })
    .catch(() => {
      if (payload && payload.deckKey === targetDeckKey) {
        payload.annotations = snap;
        refreshAnnotationsUi(slide);
      }
      showToast({ message: t("annSyncFailed"), durationMs: 3200 });
    });
}

function deleteAnnotationById(slide: SlideItem, annId: string): void {
  if (!payload) return;
  const targetDeckKey = payload.deckKey;
  const snap = snapshotAnnotations();

  payload.annotations = payload.annotations.filter((a) => a.id !== annId);
  recentlyRejectedIds.delete(annId);
  if (selectedAnnId === annId) selectedAnnId = null;
  if (previewedResolvedId === annId) previewedResolvedId = null;
  refreshAnnotationsUi(slide);

  void enqueueAnnMutation(() =>
    app.callServerTool({
      name: "delete_annotation",
      arguments: { deck_key: targetDeckKey, annotation_id: annId },
    }),
  )
    .then((res) => {
      const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
      if (sc.annotations && payload && payload.deckKey === targetDeckKey) {
        payload.annotations = sc.annotations;
        refreshAnnotationsUi(slide);
      }
    })
    .catch(() => {
      if (payload && payload.deckKey === targetDeckKey) {
        payload.annotations = snap;
        refreshAnnotationsUi(slide);
      }
      showToast({ message: t("annSyncFailed"), durationMs: 3200 });
    });
}

function buildResolvedAnnotationRow(slide: SlideItem, a: AnnotationItem): HTMLElement {
  const row = document.createElement("div");
  const isPreviewing = previewedResolvedId === a.id;
  row.className = `ann-item resolved${isPreviewing ? " is-previewing" : ""}`;

  const left = document.createElement("div");
  left.className = "ann-item-left";
  left.title = t("previewResolvedTitle");
  left.addEventListener("click", () => {
    previewedResolvedId = previewedResolvedId === a.id ? null : a.id;
    selectedAnnId = null;
    syncSvgLayerState(slide);
    renderAnnotationTray(slide);
  });

  const badge = document.createElement("span");
  badge.className = "ann-num is-check";
  badge.innerHTML = iconSvg("check", 10);
  left.appendChild(badge);

  if (a.shape_name) {
    const tag = document.createElement("span");
    tag.className = "ann-shape-tag";
    tag.textContent = a.shape_name;
    left.appendChild(tag);
  }

  const txt = document.createElement("span");
  txt.className = "ann-text";
  txt.textContent = a.note;
  txt.title = a.note;
  left.appendChild(txt);

  const actions = document.createElement("div");
  actions.className = "ann-actions";

  const reopenBtn = document.createElement("button");
  reopenBtn.type = "button";
  reopenBtn.className = "hs-ghost-circle";
  reopenBtn.title = t("reopen");
  reopenBtn.innerHTML = iconSvg("undo", 12);
  reopenBtn.addEventListener("click", () => setAnnotationStatus(slide, a.id, "open"));
  actions.appendChild(reopenBtn);

  const delBtn = document.createElement("button");
  delBtn.type = "button";
  delBtn.className = "hs-ghost-circle";
  delBtn.title = t("del");
  delBtn.innerHTML = iconSvg("trash", 12);
  delBtn.addEventListener("click", () => deleteAnnotationById(slide, a.id));
  actions.appendChild(delBtn);

  row.appendChild(left);
  row.appendChild(actions);
  return row;
}

function renderAnnotationTray(slide: SlideItem): void {
  const activeAnns = getActiveAnnotationsForSlide(slide);
  const resolvedAnns = getResolvedAnnotationsForSlide(slide);
  if (previewedResolvedId && !resolvedAnns.some((a) => a.id === previewedResolvedId)) {
    previewedResolvedId = null;
  }

  elSlideAnnCount.textContent = String(activeAnns.length);
  elAnnHeadCount.textContent = String(activeAnns.length);

  // On-demand visibility: hide completely when no active notes, not annotating, no draft, and no resolved items
  const hasDraft = !elAnnEditor.classList.contains("hidden");
  const showActiveBody = annotating || activeAnns.length > 0 || hasDraft;
  if (!showActiveBody && resolvedAnns.length === 0) {
    elAnnTray.classList.add("hidden");
    return;
  }

  elAnnTray.classList.remove("hidden");
  elAnnHead.classList.toggle("hidden", !showActiveBody);
  elAnnHeadHint.classList.toggle("hidden", !annotating);
  elAnnEmptyHint.classList.toggle("hidden", !showActiveBody || activeAnns.length > 0 || hasDraft);
  elAnnList.classList.toggle("hidden", activeAnns.length === 0);
  elAnnList.innerHTML = "";

  activeAnns.forEach((a, idx) => {
    const parsed = parseRejectNote(a.note);
    const isEditingRow = hasDraft && editingAnnId === a.id;
    const isRejected = a.status === "open" && (parsed.reasons.length > 0 || recentlyRejectedIds.has(a.id));
    const isJustRejected = lastRejectedFlashId === a.id;

    const row = document.createElement("div");
    row.className = `ann-item${a.status === "addressed" ? " addressed" : ""}${isEditingRow ? " is-editing" : ""}${isJustRejected ? " is-just-rejected" : ""}`;

    const body = document.createElement("div");
    body.className = "ann-body";

    const mainRow = document.createElement("div");
    mainRow.className = "ann-main-row";

    const left = document.createElement("div");
    left.className = "ann-item-left";
    left.addEventListener("click", () => {
      selectedAnnId = a.id;
      previewedResolvedId = null;
      syncSvgLayerState(slide);
      for (const node of elAnnResolvedList.querySelectorAll(".ann-item.is-previewing")) {
        node.classList.remove("is-previewing");
      }
    });

    const num = document.createElement("span");
    num.className = "ann-num";
    num.textContent = String(idx + 1);
    left.appendChild(num);

    const chip = document.createElement("span");
    if (a.status === "addressed") {
      chip.className = "ann-status-chip is-addressed";
      chip.textContent = t("statusAddressed");
    } else if (isRejected) {
      chip.className = "ann-status-chip is-rejected";
      chip.textContent = t("statusRejected");
    } else {
      chip.className = "ann-status-chip is-open";
      chip.textContent = t("statusOpen");
    }
    left.appendChild(chip);

    if (a.shape_name) {
      const tag = document.createElement("span");
      tag.className = "ann-shape-tag";
      tag.textContent = a.shape_name;
      left.appendChild(tag);
    }

    const txt = document.createElement("span");
    txt.className = "ann-text";
    txt.textContent = parsed.base;
    txt.title = a.note;
    left.appendChild(txt);

    mainRow.appendChild(left);
    body.appendChild(mainRow);

    if (a.status === "open" && parsed.reasons.length > 0) {
      const latestReason = parsed.reasons[parsed.reasons.length - 1];
      const reasonEl = document.createElement("div");
      reasonEl.className = "ann-reject-reason";
      reasonEl.textContent = `${t("rejectPrefix")}：${latestReason}`;
      reasonEl.title = latestReason;
      body.appendChild(reasonEl);
    }

    const actions = document.createElement("div");
    actions.className = "ann-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "hs-ghost-circle";
    editBtn.title = t("edit");
    editBtn.innerHTML = iconSvg("edit", 12);
    editBtn.addEventListener("click", () => {
      editingAnnId = a.id;
      editorMode = "edit";
      rejectBaseNote = "";
      selectedAnnId = a.id;
      previewedResolvedId = null;
      draftAnn = {
        kind: a.kind,
        x: a.x,
        y: a.y,
        w: a.w,
        h: a.h,
        shape_id: a.shape_id,
        shape_name: a.shape_name,
        text_preview: a.text_preview,
      };
      elAnnDraftTarget.textContent = a.shape_name || `P${String(a.slide_index).padStart(2, "0")}`;
      elAnnInput.value = a.note;
      elAnnInput.placeholder = t("annPlaceholder");
      elAnnSave.textContent = t("save");
      elAnnTray.classList.remove("hidden");
      elAnnHead.classList.remove("hidden");
      elAnnEmptyHint.classList.add("hidden");
      elAnnPresetsBar.classList.add("hidden");
      elPresetMgr.classList.add("hidden");
      elAnnEditor.classList.remove("hidden");
      syncSvgLayerState(slide);
      renderAnnotationTray(slide);
      elAnnInput.focus();
    });

    if (a.status === "addressed") {
      const acceptBtn = document.createElement("button");
      acceptBtn.type = "button";
      acceptBtn.className = "ann-pass-pill";
      acceptBtn.innerHTML = `${iconSvg("check", 11)}<span>${t("pass")}</span>`;
      acceptBtn.addEventListener("click", () => setAnnotationStatus(slide, a.id, "resolved"));
      actions.appendChild(acceptBtn);

      const rejectBtn = document.createElement("button");
      rejectBtn.type = "button";
      rejectBtn.className = "ann-reject-pill";
      rejectBtn.textContent = t("reject");
      rejectBtn.addEventListener("click", () => {
        editingAnnId = a.id;
        editorMode = "reject";
        rejectBaseNote = a.note;
        selectedAnnId = a.id;
        previewedResolvedId = null;
        draftAnn = {
          kind: a.kind,
          x: a.x,
          y: a.y,
          w: a.w,
          h: a.h,
          shape_id: a.shape_id,
          shape_name: a.shape_name,
          text_preview: a.text_preview,
        };
        elAnnDraftTarget.textContent = `${t("rejectPrefix")} · ${a.shape_name || `P${String(a.slide_index).padStart(2, "0")}`}`;
        elAnnInput.value = "";
        elAnnInput.placeholder = t("rejectPlaceholder");
        elAnnSave.textContent = t("confirmReject");
        elAnnTray.classList.remove("hidden");
        elAnnHead.classList.remove("hidden");
        elAnnEmptyHint.classList.add("hidden");
        elAnnPresetsBar.classList.remove("hidden");
        elAnnEditor.classList.remove("hidden");
        renderPresetChips();
        syncSvgLayerState(slide);
        renderAnnotationTray(slide);
        elAnnInput.focus();
      });
      actions.appendChild(rejectBtn);
      actions.appendChild(editBtn);
    } else {
      actions.appendChild(editBtn);
      const subtlePassBtn = document.createElement("button");
      subtlePassBtn.type = "button";
      subtlePassBtn.className = "hs-ghost-circle";
      subtlePassBtn.title = t("pass");
      subtlePassBtn.innerHTML = iconSvg("check", 12);
      subtlePassBtn.addEventListener("click", () => setAnnotationStatus(slide, a.id, "resolved"));
      actions.appendChild(subtlePassBtn);
    }

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "hs-ghost-circle";
    delBtn.title = t("del");
    delBtn.innerHTML = iconSvg("trash", 12);
    delBtn.addEventListener("click", () => deleteAnnotationById(slide, a.id));

    actions.appendChild(delBtn);
    row.appendChild(body);
    row.appendChild(actions);
    elAnnList.appendChild(row);
  });

  if (resolvedAnns.length === 0) {
    elAnnResolvedSection.classList.add("hidden");
    resolvedExpanded = false;
    elAnnResolvedList.classList.add("hidden");
    elAnnResolvedList.innerHTML = "";
  } else {
    elAnnResolvedSection.classList.remove("hidden");
    elAnnResolvedSection.classList.toggle("has-top-border", showActiveBody);
    elAnnResolvedToggle.setAttribute("aria-expanded", String(resolvedExpanded));
    elAnnResolvedToggle.innerHTML = `<span class="ann-resolved-toggle-left">${iconSvg("check", 11)}<span>${t("resolvedSection")} (${resolvedAnns.length})</span></span>${iconSvg(resolvedExpanded ? "chevronUp" : "chevronDown", 12)}`;
    elAnnResolvedList.classList.toggle("hidden", !resolvedExpanded);
    elAnnResolvedList.innerHTML = "";
    if (resolvedExpanded) {
      for (const a of resolvedAnns) {
        elAnnResolvedList.appendChild(buildResolvedAnnotationRow(slide, a));
      }
    }
  }
}

function applyFitModeClass(): void {
  elStageCard.classList.toggle("is-fit-page", fitMode === "fit-page");
  elStageCard.classList.toggle("is-actual", fitMode === "actual");
  elFitModeLabel.textContent = getFitLabel(fitMode);
}

function cycleFitMode(): void {
  fitMode = fitMode === "fit-width" ? "fit-page" : fitMode === "fit-page" ? "actual" : "fit-width";
  applyFitModeClass();
}

function renderFilmstrip(activeSlide: SlideItem): void {
  const list = getDetailNavigationList();
  elFilmstripBar.classList.toggle("is-collapsed", filmCollapsed);
  elFilmstripList.classList.toggle("hidden", filmCollapsed);
  elFilmCollapsedLabel.classList.toggle("hidden", !filmCollapsed);

  if (filmCollapsed) {
    elFilmToggle.innerHTML = `${iconSvg("chevronUp", 12)}<span>${t("filmShow")}</span>`;
    elFilmToggle.title = t("filmShow");
    elFilmCollapsedLabel.textContent = `${activeSlide.id} · ${list.findIndex((x) => x.id === activeSlide.id) + 1}/${list.length}`;
    return;
  }

  elFilmToggle.innerHTML = iconSvg("chevronDown", 12);
  elFilmToggle.title = t("filmHideTitle");
  elFilmstripList.innerHTML = "";

  const isDiff = payload?.mode === "diff";
  for (const s of list) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = `film-item${s.id === activeSlide.id ? " active" : ""}`;
    item.title = `${s.id} · ${s.title}`;

    const img = document.createElement("img");
    img.alt = s.id;
    item.appendChild(img);

    const num = document.createElement("span");
    num.className = "film-num";
    num.textContent = s.id.replace(/^P/i, "");
    item.appendChild(num);

    const slideAnns = getAnnotationsForSlide(s);
    const hasOpen = slideAnns.some((a) => a.status === "open");
    const hasAddr = slideAnns.some((a) => a.status === "addressed");
    const isChanged = isDiff && (isSlideChangedInMode(s) || s.status === "added");
    if (hasOpen || hasAddr || isChanged) {
      const dot = document.createElement("span");
      dot.className = `film-dot ${hasOpen ? "is-open" : hasAddr ? "is-addressed" : "is-changed"}`;
      item.appendChild(dot);
    }

    item.addEventListener("click", () => {
      if (s.id === selectedSlideId) return;
      resetAnnEditor();
      resetSlideAnnUiState();
      selectedSlideId = s.id;
      renderDetailView();
    });

    elFilmstripList.appendChild(item);

    const ver: "before" | "after" | "prev" = s.status === "removed" ? getSlideBeforeVersion() : "after";
    const idx = s.status === "removed" ? getSlideBeforeIndex(s) : s.afterIndex;
    if (idx !== null) {
      void fetchSlideImage(idx, ver, "thumb").then((res) => {
        if (res) img.src = res.uri;
      });
    }
  }

  const activeBtn = elFilmstripList.querySelector(".film-item.active");
  if (activeBtn && typeof activeBtn.scrollIntoView === "function") {
    activeBtn.scrollIntoView({ block: "nearest", inline: "center" });
  }
}

async function renderDetailStage(slide: SlideItem): Promise<void> {
  const seq = ++renderSeq;
  flashToggleInPlace = null;
  if (elStageCard.childElementCount > 0) {
    elStageCard.classList.add("is-stale");
  }

  const isPreviewOnly = payload?.mode === "preview";
  const bVer = getSlideBeforeVersion();
  const bIdx = getSlideBeforeIndex(slide);
  const aIdx = slide.afterIndex;

  const [bRes, aRes, slideShapes] = await Promise.all([
    bIdx !== null && (!isPreviewOnly || slide.status === "removed")
      ? fetchSlideImage(bIdx, bVer, "lossless")
      : Promise.resolve(null),
    aIdx !== null ? fetchSlideImage(aIdx, "after", "lossless") : Promise.resolve(null),
    fetchSlideShapes(slide),
  ]);

  if (seq !== renderSeq || viewMode !== "detail") return;

  const beforeUri = bRes?.uri ?? null;
  const afterUri = aRes?.uri ?? null;
  const canCompare = Boolean(beforeUri && afterUri && !isPreviewOnly);

  if (canCompare) {
    await Promise.all([preloadImage(beforeUri), preloadImage(afterUri)]);
  } else {
    await preloadImage(afterUri ?? beforeUri);
  }

  if (seq !== renderSeq || viewMode !== "detail") return;

  currentDetailShapes = slideShapes;
  disposeActiveHeatmap();
  elStageCard.innerHTML = "";
  elStageCard.classList.remove("is-stale");
  activeSvgLayer = null;
  applyFitModeClass();

  // Quietly prefetch neighboring slides
  const list = getDetailNavigationList();
  const pos = list.findIndex((x) => x.id === slide.id);
  if (pos >= 0) {
    const neighbors = [list[pos - 1], list[pos + 1]].filter(Boolean);
    for (const nb of neighbors) {
      if (nb.afterIndex !== null) void fetchSlideImage(nb.afterIndex, "after", "lossless");
      const nbBefore = getSlideBeforeIndex(nb);
      if (nbBefore !== null && !isPreviewOnly) void fetchSlideImage(nbBefore, bVer, "lossless");
      void fetchSlideShapes(nb);
    }
  }

  if (!canCompare) {
    const uri = afterUri ?? beforeUri;
    if (!uri) {
      elStageCard.innerHTML = `<div class="empty-state">${t("renderMissing")}</div>`;
      renderAnnotationTray(slide);
      return;
    }

    const frame = document.createElement("div");
    frame.className = "stage-frame";
    const img = document.createElement("img");
    img.src = uri;
    frame.appendChild(img);

    const actions = document.createElement("div");
    actions.className = "stage-actions";

    const fitBtn = document.createElement("button");
    fitBtn.type = "button";
    fitBtn.className = "stage-float-btn";
    fitBtn.innerHTML = `${iconSvg("fit", 11)}<span>${getFitLabel(fitMode)}</span>`;
    fitBtn.addEventListener("click", () => {
      cycleFitMode();
      fitBtn.innerHTML = `${iconSvg("fit", 11)}<span>${getFitLabel(fitMode)}</span>`;
    });

    const zoomBtn = document.createElement("button");
    zoomBtn.type = "button";
    zoomBtn.className = "stage-float-btn";
    zoomBtn.innerHTML = `${iconSvg("zoom", 11)}<span>1:1</span>`;
    zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · ${slide.title}`, uri));

    actions.appendChild(fitBtn);
    actions.appendChild(zoomBtn);
    frame.appendChild(actions);

    attachSvgOverlay(frame, slide, slideShapes);
    elStageCard.appendChild(frame);
    renderAnnotationTray(slide);
    return;
  }

  if (compareMode === "stack") {
    const stack = document.createElement("div");
    stack.className = "stage-stack";

    if (afterUri) {
      const fAfter = document.createElement("div");
      fAfter.className = "stage-frame";
      const img = document.createElement("img");
      img.src = afterUri;
      fAfter.appendChild(img);

      const tag = document.createElement("span");
      tag.className = "stage-tag is-after";
      tag.textContent = `${t("afterLabel")} · ${slide.id}`;
      fAfter.appendChild(tag);

      const actions = document.createElement("div");
      actions.className = "stage-actions";
      const zoomBtn = document.createElement("button");
      zoomBtn.type = "button";
      zoomBtn.className = "stage-float-btn";
      zoomBtn.innerHTML = `${iconSvg("zoom", 11)}<span>1:1</span>`;
      zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · ${t("afterLabel")}`, afterUri));
      actions.appendChild(zoomBtn);
      fAfter.appendChild(actions);

      attachSvgOverlay(fAfter, slide, slideShapes);
      stack.appendChild(fAfter);
    }

    if (beforeUri) {
      const fBefore = document.createElement("div");
      fBefore.className = "stage-frame";
      const img = document.createElement("img");
      img.src = beforeUri;
      fBefore.appendChild(img);

      const tag = document.createElement("span");
      tag.className = "stage-tag is-before";
      tag.textContent = baselineMode === "prev" ? t("beforePrevLabel") : t("beforeLabel");
      fBefore.appendChild(tag);

      const actions = document.createElement("div");
      actions.className = "stage-actions";
      const zoomBtn = document.createElement("button");
      zoomBtn.type = "button";
      zoomBtn.className = "stage-float-btn";
      zoomBtn.innerHTML = `${iconSvg("zoom", 11)}<span>1:1</span>`;
      zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · ${t("beforeLabel")}`, beforeUri));
      actions.appendChild(zoomBtn);
      fBefore.appendChild(actions);

      if (!afterUri) attachSvgOverlay(fBefore, slide, slideShapes);
      stack.appendChild(fBefore);
    }

    elStageCard.appendChild(stack);
  } else if (compareMode === "flash") {
    const frame = document.createElement("div");
    frame.className = "stage-frame";
    const img = document.createElement("img");
    frame.appendChild(img);

    const tag = document.createElement("span");
    frame.appendChild(tag);

    const applyFlashFrame = () => {
      img.src = flashShowBefore ? beforeUri! : afterUri!;
      tag.className = `stage-tag ${flashShowBefore ? "is-before" : "is-after"}`;
      tag.textContent = flashShowBefore ? t("flashBeforeTag") : t("flashAfterTag");
    };
    applyFlashFrame();

    flashToggleInPlace = () => {
      flashShowBefore = !flashShowBefore;
      applyFlashFrame();
    };

    const actions = document.createElement("div");
    actions.className = "stage-actions";
    const flipBtn = document.createElement("button");
    flipBtn.type = "button";
    flipBtn.className = "stage-float-btn";
    flipBtn.innerHTML = `${iconSvg("flip", 11)}<span>${t("flash")}</span>`;
    flipBtn.addEventListener("click", () => {
      flashToggleInPlace?.();
    });
    const zoomBtn = document.createElement("button");
    zoomBtn.type = "button";
    zoomBtn.className = "stage-float-btn";
    zoomBtn.innerHTML = `${iconSvg("zoom", 11)}<span>1:1</span>`;
    zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · ${slide.title}`, img.src));
    actions.appendChild(flipBtn);
    actions.appendChild(zoomBtn);
    frame.appendChild(actions);

    frame.addEventListener("click", (ev) => {
      if (annotating) return;
      if ((ev.target as Element).closest("button")) return;
      flashToggleInPlace?.();
    });

    attachSvgOverlay(frame, slide, slideShapes);
    elStageCard.appendChild(frame);
  } else if (compareMode === "slider") {
    const frame = document.createElement("div");
    frame.className = "stage-frame";

    const imgAfter = document.createElement("img");
    imgAfter.src = afterUri!;
    frame.appendChild(imgAfter);

    const wrapBefore = document.createElement("div");
    wrapBefore.className = "curtain-before-wrap";
    const imgBefore = document.createElement("img");
    imgBefore.src = beforeUri!;
    wrapBefore.appendChild(imgBefore);
    frame.appendChild(wrapBefore);

    const divider = document.createElement("div");
    const handle = document.createElement("div");
    handle.className = "curtain-handle";
    divider.appendChild(handle);
    frame.appendChild(divider);

    const applyCurtain = () => {
      if (curtainAxis === "x") {
        wrapBefore.style.clipPath = `inset(0 ${100 - curtainPct}% 0 0)`;
        divider.className = "curtain-divider-x";
        divider.style.left = `${curtainPct}%`;
        divider.style.top = "0";
        handle.innerHTML = iconSvg("axisX", 12);
      } else {
        wrapBefore.style.clipPath = `inset(0 0 ${100 - curtainPct}% 0)`;
        divider.className = "curtain-divider-y";
        divider.style.top = `${curtainPct}%`;
        divider.style.left = "0";
        handle.innerHTML = iconSvg("axisY", 12);
      }
    };
    applyCurtain();

    let draggingCurtain = false;
    frame.addEventListener("pointerdown", (ev) => {
      if (annotating) return;
      if ((ev.target as Element).closest("button")) return;
      draggingCurtain = true;
      frame.setPointerCapture(ev.pointerId);
    });
    frame.addEventListener("pointermove", (ev) => {
      if (!draggingCurtain) return;
      const rect = frame.getBoundingClientRect();
      curtainPct =
        curtainAxis === "x"
          ? Math.max(0, Math.min(100, ((ev.clientX - rect.left) / rect.width) * 100))
          : Math.max(0, Math.min(100, ((ev.clientY - rect.top) / rect.height) * 100));
      applyCurtain();
    });
    frame.addEventListener("pointerup", (ev) => {
      if (!draggingCurtain) return;
      draggingCurtain = false;
      try {
        frame.releasePointerCapture(ev.pointerId);
      } catch {
        // ignore
      }
    });

    const tag = document.createElement("span");
    tag.className = "stage-tag";
    tag.textContent = t("curtainTag");
    frame.appendChild(tag);

    const actions = document.createElement("div");
    actions.className = "stage-actions";
    const axisBtn = document.createElement("button");
    axisBtn.type = "button";
    axisBtn.className = "stage-float-btn";
    axisBtn.textContent = curtainAxis === "x" ? t("curtainAxisX") : t("curtainAxisY");
    axisBtn.addEventListener("click", () => {
      curtainAxis = curtainAxis === "x" ? "y" : "x";
      axisBtn.textContent = curtainAxis === "x" ? t("curtainAxisX") : t("curtainAxisY");
      applyCurtain();
    });
    actions.appendChild(axisBtn);
    frame.appendChild(actions);

    attachSvgOverlay(frame, slide, slideShapes);
    elStageCard.appendChild(frame);
  } else if (compareMode === "heatmap") {
    const frame = document.createElement("div");
    frame.className = "stage-frame";
    const canvas = document.createElement("canvas");
    frame.appendChild(canvas);

    const tag = document.createElement("span");
    tag.className = "stage-tag";
    tag.textContent = t("heatmapTag");
    frame.appendChild(tag);

    const actions = document.createElement("div");
    actions.className = "stage-actions";
    const zoomBtn = document.createElement("button");
    zoomBtn.type = "button";
    zoomBtn.className = "stage-float-btn";
    zoomBtn.innerHTML = `${iconSvg("zoom", 11)}<span>1:1</span>`;
    zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · ${t("heatmapTag")}`, canvas.toDataURL("image/png")));
    actions.appendChild(zoomBtn);
    frame.appendChild(actions);

    attachSvgOverlay(frame, slide, slideShapes);
    elStageCard.appendChild(frame);
    renderAnnotationTray(slide);

    const session = await createHeatmapRenderer(canvas, beforeUri!, afterUri!);
    if (!session || seq !== renderSeq || viewMode !== "detail") {
      session?.dispose();
      return;
    }
    activeHeatmap = session;
    activeHeatmap.render(heatmapTolerance, heatmapOpacity);
    elHmEngine.textContent = session.engine === "webgl2" ? "WebGL2" : "Canvas2D";
    return;
  }

  renderAnnotationTray(slide);
}

function renderDetailView(): void {
  let list = getDetailNavigationList();
  if (!list.length) {
    list = getActiveSlides();
  }
  if (!list.length) {
    viewMode = "grid";
    render();
    return;
  }
  let idx = list.findIndex((s) => s.id === selectedSlideId);
  if (idx < 0) {
    idx = 0;
    selectedSlideId = list[0].id;
  }
  const slide = list[idx];

  elDetailNum.textContent = slide.id;
  elDetailTitle.textContent = slide.title;

  const isDiff = payload?.mode === "diff";
  const stInfo = isDiff ? formatSlideStatusText(slide) : null;
  if (stInfo) {
    elDetailBadge.textContent = stInfo.label;
    elDetailBadge.className = `detail-status-pill ${stInfo.cls}`;
  } else {
    elDetailBadge.className = "detail-status-pill hidden";
  }

  // Hide compare subbar completely in single-deck preview mode
  elDetailSubbar.classList.toggle("hidden", !isDiff);
  elAnnotateBtn.classList.toggle("pin-active", annotating);
  for (const btn of elCmpSwitch.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.getAttribute("data-cmp") === compareMode);
  }
  elHmControls.classList.toggle("hidden", !isDiff || compareMode !== "heatmap");

  renderFilmstrip(slide);
  void renderDetailStage(slide);
}

function render(): void {
  updateTopbarControls();
  if (viewMode === "grid") {
    elGridView.classList.remove("hidden");
    elDetailView.classList.add("hidden");
    renderGridView();
  } else {
    elGridView.classList.add("hidden");
    elDetailView.classList.remove("hidden");
    renderDetailView();
  }
}

async function saveDraftOrEdit(): Promise<void> {
  if (!payload || !draftAnn) return;
  const rawInput = elAnnInput.value.trim();
  const wasReject = editorMode === "reject";
  const targetId = editingAnnId;
  const prevNote = rejectBaseNote;
  const prevDraft = { ...draftAnn };
  let note: string;
  if (wasReject) {
    note = rawInput ? `${rejectBaseNote} [${t("rejectPrefix")}: ${rawInput}]` : rejectBaseNote;
    if (!note) return;
  } else {
    if (!rawInput) return;
    note = rawInput;
  }
  const list = getDetailNavigationList();
  const slide = list.find((s) => s.id === selectedSlideId) || list[0];
  if (!slide) return;

  const targetDeckKey = payload.deckKey;
  const targetSlideIndex = getSlideTargetIndex(slide);
  const targetSlideId = slide.slideId;
  const snap = snapshotAnnotations();

  if (targetId) {
    payload.annotations = payload.annotations.map((a) =>
      a.id === targetId
        ? {
            ...a,
            status: "open",
            note,
            kind: prevDraft.kind,
            x: prevDraft.x,
            y: prevDraft.y,
            w: prevDraft.w,
            h: prevDraft.h,
            shape_id: prevDraft.shape_id,
            shape_name: prevDraft.shape_name,
            text_preview: prevDraft.text_preview,
          }
        : a,
    );
  } else {
    payload.annotations = [
      ...payload.annotations,
      {
        id: `__opt_${Date.now()}`,
        slide_index: targetSlideIndex,
        slide_id: targetSlideId,
        status: "open",
        note,
        kind: prevDraft.kind,
        x: prevDraft.x,
        y: prevDraft.y,
        w: prevDraft.w,
        h: prevDraft.h,
        shape_id: prevDraft.shape_id,
        shape_name: prevDraft.shape_name,
        text_preview: prevDraft.text_preview,
        created_at: "",
        updated_at: "",
      },
    ];
  }
  resetAnnEditor();

  if (wasReject && targetId) {
    recentlyRejectedIds.add(targetId);
    lastRejectedFlashId = targetId;
    if (rejectFlashTimer !== null) window.clearTimeout(rejectFlashTimer);
    rejectFlashTimer = window.setTimeout(() => {
      if (lastRejectedFlashId === targetId) lastRejectedFlashId = null;
      rejectFlashTimer = null;
    }, 1800);

    elSubmitNotes.classList.remove("is-pulse");
    void elSubmitNotes.offsetWidth;
    elSubmitNotes.classList.add("is-pulse");
    if (submitPulseTimer !== null) window.clearTimeout(submitPulseTimer);
    submitPulseTimer = window.setTimeout(() => {
      elSubmitNotes.classList.remove("is-pulse");
      submitPulseTimer = null;
    }, 1900);

    const openCount = getOpenAnnotations().length;
    const caps = app.getHostCapabilities();
    const toastActions: Array<{ label: string; primary?: boolean; onClick: () => void }> = [];
    if (caps?.message && openCount > 0) {
      toastActions.push({
        label: t("toastSendNow"),
        primary: true,
        onClick: () => {
          hideToast();
          void submitOpenAnnotations();
        },
      });
    }
    toastActions.push({
      label: t("toastUndo"),
      onClick: () => {
        hideToast();
        if (!payload) return;
        const undoSnap = snapshotAnnotations();
        payload.annotations = payload.annotations.map((a) =>
          a.id === targetId ? { ...a, status: "addressed", note: prevNote } : a,
        );
        recentlyRejectedIds.delete(targetId);
        refreshAnnotationsUi(slide);

        void enqueueAnnMutation(() =>
          app.callServerTool({
            name: "save_annotation",
            arguments: {
              deck_key: targetDeckKey,
              annotation_id: targetId,
              slide_index: targetSlideIndex,
              slide_id: targetSlideId,
              status: "addressed",
              note: prevNote,
              kind: prevDraft.kind,
              x: prevDraft.x,
              y: prevDraft.y,
              w: prevDraft.w,
              h: prevDraft.h,
              shape_id: prevDraft.shape_id,
              shape_name: prevDraft.shape_name,
              text_preview: prevDraft.text_preview,
            },
          }),
        )
          .then((undoRes) => {
            const usc = (undoRes.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
            if (usc.annotations && payload && payload.deckKey === targetDeckKey) {
              payload.annotations = usc.annotations;
              refreshAnnotationsUi(slide);
            }
            showToast({ message: t("toastUndone"), durationMs: 2200 });
          })
          .catch(() => {
            if (payload && payload.deckKey === targetDeckKey) {
              payload.annotations = undoSnap;
              recentlyRejectedIds.add(targetId);
              refreshAnnotationsUi(slide);
            }
            showToast({ message: t("annSyncFailed"), durationMs: 3200 });
          });
      },
    });
    showToast({
      message: `${t("toastRejectedPrefix")}${openCount}${t("toastRejectedSuffix")}`,
      actions: toastActions,
      durationMs: 6500,
    });
  }

  refreshAnnotationsUi(slide);

  try {
    const res = await enqueueAnnMutation(() =>
      app.callServerTool({
        name: "save_annotation",
        arguments: {
          deck_key: targetDeckKey,
          annotation_id: targetId,
          slide_index: targetSlideIndex,
          slide_id: targetSlideId,
          status: "open",
          note,
          kind: prevDraft.kind,
          x: prevDraft.x,
          y: prevDraft.y,
          w: prevDraft.w,
          h: prevDraft.h,
          shape_id: prevDraft.shape_id,
          shape_name: prevDraft.shape_name,
          text_preview: prevDraft.text_preview,
        },
      }),
    );
    const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
    if (sc.annotations && payload && payload.deckKey === targetDeckKey) {
      payload.annotations = sc.annotations;
      refreshAnnotationsUi(slide);
    }
  } catch {
    if (payload && payload.deckKey === targetDeckKey) {
      payload.annotations = snap;
      if (wasReject && targetId) recentlyRejectedIds.delete(targetId);
      refreshAnnotationsUi(slide);
    }
    showToast({ message: t("annSyncFailed"), durationMs: 3200 });
  }
}

// Static control bindings
elColSwitch.addEventListener("click", (ev) => {
  const btn = (ev.target as Element).closest("button[data-cols]");
  if (!btn) return;
  gridCols = Number(btn.getAttribute("data-cols") || 2);
  userPickedGridCols = true;
  try {
    window.localStorage?.setItem(GRID_COLS_STORAGE_KEY, String(gridCols));
  } catch {
    // ignore storage errors inside sandboxed iframes
  }
  updateTopbarControls();
  if (viewMode === "grid" && getGridThumbTier() !== lastGridThumbTier) {
    renderGridView();
  }
});

elOnlyChanged.addEventListener("click", () => {
  onlyChanged = !onlyChanged;
  render();
});

elBaselineSwitch.addEventListener("click", (ev) => {
  const btn = (ev.target as Element).closest("button[data-base]");
  if (!btn) return;
  baselineMode = btn.getAttribute("data-base") as "baseline" | "prev";
  render();
});

elLangToggle.addEventListener("click", () => {
  setLang(getLang() === "zh" ? "en" : "zh");
  render();
});

elFitModeBtn.addEventListener("click", () => {
  cycleFitMode();
});

elDetailZoomBtn.addEventListener("click", () => {
  const slide = getDetailNavigationList().find((s) => s.id === selectedSlideId);
  if (!slide) return;
  const ver: "before" | "after" | "prev" = slide.status === "removed" ? getSlideBeforeVersion() : "after";
  const idx = slide.status === "removed" ? getSlideBeforeIndex(slide) : slide.afterIndex;
  void fetchSlideImage(idx, ver, "lossless").then((res) => {
    if (res) openLightbox(`${slide.id} · ${slide.title}`, res.uri);
  });
});

elFilmToggle.addEventListener("click", () => {
  filmCollapsed = !filmCollapsed;
  const slide = getDetailNavigationList().find((s) => s.id === selectedSlideId);
  if (slide) renderFilmstrip(slide);
});

function renderDeckCandidateList(container: HTMLElement, items: DeckCandidate[], emptyText: string): void {
  container.innerHTML = "";
  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "deck-picker-empty";
    empty.textContent = emptyText;
    container.appendChild(empty);
    return;
  }
  for (const item of items) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "deck-item-btn";
    btn.title = item.deckPath;

    const name = document.createElement("span");
    name.className = "deck-item-name";
    name.textContent = item.deckName;

    const pathEl = document.createElement("span");
    pathEl.className = "deck-item-path";
    pathEl.textContent = item.deckPath;

    btn.appendChild(name);
    btn.appendChild(pathEl);
    btn.addEventListener("click", () => {
      void loadDeckFromPicker(item.deckPath);
    });
    container.appendChild(btn);
  }
}

async function refreshAvailableDecks(): Promise<void> {
  elDeckPickerMsg.classList.add("hidden");
  try {
    const res = await app.callServerTool({
      name: "list_available_decks",
      arguments: {},
    });
    const sc = (res.structuredContent ?? {}) as Partial<AvailableDecksResponse>;
    renderDeckCandidateList(
      elWorkspaceDeckList,
      Array.isArray(sc.workspaceDecks) ? sc.workspaceDecks : [],
      t("noWorkspaceDecks"),
    );
    renderDeckCandidateList(
      elRecentDeckList,
      Array.isArray(sc.recentDecks) ? sc.recentDecks : [],
      t("noRecentDecks"),
    );
  } catch (err) {
    elDeckPickerMsg.textContent = `${t("listDecksFail")}${err instanceof Error ? err.message : String(err)}`;
    elDeckPickerMsg.classList.remove("hidden");
  }
}

function applyIncomingPayload(incoming: WorkbenchPayload): void {
  renderSeq++;
  disposeActiveHeatmap();
  imageCache.clear();
  pendingImageLoads.clear();
  shapesCache.clear();
  pendingShapesLoads.clear();
  currentDetailShapes = [];

  const prevDeckKey = payload?.deckKey;
  payload = incoming;
  for (const a of incoming.annotations) {
    if (a.status !== "open") recentlyRejectedIds.delete(a.id);
  }
  if (typeof incoming.revision === "number" && incoming.revision > currentRevision) {
    currentRevision = incoming.revision;
  }

  if (incoming.mode === "empty") {
    resetAnnEditor();
    resetSlideAnnUiState();
    pickerOpen = true;
    viewMode = "grid";
    selectedSlideId = null;
    void refreshAvailableDecks();
  } else {
    pickerOpen = false;
    if (prevDeckKey && prevDeckKey === incoming.deckKey) {
      if (selectedSlideId && !incoming.slides.some((s) => s.id === selectedSlideId)) {
        resetAnnEditor();
        resetSlideAnnUiState();
        selectedSlideId = incoming.slides[0]?.id ?? null;
      }
    } else {
      resetAnnEditor();
      resetSlideAnnUiState();
      viewMode = "grid";
      selectedSlideId = incoming.slides[0]?.id ?? null;
    }
  }

  render();
  void syncModelContextPills();
}

async function loadDeckFromPicker(rawPath: string): Promise<void> {
  const cleaned = rawPath.trim().replace(/^["']+|["']+$/g, "");
  if (!cleaned) return;
  elDeckPickerMsg.classList.add("hidden");
  elDeckMeta.textContent = t("loadingDeck");
  try {
    const res = await app.callServerTool({
      name: "load_deck",
      arguments: { pptx_path: cleaned },
    });
    const sc = (res.structuredContent ?? {}) as WorkbenchPayload | undefined;
    if (!sc || sc.mode === "empty") {
      elDeckPickerMsg.textContent = t("loadDeckNotFound");
      elDeckPickerMsg.classList.remove("hidden");
      updateTopbarControls();
      return;
    }
    elDeckPathInput.value = "";
    applyIncomingPayload(sc);
  } catch (err) {
    elDeckPickerMsg.textContent = `${t("loadDeckFail")}${err instanceof Error ? err.message : String(err)}`;
    elDeckPickerMsg.classList.remove("hidden");
    updateTopbarControls();
  }
}

elAcceptAddressed.addEventListener("click", () => {
  void acceptAllAddressedAnnotations();
});

elSubmitNotes.addEventListener("click", () => {
  void submitOpenAnnotations();
});

elDeckSwitcher.addEventListener("click", () => {
  pickerOpen = !pickerOpen;
  updateTopbarControls();
  if (pickerOpen) {
    void refreshAvailableDecks();
  }
});

elClosePickerBtn.addEventListener("click", () => {
  pickerOpen = false;
  updateTopbarControls();
});

elRefreshDecksBtn.addEventListener("click", () => {
  void refreshAvailableDecks();
});

elLoadPathBtn.addEventListener("click", () => {
  void loadDeckFromPicker(elDeckPathInput.value);
});

elDeckPathInput.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    void loadDeckFromPicker(elDeckPathInput.value);
  }
});

elBackGrid.addEventListener("click", () => {
  resetAnnEditor();
  resetSlideAnnUiState();
  viewMode = "grid";
  render();
});

elAnnotateBtn.addEventListener("click", () => {
  annotating = !annotating;
  elAnnotateBtn.classList.toggle("pin-active", annotating);
  const list = getDetailNavigationList();
  const slide = list.find((s) => s.id === selectedSlideId);
  if (slide) {
    syncSvgLayerState(slide);
    renderAnnotationTray(slide);
  }
});

elAnnResolvedToggle.addEventListener("click", () => {
  resolvedExpanded = !resolvedExpanded;
  if (!resolvedExpanded) previewedResolvedId = null;
  const slide = getDetailNavigationList().find((s) => s.id === selectedSlideId);
  if (slide) {
    syncSvgLayerState(slide);
    renderAnnotationTray(slide);
  }
});

elCmpSwitch.addEventListener("click", (ev) => {
  const btn = (ev.target as Element).closest("button[data-cmp]");
  if (!btn) return;
  compareMode = btn.getAttribute("data-cmp") as CompareMode;
  renderDetailView();
});

elHmTol.addEventListener("input", () => {
  heatmapTolerance = Number(elHmTol.value);
  elHmTolVal.textContent = String(heatmapTolerance);
  scheduleHeatmapRedraw();
});

elHmAlpha.addEventListener("input", () => {
  const v = Number(elHmAlpha.value);
  heatmapOpacity = v / 100;
  elHmAlphaVal.textContent = `${v}%`;
  scheduleHeatmapRedraw();
});

elPresetManageBtn.addEventListener("click", () => {
  presetMgrOpen = !presetMgrOpen;
  renderPresetChips();
  if (presetMgrOpen) elPresetNewInput.focus();
});

function addCustomPreset(): void {
  const raw = elPresetNewInput.value.trim();
  if (!raw) return;
  const cur = getActivePresets().filter((p) => p !== raw);
  const next = [...cur, raw].slice(-12);
  elPresetNewInput.value = "";
  saveCustomPresets(next);
}

elPresetAddBtn.addEventListener("click", addCustomPreset);
elPresetNewInput.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    addCustomPreset();
  }
});
elPresetResetBtn.addEventListener("click", () => {
  saveCustomPresets(null);
});

elAnnSave.addEventListener("click", () => {
  void saveDraftOrEdit();
});

elAnnCancel.addEventListener("click", () => {
  resetAnnEditor();
  const slide = getDetailNavigationList().find((s) => s.id === selectedSlideId);
  if (slide) {
    syncSvgLayerState(slide);
    renderAnnotationTray(slide);
  }
});

elAnnInput.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    void saveDraftOrEdit();
  } else if (ev.key === "Escape") {
    resetAnnEditor();
    const slide = getDetailNavigationList().find((s) => s.id === selectedSlideId);
    if (slide) {
      syncSvgLayerState(slide);
      renderAnnotationTray(slide);
    }
  }
});

elLbToggle1to1.addEventListener("click", () => {
  elLbWrap.classList.toggle("actual-size");
});

elLbClose.addEventListener("click", () => elLightbox.classList.remove("open"));
elLightbox.addEventListener("click", (ev) => {
  if (ev.target === elLightbox) elLightbox.classList.remove("open");
});

document.addEventListener("keydown", (ev) => {
  if (
    document.activeElement === elAnnInput ||
    document.activeElement === elDeckPathInput ||
    document.activeElement === elPresetNewInput
  ) {
    return;
  }
  if (ev.key === "Escape") {
    if (elLightbox.classList.contains("open")) {
      elLightbox.classList.remove("open");
    } else if (pickerOpen) {
      pickerOpen = false;
      updateTopbarControls();
    }
    return;
  }
  if (viewMode !== "detail") return;
  const list = getDetailNavigationList();
  const idx = list.findIndex((s) => s.id === selectedSlideId);
  if (ev.key === "ArrowLeft" && idx > 0) {
    resetAnnEditor();
    resetSlideAnnUiState();
    selectedSlideId = list[idx - 1].id;
    renderDetailView();
  } else if (ev.key === "ArrowRight" && idx >= 0 && idx < list.length - 1) {
    resetAnnEditor();
    resetSlideAnnUiState();
    selectedSlideId = list[idx + 1].id;
    renderDetailView();
  } else if (ev.key === " " && compareMode === "flash") {
    ev.preventDefault();
    if (flashToggleInPlace) {
      flashToggleInPlace();
    } else {
      flashShowBefore = !flashShowBefore;
      renderDetailView();
    }
  }
});

// Register MCP App handlers BEFORE connect()
app.ontoolinput = () => {
  elDeckMeta.textContent = t("renderingDeck");
};

app.ontoolcancelled = () => {
  elDeckMeta.textContent = t("cancelledOp");
};

app.ontoolresult = (result) => {
  const incoming = result?.structuredContent as WorkbenchPayload | undefined;
  if (!incoming || typeof incoming !== "object") return;
  applyIncomingPayload(incoming);
};

app.onhostcontextchanged = (ctx) => {
  applyHostContext(ctx);
};

function stopLiveSyncLoop(): void {
  liveSyncGen++;
  liveSyncActive = false;
}

function startLiveSyncLoop(): void {
  if (liveSyncActive || document.hidden) return;
  const gen = ++liveSyncGen;
  liveSyncActive = true;
  void (async () => {
    let backoffMs = 1500;
    try {
      while (gen === liveSyncGen && !document.hidden) {
        try {
          const res = await app.callServerTool({
            name: "wait_for_deck_update",
            arguments: { since_revision: currentRevision, timeout_sec: 20 },
          });
          if (gen !== liveSyncGen) break;
          backoffMs = 1500;
          const sc = (res.structuredContent ?? {}) as {
            changed?: boolean;
            revision?: number;
            payload?: WorkbenchPayload;
          };
          if (sc.changed && sc.payload && typeof sc.payload === "object") {
            applyIncomingPayload(sc.payload);
          } else if (typeof sc.revision === "number" && sc.revision > currentRevision) {
            currentRevision = sc.revision;
          }
        } catch {
          if (gen !== liveSyncGen) break;
          await new Promise((r) => setTimeout(r, backoffMs));
          backoffMs = Math.min(5000, backoffMs * 2);
        }
      }
    } finally {
      if (gen === liveSyncGen) {
        liveSyncActive = false;
      }
    }
  })();
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    stopLiveSyncLoop();
  } else {
    startLiveSyncLoop();
  }
});

window.addEventListener("pagehide", stopLiveSyncLoop);

async function init(): Promise<void> {
  initLang();
  initPresets();
  initGridCols();
  syncStaticLocaleLabels();
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => {
      if (!userPickedGridCols) {
        const w = getPaneWidth();
        const autoCols = w > 0 && w <= 420 ? 1 : 2;
        if (autoCols !== gridCols) {
          gridCols = autoCols;
          updateTopbarControls();
        }
      }
      if (viewMode === "grid" && getGridThumbTier() !== lastGridThumbTier) {
        renderGridView();
      }
    });
    ro.observe(document.body);
  }
  await app.connect();
  applyHostContext(app.getHostContext());
  updateTopbarControls();
  setTimeout(() => {
    startLiveSyncLoop();
  }, 150);
}

void init();
