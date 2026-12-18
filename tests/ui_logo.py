"""Один логотип шапки и ответов в каждой теме и при узком окне."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
opts = {"executable_path": os.environ["REPETITOR_TEST_BROWSER"]} if os.environ.get("REPETITOR_TEST_BROWSER") else {}
with sync_playwright() as pw:
    b = pw.chromium.launch(**opts)
    p = b.new_page(viewport={"width":400,"height":780})
    p.set_default_timeout(4000)
    errors=[]
    p.on("pageerror",lambda e:errors.append(str(e)))
    p.goto((ROOT/"ui/index.html").as_uri())
    p.evaluate("noteMessage('Тест', ['Сообщение'])")
    for theme in ("classic","glass","soft","soft-mint","clay","sis"):
        p.evaluate("applyTheme",theme)
        for width in (360,500):
            p.set_viewport_size({"width":width,"height":780})
            for selector in (".brand img.app-logo",".who img.app-logo"):
                img=p.locator(selector).first
                expect(img).to_be_visible()
                target = 36 if selector.startswith(".brand") else 16
                expect(img).to_have_css("width", f"{target}px")
                expect(img).to_have_css("height", f"{target}px")
                assert img.evaluate("(e)=>e.complete && e.naturalWidth === 512 && getComputedStyle(e).maskImage === 'none'"),(theme,width)
            p.evaluate("document.body.classList.add('frameless')")
            assert p.locator(".top #bSet").bounding_box()["x"] + p.locator(".top #bSet").bounding_box()["width"] <= width
    assert not p.locator(".brand b,.who b").count()
    assert not errors,errors
    b.close()
print("PASS same new logo in six themes, no old marks, native settings button in viewport")
