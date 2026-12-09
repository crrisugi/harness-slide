import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { AnnotationSvgLayer, type DraftAnnotationPayload } from "./annotations";
import { createHeatmapRenderer, type HeatmapRenderer } from "./heatmap";
import type {
  AnnotationItem,
  AvailableDecksResponse,
  ChangeCategory,
  CompareMode,
  DeckCandidate,
  LintIssueItem,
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

let payload: WorkbenchPayload | null = null;
let viewMode: "grid" | "detail" = "grid";
let selectedSlideId: string | null = null;
let compareMode: CompareMode = "stack";
let baselineMode: "baseline" | "prev" = "baseline";
let curtainAxis: "x" | "y" = "x";
let curtainPct = 50;
let flashShowBefore = false;
let onlyChanged = false;
let gridCols = 2;
let annotating = false;
let pickerOpen = false;
let selectedAnnId: string | null = null;
let draftAnn: DraftAnnotationPayload | null = null;
let editingAnnId: string | null = null;
let editorMode: "create" | "edit" | "reject" = "create";
let rejectBaseNote = "";
let heatmapTolerance = 6;
let heatmapOpacity = 0.8;
let lintPanelOpen = false;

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
const elViewSwitch = document.getElementById("view-switch")!;
const elDeckSwitcher = document.getElementById("btn-deck-switcher")!;
const elDeckMeta = document.getElementById("deck-meta")!;
const elOnlyChanged = document.getElementById("btn-only-changed")!;
const elChangedCount = document.getElementById("changed-count")!;
const elBaselineSwitch = document.getElementById("baseline-switch")!;
const elColSwitch = document.getElementById("col-switch")!;
const elAcceptAddressed = document.getElementById("btn-accept-addressed")!;
const elAddressedNotesCount = document.getElementById("addressed-notes-count")!;
const elSubmitNotes = document.getElementById("btn-submit-notes")!;
const elOpenNotesCount = document.getElementById("open-notes-count")!;
const elExtWarn = document.getElementById("external-warn")!;
const elFontWarn = document.getElementById("font-warn")!;

const elDeckPicker = document.getElementById("deck-picker")!;
const elDeckPathInput = document.getElementById("deck-path-input") as HTMLInputElement;
const elLoadPathBtn = document.getElementById("btn-load-path")!;
const elRefreshDecksBtn = document.getElementById("btn-refresh-decks")!;
const elClosePickerBtn = document.getElementById("btn-close-picker")!;
const elDeckPickerMsg = document.getElementById("deck-picker-msg")!;
const elWorkspaceDeckList = document.getElementById("workspace-deck-list")!;
const elRecentDeckList = document.getElementById("recent-deck-list")!;

const elGridView = document.getElementById("grid-view")!;
const elEmptyState = document.getElementById("empty-state")!;
const elContactGrid = document.getElementById("contact-grid")!;
const elRemovedSection = document.getElementById("removed-section")!;
const elRemovedSummary = document.getElementById("removed-summary")!;
const elRemovedGrid = document.getElementById("removed-grid")!;

const elDetailView = document.getElementById("detail-view")!;
const elBackGrid = document.getElementById("btn-back-grid")!;
const elPrevSlide = document.getElementById("btn-prev-slide") as HTMLButtonElement;
const elNextSlide = document.getElementById("btn-next-slide") as HTMLButtonElement;
const elDetailTitle = document.getElementById("detail-title")!;
const elDetailBadge = document.getElementById("detail-badge")!;
const elDetailCats = document.getElementById("detail-cats")!;
const elDetailLint = document.getElementById("detail-lint") as HTMLButtonElement;
const elDetailLintPanel = document.getElementById("detail-lint-panel")!;
const elAnnotateBtn = document.getElementById("btn-annotate-mode")!;
const elSlideAnnCount = document.getElementById("slide-ann-count")!;
const elCmpSwitch = document.getElementById("cmp-switch")!;
const elHmControls = document.getElementById("heatmap-controls")!;
const elHmTol = document.getElementById("hm-tol") as HTMLInputElement;
const elHmTolVal = document.getElementById("hm-tol-val")!;
const elHmAlpha = document.getElementById("hm-alpha") as HTMLInputElement;
const elHmAlphaVal = document.getElementById("hm-alpha-val")!;
const elHmEngine = document.getElementById("hm-engine")!;
const elStageCard = document.getElementById("stage-card")!;

const elAnnTray = document.getElementById("ann-tray")!;
const elAnnEditor = document.getElementById("ann-editor")!;
const elAnnDraftTarget = document.getElementById("ann-draft-target")!;
const elAnnInput = document.getElementById("ann-input") as HTMLInputElement;
const elAnnSave = document.getElementById("ann-save-btn")!;
const elAnnCancel = document.getElementById("ann-cancel-btn")!;
const elAnnList = document.getElementById("ann-list")!;

const elLightbox = document.getElementById("lightbox")!;
const elLbTitle = document.getElementById("lb-title")!;
const elLbWrap = document.getElementById("lb-img-wrap")!;
const elLbImg = document.getElementById("lb-img") as HTMLImageElement;
const elLbToggle1to1 = document.getElementById("lb-toggle-1to1")!;
const elLbClose = document.getElementById("lb-close")!;

function applyHostContext(ctx: ReturnType<App["getHostContext"]> | undefined): void {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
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
  qualityTier: "lossless" | "thumb",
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

function getSlideDiffPct(s: SlideItem): number | null {
  if (baselineMode === "prev" && payload?.hasPrevBaseline) {
    return s.prevDiffRatioPct ?? null;
  }
  return s.diffRatioPct;
}

function getSlideChangeCategories(s: SlideItem): ChangeCategory[] {
  if (baselineMode === "prev" && payload?.hasPrevBaseline) {
    return s.prevChangeCategories ?? [];
  }
  return s.changeCategories;
}

function getLintIssuesForSlide(s: SlideItem): LintIssueItem[] {
  if (!payload || s.afterIndex === null) return [];
  return payload.lintIssues.filter((i) => i.slide_index === s.afterIndex && i.severity !== "info");
}

function formatLintRuleLabel(rule: string): string {
  const map: Record<string, string> = {
    SHAPE_OUT_OF_BOUNDS: "元素出界",
    TEXT_OCCLUDED: "文字被遮挡",
    SHAPE_TEXT_OVERLAP: "文本框重叠",
    TEXT_OVERFLOW_RISK: "文本溢出风险",
    FONT_TOO_SMALL: "字号过小",
    HIGH_TEXT_DENSITY: "文本偏密",
  };
  return map[rule] ?? rule;
}

function formatLintTooltip(issues: LintIssueItem[]): string {
  return issues
    .map((i) => {
      const sevLabel = i.severity === "error" ? "严重" : "警告";
      const ruleLabel = formatLintRuleLabel(i.rule);
      return `[${sevLabel}] ${ruleLabel}${i.shape_name ? ` (${i.shape_name})` : ""}: ${i.message}`;
    })
    .join("\n");
}

function renderLintDrawer(issues: LintIssueItem[]): void {
  elDetailLintPanel.innerHTML = "";
  if (!lintPanelOpen || issues.length === 0) {
    elDetailLintPanel.classList.add("hidden");
    return;
  }
  for (const iss of issues) {
    const row = document.createElement("div");
    row.className = `lint-item ${iss.severity === "error" ? "is-error" : "is-warn"}`;

    const sev = document.createElement("span");
    sev.className = "lint-sev";
    sev.textContent = iss.severity === "error" ? "严重" : "警告";

    const ruleEl = document.createElement("span");
    ruleEl.className = "lint-rule";
    ruleEl.textContent = formatLintRuleLabel(iss.rule);

    row.appendChild(sev);
    row.appendChild(ruleEl);

    if (iss.shape_name) {
      const shp = document.createElement("span");
      shp.className = "lint-shape";
      shp.textContent = iss.shape_name;
      row.appendChild(shp);
    }

    const msg = document.createElement("span");
    msg.className = "lint-msg";
    msg.textContent = iss.message;
    row.appendChild(msg);

    elDetailLintPanel.appendChild(row);
  }
  elDetailLintPanel.classList.remove("hidden");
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
  const targetIdx = getSlideTargetIndex(s);
  return payload.annotations.filter((a) => {
    if (a.slide_id !== null && s.slideId !== null) {
      return a.slide_id === s.slideId;
    }
    return a.slide_index === targetIdx;
  });
}

function getOpenAnnotations(): AnnotationItem[] {
  if (!payload) return [];
  return payload.annotations.filter((a) => a.status === "open");
}

function getAddressedAnnotations(): AnnotationItem[] {
  if (!payload) return [];
  return payload.annotations.filter((a) => a.status === "addressed");
}

function formatAnnotationLine(a: AnnotationItem, i: number): string {
  const shapeInfo = a.shape_name
    ? ` [${a.shape_name}${a.shape_id !== null ? ` #${a.shape_id}` : ""}]`
    : "";
  const coord =
    a.kind === "box"
      ? `box(${Math.round(a.x * 100)}%,${Math.round(a.y * 100)}%,${Math.round(a.w * 100)}%×${Math.round(a.h * 100)}%)`
      : `pt(${Math.round(a.x * 100)}%,${Math.round(a.y * 100)}%)`;
  return `${i + 1}. P${String(a.slide_index).padStart(2, "0")}${shapeInfo} @ ${coord}: ${a.note}`;
}

async function syncModelContextPills(): Promise<void> {
  const caps = app.getHostCapabilities();
  if (!caps?.updateModelContext) return;
  const hasDeck = Boolean(payload && payload.mode !== "empty" && payload.deckPath);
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
      ? ` | 元素: \`${a.shape_name}\`${a.shape_id !== null ? ` (shape_id=${a.shape_id})` : ""}`
      : "";
    const excerpt = a.text_preview ? ` | 原文: "${a.text_preview}"` : "";
    const coord =
      a.kind === "box"
        ? `box(x=${a.x.toFixed(3)}, y=${a.y.toFixed(3)}, w=${a.w.toFixed(3)}, h=${a.h.toFixed(3)})`
        : `point(x=${a.x.toFixed(3)}, y=${a.y.toFixed(3)})`;
    return `${idx + 1}. **[P${String(a.slide_index).padStart(2, "0")}]** (${coord}${shapeTag}${excerpt}) — ${a.note}`;
  });

  const msg = [
    `请根据以下 ${open.length} 条 PPT 审片批注修改 \`${payload.deckPath || payload.deckName}\`：`,
    "",
    ...lines,
  ].join("\n");

  await app.sendMessage({
    role: "user",
    content: [{ type: "text", text: msg }],
  });
}

