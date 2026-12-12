"""Playwright HTML screenshot helper (headless Chromium, scale factor 1)."""

from __future__ import annotations

import io

from PIL import Image


def screenshot_html(html_text: str, width: int, height: int) -> Image.Image:
    """Render a self-contained HTML document to an RGB PNG image."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
            )
            page.set_content(html_text, wait_until="load")
            page.evaluate("document.fonts.ready.then(() => true)")
            png = page.screenshot(
                type="png", clip={"x": 0, "y": 0, "width": width, "height": height}
            )
        finally:
            browser.close()
    return Image.open(io.BytesIO(png)).convert("RGB")
