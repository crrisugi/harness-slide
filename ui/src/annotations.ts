import type { AnnotationItem, ShapeHit } from "./types";

const SVG_NS = "http://www.w3.org/2000/svg";

export interface DraftAnnotationPayload {
  kind: "point" | "box";
  x: number;
  y: number;
  w: number;
  h: number;
  shape_id: number | null;
  shape_name: string;
  text_preview: string;
}

export interface AnnotationOverlayCallbacks {
  onCreateDraft: (draft: DraftAnnotationPayload) => void;
  onSelectAnnotation: (id: string) => void;
  onUpdateGeometry: (item: AnnotationItem) => void;
}

export function findHitShapeAt(shapes: ShapeHit[], nx: number, ny: number): ShapeHit | null {
  const hits = shapes.filter(
    (s) => s.w > 0 && s.h > 0 && nx >= s.x && nx <= s.x + s.w && ny >= s.y && ny <= s.y + s.h,
  );
  if (!hits.length) return null;
  hits.sort((a, b) => {
    if (b.z !== a.z) return b.z - a.z;
    return a.w * a.h - b.w * b.h;
  });
  return hits[0];
}

export function findBestOverlappingShape(
  shapes: ShapeHit[],
  rx: number,
  ry: number,
  rw: number,
  rh: number,
): ShapeHit | null {
  let best: ShapeHit | null = null;
  let bestScore = 0;
  for (const s of shapes) {
    const x0 = Math.max(rx, s.x);
    const y0 = Math.max(ry, s.y);
    const x1 = Math.min(rx + rw, s.x + s.w);
    const y1 = Math.min(ry + rh, s.y + s.h);
    if (x1 <= x0 || y1 <= y0) continue;
    const inter = (x1 - x0) * (y1 - y0);
    const union = rw * rh + s.w * s.h - inter;
    const score = union > 0 ? inter / union : 0;
    if (score > bestScore) {
      bestScore = score;
      best = s;
    }
  }
  return bestScore >= 0.05 ? best : null;
}

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v));
}

export class AnnotationSvgLayer {
  private svg: SVGSVGElement;
  private tooltip: HTMLElement;
  private shapes: ShapeHit[] = [];
  private annotations: AnnotationItem[] = [];
  private previewResolved: AnnotationItem | null = null;
  private selectedId: string | null = null;
  private annotating = false;
  private callbacks: AnnotationOverlayCallbacks;

  private hoveredShape: ShapeHit | null = null;
  private dragMode:
    | { type: "create"; startX: number; startY: number; curX: number; curY: number; active: boolean }
    | { type: "move"; ann: AnnotationItem; offsetX: number; offsetY: number }
    | { type: "resize"; ann: AnnotationItem; corner: "nw" | "ne" | "sw" | "se" }
    | null = null;

  constructor(svg: SVGSVGElement, tooltip: HTMLElement, callbacks: AnnotationOverlayCallbacks) {
    this.svg = svg;
    this.tooltip = tooltip;
    this.callbacks = callbacks;
    this.bindEvents();
  }

  setState(opts: {
    shapes: ShapeHit[];
    annotations: AnnotationItem[];
    previewResolved?: AnnotationItem | null;
    selectedId: string | null;
    annotating: boolean;
  }): void {
    this.shapes = opts.shapes;
    this.annotations = opts.annotations;
    this.previewResolved = opts.previewResolved ?? null;
    this.selectedId = opts.selectedId;
    this.annotating = opts.annotating;
    if (!this.annotating) {
      this.hoveredShape = null;
      this.tooltip.classList.add("hidden");
    }
    this.render();
  }

  private toNorm(ev: PointerEvent): { x: number; y: number } {
    const rect = this.svg.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return { x: 0.5, y: 0.5 };
    return {
      x: clamp01((ev.clientX - rect.left) / rect.width),
      y: clamp01((ev.clientY - rect.top) / rect.height),
    };
  }