async function acceptAllAddressedAnnotations(): Promise<void> {
  const addressed = getAddressedAnnotations();
  if (!addressed.length || !payload) return;
  const res = await app.callServerTool({
    name: "resolve_annotations",
    arguments: {
      deck_key: payload.deckKey,
      annotation_ids: addressed.map((a) => a.id),
      status: "resolved",
    },
  });
  const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
  if (sc.annotations && payload) {
    payload.annotations = sc.annotations;
    await syncModelContextPills();
    render();
  }
}

function updateTopbarControls(): void {
  const caps = app.getHostCapabilities();
  const hasDeck = Boolean(payload && payload.mode !== "empty");

  document.documentElement.style.setProperty(
    "--slide-aspect",
    String(payload?.aspectRatio || 1.7778),
  );

  for (const btn of elViewSwitch.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.getAttribute("data-view") === viewMode);
  }
  for (const btn of elColSwitch.querySelectorAll("button")) {
    btn.classList.toggle("active", Number(btn.getAttribute("data-cols")) === gridCols);
  }
  elContactGrid.style.setProperty("--grid-cols", String(gridCols));
  elRemovedGrid.style.setProperty("--grid-cols", String(gridCols));

  if (!payload || !hasDeck) {
    elDeckMeta.textContent = "选择演示文稿";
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
  elDeckMeta.textContent = `${payload.deckName} · ${totalSlots}页`;
  elDeckPicker.classList.toggle("hidden", !pickerOpen);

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
    elExtWarn.textContent = `⚠ 检测到磁盘 .pptx 存在外部修改（${payload.externalEdits.reason}），请确认后再同步或覆盖。`;
    elExtWarn.classList.remove("hidden");
  } else {
    elExtWarn.classList.add("hidden");
  }

  const missingFonts = Array.isArray(payload.missingFonts) ? payload.missingFonts : [];
  if (missingFonts.length > 0) {
    const shown = missingFonts.slice(0, 4).join("、");
    const extra = missingFonts.length > 4 ? ` 等 ${missingFonts.length} 项` : "";
    elFontWarn.textContent = `⚠ 本机缺少文稿字体（${shown}${extra}），渲染可能出现自动替字与折行漂移风险。`;
    elFontWarn.classList.remove("hidden");
  } else {
    elFontWarn.classList.add("hidden");
  }
}

