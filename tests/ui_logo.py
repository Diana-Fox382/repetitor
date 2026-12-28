"""Черепок в Special for sis, общий логотип в других темах, без перекрытия кнопок."""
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
    p.evaluate("document.body.classList.add('frameless')")
    p.evaluate("for (const id of ['#bJour', '#bClean']) document.querySelector(id).hidden = false")
    for theme in ("classic","glass","soft","soft-mint","clay","sis","classic"):
        p.evaluate("applyTheme",theme)
        expect(p.locator("#appFavicon")).to_have_attribute(
            "href", "img/sis-logo.png" if theme == "sis" else "img/repetitor-logo.png")
        for width in (360,380,441,500,521,712):
            p.set_viewport_size({"width":width,"height":780})
            for selector in (".brand img.app-logo",".who img.app-logo"):
                img=p.locator(selector).first
                target = 48 if selector.startswith(".brand") else 20
                if theme == "sis":
                    target = 48 if target == 48 else 16
                    expect(img).to_be_hidden()
                    assert img.evaluate("""(e, target)=>{
                        const s = getComputedStyle(e.parentElement, "::before");
                        const style = getComputedStyle(document.documentElement);
                        const mask = style.getPropertyValue(target === 48 ? "--i-skull" : "--i-skull6").trim();
                        return !!mask && s.display === "block" && s.maskImage === mask &&
                            s.width === target + "px" && s.height === target + "px";
                    }""", target), (theme,width,selector)
                else:
                    expect(img).to_be_visible()
                    expect(img).to_have_css("width", f"{target}px")
                    expect(img).to_have_css("height", f"{target}px")
                    assert img.evaluate("(e)=>e.complete && e.naturalWidth === 512 && getComputedStyle(e).maskImage === 'none'"),(theme,width)
            for control in p.locator(".top button:visible").all():
                rect = control.bounding_box()
                assert rect["x"] >= 0 and rect["x"] + rect["width"] <= width, (theme, width, control.get_attribute("id"))
            bar = p.locator(".top").bounding_box()
            logo = p.locator(".brand .app-logo").bounding_box()
            if theme == "sis":
                brand = p.locator(".brand").bounding_box()
                assert brand["height"] == 48
                logo = dict(x=brand["x"], y=brand["y"], width=48, height=48)
            assert logo["x"] + logo["width"] <= p.locator(".top button:visible").first.bounding_box()["x"], (theme, width)
            assert bar["y"] <= logo["y"] and logo["y"] + logo["height"] <= bar["y"] + bar["height"]
    assert not p.locator(".brand b,.who b").count()
    assert not errors,errors
    b.close()
print("PASS butterfly and sister skull switch in all themes, six widths, no cropped controls")
