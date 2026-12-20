"""Chromium + реальный мост сохранения; только вымышленные ключи и каталог."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import MagicMock, patch

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import connections
import core
import tutor

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
seen = []
def response(url, **kw):
    assert not kw["allow_redirects"] and kw["stream"]
    key = kw["headers"]["Authorization"]
    seen.append((url,key))
    allowed = {
        ("https://apiddt.com/v1/models", "Bearer fake-first"): ["incumbent", "lab/fast", "lab/fast"],
        ("https://ddtnew.com/v1/models", "Bearer fake-second"): ["second-channel/vision"],
    }
    assert (url,key) in allowed or key=="Bearer rejected", (url,key)
    result=MagicMock(status_code=401 if key=="Bearer rejected" else 200)
    result.__enter__.return_value=result
    result.iter_content.return_value=[json.dumps({"data":[{"id":i,"name":"Fast Lab" if i=="lab/fast" else ""} for i in allowed.get((url,key),[])]+[{"id":"bad\nmodel"}]}).encode()]
    return result

with tempfile.TemporaryDirectory(prefix="rep-ddtokens-") as tmp, sync_playwright() as pw:
    root=Path(tmp)
    ui=root/"ui"
    shutil.copytree(ROOT/"ui",ui,ignore=shutil.ignore_patterns("tmp","bg"))
    (ui/"tmp").mkdir()
    conf=root/"config.json"
    initial=connections.load(core.DEFAULTS | {"base_url":"https://apiddt.com/v1","api_key":"fake-first","model":"incumbent",
        "api_format":"anthropic","update_check":False,"voice_enabled":False})
    first=initial["active_profile"]
    initial=connections.save(initial,{"base_url":"https://ddtnew.com/v1","api_key":"fake-second","model":"old-second",
        "api_format":"openai","profile_name":"Второй канал"})
    second=initial["active_profile"]
    initial=connections.select(initial,first)
    core.save_config(conf,initial)
    with patch.multiple(tutor,CONFIG_PATH=conf,HISTORY_DIR=root/"history",JOURNALS_DIR=root/"journals",
                        TMP_DIR=ui/"tmp",UI_DIR=ui,USAGE_PATH=root/"usage.json"), \
        patch.object(tutor.updates,"take_result",return_value=None), \
        patch.object(tutor.ddtokens_catalog.requests,"get",side_effect=response):
        a=tutor.Api()
        a._started.set()
        a._drop_hooked=True
        for bad in ("http://apiddt.com/v1","https://apiddt.com.evil.invalid/v1","https://apiddt.com@evil.invalid/v1",
                    "https://not-ddt.invalid/v1","https://ddtnew.com:8888/v1","https://apiddt.com/v1?key=x"):
            assert a.ddtokens_models(first,bad,"new-key").get("error")
        assert a.ddtokens_models(first,"https://ddtnew.com/v1").get("error")
        assert not seen
        opts={"executable_path":os.environ["REPETITOR_TEST_BROWSER"]} if os.environ.get("REPETITOR_TEST_BROWSER") else {}
        b=pw.chromium.launch(**opts)
        p=b.new_page(viewport={"width":490,"height":830})
        errors=[]
        p.on("pageerror",lambda e:errors.append(str(e)))
        bridge={"ready","get_settings","connection_save","connection_select","theme_chrome","ddtokens_models","openrouter_models"}
        def call(_src,name,args):
            assert name in bridge,name
            return getattr(a,name)(*args)
        p.expose_binding("callRep",call)
        p.add_init_script("window.pywebview={api:Object.fromEntries("+json.dumps(list(bridge))+
                          ".map(k=>[k,(...args)=>window.callRep(k,args)]))};")
        p.goto((ui/"index.html").as_uri())
        p.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        def l(i): return p.locator("#"+i)
        l("bSet").click()
        expect(l("sDdtPick").locator('option[value="lab/fast"]')).to_have_count(1)
        expect(l("sFmt")).to_have_value("anthropic")
        l("sDdtSearch").fill("fast lab")
        expect(l("sDdtPick").locator('option[value="incumbent"]')).to_have_count(0)
        l("sDdtSearch").fill("")
        l("sDdtPick").select_option("lab/fast")
        expect(l("sConnStatus")).to_contain_text("Подключение и модель сохранены")
        assert a._cfg["model"]=="lab/fast" and a._cfg["api_format"]=="anthropic"
        l("sModelName").fill("Любимая")
        expect(l("sConnStatus")).to_contain_text("Подключение и модель сохранены")
        for ident in ("incumbent","lab/fast"):
            l("sDdtPick").select_option(ident)
            expect(l("sConnStatus")).to_contain_text("Подключение и модель сохранены")
        expect(l("sModelName")).to_have_value("Любимая")
        assert a._cfg["model"]=="lab/fast"
        l("sProfile").select_option(second)
        expect(l("sDdtPick").locator('option[value="second-channel/vision"]')).to_have_count(1)
        expect(l("sDdtPick").locator('option[value="lab/fast"]')).to_have_count(0)
        assert seen[-1]==("https://ddtnew.com/v1/models","Bearer fake-second")
        l("sDdtPick").select_option("second-channel/vision")
        expect(l("sConnStatus")).to_contain_text("Подключение и модель сохранены")
        assert tutor.Api()._cfg["model"]=="second-channel/vision" and a._cfg["api_format"]=="openai"
        l("sDdtReload").click()
        expect(l("sDdtPick").locator('option[value="second-channel/vision"]')).to_have_count(1)
        expect(l("sManualModel")).to_be_visible()
        wrong=a.ddtokens_models(second,"https://ddtnew.com/v1","rejected")
        assert "не принял ключ" in wrong["error"] and "rejected" not in str(wrong)
        assert len(a._cfg["connection_profiles"][0]["models"])==2
        assert "fake-first" not in json.dumps(a.get_settings())
        assert not errors,errors
print("PASS DDTokens per-key catalogs, two hosts and formats, search, no duplicates, manual fallback, no credential leak")