function buildSlideCard(s: SlideItem): HTMLElement {
  const card = document.createElement("article");
  const changed = isSlideChangedInMode(s);
  card.className = `slide-card${s.status === "added" ? " is-added" : s.status === "removed" ? " is-removed" : changed ? " is-changed" : ""}`;

  const wrap = document.createElement("div");
  wrap.className = "thumb-wrap";

  const placeholder = document.createElement("span");
  placeholder.className = "thumb-placeholder";
  placeholder.textContent = `加载 ${s.id}…`;
  wrap.appendChild(placeholder);

  const img = document.createElement("img");
  img.alt = s.title;
  img.className = "hidden";
  wrap.appendChild(img);

  const tl = document.createElement("span");
  tl.className = "badge-tl";
  tl.textContent = s.id + (s.hidden ? " (隐藏)" : "");
  wrap.appendChild(tl);

  const diffPct = getSlideDiffPct(s);
  if (s.status === "added" || s.status === "removed" || s.moved || changed) {
    const tr = document.createElement("span");
    const cls =
      s.status === "added"
        ? "st-added"
        : s.status === "removed"
          ? "st-removed"
          : s.moved
            ? "st-moved"
            : "st-modified";
    tr.className = `badge-tr ${cls}`;
    const pctTag = diffPct !== null && diffPct > 0 ? ` ${diffPct.toFixed(1)}%` : "";
    tr.textContent =
      s.status === "added"
        ? "新增"
        : s.status === "removed"
          ? "已删"
          : (s.moved ? "调序" : "修改") + pctTag;
    wrap.appendChild(tr);
  }

  const slideAnns = getAnnotationsForSlide(s);
  const slideOpen = slideAnns.filter((a) => a.status === "open");
  const slideAddressed = slideAnns.filter((a) => a.status === "addressed");
  if (slideOpen.length > 0) {
    const bl = document.createElement("span");
    bl.className = "badge-bl";
    bl.textContent = `✎ ${slideOpen.length}`;
    wrap.appendChild(bl);
  }
  if (slideAddressed.length > 0) {
    const bl2 = document.createElement("span");
    bl2.className = slideOpen.length > 0 ? "badge-bl-stack" : "badge-bl is-addressed";
    bl2.textContent = `待验 ${slideAddressed.length}`;
    wrap.appendChild(bl2);
  }

  const foot = document.createElement("div");
  foot.className = "card-foot";
  const titleEl = document.createElement("span");
  titleEl.className = "card-title";
  titleEl.textContent = s.title;

  const footMeta = document.createElement("span");
  footMeta.className = "card-foot-meta";

  const slideLints = getLintIssuesForSlide(s);
  if (slideLints.length > 0) {
    const lintBadge = document.createElement("span");
    const hasErr = slideLints.some((i) => i.severity === "error");
    lintBadge.className = `lint-badge ${hasErr ? "is-error" : "is-warn"}`;
    lintBadge.textContent = `⚠ ${slideLints.length}`;
    lintBadge.title = formatLintTooltip(slideLints);
    footMeta.appendChild(lintBadge);
  }

  const cats = getSlideChangeCategories(s);
  const subEl = document.createElement("span");
  subEl.className = "card-sub";
  subEl.textContent = cats.length ? cats.join("/") : (s.section || "");
  footMeta.appendChild(subEl);

  foot.appendChild(titleEl);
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

function renderGridView(): void {
  renderSeq++;
  disposeActiveHeatmap();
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
        void fetchSlideImage(sIdx, ver, "thumb").then((res) => {
          const img = el.querySelector("img");
          const ph = el.querySelector(".thumb-placeholder");
          if (res && img) {
            img.src = res.uri;
            img.classList.remove("hidden");
            ph?.classList.add("hidden");
          } else if (ph) {
            ph.textContent = "无缩略图";
          }
        });
      }
    },
    { rootMargin: "160px" },
  );

  elContactGrid.innerHTML = "";
  elRemovedGrid.innerHTML = "";

  if (!payload || payload.mode === "empty" || payload.slides.length === 0) {
    elEmptyState.classList.remove("hidden");
    elRemovedSection.classList.add("hidden");
    return;
  }
  elEmptyState.classList.add("hidden");

  const active = getActiveSlides();
  if (active.length === 0) {
    elEmptyState.textContent = "当前过滤条件下无幻灯片。";
    elEmptyState.classList.remove("hidden");
  } else {
    for (const s of active) {
      elContactGrid.appendChild(buildSlideCard(s));
    }
  }

  const removed = getRemovedSlides();
  if (removed.length > 0 && !onlyChanged) {
    elRemovedSummary.textContent = `已删除页面 (${removed.length})`;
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
      const shapeTag = draft.shape_name
        ? `${draft.shape_name}${draft.shape_id !== null ? ` (#${draft.shape_id})` : ""}`
        : `自由坐标 (${Math.round(draft.x * 100)}%, ${Math.round(draft.y * 100)}%)`;
      elAnnDraftTarget.textContent = shapeTag;
      elAnnInput.value = "";
      elAnnInput.placeholder = "输入修改意见，回车保存到 annotations.json…";
      elAnnSave.textContent = "保存";
      elAnnTray.classList.remove("hidden");
      elAnnEditor.classList.remove("hidden");
      elAnnInput.focus();
    },
    onSelectAnnotation: (id) => {
      selectedAnnId = id;
      activeSvgLayer?.render();
    },
    onUpdateGeometry: (updated) => {
      if (!payload) return;
      void app
        .callServerTool({
          name: "save_annotation",
          arguments: {
            deck_key: payload.deckKey,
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
        })
        .then((res) => {
          const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
          if (sc.annotations && payload) {
            payload.annotations = sc.annotations;
            void syncModelContextPills();
            renderAnnotationTray(slide);
          }
        });
    },
  });

  activeSvgLayer.setState({
    shapes,
    annotations: getAnnotationsForSlide(slide),
    selectedId: selectedAnnId,
    annotating,
  });
}