  private bindEvents(): void {
    this.svg.addEventListener("pointermove", (ev) => {
      const pt = this.toNorm(ev);
      if (this.dragMode) {
        if (this.dragMode.type === "create") {
          this.dragMode.curX = pt.x;
          this.dragMode.curY = pt.y;
          const rect = this.svg.getBoundingClientRect();
          const dxPx = Math.abs(pt.x - this.dragMode.startX) * rect.width;
          const dyPx = Math.abs(pt.y - this.dragMode.startY) * rect.height;
          if (dxPx > 8 || dyPx > 8) this.dragMode.active = true;
          this.render();
        } else if (this.dragMode.type === "move") {
          const ann = this.dragMode.ann;
          if (ann.kind === "point") {
            ann.x = clamp01(pt.x - this.dragMode.offsetX);
            ann.y = clamp01(pt.y - this.dragMode.offsetY);
          } else {
            ann.x = clamp01(Math.min(1 - ann.w, pt.x - this.dragMode.offsetX));
            ann.y = clamp01(Math.min(1 - ann.h, pt.y - this.dragMode.offsetY));
          }
          this.render();
        } else if (this.dragMode.type === "resize") {
          const ann = this.dragMode.ann;
          const right = ann.x + ann.w;
          const bottom = ann.y + ann.h;
          const minSize = 0.025;
          if (this.dragMode.corner === "nw") {
            ann.x = Math.min(pt.x, right - minSize);
            ann.y = Math.min(pt.y, bottom - minSize);
            ann.w = right - ann.x;
            ann.h = bottom - ann.y;
          } else if (this.dragMode.corner === "ne") {
            ann.y = Math.min(pt.y, bottom - minSize);
            ann.w = Math.max(minSize, pt.x - ann.x);
            ann.h = bottom - ann.y;
          } else if (this.dragMode.corner === "sw") {
            ann.x = Math.min(pt.x, right - minSize);
            ann.w = right - ann.x;
            ann.h = Math.max(minSize, pt.y - ann.y);
          } else {
            ann.w = Math.max(minSize, pt.x - ann.x);
            ann.h = Math.max(minSize, pt.y - ann.y);
          }
          this.render();
        }
        return;
      }

      if (!this.annotating) return;
      const hit = findHitShapeAt(this.shapes, pt.x, pt.y);
      if (hit !== this.hoveredShape) {
        this.hoveredShape = hit;
        this.render();
      }
      if (hit) {
        const label = `${hit.name}${hit.id !== null ? ` (#${hit.id})` : ""}${hit.text ? ` · ${hit.text}` : ""}`;
        this.tooltip.textContent = label;
        this.tooltip.classList.remove("hidden");
      } else {
        this.tooltip.classList.add("hidden");
      }
    });

    this.svg.addEventListener("pointerleave", () => {
      if (!this.dragMode) {
        this.hoveredShape = null;
        this.tooltip.classList.add("hidden");
        this.render();
      }
    });

    this.svg.addEventListener("pointerdown", (ev) => {
      const target = ev.target as Element | null;
      const handleCorner = target?.getAttribute("data-resize") as "nw" | "ne" | "sw" | "se" | null;
      const annId = target?.getAttribute("data-ann-id");
      const pt = this.toNorm(ev);

      if (handleCorner && annId) {
        const found = this.annotations.find((a) => a.id === annId);
        if (found && found.kind === "box") {
          ev.stopPropagation();
          this.svg.setPointerCapture(ev.pointerId);
          this.dragMode = { type: "resize", ann: { ...found }, corner: handleCorner };
          this.callbacks.onSelectAnnotation(annId);
          return;
        }
      }

      if (annId) {
        const found = this.annotations.find((a) => a.id === annId);
        if (found) {
          ev.stopPropagation();
          this.svg.setPointerCapture(ev.pointerId);
          this.dragMode = {
            type: "move",
            ann: { ...found },
            offsetX: pt.x - found.x,
            offsetY: pt.y - found.y,
          };
          this.callbacks.onSelectAnnotation(annId);
          return;
        }
      }

      if (!this.annotating) return;
      ev.stopPropagation();
      this.svg.setPointerCapture(ev.pointerId);
      this.dragMode = {
        type: "create",
        startX: pt.x,
        startY: pt.y,
        curX: pt.x,
        curY: pt.y,
        active: false,
      };
    });

    this.svg.addEventListener("pointerup", (ev) => {
      if (!this.dragMode) return;
      const mode = this.dragMode;
      this.dragMode = null;
      try {
        this.svg.releasePointerCapture(ev.pointerId);
      } catch {
        // ignore
      }

      if (mode.type === "create") {
        if (mode.active) {
          const x = Math.min(mode.startX, mode.curX);
          const y = Math.min(mode.startY, mode.curY);
          const w = Math.max(0.015, Math.abs(mode.curX - mode.startX));
          const h = Math.max(0.015, Math.abs(mode.curY - mode.startY));
          const matched = findBestOverlappingShape(this.shapes, x, y, w, h);
          this.callbacks.onCreateDraft({
            kind: "box",
            x,
            y,
            w,
            h,
            shape_id: matched ? matched.id : null,
            shape_name: matched ? matched.name : "",
            text_preview: matched ? matched.text : "",
          });
        } else {
          const hit = findHitShapeAt(this.shapes, mode.startX, mode.startY);
          this.callbacks.onCreateDraft({
            kind: "point",
            x: mode.startX,
            y: mode.startY,
            w: 0,
            h: 0,
            shape_id: hit ? hit.id : null,
            shape_name: hit ? hit.name : "",
            text_preview: hit ? hit.text : "",
          });
        }
        this.render();
      } else if (mode.type === "move" || mode.type === "resize") {
        const hit =
          mode.ann.kind === "point"
            ? findHitShapeAt(this.shapes, mode.ann.x, mode.ann.y)
            : findBestOverlappingShape(this.shapes, mode.ann.x, mode.ann.y, mode.ann.w, mode.ann.h);
        if (hit) {
          mode.ann.shape_id = hit.id;
          mode.ann.shape_name = hit.name;
          mode.ann.text_preview = hit.text;
        } else {
          mode.ann.shape_id = null;
          mode.ann.shape_name = "";
          mode.ann.text_preview = "";
        }
        this.callbacks.onUpdateGeometry(mode.ann);
      }
    });
  }

  private el<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>): SVGElementTagNameMap[K] {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
    return node;
  }

