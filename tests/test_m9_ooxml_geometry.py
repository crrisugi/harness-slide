"""Tests for P2-1 OOXML geometry & extraction overhaul: rotations, AlternateContent, table cells, overflow hit-boxes, layout/master shapes, and SmartArt."""

from __future__ import annotations

import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt

from harness_slide.extract import (
    A_NS,
    DGM_NS,
    DSP_NS,
    MC_NS,
    M_NS,
    P_NS,
    R_NS,
    extract_deck_snapshot,
)
from harness_slide.lint import _collect_opaque_boxes, lint_deck


def test_rotated_shape_and_nested_group_aabb(tmp_path: Path):
    prs = Presentation()
    prs.slide_width = Inches(10.0)
    prs.slide_height = Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[6])

    # 1. Standalone 4x1 box centered at (5.0, 3.0), rotated 90 degrees -> AABB ~ 1x4 centered at (5.0, 3.0)
    tb = s.shapes.add_textbox(Inches(3.0), Inches(2.5), Inches(4.0), Inches(1.0))
    tb.name = "Rotated90Box"
    tb.rotation = 90.0
    tb.text_frame.paragraphs[0].add_run().text = "Rotated heading"

    # 2. Solid opaque box rotated 90 deg inside a group -> lint._collect_opaque_boxes uses exact same Transform2D
    grp = s.shapes.add_group_shape()
    inner = grp.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(1.0), Inches(1.0), Inches(3.0), Inches(0.8))
    inner.name = "GroupedOpaque"
    inner.rotation = 90.0
    inner.fill.solid()
    inner.fill.fore_color.rgb = RGBColor(20, 40, 120)

    pptx_path = tmp_path / "rotated.pptx"
    prs.save(str(pptx_path))

    snap = extract_deck_snapshot(pptx_path)
    by_name = {sh.shape_name: sh for sh in snap.slides[0].shapes}
    rot_box = by_name["Rotated90Box"]
    assert abs(rot_box.width_in - 1.0) < 0.05
    assert abs(rot_box.height_in - 4.0) < 0.05
    assert abs((rot_box.left_in + rot_box.width_in / 2.0) - 5.0) < 0.05
    assert abs((rot_box.top_in + rot_box.height_in / 2.0) - 3.0) < 0.05

    grp_box = by_name["GroupedOpaque"]
    assert abs(grp_box.width_in - 0.8) < 0.05
    assert abs(grp_box.height_in - 3.0) < 0.05

    opaque_boxes = {b.shape_name: b for b in _collect_opaque_boxes(pptx_path)[1]}
    assert abs(opaque_boxes["GroupedOpaque"].width_in - 0.8) < 0.05
    assert abs(opaque_boxes["GroupedOpaque"].height_in - 3.0) < 0.05


