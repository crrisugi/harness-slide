export type ShapeKind = "text" | "placeholder" | "table" | "chart" | "picture" | "shape";
export type ChangeCategory = "moved" | "resized" | "text_edited" | "style_changed" | "added" | "removed";
export type AnnotationStatus = "open" | "addressed" | "resolved";
export type CompareMode = "stack" | "flash" | "slider" | "heatmap";

export interface DeckCandidate {
  deckName: string;
  deckPath: string;
  updatedAt?: string;
}

export interface AvailableDecksResponse {
  recentDecks: DeckCandidate[];
  workspaceDecks: DeckCandidate[];
  scannedRoots: string[];
}

export interface ShapeHit {
  id: number | null;
  name: string;
  kind: ShapeKind;
  z: number;
  x: number;
  y: number;
  w: number;
  h: number;
  text: string;
}

export interface DiffBBox {
  x: number;
  y: number;
  w: number;
  h: number;
  area_pct: number;
}

export interface ShapeChange {
  shape_id: number | null;
  shape_name: string;
  kind: string;
  categories: ChangeCategory[];
  before_bbox_norm: [number, number, number, number] | null;
  after_bbox_norm: [number, number, number, number] | null;
  before_text: string;
  after_text: string;
}

export interface SourceMapping {
  function_name: string;
  line_start: number;
  line_end: number;
  script_path: string;
}

export interface SlideItem {
  id: string;
  status: "unchanged" | "modified" | "added" | "removed";
  changed: boolean;
  moved: boolean;
  beforeIndex: number | null;
  afterIndex: number | null;
  slideId: number | null;
  hidden: boolean;
  title: string;
  section: string;
  kicker: string;
  charDelta: number;
  diffRatioPct: number | null;
  diffBboxes: DiffBBox[];
  changeCategories: ChangeCategory[];
  shapeChanges: ShapeChange[];
  shapes: ShapeHit[];
  sourceMapping: SourceMapping | null;
  hasBeforeImg: boolean;
  hasAfterImg: boolean;
  hasPrevImg: boolean;
  prevIndex?: number | null;
  prevChanged?: boolean;
  prevDiffRatioPct?: number | null;
  prevDiffBboxes?: DiffBBox[];
  prevChangeCategories?: ChangeCategory[];
}

export interface AnnotationItem {
  id: string;
  slide_index: number;
  slide_id: number | null;
  status: AnnotationStatus;
  note: string;
  kind: "point" | "box";
  x: number;
  y: number;
  w: number;
  h: number;
  shape_id: number | null;
  shape_name: string;
  text_preview: string;
  created_at: string;
  updated_at: string;
}

export interface LintIssueItem {
  rule: string;
  severity: "error" | "warning" | "info";
  slide_index: number;
  message: string;
  shape_name: string;
}

export interface ExternalEditReport {
  detected: boolean;
  reason: string;
  expected_slide_count: number;
  actual_slide_count: number;
}

export interface WorkbenchPayload {
  schemaVersion: string;
  mode: "preview" | "diff" | "empty";
  deckKey: string;
  stateDir: string;
  deckName: string;
  deckPath: string;
  aspectRatio: number;
  hasPrevBaseline: boolean;
  publishCount: number;
  summary: {
    unchanged: number;
    modified: number;
    added: number;
    removed: number;
    moved: number;
    changed_total: number;
  };
  lintIssues: LintIssueItem[];
  annotations: AnnotationItem[];
  externalEdits: ExternalEditReport | null;
  missingFonts?: string[];
  slides: SlideItem[];
}