function resetAnnEditor(): void {
  draftAnn = null;
  editingAnnId = null;
  editorMode = "create";
  rejectBaseNote = "";
  elAnnSave.textContent = "保存";
  elAnnInput.placeholder = "输入修改意见，回车保存到 annotations.json…";
  elAnnEditor.classList.add("hidden");
}

function renderAnnotationTray(slide: SlideItem): void {
  const anns = getAnnotationsForSlide(slide);
  elSlideAnnCount.textContent = String(anns.filter((a) => a.status !== "resolved").length);

  if (!annotating && anns.length === 0 && !draftAnn) {
    elAnnTray.classList.add("hidden");
    return;
  }
  elAnnTray.classList.remove("hidden");
  elAnnList.innerHTML = "";

  anns.forEach((a, idx) => {
    const row = document.createElement("div");
    row.className = `ann-item${a.status === "addressed" ? " addressed" : a.status === "resolved" ? " resolved" : ""}`;

    const left = document.createElement("div");
    left.className = "ann-item-left";

    const num = document.createElement("span");
    num.className = "ann-num";
    num.textContent = String(idx + 1);
    left.appendChild(num);

    if (a.status === "addressed" || a.status === "resolved") {
      const stChip = document.createElement("span");
      stChip.className = `ann-status-chip ${a.status === "addressed" ? "is-addressed" : "is-resolved"}`;
      stChip.textContent = a.status === "addressed" ? "已改·待验收" : "已解决";
      left.appendChild(stChip);
    }

    if (a.shape_name) {
      const stag = document.createElement("span");
      stag.className = "ann-shape-tag";
      stag.textContent = `${a.shape_name}${a.shape_id !== null ? ` #${a.shape_id}` : ""}`;
      stag.title = a.text_preview || a.shape_name;
      left.appendChild(stag);
    }

    const text = document.createElement("span");
    text.className = "ann-text";
    text.textContent = a.note;
    text.title = a.note;
    left.appendChild(text);

    const actions = document.createElement("div");
    actions.className = "topbar-group";

    const setStatus = (nextStatus: "open" | "resolved") => {
      if (!payload) return;
      void app
        .callServerTool({
          name: "resolve_annotations",
          arguments: {
            deck_key: payload.deckKey,
            annotation_ids: [a.id],
            status: nextStatus,
          },
        })
        .then((res) => {
          const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
          if (sc.annotations && payload) {
            payload.annotations = sc.annotations;
            updateTopbarControls();
            void syncModelContextPills();
            renderDetailStage(slide);
          }
        });
    };

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "icon-btn";
    editBtn.textContent = "改";
    editBtn.addEventListener("click", () => {
      editingAnnId = a.id;
      editorMode = "edit";
      rejectBaseNote = "";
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
      elAnnInput.placeholder = "输入修改意见，回车保存到 annotations.json…";
      elAnnSave.textContent = "保存";
      elAnnTray.classList.remove("hidden");
      elAnnEditor.classList.remove("hidden");
      elAnnInput.focus();
    });

    if (a.status === "open") {
      const acceptBtn = document.createElement("button");
      acceptBtn.type = "button";
      acceptBtn.className = "icon-btn";
      acceptBtn.textContent = "✓ 通过";
      acceptBtn.addEventListener("click", () => setStatus("resolved"));
      actions.appendChild(editBtn);
      actions.appendChild(acceptBtn);
    } else if (a.status === "addressed") {
      const acceptBtn = document.createElement("button");
      acceptBtn.type = "button";
      acceptBtn.className = "icon-btn accept";
      acceptBtn.textContent = "✓ 通过";
      acceptBtn.addEventListener("click", () => setStatus("resolved"));

      const rejectBtn = document.createElement("button");
      rejectBtn.type = "button";
      rejectBtn.className = "icon-btn";
      rejectBtn.textContent = "↺ 打回";
      rejectBtn.addEventListener("click", () => {
        editingAnnId = a.id;
        editorMode = "reject";
        rejectBaseNote = a.note;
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
        elAnnDraftTarget.textContent = `打回 · ${a.shape_name || `P${String(a.slide_index).padStart(2, "0")}`}`;
        elAnnInput.value = "";
        elAnnInput.placeholder = "可选：补充打回原因（直接回车保留原批注并打回）…";
        elAnnSave.textContent = "确认打回";
        elAnnTray.classList.remove("hidden");
        elAnnEditor.classList.remove("hidden");
        elAnnInput.focus();
      });

      actions.appendChild(acceptBtn);
      actions.appendChild(rejectBtn);
      actions.appendChild(editBtn);
    } else {
      const reopenBtn = document.createElement("button");
      reopenBtn.type = "button";
      reopenBtn.className = "icon-btn";
      reopenBtn.textContent = "↺ 重开";
      reopenBtn.addEventListener("click", () => setStatus("open"));
      actions.appendChild(reopenBtn);
    }

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "icon-btn";
    delBtn.textContent = "删";
    delBtn.addEventListener("click", () => {
      if (!payload) return;
      void app
        .callServerTool({
          name: "delete_annotation",
          arguments: { deck_key: payload.deckKey, annotation_id: a.id },
        })
        .then((res) => {
          const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
          if (sc.annotations && payload) {
            payload.annotations = sc.annotations;
            updateTopbarControls();
            void syncModelContextPills();
            renderDetailStage(slide);
          }
        });
    });

    actions.appendChild(delBtn);
    row.appendChild(left);
    row.appendChild(actions);
    elAnnList.appendChild(row);
  });
}