def test_mc_alternate_content_and_omml_math_extraction(tmp_path: Path):
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[6])
    raw_pptx = tmp_path / "alt_raw.pptx"
    prs.save(str(raw_pptx))

    # Inject an <mc:AlternateContent> with Fallback <p:sp> containing <a:t> and <m:t>
    patched_pptx = tmp_path / "alt_patched.pptx"
    with zipfile.ZipFile(raw_pptx, "r") as zin, zipfile.ZipFile(patched_pptx, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "ppt/slides/slide1.xml":
                ET.register_namespace("p", P_NS)
                ET.register_namespace("a", A_NS)
                ET.register_namespace("mc", MC_NS)
                ET.register_namespace("m", M_NS)
                root = ET.fromstring(data)
                sp_tree = root.find(f".//{{{P_NS}}}spTree")
                assert sp_tree is not None
                alt = ET.SubElement(sp_tree, f"{{{MC_NS}}}AlternateContent")
                ET.SubElement(alt, f"{{{MC_NS}}}Choice", {"Requires": "unsupported_ext_xyz"})
                fb = ET.SubElement(alt, f"{{{MC_NS}}}Fallback")
                sp = ET.SubElement(fb, f"{{{P_NS}}}sp")
                nv = ET.SubElement(sp, f"{{{P_NS}}}nvSpPr")
                ET.SubElement(nv, f"{{{P_NS}}}cNvPr", {"id": "77", "name": "FormulaBox"})
                ET.SubElement(nv, f"{{{P_NS}}}cNvSpPr", {"txBox": "1"})
                ET.SubElement(nv, f"{{{P_NS}}}nvPr")
                sp_pr = ET.SubElement(sp, f"{{{P_NS}}}spPr")
                xfrm = ET.SubElement(sp_pr, f"{{{A_NS}}}xfrm")
                ET.SubElement(xfrm, f"{{{A_NS}}}off", {"x": str(914400 * 2), "y": str(914400 * 2)})
                ET.SubElement(xfrm, f"{{{A_NS}}}ext", {"cx": str(914400 * 4), "cy": str(914400 * 1)})
                tx = ET.SubElement(sp, f"{{{P_NS}}}txBody")
                ET.SubElement(tx, f"{{{A_NS}}}bodyPr")
                ET.SubElement(tx, f"{{{A_NS}}}lstStyle")
                p_el = ET.SubElement(tx, f"{{{A_NS}}}p")
                r_el = ET.SubElement(p_el, f"{{{A_NS}}}r")
                t_el = ET.SubElement(r_el, f"{{{A_NS}}}t")
                t_el.text = "Energy: "
                m_el = ET.SubElement(p_el, f"{{{M_NS}}}t")
                m_el.text = "E=mc^2"
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            zout.writestr(item, data)

    snap = extract_deck_snapshot(patched_pptx)
    by_name = {sh.shape_name: sh for sh in snap.slides[0].shapes}
    assert "FormulaBox" in by_name
    assert by_name["FormulaBox"].shape_id == 77
    assert "E=mc^2" in by_name["FormulaBox"].text_preview
    assert "E=mc^2" in snap.slides[0].full_text


def test_table_cell_subshapes_and_overflow_hit_compensation(tmp_path: Path):
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[6])

    # 1. Native 2x2 table
    tbl_shp = s.shapes.add_table(2, 2, Inches(1.0), Inches(1.0), Inches(6.0), Inches(2.0))
    tbl_shp.name = "MetricsTable"
    tbl = tbl_shp.table
    tbl.cell(0, 0).text = "Metric"
    tbl.cell(0, 1).text = "Value"
    tbl.cell(1, 0).text = "Latency"
    tbl.cell(1, 1).text = "12ms"

    # 2. Severely vertically under-sized multi-line textbox (XML height 0.25 in, 6 lines at 18pt)
    ov = s.shapes.add_textbox(Inches(8.0), Inches(1.0), Inches(2.2), Inches(0.25))
    ov.name = "OverflowBox"
    r = ov.text_frame.paragraphs[0].add_run()
    r.font.size = Pt(18)
    r.text = "\n".join([f"Overflow line {k}" for k in range(1, 7)])

    pptx_path = tmp_path / "table_overflow.pptx"
    prs.save(str(pptx_path))

    snap = extract_deck_snapshot(pptx_path)
    shapes = snap.slides[0].shapes
    by_name = {sh.shape_name: sh for sh in shapes}

    # Outer table + 4 cell sub-shapes
    assert by_name["MetricsTable"].kind == "table"
    assert by_name["MetricsTable [R1C1]"].kind == "text"
    assert by_name["MetricsTable [R2C2]"].shape_id is None
    assert by_name["MetricsTable [R2C2]"].text_preview == "12ms"
    assert by_name["MetricsTable [R2C2]"].left_in > by_name["MetricsTable [R1C1]"].left_in
    assert by_name["MetricsTable [R2C2]"].top_in > by_name["MetricsTable [R1C1]"].top_in

    # OverflowBox keeps exact XML height_in for lint_deck, while to_hit_dict() expands h for UI clicking!
    ov_box = by_name["OverflowBox"]
    assert abs(ov_box.height_in - 0.25) < 0.02
    assert ov_box.hit_height_norm is not None
    assert ov_box.to_hit_dict()["h"] > ov_box.height_norm * 3.0

    issues = lint_deck(pptx_path, deck=snap)
    assert any(i.rule == "TEXT_OVERFLOW_RISK" and i.shape_name == "OverflowBox" for i in issues)


def test_layout_static_text_in_shapes_not_full_text(tmp_path: Path):
    from pptx.oxml import parse_xml

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    layout = prs.slide_layouts[6]
    sp_xml = (
        f'<p:sp xmlns:p="{P_NS}" xmlns:a="{A_NS}">'
        f'<p:nvSpPr><p:cNvPr id="88" name="WatermarkTag"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{int(Inches(0.5))}" y="{int(Inches(0.2))}"/>'
        f'<a:ext cx="{int(Inches(3.0))}" cy="{int(Inches(0.4))}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>CONFIDENTIAL DRAFT</a:t></a:r></a:p></p:txBody>'
        f'</p:sp>'
    )
    layout.shapes._spTree.append(parse_xml(sp_xml))

    s = prs.slides.add_slide(layout)
    body = s.shapes.add_textbox(Inches(1.0), Inches(2.0), Inches(6.0), Inches(1.0))
    body.name = "SlideBody"
    body.text_frame.paragraphs[0].add_run().text = "Actual slide content"

    pptx_path = tmp_path / "layout_static.pptx"
    prs.save(str(pptx_path))

    snap = extract_deck_snapshot(pptx_path)
    slide = snap.slides[0]
    by_name = {sh.shape_name: sh for sh in slide.shapes}
    assert "[Layout] WatermarkTag" in by_name
    assert by_name["[Layout] WatermarkTag"].z_order < 0
    assert "CONFIDENTIAL DRAFT" in by_name["[Layout] WatermarkTag"].text_preview
    assert "CONFIDENTIAL DRAFT" not in slide.full_text
    assert "Actual slide content" in slide.full_text


