"""Tests for Milestone 7: plugin.json, mcp_config.json, SKILL.md, and deprecated static HTML removal."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_ALLOWED_PLUGIN_FIELDS = {
    "name",
    "description",
    "logo",
    "suggestedPrompts",
    "displayName",
    "version",
    "author",
    "homepage",
    "repository",
    "disabled",
}


def test_plugin_manifest_and_mcp_config():
    plugin_path = ROOT / "plugin.json"
    mcp_cfg_path = ROOT / "mcp_config.json"
    assert plugin_path.exists()
    assert mcp_cfg_path.exists()

    plugin = json.loads(plugin_path.read_text(encoding="utf-8"))
    assert set(plugin.keys()).issubset(_ALLOWED_PLUGIN_FIELDS)
    assert plugin["name"] == "harness-slide"
    assert (ROOT / plugin["logo"]).exists()
    assert len(plugin["suggestedPrompts"]) == 3

    cfg = json.loads(mcp_cfg_path.read_text(encoding="utf-8"))
    server = cfg["mcpServers"]["harness-slide"]
    joined_args = " ".join(server["args"])
    assert "${PLUGIN_ROOT}" in joined_args
    assert "${PLUGIN_DATA}" in joined_args
    assert "harness-slide-mcp" in joined_args


def test_skill_and_templates_converged_to_mcp_app():
    skill_text = (ROOT / "skills" / "harness-slide" / "SKILL.md").read_text(encoding="utf-8")
    assert len(skill_text.splitlines()) <= 25
    assert "readable contrast" not in skill_text
    assert "open_workbench" not in skill_text
    assert "publish_slides" in skill_text
    assert "verify_slides" in skill_text
    assert "check_pre_edit_status" in skill_text
    assert "resolve_review_annotations" in skill_text
    assert "addressed" in skill_text
    assert "Do not use for" in skill_text
    assert "workbench.html" not in skill_text
    assert "--view deck" not in skill_text

    assert not (ROOT / "src" / "harness_slide" / "templates" / "core_deck.html").exists()
    assert (ROOT / "src" / "harness_slide" / "templates" / "mcp_workbench.html").exists()
