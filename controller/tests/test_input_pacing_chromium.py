"""Real Chromium tests for HUMAN_LIKE_INPUT in both human-like and direct modes.

Exercises a hover menu, typing with Enter submission, and an editor created on
click in both ``HUMAN_LIKE_INPUT=true`` and ``HUMAN_LIKE_INPUT=false``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_element_ids import _shared_chromium, browser_env, pytestmark  # noqa: F401

FIXTURE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>pacing</title>
<style>
  #menu-box { position: relative; display: inline-block; margin: 16px; }
  #menu-trigger { padding: 10px 18px; background: #eee; border: 1px solid #333; cursor: pointer; }
  #menu-item { display: none; margin-top: 4px; padding: 8px 16px; background: #cfc; border: 1px solid #363; }
  #menu-box.open #menu-item { display: block; }
  #editor-host { margin: 16px; padding: 12px; border: 1px solid #339; width: 260px; min-height: 40px; }
</style>
</head>
<body>
  <div id="menu-box">
    <div id="menu-trigger">Hover me</div>
    <button id="menu-item" type="button">Menu action</button>
  </div>
  <div id="menu-result">none</div>

  <form id="search-form" style="margin: 16px;">
    <input id="search-input" type="text" />
  </form>
  <div id="form-result">none</div>

  <div id="editor-host">Click to edit</div>
  <div id="editor-result">none</div>

  <script>
    const box = document.getElementById('menu-box');
    const trigger = document.getElementById('menu-trigger');
    const item = document.getElementById('menu-item');
    trigger.addEventListener('mouseenter', () => box.classList.add('open'));
    item.addEventListener('click', () => {
      document.getElementById('menu-result').textContent = 'menu-clicked';
    });

    const form = document.getElementById('search-form');
    const input = document.getElementById('search-input');
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      document.getElementById('form-result').textContent = 'submitted:' + input.value;
    });

    const host = document.getElementById('editor-host');
    host.addEventListener('click', () => {
      if (document.getElementById('dynamic-editor')) return;
      const ta = document.createElement('textarea');
      ta.id = 'dynamic-editor';
      ta.addEventListener('input', () => {
        document.getElementById('editor-result').textContent = ta.value;
      });
      host.textContent = '';
      host.appendChild(ta);
      ta.focus();
    });
  </script>
</body>
</html>
"""


@pytest.mark.parametrize("human_like_input", [True, False], ids=["human-like", "direct"])
async def test_hover_menu_type_enter_and_click_created_editor_work_in_both_modes(
    tmp_path: Path, human_like_input: bool
) -> None:
    async with browser_env(tmp_path, {"/": FIXTURE_HTML}) as env:
        env.manager.settings.human_like_input = human_like_input
        session_id = await env.create("/")
        page = env.page(session_id)

        # 1. Hover menu opens and its item can be clicked.
        await env.manager.hover(session_id, selector="#menu-trigger")
        await env.manager.click(session_id, selector="#menu-item")
        assert await page.locator("#menu-result").text_content() == "menu-clicked"

        # 2. Type then Enter submits the form.
        await env.manager.type(session_id, selector="#search-input", text="alpha\n")
        assert await page.locator("#form-result").text_content() == "submitted:alpha"

        # 3. Clicking a host creates an editor and typing into it succeeds.
        await env.manager.click(session_id, selector="#editor-host")
        await env.manager.type(session_id, selector="#dynamic-editor", text="created on click")
        assert await page.locator("#editor-result").text_content() == "created on click"
