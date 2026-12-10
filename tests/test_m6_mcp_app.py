"""Tests for Milestone 6: MCP App (SEP-1865) server tools, resources, Lossless WebP, and annotations loop."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches, Pt

from harness_slide import mcp_server
from harness_slide.bundle import MAX_MCP_TOOL_RESULT_BYTES
from harness_slide.render.base import Renderer, RenderResult, slide_png_filename


class _MockMCPRenderer(Renderer):
    name = "mock_mcp"

    def is_available(self) -> bool:
        return True

    def render_slides(self, pptx_path, out_dir, slides=None, width=1280, height=720) -> RenderResult:
        prs = Presentation(str(pptx_path))
        dest = Path(out_dir)
        dest.mkdir(parents=True, exist_ok=True)
        exported = {}
        for idx, s in enumerate(prs.slides, start=1):
            img = Image.new("RGB", (width, height), (248, 250, 252))
            draw = ImageDraw.Draw(img)
            sig_offset = sum(ord(c) for sh in s.shapes if sh.has_text_frame for c in sh.text) % 200
            draw.rectangle(
                [80 + sig_offset, 80 + idx * 30, 520 + sig_offset, 240 + idx * 30],
                fill=(37, 99, 235),
            )
            p = dest / slide_png_filename(idx)
            img.save(p)
            exported[idx] = p
        return RenderResult(
            backend=self.name,
            pptx_path=Path(pptx_path),
            out_dir=dest,
            total_slides=len(prs.slides),
            exported_paths=exported,
        )


def _build_deck(path: Path, subtitle: str) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    s = prs.slides.add_slide(blank)
    t1 = s.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(10.0), Inches(0.8))
    t1.name = "DeckTitle"
    t1.text_frame.paragraphs[0].add_run().text = "MCP App Test Deck"
    t1.text_frame.paragraphs[0].runs[0].font.size = Pt(32)

    t2 = s.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(9.0), Inches(1.0))
    t2.name = "DeckSubtitle"
    t2.text_frame.paragraphs[0].add_run().text = subtitle
    t2.text_frame.paragraphs[0].runs[0].font.size = Pt(18)

    prs.save(str(path))
    return path


def test_mcp_app_resources_tools_and_full_roundtrip(tmp_path: Path, monkeypatch):
    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data")
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _MockMCPRenderer())

    async def _run():
        # 1. Verify UI resource metadata and self-contained HTML (zero CDN)
        resources = await mcp_server.mcp.list_resources()
        assert any(str(r.uri) == mcp_server.APP_URI for r in resources)
        res_contents = await mcp_server.mcp.read_resource(mcp_server.APP_URI)
        assert len(res_contents) == 1
        rc = res_contents[0]
        assert rc.mime_type == "text/html;profile=mcp-app"
        assert len(rc.content.encode("utf-8")) < 10 * 1024 * 1024
        assert not re.search(r"<(?:script|link)[^>]+https?://", rc.content, re.IGNORECASE)
        assert "webgl2" in rc.content.lower()
        assert "get_slide_image" in rc.content
        assert "get_slide_shapes" in rc.content
        assert "detail-lint" not in rc.content
        assert "lint-badge" not in rc.content
        assert "lint-drawer" not in rc.content
        assert "filmstrip-bar" in rc.content
        assert "ann-resolved-section" in rc.content
        assert 'data-cols="1"' in rc.content
        assert "hs-toast" in rc.content
        assert "ann-head-hint" in rc.content
        assert "ann-presets-bar" in rc.content
        assert "ann-preset-mgr" in rc.content
        assert "is-stale" in rc.content
        assert "Preservation Constraints" in rc.content
        assert "#col-switch { display: none;" not in rc.content
        assert "@container" in rc.content
        assert "确认打回" in rc.content or "\\u786e\\u8ba4\\u6253\\u56de" in rc.content.lower()
        assert "wait_for_deck_update" in rc.content
        assert "updateModelContext" in rc.content
        assert "list_available_decks" in rc.content
        assert "load_deck" in rc.content
        assert "btn-accept-addressed" in rc.content

        # 2. Verify tool visibilities & strictly ONE side-pane UI entrypoint (app-only, never inline in chat)
        tools = {t.name: t for t in await mcp_server.mcp.list_tools()}
        assert "open_workbench" in tools
        assert "publish_slides" in tools
        assert "publish_review" not in tools
        assert "verify_slides" in tools
        assert "wait_for_deck_update" in tools
        assert "list_available_decks" in tools
        assert "load_deck" in tools
        assert "get_slide_image" in tools
        assert "get_slide_shapes" in tools

        aux_pane_tools = [
            name
            for name, t in tools.items()
            if t.meta
            and any(
                ep.get("type") == "aux_pane"
                for ep in t.meta.get("com.google.antigravity/ui", {}).get("entrypoints", [])
            )
        ]
        thread_tools = [
            name
            for name, t in tools.items()
            if t.meta
            and any(
                ep.get("type") == "thread"
                for ep in t.meta.get("openai/ui", {}).get("entrypoints", [])
            )
        ]
        assert aux_pane_tools == ["open_workbench"]
        assert thread_tools == ["open_workbench"]
        assert tools["open_workbench"].meta["ui"]["visibility"] == ["app"]
        assert tools["open_workbench"].meta["ui"]["resourceUri"] == mcp_server.APP_URI
        assert "ctx" not in tools["list_available_decks"].inputSchema.get("properties", {})
        assert "ctx" not in tools["publish_slides"].inputSchema.get("properties", {})

        assert tools["publish_slides"].meta["ui"]["visibility"] == ["model"]
        assert "resourceUri" not in tools["publish_slides"].meta["ui"]
        assert tools["verify_slides"].meta["ui"]["visibility"] == ["model"]
        assert tools["check_pre_edit_status"].meta["ui"]["visibility"] == ["model"]
        assert tools["resolve_review_annotations"].meta["ui"]["visibility"] == ["model"]
        assert tools["wait_for_deck_update"].meta["ui"]["visibility"] == ["app"]
        assert tools["get_slide_image"].meta["ui"]["visibility"] == ["app"]
        assert tools["get_slide_shapes"].meta["ui"]["visibility"] == ["app"]
        assert tools["save_annotation"].meta["ui"]["visibility"] == ["app"]
        assert tools["list_available_decks"].meta["ui"]["visibility"] == ["app"]
        assert tools["load_deck"].meta["ui"]["visibility"] == ["app"]

        # 3. Entrypoint {} call returns empty state cleanly
        empty_res = await mcp_server.open_workbench()
        assert empty_res.structuredContent["mode"] == "empty"
        assert "publish_review" not in empty_res.content[0].text
        assert "publish_slides" in empty_res.content[0].text

        # 4. Model publishes a real deck via publish_slides -> lightweight < 1 MiB payload, zero base64, auto-freezes baseline
        deck = _build_deck(tmp_path / "demo.pptx", "Round 0 subtitle")
        # Add an Office lock file ~$temp.pptx to verify scanner skips it
        (tmp_path / "~$temp.pptx").write_bytes(b"lock")
        state_dir = tmp_path / "state"
        open_res = await mcp_server.publish_slides(pptx_path=str(deck), state_dir=str(state_dir))
        sc = open_res.structuredContent
        restored = (await mcp_server.open_workbench()).structuredContent
        assert restored["deckKey"] == sc["deckKey"]
        assert restored["revision"] == sc["revision"]
        raw_bytes = len(json.dumps(sc, ensure_ascii=False).encode("utf-8"))
        assert raw_bytes < MAX_MCP_TOOL_RESULT_BYTES
        assert "data:image/" not in json.dumps(sc)
        assert sc["mode"] == "preview"
        assert (state_dir / "manifest.json").exists()
        assert len(sc["slides"]) == 1
        assert "shapes" not in sc["slides"][0]
        assert "shapeChanges" not in sc["slides"][0]
        assert "textDiffs" not in sc["slides"][0]
        deck_key = sc["deckKey"]

        # 4a. App-only get_slide_shapes returns compact OOXML shapes (both from memory cache & disk fallback)
        shapes_res = (
            await mcp_server.get_slide_shapes(deck_key=deck_key, slide_id=sc["slides"][0]["id"])
        ).structuredContent
        assert len(shapes_res["shapes"]) >= 2
        mcp_server._RUNTIME._shapes_cache.clear()
        shapes_disk = (
            await mcp_server.get_slide_shapes(deck_key=deck_key, slide_id=sc["slides"][0]["id"])
        ).structuredContent
        assert len(shapes_disk["shapes"]) >= 2

        # 4b. Single-file self-service switcher (app-only tools)
        listed = (await mcp_server.list_available_decks(directory=str(tmp_path))).structuredContent
        assert any(d["deckPath"] == str(deck.resolve()) for d in listed["recentDecks"])
        ws_paths = [d["deckPath"] for d in listed["workspaceDecks"]]
        assert str(deck.resolve()) in ws_paths
        assert all("~$temp.pptx" not in p for p in ws_paths)

        loaded = (await mcp_server.load_deck(pptx_path=f'"{deck}"')).structuredContent
        assert loaded["deckPath"] == str(deck.resolve())

        # 5. App-only get_slide_image returns Lossless, Medium, and Thumb WebP
        img_lossless = (
            await mcp_server.get_slide_image(deck_key, 1, version="after", quality_tier="lossless")
        ).structuredContent
        assert img_lossless["dataUri"].startswith("data:image/webp;base64,")
        assert img_lossless["width"] == 1280
        img_medium = (
            await mcp_server.get_slide_image(deck_key, 1, version="after", quality_tier="medium")
        ).structuredContent
        assert img_medium["dataUri"].startswith("data:image/webp;base64,")
        assert img_medium["width"] == 1024
        img_thumb = (
            await mcp_server.get_slide_image(deck_key, 1, version="after", quality_tier="thumb")
        ).structuredContent
        assert img_thumb["dataUri"].startswith("data:image/webp;base64,")
        assert img_thumb["width"] == 640

        # 6. App-only annotation persistence + pre-edit check + silent verify + 3-state guard
        saved = (
            await mcp_server.save_annotation(
                deck_key=deck_key,
                slide_index=1,
                note="副标题换个重点颜色",
                kind="point",
                x=0.25,
                y=0.35,
                shape_id=3,
                shape_name="DeckSubtitle",
                text_preview="Round 0 subtitle",
            )
        ).structuredContent
        ann_id = saved["annotation"]["id"]
        assert len(saved["annotations"]) == 1

        # Round 1 publish via model-only publish_slides(..., publish=True), then pre-edit check
        pub1 = (
            await mcp_server.publish_slides(pptx_path=str(deck), state_dir=str(state_dir), publish=True)
        ).structuredContent
        assert pub1["publishCount"] == 1
        pre = (await mcp_server.check_pre_edit_status(pptx_path=str(deck), state_dir=str(state_dir))).structuredContent
        assert pre["open_annotations_count"] == 1
        assert pre["addressed_annotations_count"] == 0
        assert pre["external_edits"]["detected"] is False

        # Modify deck, test silent verify_slides (MODEL_ONLY), including default None & unexpected_drift_slides
        _build_deck(deck, "Round 2 updated subtitle with distinct layout")
        v_default = (
            await mcp_server.verify_slides(
                pptx_path=str(deck),
                state_dir=str(state_dir),
            )
        ).structuredContent
        assert v_default["converged"] is True
        assert v_default["summary"]["changed_total"] == 1

        v_drift = (
            await mcp_server.verify_slides(
                pptx_path=str(deck),
                state_dir=str(state_dir),
                expect_only=[2],
            )
        ).structuredContent
        assert v_drift["converged"] is False
        assert v_drift["unexpected_drift_slides"] == [1]

        v_ok = (
            await mcp_server.verify_slides(
                pptx_path=str(deck),
                state_dir=str(state_dir),
                slides=[1],
                expect_only=[1],
            )
        ).structuredContent
        assert v_ok["converged"] is True
        assert v_ok["unexpected_drift_slides"] == []

        # Round 2 publish via model-only publish_slides(..., publish=True): verify `prev` != `after` Lossless WebP
        pub2 = (
            await mcp_server.publish_slides(
                pptx_path=str(deck), state_dir=str(state_dir), publish=True, compare="both"
            )
        ).structuredContent
        assert pub2["publishCount"] == 2
        assert pub2["hasPrevBaseline"] is True
        prev_img = (
            await mcp_server.get_slide_image(pub2["deckKey"], 1, version="prev", quality_tier="lossless")
        ).structuredContent
        after_img = (
            await mcp_server.get_slide_image(pub2["deckKey"], 1, version="after", quality_tier="lossless")
        ).structuredContent
        assert prev_img["dataUri"] != after_img["dataUri"]

        # Concurrent async fetch sanity check (non-blocking event loop offloading)
        concurrent_thumbs = await asyncio.gather(
            *[
                mcp_server.get_slide_image(pub2["deckKey"], 1, version="after", quality_tier="thumb")
                for _ in range(6)
            ]
        )
        assert len(concurrent_thumbs) == 6
        assert all(item.structuredContent["width"] == 640 for item in concurrent_thumbs)

        # 3-state annotation guard:
        # AI cannot mark 'resolved' directly -> raises ValueError
        with pytest.raises(ValueError):
            await mcp_server.resolve_review_annotations(
                state_dir=str(state_dir), annotation_ids=[ann_id], status="resolved"  # type: ignore[arg-type]
            )

        # AI marks open -> addressed (awaiting human acceptance)
        addr_res = (
            await mcp_server.resolve_review_annotations(
                state_dir=str(state_dir), annotation_ids=[ann_id], status="addressed"
            )
        ).structuredContent
        assert addr_res["open_count"] == 0
        assert addr_res["addressed_count"] == 1

        pre2 = (await mcp_server.check_pre_edit_status(pptx_path=str(deck), state_dir=str(state_dir))).structuredContent
        assert pre2["open_annotations_count"] == 0
        assert pre2["addressed_annotations_count"] == 1

        # Human accepts in UI via app-only resolve_annotations_tool -> resolved
        ui_accept = (
            await mcp_server.resolve_annotations_tool(
                deck_key=pub2["deckKey"], annotation_ids=[ann_id], status="resolved"
            )
        ).structuredContent
        assert ui_accept["annotations"][0]["status"] == "resolved"

        # Add a second open annotation and bulk-mark open -> addressed; resolved ann_id must stay resolved!
        saved2 = (
            await mcp_server.save_annotation(
                deck_key=pub2["deckKey"],
                slide_index=1,
                note="Second pass note",
                kind="point",
                x=0.5,
                y=0.5,
            )
        ).structuredContent
        ann2_id = saved2["annotation"]["id"]
        addr_bulk = (
            await mcp_server.resolve_review_annotations(
                state_dir=str(state_dir), annotation_ids=None, status="addressed"
            )
        ).structuredContent
        statuses_by_id = {a["id"]: a["status"] for a in addr_bulk["annotations"]}
        assert statuses_by_id[ann_id] == "resolved"
        assert statuses_by_id[ann2_id] == "addressed"

        # Rejecting an addressed annotation via save_annotation(status="open") appends reason cleanly
        rejected = (
            await mcp_server.save_annotation(
                deck_key=pub2["deckKey"],
                annotation_id=ann2_id,
                slide_index=1,
                note="Second pass note [打回: 配色仍偏暗]",
                kind="point",
                x=0.5,
                y=0.5,
                status="open",
            )
        ).structuredContent
        assert rejected["annotation"]["status"] == "open"
        assert "[打回: 配色仍偏暗]" in rejected["annotation"]["note"]

        del_res = (
            await mcp_server.delete_annotation_tool(deck_key=pub2["deckKey"], annotation_id=ann_id)
        ).structuredContent
        assert del_res["deleted"] is True

    asyncio.run(_run())


def _build_3slide_deck_for_mcp(path: Path) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    for title, body in [("封面页", "Deck Cover"), ("第二页架构", "Core Architecture"), ("第三页结论", "Final Summary")]:
        s = prs.slides.add_slide(blank)
        t1 = s.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(10.0), Inches(0.8))
        t1.name = "SlideTitle"
        t1.text_frame.paragraphs[0].add_run().text = title
        t1.text_frame.paragraphs[0].runs[0].font.size = Pt(28)
        t2 = s.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(9.0), Inches(1.0))
        t2.name = "SlideBody"
        t2.text_frame.paragraphs[0].add_run().text = body
        t2.text_frame.paragraphs[0].runs[0].font.size = Pt(18)
    prs.save(str(path))
    return path


def test_annotations_follow_slide_id_after_slide_insertion(tmp_path: Path, monkeypatch):
    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data")
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _MockMCPRenderer())

    async def _run():
        deck = _build_3slide_deck_for_mcp(tmp_path / "insert_ann.pptx")
        state_dir = tmp_path / "state_ann"

        # 1. Initial publish -> auto-freezes baseline with 3 slides
        open_res = (await mcp_server.publish_slides(pptx_path=str(deck), state_dir=str(state_dir))).structuredContent
        deck_key = open_res["deckKey"]
        s2_id = open_res["slides"][1]["slideId"]
        assert s2_id is not None

        # 2. Save one slide_id-bound annotation and one legacy slide_id=None fallback annotation on Slide 2
        ann1 = (
            await mcp_server.save_annotation(
                deck_key=deck_key,
                slide_index=2,
                slide_id=s2_id,
                note="架构图对齐微调",
                kind="point",
                x=0.3,
                y=0.4,
            )
        ).structuredContent["annotation"]
        ann2 = (
            await mcp_server.save_annotation(
                deck_key=deck_key,
                slide_index=2,
                slide_id=None,
                note="无 slide_id 兜底批注",
                kind="point",
                x=0.6,
                y=0.5,
            )
        ).structuredContent["annotation"]

        # 3. Insert a new slide at position 2 (preserving original Slide 2's slide_id, now at index 3)
        prs = Presentation(str(deck))
        new_slide = prs.slides.add_slide(prs.slide_layouts[6])
        tb = new_slide.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(9.0), Inches(1.0))
        tb.text_frame.paragraphs[0].add_run().text = "新增第2页目录"
        sld_id_lst = prs.slides._sldIdLst
        sld_id_lst.insert(1, sld_id_lst[-1])
        prs.save(str(deck))

        # 4. Publish updated deck -> sync_deck reconciles annotations.json slide_index to 3
        pub_res = (
            await mcp_server.publish_slides(pptx_path=str(deck), state_dir=str(state_dir), publish=True)
        ).structuredContent
        slide_by_sid = {sl["slideId"]: sl for sl in pub_res["slides"] if sl["slideId"] is not None}
        assert slide_by_sid[s2_id]["afterIndex"] == 3

        ann_by_id = {a["id"]: a for a in pub_res["annotations"]}
        assert ann_by_id[ann1["id"]]["slide_index"] == 3
        assert ann_by_id[ann1["id"]]["slide_id"] == s2_id
        assert ann_by_id[ann2["id"]]["slide_index"] == 3

        # Verify check_pre_edit_status and disk annotations.json agree
        pre = (await mcp_server.check_pre_edit_status(pptx_path=str(deck), state_dir=str(state_dir))).structuredContent
        pre_by_id = {a["id"]: a for a in pre["open_annotations"]}
        assert pre_by_id[ann1["id"]]["slide_index"] == 3
        assert pre_by_id[ann2["id"]]["slide_index"] == 3

        disk_doc = json.loads((state_dir / "annotations.json").read_text(encoding="utf-8"))
        disk_by_id = {a["id"]: a for a in disk_doc["annotations"]}
        assert disk_by_id[ann1["id"]]["slide_index"] == 3
        assert disk_by_id[ann2["id"]]["slide_index"] == 3

        # 5. Idempotency check: publishing again without edits must NOT double-shift slide_index
        pub_res2 = (
            await mcp_server.publish_slides(pptx_path=str(deck), state_dir=str(state_dir), publish=True)
        ).structuredContent
        ann_by_id2 = {a["id"]: a for a in pub_res2["annotations"]}
        assert ann_by_id2[ann1["id"]]["slide_index"] == 3
        assert ann_by_id2[ann2["id"]]["slide_index"] == 3

        # 6. Verify compiled UI bundle contains slideId matching logic
        res_contents = await mcp_server.mcp.read_resource(mcp_server.APP_URI)
        assert "slideId" in res_contents[0].content

    asyncio.run(_run())


def test_wait_for_deck_update_instant_long_poll(tmp_path: Path, monkeypatch):
    import time

    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data_poll")
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _MockMCPRenderer())

    async def _run():
        deck = _build_deck(tmp_path / "poll_demo.pptx", "Initial poll deck")
        state_dir = tmp_path / "poll_state"

        pub0 = (await mcp_server.publish_slides(pptx_path=str(deck), state_dir=str(state_dir))).structuredContent
        rev0 = pub0["revision"]
        deck_key = pub0["deckKey"]

        # 1. Timeout returns changed=False cleanly when nothing updates
        idle_res = (
            await mcp_server.wait_for_deck_update(since_revision=rev0, timeout_sec=0.06)
        ).structuredContent
        assert idle_res["changed"] is False
        assert idle_res["revision"] == rev0

        # 2. Long-poll wakes up immediately (< 1.0s) when publish_slides updates the deck
        async def _delayed_publish():
            await asyncio.sleep(0.05)
            _build_deck(deck, "Updated poll deck")
            await mcp_server.publish_slides(pptx_path=str(deck), state_dir=str(state_dir), publish=True)

        t0 = time.monotonic()
        wait_res, _ = await asyncio.gather(
            mcp_server.wait_for_deck_update(since_revision=rev0, timeout_sec=5.0),
            _delayed_publish(),
        )
        elapsed_pub = time.monotonic() - t0
        sc1 = wait_res.structuredContent
        assert elapsed_pub < 1.0
        assert sc1["changed"] is True
        assert sc1["revision"] > rev0
        assert sc1["payload"]["publishCount"] == 1
        rev1 = sc1["revision"]

        # 3. Long-poll also wakes immediately when resolve_review_annotations changes status
        await mcp_server.save_annotation(
            deck_key=deck_key,
            slide_index=1,
            note="Check poll wakeup on addressed",
            kind="point",
            x=0.4,
            y=0.4,
        )

        async def _delayed_resolve():
            await asyncio.sleep(0.05)
            await mcp_server.resolve_review_annotations(state_dir=str(state_dir), status="addressed")

        t1 = time.monotonic()
        wait_ann_res, _ = await asyncio.gather(
            mcp_server.wait_for_deck_update(since_revision=rev1, timeout_sec=5.0),
            _delayed_resolve(),
        )
        elapsed_ann = time.monotonic() - t1
        sc2 = wait_ann_res.structuredContent
        assert elapsed_ann < 1.0
        assert sc2["changed"] is True
        assert sc2["revision"] > rev1
        assert sc2["payload"]["annotations"][0]["status"] == "addressed"

    asyncio.run(_run())


def test_publish_slides_host_aware_open_hint(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data_hint")
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _MockMCPRenderer())

    def _fake_ctx(client_name: str):
        return SimpleNamespace(
            session=SimpleNamespace(
                client_params=SimpleNamespace(
                    clientInfo=SimpleNamespace(name=client_name),
                )
            )
        )

    async def _run():
        deck = _build_deck(tmp_path / "hint_demo.pptx", "Host hint deck")
        state_dir = tmp_path / "hint_state"

        # 1. Disconnected pane on Antigravity -> returns Antigravity-specific openHint
        res_ag = await mcp_server.publish_slides(
            pptx_path=str(deck),
            state_dir=str(state_dir),
            ctx=_fake_ctx("antigravity"),
        )
        assert res_ag.structuredContent["paneConnected"] is False
        assert "Antigravity" in res_ag.structuredContent["openHint"]
        assert "Plugins -> Slide Review" in res_ag.structuredContent["openHint"]
        assert "Antigravity" in res_ag.content[0].text

        # 2. Disconnected pane on Codex -> returns Codex-specific openHint
        res_cx = await mcp_server.publish_slides(
            pptx_path=str(deck),
            state_dir=str(state_dir),
            ctx=_fake_ctx("codex-desktop"),
        )
        assert res_cx.structuredContent["paneConnected"] is False
        assert "Codex" in res_cx.structuredContent["openHint"]
        assert "More tools -> Slide Review" in res_cx.structuredContent["openHint"]

        # 3. Unknown host -> no openHint added
        res_unk = await mcp_server.publish_slides(
            pptx_path=str(deck),
            state_dir=str(state_dir),
            ctx=_fake_ctx("some-other-client"),
        )
        assert res_unk.structuredContent["paneConnected"] is False
        assert "openHint" not in res_unk.structuredContent

        # 4. Once pane connects (e.g. open_workbench / wait_for_deck_update), publish_slides stays quiet
        await mcp_server.open_workbench()
        res_conn = await mcp_server.publish_slides(
            pptx_path=str(deck),
            state_dir=str(state_dir),
            publish=True,
            ctx=_fake_ctx("codex-desktop"),
        )
        assert res_conn.structuredContent["paneConnected"] is True
        assert "openHint" not in res_conn.structuredContent
        assert "Side pane not open yet" not in res_conn.content[0].text

    asyncio.run(_run())


def test_compact_shapes_preserves_text_over_decorative_shapes():
    from harness_slide.bundle import build_slide_shapes_map
    from harness_slide.models import DeckSnapshot, ShapeBox, SlideSnapshot

    shapes = []
    # 5 low-z_order text shapes (z_order=1..5)
    for i in range(1, 6):
        shapes.append(
            ShapeBox(
                shape_id=i,
                shape_name=f"TextBox {i}",
                kind="text",
                left_in=1.0,
                top_in=float(i),
                width_in=4.0,
                height_in=0.5,
                left_norm=0.08,
                top_norm=0.08 * i,
                width_norm=0.3,
                height_norm=0.07,
                z_order=i,
                text_preview=f"Important heading {i}",
            )
        )
    # 210 higher-z_order empty decorative shapes (z_order=6..215)
    for j in range(6, 216):
        shapes.append(
            ShapeBox(
                shape_id=j,
                shape_name=f"DecorRect {j}",
                kind="shape",
                left_in=0.5,
                top_in=0.5,
                width_in=10.0,
                height_in=6.0,
                left_norm=0.04,
                top_norm=0.06,
                width_norm=0.75,
                height_norm=0.8,
                z_order=j,
                text_preview="",
            )
        )

    deck = DeckSnapshot(
        pptx_path="dummy.pptx",
        file_hash="abc",
        slide_width_in=13.333,
        slide_height_in=7.5,
        slide_count=1,
        slides=[SlideSnapshot(index=1, slide_id=256, title="Dense Slide", shapes=shapes)],
    )
    shapes_map = build_slide_shapes_map(mode="preview", deck=deck)
    kept = shapes_map["P01"]
    assert len(kept) <= 200
    kept_names = {s["name"] for s in kept}
    for i in range(1, 6):
        assert f"TextBox {i}" in kept_names
