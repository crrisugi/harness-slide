"""Cross-version slide sequence alignment and reading-order text diffing."""

from __future__ import annotations

import difflib
import re
from typing import Iterable

from harness_slide.models import DeckSnapshot, SlideAlignment, SlideSnapshot, TextDiffItem

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u4e00-\u9fff]")


def _tokenize(text: str) -> list[str]:
    """Tokenize mixed CJK/Latin text into words and CJK unigrams+bigrams."""
    if not text:
        return []
    raw = _TOKEN_RE.findall(text.lower())
    tokens: list[str] = []
    for idx, tok in enumerate(raw):
        tokens.append(tok)
        # Add CJK bigrams for stronger structural discrimination
        if len(tok) == 1 and "\u4e00" <= tok <= "\u9fff" and idx + 1 < len(raw):
            nxt = raw[idx + 1]
            if len(nxt) == 1 and "\u4e00" <= nxt <= "\u9fff":
                tokens.append(tok + nxt)
    return tokens


def _jaccard(tokens_a: Iterable[str], tokens_b: Iterable[str]) -> float:
    sa = set(tokens_a)
    sb = set(tokens_b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _seq_sim(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def slide_similarity(before: SlideSnapshot, after: SlideSnapshot) -> float:
    """Compute composite content similarity in [0.0, 1.0] between two slides."""
    title_a = before.title if before.title != f"Slide {before.index}" else ""
    title_b = after.title if after.title != f"Slide {after.index}" else ""
    body_a = before.full_text
    body_b = after.full_text
    notes_a = before.notes
    notes_b = after.notes

    if not body_a and not body_b and not notes_a and not notes_b:
        # Pure-image or blank slides: compare image/shape counts conservatively
        if before.image_count == after.image_count and before.shape_count == after.shape_count:
            return 0.85
        return 0.20

    weights: list[tuple[float, float]] = []
    if title_a or title_b:
        weights.append((0.55, _seq_sim(title_a, title_b)))
    if body_a or body_b:
        weights.append((0.35, _jaccard(_tokenize(body_a), _tokenize(body_b))))
    if notes_a or notes_b:
        weights.append((0.10, _jaccard(_tokenize(notes_a), _tokenize(notes_b))))

    total_w = sum(w for w, _ in weights)
    if total_w <= 0:
        return 0.0
    return sum(w * s for w, s in weights) / total_w


def _inline_token_diff(before_text: str, after_text: str) -> list[dict[str, str]]:
    """Compute fine-grained inline diff ops for machine-readable JSON output."""
    tok_re = re.compile(r"\s+|[A-Za-z0-9_]+|[\u4e00-\u9fff]|[^\sA-Za-z0-9_\u4e00-\u9fff]")
    a_toks = tok_re.findall(before_text)
    b_toks = tok_re.findall(after_text)
    sm = difflib.SequenceMatcher(None, a_toks, b_toks)
    ops: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            ops.append({"op": "equal", "text": "".join(a_toks[i1:i2])})
        elif tag == "delete":
            ops.append({"op": "delete", "text": "".join(a_toks[i1:i2])})
        elif tag == "insert":
            ops.append({"op": "insert", "text": "".join(b_toks[j1:j2])})
        elif tag == "replace":
            ops.append({"op": "delete", "text": "".join(a_toks[i1:i2])})
            ops.append({"op": "insert", "text": "".join(b_toks[j1:j2])})
    return ops


def compute_text_diffs(
    before: SlideSnapshot | None,
    after: SlideSnapshot | None,
) -> tuple[list[TextDiffItem], bool, bool]:
    """Compute structured reading-order block diffs and notes change flag."""
    if before is None and after is None:
        return [], False, False
    if before is None and after is not None:
        items = [
            TextDiffItem(status="added", kind=b.kind, after_text=b.text)
            for b in after.content_blocks
        ]
        notes_changed = bool(after.notes)
        if after.notes:
            items.append(TextDiffItem(status="added", kind="note", after_text=after.notes))
        return items, bool(after.content_blocks), notes_changed
    if before is not None and after is None:
        items = [
            TextDiffItem(status="removed", kind=b.kind, before_text=b.text)
            for b in before.content_blocks
        ]
        notes_changed = bool(before.notes)
        if before.notes:
            items.append(TextDiffItem(status="removed", kind="note", before_text=before.notes))
        return items, bool(before.content_blocks), notes_changed

    assert before is not None and after is not None
    b_texts = [b.text for b in before.content_blocks]
    a_texts = [b.text for b in after.content_blocks]
    sm = difflib.SequenceMatcher(None, b_texts, a_texts)

    items: list[TextDiffItem] = []
    text_changed = False
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for bi, ai in zip(range(i1, i2), range(j1, j2)):
                items.append(
                    TextDiffItem(
                        status="equal",
                        kind=after.content_blocks[ai].kind,
                        before_text=before.content_blocks[bi].text,
                        after_text=after.content_blocks[ai].text,
                    )
                )
        elif tag == "delete":
            text_changed = True
            for bi in range(i1, i2):
                items.append(
                    TextDiffItem(
                        status="removed",
                        kind=before.content_blocks[bi].kind,
                        before_text=before.content_blocks[bi].text,
                    )
                )
        elif tag == "insert":
            text_changed = True
            for ai in range(j1, j2):
                items.append(
                    TextDiffItem(
                        status="added",
                        kind=after.content_blocks[ai].kind,
                        after_text=after.content_blocks[ai].text,
                    )
                )
        elif tag == "replace":
            text_changed = True
            pair_count = min(i2 - i1, j2 - j1)
            for k in range(pair_count):
                b_blk = before.content_blocks[i1 + k]
                a_blk = after.content_blocks[j1 + k]
                items.append(
                    TextDiffItem(
                        status="modified",
                        kind=a_blk.kind,
                        before_text=b_blk.text,
                        after_text=a_blk.text,
                        inline_ops=_inline_token_diff(b_blk.text, a_blk.text),
                    )
                )
            for bi in range(i1 + pair_count, i2):
                items.append(
                    TextDiffItem(
                        status="removed",
                        kind=before.content_blocks[bi].kind,
                        before_text=before.content_blocks[bi].text,
                    )
                )
            for ai in range(j1 + pair_count, j2):
                items.append(
                    TextDiffItem(
                        status="added",
                        kind=after.content_blocks[ai].kind,
                        after_text=after.content_blocks[ai].text,
                    )
                )

    notes_changed = before.notes != after.notes
    if notes_changed:
        if before.notes and after.notes:
            items.append(
                TextDiffItem(
                    status="modified",
                    kind="note",
                    before_text=before.notes,
                    after_text=after.notes,
                    inline_ops=_inline_token_diff(before.notes, after.notes),
                )
            )
        elif after.notes:
            items.append(TextDiffItem(status="added", kind="note", after_text=after.notes))
        else:
            items.append(TextDiffItem(status="removed", kind="note", before_text=before.notes))

    return items, text_changed, notes_changed


def _needleman_wunsch_align(
    before_slides: list[SlideSnapshot],
    after_slides: list[SlideSnapshot],
    sim_matrix: list[list[float]],
    min_pair_sim: float = 0.35,
    gap_penalty: float = 0.25,
) -> list[tuple[int | None, int | None, float]]:
    """Sequence alignment maximizing similarity while penalizing mismatches below min_pair_sim."""
    m = len(before_slides)
    n = len(after_slides)
    dp = [[0.0] * (n + 1) for _ in range(m + 1)]
    bt = [[0] * (n + 1) for _ in range(m + 1)]  # 1: diag, 2: up (del), 3: left (ins)

    for i in range(1, m + 1):
        dp[i][0] = dp[i - 1][0] - gap_penalty
        bt[i][0] = 2
    for j in range(1, n + 1):
        dp[0][j] = dp[0][j - 1] - gap_penalty
        bt[0][j] = 3

    for i in range(1, m + 1):
        for j in range(1, n + 1):
            sim = sim_matrix[i - 1][j - 1]
            # Reward valid pairings, heavily discourage low-similarity forced pairings
            pair_gain = sim if sim >= min_pair_sim else -1.0
            diag = dp[i - 1][j - 1] + pair_gain
            up = dp[i - 1][j] - gap_penalty
            left = dp[i][j - 1] - gap_penalty

            if diag >= up and diag >= left:
                dp[i][j] = diag
                bt[i][j] = 1
            elif up >= left:
                dp[i][j] = up
                bt[i][j] = 2
            else:
                dp[i][j] = left
                bt[i][j] = 3

    # Backtrack
    pairs: list[tuple[int | None, int | None, float]] = []
    i, j = m, n
    while i > 0 or j > 0:
        move = bt[i][j]
        if move == 1:
            sim = sim_matrix[i - 1][j - 1]
            if sim >= min_pair_sim:
                pairs.append((i - 1, j - 1, sim))
            else:
                pairs.append((i - 1, None, 0.0))
                pairs.append((None, j - 1, 0.0))
            i -= 1
            j -= 1
        elif move == 2:
            pairs.append((i - 1, None, 0.0))
            i -= 1
        else:
            pairs.append((None, j - 1, 0.0))
            j -= 1

    pairs.reverse()
    return pairs


def align_decks(
    before: DeckSnapshot,
    after: DeckSnapshot,
    min_pair_sim: float = 0.35,
    move_sim_threshold: float = 0.65,
) -> list[SlideAlignment]:
    """Align slides across two arbitrary .pptx versions (handles inserts, deletes, reorders, regenerations)."""
    b_slides = before.slides
    a_slides = after.slides
    m, n = len(b_slides), len(a_slides)

    # Check if slide_ids are meaningfully preserved (same-source edit rather than fresh Presentation())
    b_by_id = {s.slide_id: idx for idx, s in enumerate(b_slides)}
    id_matches = [
        (b_by_id[s.slide_id], a_idx)
        for a_idx, s in enumerate(a_slides)
        if s.slide_id in b_by_id
    ]
    # Verify slide_id stability: require high content agreement on shared IDs to avoid python-pptx sequential ID coincidence
    use_id_boost = False
    if id_matches:
        id_sims = [slide_similarity(b_slides[bi], a_slides[ai]) for bi, ai in id_matches]
        avg_id_sim = sum(id_sims) / len(id_sims)
        # Only trust slide_id boost if IDs are not trivial identical 256..N sequential regeneration with mismatched content
        if avg_id_sim >= 0.55:
            use_id_boost = True

    sim_matrix: list[list[float]] = []
    for bi, bs in enumerate(b_slides):
        row: list[float] = []
        for ai, as_ in enumerate(a_slides):
            s = slide_similarity(bs, as_)
            if use_id_boost and bs.slide_id == as_.slide_id and s >= 0.25:
                s = min(1.0, s + 0.20)
            row.append(s)
        sim_matrix.append(row)

    raw_pairs = _needleman_wunsch_align(
        b_slides,
        a_slides,
        sim_matrix,
        min_pair_sim=min_pair_sim,
    )

    # Detect moved slides among unmatched removed & added slots
    removed_indices = [bi for bi, ai, _ in raw_pairs if bi is not None and ai is None]
    added_indices = [ai for bi, ai, _ in raw_pairs if bi is None and ai is not None]

    moved_pairs: dict[int, tuple[int, float]] = {}  # after_idx -> (before_idx, sim)
    consumed_removed: set[int] = set()
    if removed_indices and added_indices:
        candidates: list[tuple[float, int, int]] = []
        for bi in removed_indices:
            for ai in added_indices:
                sim = slide_similarity(b_slides[bi], a_slides[ai])
                if sim >= move_sim_threshold:
                    candidates.append((sim, bi, ai))
        candidates.sort(key=lambda x: x[0], reverse=True)
        used_a: set[int] = set()
        for sim, bi, ai in candidates:
            if bi not in consumed_removed and ai not in used_a:
                consumed_removed.add(bi)
                used_a.add(ai)
                moved_pairs[ai] = (bi, sim)

    alignments: list[SlideAlignment] = []
    for bi, ai, sim in raw_pairs:
        if bi is not None and ai is None and bi in consumed_removed:
            # Will be emitted at its new `after` position as a moved slide
            continue

        moved = False
        if bi is None and ai is not None and ai in moved_pairs:
            bi, sim = moved_pairs[ai]
            moved = True

        bs = b_slides[bi] if bi is not None else None
        as_ = a_slides[ai] if ai is not None else None
        text_diffs, text_changed, notes_changed = compute_text_diffs(bs, as_)

        if bs is not None and as_ is not None:
            char_delta = as_.char_count - bs.char_count
            if bs.content_hash == as_.content_hash and not text_changed and not notes_changed and not moved:
                status = "unchanged"
            else:
                status = "modified"
            alignments.append(
                SlideAlignment(
                    status=status,
                    moved=moved,
                    before_index=bs.index,
                    after_index=as_.index,
                    before_slide_id=bs.slide_id,
                    after_slide_id=as_.slide_id,
                    similarity=sim,
                    title=as_.title or bs.title,
                    section=as_.section or bs.section,
                    kicker=as_.kicker or bs.kicker,
                    text_diffs=text_diffs,
                    text_changed=text_changed,
                    notes_changed=notes_changed,
                    char_delta=char_delta,
                    before_slide=bs,
                    after_slide=as_,
                )
            )
        elif as_ is not None:
            alignments.append(
                SlideAlignment(
                    status="added",
                    moved=False,
                    before_index=None,
                    after_index=as_.index,
                    before_slide_id=None,
                    after_slide_id=as_.slide_id,
                    similarity=0.0,
                    title=as_.title,
                    section=as_.section,
                    kicker=as_.kicker,
                    text_diffs=text_diffs,
                    text_changed=True,
                    notes_changed=bool(as_.notes),
                    char_delta=as_.char_count,
                    before_slide=None,
                    after_slide=as_,
                )
            )
        elif bs is not None:
            alignments.append(
                SlideAlignment(
                    status="removed",
                    moved=False,
                    before_index=bs.index,
                    after_index=None,
                    before_slide_id=bs.slide_id,
                    after_slide_id=None,
                    similarity=0.0,
                    title=bs.title,
                    section=bs.section,
                    kicker=bs.kicker,
                    text_diffs=text_diffs,
                    text_changed=True,
                    notes_changed=bool(bs.notes),
                    char_delta=-bs.char_count,
                    before_slide=bs,
                    after_slide=None,
                )
            )

    return alignments