async function renderDetailStage(slide: SlideItem): Promise<void> {
  const seq = ++renderSeq;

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

  currentDetailShapes = slideShapes;
  disposeActiveHeatmap();
  elStageCard.innerHTML = "";
  activeSvgLayer = null;

  // Prefetch next/prev slides in lossless quality & shapes quietly
  const list = getDetailNavigationList();
  const pos = list.findIndex((x) => x.id === slide.id);
  if (pos >= 0) {
    const neighbors = [list[pos - 1], list[pos + 1]].filter(Boolean);
    for (const nb of neighbors) {
      if (nb.afterIndex !== null) {
        void fetchSlideImage(nb.afterIndex, "after", "lossless");
      } else {
        const nbBefore = getSlideBeforeIndex(nb);
        if (nbBefore !== null) void fetchSlideImage(nbBefore, bVer, "lossless");
      }
      void fetchSlideShapes(nb);
    }
  }

  const beforeUri = bRes?.uri ?? null;
  const afterUri = aRes?.uri ?? null;

  if (compareMode === "stack" || !beforeUri || !afterUri) {
    const stack = document.createElement("div");
    stack.className = "stack-grid";

    if (afterUri) {
      const fAfter = document.createElement("div");
      fAfter.className = "stage-frame";
      const img = document.createElement("img");
      img.src = afterUri;
      fAfter.appendChild(img);

      if (!isPreviewOnly) {
        const tag = document.createElement("span");
        tag.className = "stage-tag is-after";
        tag.textContent = "AFTER (最新版)";
        fAfter.appendChild(tag);
      }

      const actions = document.createElement("div");
      actions.className = "stage-actions";
      const zoomBtn = document.createElement("button");
      zoomBtn.type = "button";
      zoomBtn.className = "zoom-trigger";
      zoomBtn.textContent = "🔍 1:1";
      zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · After`, afterUri));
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
      tag.textContent = baselineMode === "prev" ? "BEFORE (上一轮)" : "BEFORE (初版)";
      fBefore.appendChild(tag);

      const actions = document.createElement("div");
      actions.className = "stage-actions";
      const zoomBtn = document.createElement("button");
      zoomBtn.type = "button";
      zoomBtn.className = "zoom-trigger";
      zoomBtn.textContent = "🔍 1:1";
      zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · Before`, beforeUri));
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
    img.src = flashShowBefore ? beforeUri : afterUri;
    frame.appendChild(img);

    const tag = document.createElement("span");
    tag.className = `stage-tag ${flashShowBefore ? "is-before" : "is-after"}`;
    tag.textContent = flashShowBefore ? "BEFORE (按 Space 切换)" : "AFTER (按 Space 切换)";
    frame.appendChild(tag);

    const actions = document.createElement("div");
    actions.className = "stage-actions";
    const flipBtn = document.createElement("button");
    flipBtn.type = "button";
    flipBtn.className = "zoom-trigger";
    flipBtn.textContent = "⇄ 闪切";
    flipBtn.addEventListener("click", () => {
      flashShowBefore = !flashShowBefore;
      void renderDetailStage(slide);
    });
    const zoomBtn = document.createElement("button");
    zoomBtn.type = "button";
    zoomBtn.className = "zoom-trigger";
    zoomBtn.textContent = "🔍 1:1";
    zoomBtn.addEventListener("click", () => openLightbox(`${slide.id}`, img.src));
    actions.appendChild(flipBtn);
    actions.appendChild(zoomBtn);
    frame.appendChild(actions);

    frame.addEventListener("click", (ev) => {
      if (annotating) return;
      if ((ev.target as Element).closest("button")) return;
      flashShowBefore = !flashShowBefore;
      void renderDetailStage(slide);
    });

    attachSvgOverlay(frame, slide, slideShapes);
    elStageCard.appendChild(frame);
  } else if (compareMode === "slider") {
    const frame = document.createElement("div");
    frame.className = "stage-frame";

    const imgAfter = document.createElement("img");
    imgAfter.src = afterUri;
    frame.appendChild(imgAfter);

    const wrapBefore = document.createElement("div");
    wrapBefore.className = "curtain-before-wrap";
    const imgBefore = document.createElement("img");
    imgBefore.src = beforeUri;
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
        handle.textContent = "⇄";
      } else {
        wrapBefore.style.clipPath = `inset(0 0 ${100 - curtainPct}% 0)`;
        divider.className = "curtain-divider-y";
        divider.style.top = `${curtainPct}%`;
        divider.style.left = "0";
        handle.textContent = "⇅";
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
    tag.textContent = "BEFORE / AFTER 卷帘";
    frame.appendChild(tag);

    const actions = document.createElement("div");
    actions.className = "stage-actions";
    const axisBtn = document.createElement("button");
    axisBtn.type = "button";
    axisBtn.className = "zoom-trigger";
    axisBtn.textContent = curtainAxis === "x" ? "⇄ 左右" : "⇅ 上下";
    axisBtn.addEventListener("click", () => {
      curtainAxis = curtainAxis === "x" ? "y" : "x";
      axisBtn.textContent = curtainAxis === "x" ? "⇄ 左右" : "⇅ 上下";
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
    tag.textContent = "实时像素差异热力图";
    frame.appendChild(tag);

    const actions = document.createElement("div");
    actions.className = "stage-actions";
    const zoomBtn = document.createElement("button");
    zoomBtn.type = "button";
    zoomBtn.className = "zoom-trigger";
    zoomBtn.textContent = "🔍 1:1";
    zoomBtn.addEventListener("click", () => openLightbox(`${slide.id} · Diff Heatmap`, canvas.toDataURL("image/png")));
    actions.appendChild(zoomBtn);
    frame.appendChild(actions);

    attachSvgOverlay(frame, slide, slideShapes);
    elStageCard.appendChild(frame);
    renderAnnotationTray(slide);

    const session = await createHeatmapRenderer(canvas, beforeUri, afterUri);
    if (!session || seq !== renderSeq || viewMode !== "detail") {
      session?.dispose();
      return;
    }
    activeHeatmap = session;
    activeHeatmap.render(heatmapTolerance, heatmapOpacity);
    elHmEngine.textContent = session.engine === "webgl2" ? "WebGL2 Shader" : "Canvas2D";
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

  elPrevSlide.disabled = idx <= 0;
  elNextSlide.disabled = idx >= list.length - 1;
  elDetailTitle.textContent = `${slide.id} · ${slide.title}`;

  const diffPct = getSlideDiffPct(slide);
  elDetailBadge.textContent =
    diffPct !== null ? `${slide.status} · ${diffPct.toFixed(2)}%` : slide.status;

  const cats = getSlideChangeCategories(slide);
  if (cats.length > 0) {
    elDetailCats.textContent = cats.join(" · ");
    elDetailCats.classList.remove("hidden");
  } else {
    elDetailCats.classList.add("hidden");
  }

  const slideLints = getLintIssuesForSlide(slide);
  if (slideLints.length > 0) {
    const hasErr = slideLints.some((i) => i.severity === "error");
    elDetailLint.textContent = `⚠ ${slideLints.length} 排版告警 ${lintPanelOpen ? "▴" : "▾"}`;
    elDetailLint.title = formatLintTooltip(slideLints);
    elDetailLint.setAttribute("aria-expanded", String(lintPanelOpen));
    elDetailLint.classList.toggle("is-error", hasErr);
    elDetailLint.classList.toggle("is-warn", !hasErr);
    elDetailLint.classList.remove("hidden");
    renderLintDrawer(slideLints);
  } else {
    lintPanelOpen = false;
    elDetailLint.setAttribute("aria-expanded", "false");
    elDetailLint.classList.add("hidden");
    elDetailLintPanel.classList.add("hidden");
  }

  elAnnotateBtn.classList.toggle("pin-active", annotating);
  for (const btn of elCmpSwitch.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.getAttribute("data-cmp") === compareMode);
  }
  elHmControls.classList.toggle("hidden", compareMode !== "heatmap");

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
  let note: string;
  if (editorMode === "reject") {
    note = rawInput ? `${rejectBaseNote} [打回: ${rawInput}]` : rejectBaseNote;
    if (!note) return;
  } else {
    if (!rawInput) return;
    note = rawInput;
  }
  const list = getDetailNavigationList();
  const slide = list.find((s) => s.id === selectedSlideId) || list[0];
  if (!slide) return;

  const res = await app.callServerTool({
    name: "save_annotation",
    arguments: {
      deck_key: payload.deckKey,
      annotation_id: editingAnnId,
      slide_index: getSlideTargetIndex(slide),
      slide_id: slide.slideId,
      status: "open",
      note,
      kind: draftAnn.kind,
      x: draftAnn.x,
      y: draftAnn.y,
      w: draftAnn.w,
      h: draftAnn.h,
      shape_id: draftAnn.shape_id,
      shape_name: draftAnn.shape_name,
      text_preview: draftAnn.text_preview,
    },
  });
  const sc = (res.structuredContent ?? {}) as { annotations?: AnnotationItem[] };
  if (sc.annotations && payload) {
    payload.annotations = sc.annotations;
  }
  resetAnnEditor();
  updateTopbarControls();
  await syncModelContextPills();
  renderDetailStage(slide);
}

// Wire static UI controls
elViewSwitch.addEventListener("click", (ev) => {
  const btn = (ev.target as Element).closest("button[data-view]");
  if (!btn) return;
  const nextView = btn.getAttribute("data-view") as "grid" | "detail";
  if (nextView !== viewMode) {
    resetAnnEditor();
    lintPanelOpen = false;
  }
  viewMode = nextView;
  if (viewMode === "detail" && !selectedSlideId) {
    const active = getActiveSlides();
    selectedSlideId = active[0]?.id ?? null;
  }
  render();
});

elColSwitch.addEventListener("click", (ev) => {
  const btn = (ev.target as Element).closest("button[data-cols]");
  if (!btn) return;
  gridCols = Number(btn.getAttribute("data-cols") || 2);
  updateTopbarControls();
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
      "当前目录未发现 .pptx（可直接在上方粘贴完整路径打开）",
    );
    renderDeckCandidateList(
      elRecentDeckList,
      Array.isArray(sc.recentDecks) ? sc.recentDecks : [],
      "暂无最近打开记录",
    );
  } catch (err) {
    elDeckPickerMsg.textContent = `获取文稿列表失败：${err instanceof Error ? err.message : String(err)}`;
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
  if (typeof incoming.revision === "number" && incoming.revision > currentRevision) {
    currentRevision = incoming.revision;
  }

  if (incoming.mode === "empty") {
    resetAnnEditor();
    lintPanelOpen = false;
    pickerOpen = true;
    viewMode = "grid";
    selectedSlideId = null;
    void refreshAvailableDecks();
  } else {
    pickerOpen = false;
    if (prevDeckKey && prevDeckKey === incoming.deckKey) {
      if (selectedSlideId && !incoming.slides.some((s) => s.id === selectedSlideId)) {
        resetAnnEditor();
        lintPanelOpen = false;
        selectedSlideId = incoming.slides[0]?.id ?? null;
      }
    } else {
      resetAnnEditor();
      lintPanelOpen = false;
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
  elDeckMeta.textContent = "正在加载演示文稿…";
  try {
    const res = await app.callServerTool({
      name: "load_deck",
      arguments: { pptx_path: cleaned },
    });
    const sc = (res.structuredContent ?? {}) as WorkbenchPayload | undefined;
    if (!sc || sc.mode === "empty") {
      elDeckPickerMsg.textContent = "未能加载该 .pptx，请检查路径是否存在。";
      elDeckPickerMsg.classList.remove("hidden");
      updateTopbarControls();
      return;
    }
    elDeckPathInput.value = "";
    applyIncomingPayload(sc);
  } catch (err) {
    elDeckPickerMsg.textContent = `打开失败：${err instanceof Error ? err.message : String(err)}`;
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
  lintPanelOpen = false;
  viewMode = "grid";
  render();
});

elDetailLint.addEventListener("click", () => {
  const list = getDetailNavigationList();
  const slide = list.find((s) => s.id === selectedSlideId);
  if (!slide) return;
  const slideLints = getLintIssuesForSlide(slide);
  if (slideLints.length === 0) return;
  lintPanelOpen = !lintPanelOpen;
  elDetailLint.textContent = `⚠ ${slideLints.length} 排版告警 ${lintPanelOpen ? "▴" : "▾"}`;
  elDetailLint.setAttribute("aria-expanded", String(lintPanelOpen));
  renderLintDrawer(slideLints);
});

elPrevSlide.addEventListener("click", () => {
  const list = getDetailNavigationList();
  const idx = list.findIndex((s) => s.id === selectedSlideId);
  if (idx > 0) {
    resetAnnEditor();
    lintPanelOpen = false;
    selectedSlideId = list[idx - 1].id;
    renderDetailView();
  }
});

elNextSlide.addEventListener("click", () => {
  const list = getDetailNavigationList();
  const idx = list.findIndex((s) => s.id === selectedSlideId);
  if (idx >= 0 && idx < list.length - 1) {
    resetAnnEditor();
    lintPanelOpen = false;
    selectedSlideId = list[idx + 1].id;
    renderDetailView();
  }
});

elAnnotateBtn.addEventListener("click", () => {
  annotating = !annotating;
  elAnnotateBtn.classList.toggle("pin-active", annotating);
  const list = getDetailNavigationList();
  const slide = list.find((s) => s.id === selectedSlideId);
  if (slide && activeSvgLayer) {
    activeSvgLayer.setState({
      shapes: currentDetailShapes,
      annotations: getAnnotationsForSlide(slide),
      selectedId: selectedAnnId,
      annotating,
    });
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

elAnnSave.addEventListener("click", () => {
  void saveDraftOrEdit();
});

elAnnCancel.addEventListener("click", () => {
  resetAnnEditor();
});

elAnnInput.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    void saveDraftOrEdit();
  } else if (ev.key === "Escape") {
    resetAnnEditor();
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
  if (document.activeElement === elAnnInput) return;
  if (ev.key === "Escape") {
    elLightbox.classList.remove("open");
    return;
  }
  if (viewMode !== "detail") return;
  if (ev.key === "ArrowLeft") elPrevSlide.click();
  else if (ev.key === "ArrowRight") elNextSlide.click();
  else if (ev.key === " " && compareMode === "flash") {
    ev.preventDefault();
    flashShowBefore = !flashShowBefore;
    renderDetailView();
  }
});

// Register MCP App handlers BEFORE connect()
app.ontoolinput = () => {
  elDeckMeta.textContent = "正在渲染与对齐演示文稿…";
};

app.ontoolcancelled = () => {
  elDeckMeta.textContent = "已取消当前操作";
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
  await app.connect();
  applyHostContext(app.getHostContext());
  updateTopbarControls();
  setTimeout(() => {
    startLiveSyncLoop();
  }, 150);
}

void init();
