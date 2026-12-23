"""Интерфейс Chromium и настоящее локальное сохранение с имитацией OpenRouter."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import MagicMock, patch

from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import connections
import core
import tutor

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR


def provider(ident, name, image, output="text"):
    return {"id": ident, "name":name, "architecture":{
        "input_modalities":["text", "image"] if image else ["text"], "output_modalities":[output]
    }}


def response(url, **kw):
    assert url == connections.OPENROUTER_URL + "/models/user"
    assert not kw["allow_redirects"]
    key=kw["headers"]["Authorization"]
    assert "dd-fake-key" not in key
    seen.append(key)
    result=MagicMock(status_code=401 if key=="Bearer incorrect" else 200)
    result.__enter__.return_value=result
    result.json.return_value={"data":[
        provider("lab/vision", "Lab Vision", True),
        provider("orb/second:free", "Orb Second", True),
        provider("lab/text", "Lab Text", False),
        provider("lab/draw", "Lab Draw", True, "image"),
    ]}
    return result


seen=[]
with tempfile.TemporaryDirectory(prefix="repetitor-openrouter-") as tmp, sync_playwright() as pw:
    root=Path(tmp)
    ui=root/"ui"
    shutil.copytree(ROOT/"ui",ui,ignore=shutil.ignore_patterns("tmp","bg"))
    (ui/"tmp").mkdir()
    conf=root/"config.json"
    core.save_config(conf,{"base_url":"https://example.invalid/v1","api_key":"dd-fake-key","model":"gpt/fixture",
                           "update_check":False,"voice_enabled":False})
    opts = {"executable_path":os.environ["REPETITOR_TEST_BROWSER"]} if os.environ.get("REPETITOR_TEST_BROWSER") else {}
    with patch.multiple(tutor,CONFIG_PATH=conf,HISTORY_DIR=root/"history",JOURNALS_DIR=root/"journals",
                        TMP_DIR=ui/"tmp",UI_DIR=ui,USAGE_PATH=root/"usage.json"), \
        patch.object(tutor.updates,"take_result",return_value=None), \
        patch.object(tutor.openrouter_catalog.requests,"get",side_effect=response):
        app=tutor.Api()
        app._started.set()
        app._drop_hooked=True
        b=pw.chromium.launch(**opts)
        p=b.new_page(viewport={"width":460,"height":820})
        p.set_default_timeout(5000)
        errors=[]
        p.on("pageerror",lambda e:errors.append(str(e)))
        allowed={"ready","get_settings","save_settings","connection_save","connection_select","theme_chrome","openrouter_models"}
        def call(_src,name,args):
            assert name in allowed
            return getattr(app,name)(*args)
        p.expose_binding("callRep",call)
        p.add_init_script("window.pywebview={api:Object.fromEntries("+json.dumps(list(allowed))+
                          ".map(k=>[k,(...args)=>window.callRep(k,args)]))};")
        p.goto((ui/"index.html").as_uri())
        p.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        def l(id):return p.locator("#"+id)
        def status(text):expect(l("sConnStatus")).to_contain_text(text)
        def wait_catalog():expect(l("sOrPick").locator('option[value="lab/vision"]')).to_have_count(1)
        l("bSet").click()
        expect(p.get_by_label("Формат модели")).to_be_visible()
        l("sFmt").select_option("openrouter")
        expect(l("sManualModel")).to_be_hidden()
        expect(l("sUrl")).to_have_value(connections.OPENROUTER_URL)
        expect(l("sUrl")).to_have_attribute("readonly","")
        assert app.openrouter_models("legacy").get("error") and not seen
        l("sKey").fill("incorrect")
        expect(l("sOrStatus")).to_contain_text("не принял ключ")
        l("sKey").fill("or-test-only")
        wait_catalog()
        assert seen[-1]=="Bearer or-test-only"
        expect(l("sOrPick").locator('option[value="lab/text"]')).to_have_count(0)
        l("sOrAll").check()
        expect(l("sOrPick").locator('option[value="lab/text"]')).to_have_count(1)
        expect(l("sOrPick").locator('option[value="lab/draw"]')).to_have_count(0)
        l("sOrAll").uncheck()
        l("sOrSearch").fill("second")
        expect(l("sOrPick").locator('option[value="orb/second:free"]')).to_have_count(1)
        expect(l("sOrPick").locator('option[value="lab/vision"]')).to_have_count(0)
        l("sOrSearch").fill("")
        l("sOrPick").select_option("lab/vision")
        status("Подключение и модель сохранены")
        assert app._cfg["model"]=="lab/vision" and app._cfg["api_format"]=="openrouter"
        assert len(app._cfg["connection_profiles"])==2
        assert app._cfg["connection_profiles"][0]["api_key"]=="dd-fake-key"
        assert l("sKey").input_value()=="" and "or-test-only" not in json.dumps(app.get_settings())
        l("sModelName").fill("Мой урок")
        status("Подключение и модель сохранены")
        l("sOrPick").select_option("orb/second:free")
        status("Подключение и модель сохранены")
        l("sOrPick").select_option("lab/vision")
        status("Подключение и модель сохранены")
        assert [m["model"] for m in app._cfg["connection_profiles"][1]["models"]]==["lab/vision","orb/second:free"]
        expect(l("sModelName")).to_have_value("Мой урок")
        assert tutor.Api()._cfg["model"]=="lab/vision"
        l("sClose").click()
        l("bSet").click()
        wait_catalog()
        assert l("sFmt").input_value()=="openrouter" and l("sOrPick").input_value()=="lab/vision"
        expect(l("sKey")).to_have_value("")
        l("sProfile").select_option("legacy")
        expect(l("sFmt")).to_have_value("openai")
        expect(l("sOpenRouter")).to_be_hidden()
        expect(l("sModel")).to_have_value("gpt/fixture")
        assert not errors,errors
        b.close()

print("PASS OpenRouter format, automatic catalog by key, errors, search, vision filter, saved selection, existing profile unchanged.")