  render(): void {
    this.svg.innerHTML = "";
    this.svg.classList.toggle("annotating", this.annotating);

    // 1. Hovered OOXML shape smart-snap highlight
    if (this.annotating && this.hoveredShape) {
      const s = this.hoveredShape;
      this.svg.appendChild(
        this.el("rect", {
          x: s.x * 1000,
          y: s.y * 1000,
          width: Math.max(4, s.w * 1000),
          height: Math.max(4, s.h * 1000),
          rx: 4,
          class: "svg-snap-box",
        }),
      );
    }

    // 2. Active rubber-band drag box
    if (this.dragMode && this.dragMode.type === "create" && this.dragMode.active) {
      const x = Math.min(this.dragMode.startX, this.dragMode.curX) * 1000;
      const y = Math.min(this.dragMode.startY, this.dragMode.curY) * 1000;
      const w = Math.abs(this.dragMode.curX - this.dragMode.startX) * 1000;
      const h = Math.abs(this.dragMode.curY - this.dragMode.startY) * 1000;
      this.svg.appendChild(
        this.el("rect", {
          x,
          y,
          width: Math.max(2, w),
          height: Math.max(2, h),
          rx: 3,
          class: "svg-draft-box",
        }),
      );
    }

    // 3. Existing annotations (merge any active drag preview)
    const activeMoved = this.dragMode && (this.dragMode.type === "move" || this.dragMode.type === "resize")
      ? this.dragMode.ann
      : null;

    this.annotations.forEach((rawAnn, idx) => {
      const ann = activeMoved && activeMoved.id === rawAnn.id ? activeMoved : rawAnn;
      const isSelected = ann.id === this.selectedId;
      const isAddressed = ann.status === "addressed";
      const isResolved = ann.status === "resolved";
      const clsSuffix = `${isSelected ? " selected" : ""}${isAddressed ? " addressed" : ""}${isResolved ? " resolved" : ""}`;

      if (ann.kind === "box") {
        const bx = ann.x * 1000;
        const by = ann.y * 1000;
        const bw = Math.max(12, ann.w * 1000);
        const bh = Math.max(12, ann.h * 1000);
        this.svg.appendChild(
          this.el("rect", {
            x: bx,
            y: by,
            width: bw,
            height: bh,
            rx: 4,
            class: `svg-ann-box${clsSuffix}`,
            "data-ann-id": ann.id,
          }),
        );
        // Badge at top-left corner of box
        const badgeG = this.el("g", { "data-ann-id": ann.id, class: "svg-ann-handle" });
        badgeG.appendChild(
          this.el("circle", {
            cx: bx,
            cy: by,
            r: 13,
            class: `svg-pin-circle${clsSuffix}`,
            "data-ann-id": ann.id,
          }),
        );
        const txt = this.el("text", {
          x: bx,
          y: by + 4,
          "text-anchor": "middle",
          class: "svg-pin-label",
          "data-ann-id": ann.id,
        });
        txt.textContent = String(idx + 1);
        badgeG.appendChild(txt);
        this.svg.appendChild(badgeG);

        // Corner resize handles
        const corners: Array<["nw" | "ne" | "sw" | "se", number, number]> = [
          ["nw", bx, by],
          ["ne", bx + bw, by],
          ["sw", bx, by + bh],
          ["se", bx + bw, by + bh],
        ];
        for (const [c, cx, cy] of corners) {
          if (c === "nw") continue; // nw holds the numbered badge
          this.svg.appendChild(
            this.el("rect", {
              x: cx - 5,
              y: cy - 5,
              width: 10,
              height: 10,
              rx: 2,
              class: `svg-resize-handle${clsSuffix}`,
              "data-ann-id": ann.id,
              "data-resize": c,
            }),
          );
        }
      } else {
        const cx = ann.x * 1000;
        const cy = ann.y * 1000;
        const g = this.el("g", { "data-ann-id": ann.id, class: "svg-ann-handle" });
        g.appendChild(
          this.el("circle", {
            cx,
            cy,
            r: 15,
            class: `svg-pin-circle${clsSuffix}`,
            "data-ann-id": ann.id,
          }),
        );
        const txt = this.el("text", {
          x: cx,
          y: cy + 4.5,
          "text-anchor": "middle",
          class: "svg-pin-label",
          "data-ann-id": ann.id,
        });
        txt.textContent = String(idx + 1);
        g.appendChild(txt);
        this.svg.appendChild(g);
      }
    });

    // 4. Optional read-only ghost preview for a single resolved annotation
    if (this.previewResolved) {
      const ann = this.previewResolved;
      if (ann.kind === "box") {
        const bx = ann.x * 1000;
        const by = ann.y * 1000;
        const bw = Math.max(12, ann.w * 1000);
        const bh = Math.max(12, ann.h * 1000);
        this.svg.appendChild(
          this.el("rect", {
            x: bx,
            y: by,
            width: bw,
            height: bh,
            rx: 4,
            class: "svg-ann-box resolved-preview",
          }),
        );
        const badgeG = this.el("g", { class: "svg-resolved-preview" });
        badgeG.appendChild(
          this.el("circle", {
            cx: bx,
            cy: by,
            r: 12,
            class: "svg-pin-circle resolved-preview",
          }),
        );
        const txt = this.el("text", {
          x: bx,
          y: by + 4,
          "text-anchor": "middle",
          class: "svg-pin-label",
        });
        txt.textContent = "✓";
        badgeG.appendChild(txt);
        this.svg.appendChild(badgeG);
      } else {
        const cx = ann.x * 1000;
        const cy = ann.y * 1000;
        const g = this.el("g", { class: "svg-resolved-preview" });
        g.appendChild(
          this.el("circle", {
            cx,
            cy,
            r: 13,
            class: "svg-pin-circle resolved-preview",
          }),
        );
        const txt = this.el("text", {
          x: cx,
          y: cy + 4,
          "text-anchor": "middle",
          class: "svg-pin-label",
        });
        txt.textContent = "✓";
        g.appendChild(txt);
        this.svg.appendChild(g);
      }
    }
  }
}