def test_smartart_diagram_extraction(tmp_path: Path):
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    prs.slides.add_slide(prs.slide_layouts[6])
    raw_pptx = tmp_path / "smartart_raw.pptx"
    prs.save(str(raw_pptx))

    patched_pptx = tmp_path / "smartart_patched.pptx"
    ct_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
    rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"

    data_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<dgm:dataModel xmlns:dgm="{DGM_NS}" xmlns:a="{A_NS}" xmlns:dsp="{DSP_NS}">'
        f'<dgm:extLst><a:ext uri="{DSP_NS}"><dsp:dataModelExt relId="rIdDsp1"/></a:ext></dgm:extLst>'
        f"</dgm:dataModel>"
    ).encode("utf-8")

    drawing_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<dsp:drawing xmlns:dsp="{DSP_NS}" xmlns:a="{A_NS}">'
        f"<dsp:spTree>"
        f'<dsp:sp modelId="1"><dsp:nvSpPr><dsp:cNvPr id="1" name="StepOne"/><dsp:cNvSpPr/></dsp:nvSpPr>'
        f'<dsp:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1828800" cy="914400"/></a:xfrm></dsp:spPr>'
        f"<dsp:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>Collect Data</a:t></a:r></a:p></dsp:txBody></dsp:sp>"
        f'<dsp:sp modelId="2"><dsp:nvSpPr><dsp:cNvPr id="2" name="StepTwo"/><dsp:cNvSpPr/></dsp:nvSpPr>'
        f'<dsp:spPr><a:xfrm><a:off x="2286000" y="0"/><a:ext cx="1828800" cy="914400"/></a:xfrm></dsp:spPr>'
        f"<dsp:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>Train Model</a:t></a:r></a:p></dsp:txBody></dsp:sp>"
        f"</dsp:spTree></dsp:drawing>"
    ).encode("utf-8")

    with zipfile.ZipFile(raw_pptx, "r") as zin, zipfile.ZipFile(patched_pptx, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                ct_root = ET.fromstring(data)
                ET.SubElement(
                    ct_root,
                    f"{{{ct_ns}}}Override",
                    {
                        "PartName": "/ppt/diagrams/data1.xml",
                        "ContentType": "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml",
                    },
                )
                ET.SubElement(
                    ct_root,
                    f"{{{ct_ns}}}Override",
                    {
                        "PartName": "/ppt/diagrams/drawing1.xml",
                        "ContentType": "application/vnd.ms-office.drawingml.diagramDrawing+xml",
                    },
                )
                data = ET.tostring(ct_root, encoding="utf-8", xml_declaration=True)
            elif item.filename == "ppt/slides/_rels/slide1.xml.rels":
                rels_root = ET.fromstring(data)
                ET.SubElement(
                    rels_root,
                    f"{{{rel_ns}}}Relationship",
                    {
                        "Id": "rIdDm1",
                        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramData",
                        "Target": "../diagrams/data1.xml",
                    },
                )
                ET.SubElement(
                    rels_root,
                    f"{{{rel_ns}}}Relationship",
                    {
                        "Id": "rIdDsp1",
                        "Type": "http://schemas.microsoft.com/office/2007/relationships/diagramDrawing",
                        "Target": "../diagrams/drawing1.xml",
                    },
                )
                data = ET.tostring(rels_root, encoding="utf-8", xml_declaration=True)
            elif item.filename == "ppt/slides/slide1.xml":
                root = ET.fromstring(data)
                sp_tree = root.find(f".//{{{P_NS}}}spTree")
                assert sp_tree is not None
                gf = ET.SubElement(sp_tree, f"{{{P_NS}}}graphicFrame")
                nv = ET.SubElement(gf, f"{{{P_NS}}}nvGraphicFramePr")
                ET.SubElement(nv, f"{{{P_NS}}}cNvPr", {"id": "55", "name": "ProcessDiagram"})
                ET.SubElement(nv, f"{{{P_NS}}}cNvGraphicFramePr")
                ET.SubElement(nv, f"{{{P_NS}}}nvPr")
                xf = ET.SubElement(gf, f"{{{P_NS}}}xfrm")
                ET.SubElement(xf, f"{{{A_NS}}}off", {"x": str(914400 * 1), "y": str(914400 * 2)})
                ET.SubElement(xf, f"{{{A_NS}}}ext", {"cx": str(914400 * 8), "cy": str(914400 * 2)})
                g = ET.SubElement(gf, f"{{{A_NS}}}graphic")
                gd = ET.SubElement(g, f"{{{A_NS}}}graphicData", {"uri": DGM_NS})
                ET.SubElement(
                    gd,
                    f"{{{DGM_NS}}}relIds",
                    {f"{{{R_NS}}}dm": "rIdDm1"},
                )
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            zout.writestr(item, data)
        zout.writestr("ppt/diagrams/data1.xml", data_xml)
        zout.writestr("ppt/diagrams/drawing1.xml", drawing_xml)

    snap = extract_deck_snapshot(patched_pptx)
    slide = snap.slides[0]
    by_name = {sh.shape_name: sh for sh in slide.shapes}
    assert "ProcessDiagram · StepOne" in by_name
    assert "ProcessDiagram · StepTwo" in by_name
    assert by_name["ProcessDiagram · StepOne"].text_preview == "Collect Data"
    assert "Train Model" in slide.full_text
