"""Offline mobile rendering checks. Requires Playwright and Chromium for development only."""
import os
from playwright.sync_api import sync_playwright
from pathlib import Path

def exercise(browser,width):
    assets=Path(__file__).resolve().parent/"web/assets"
    origin="https://app.invalid"
    shell="""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="stylesheet" href="/app.css"><button id="installBtn" hidden></button>
    <main id="app"><section id="page-gex" class="page"></section><section id="page-desk" class="page"></section></main>
    <script>
    window.MobileCascade={migrate(){}};
    window.Hosted={pages:["desk"],render(){},health(){},pauseVolume(){},start(){showPage("gex")}};
    </script><script src="/app.js"></script>"""
    ctx=browser.new_context(viewport=dict(width=width,height=780),is_mobile=True,has_touch=True,service_workers='block')
    page=ctx.new_page()
    page.set_default_timeout(3000)
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    gx=dict(available=True,ticker="SOXL",chain_source="OCC daily open interest",
            volatility_estimated=True,volatility_through="2026-12-22",chain_as_of="2026-12-23T11:05:00-05:00",
            returns=20,hv_pct=38.2,options_count=4,call_wall=101,put_wall=99,spot=100,net_gex_mm=1.2,
            zero_gamma_spot=None,history_lagged=True)
    def router(route):
        path=route.request.url.removeprefix(origin)
        if path=="/":return route.fulfill(body=shell,content_type="text/html")
        if path in ("/app.css","/app.js"):return route.fulfill(path=assets/path[1:])
        if path=="/api/gex/analyze":return route.fulfill(json={"gex":gx,"price_info":{"price":100}})
        if path=="/api/health":return route.fulfill(json={"ok":True})
        return route.abort()
    page.route("**/*",router)
    page.goto(origin)
    page.locator("#gexTicker").fill("SOXL")
    page.locator("#gexRun").click()
    out=page.locator("#gexResult")
    out.get_by_text("Estimated IV",exact=False).first.wait_for()
    msg=out.inner_text()
    for label in ("OCC daily open interest","Retrieved","2026-12-22","38.2%","one session behind","$101.00","$99.00","Open interest date unknown"):
        assert label in msg,(label,msg)
    assert "$0.00" not in msg
    for name in ("optionsNote","bounceWallBlock"):
        text=page.evaluate("([name,g]) => window[name](g)",[name,gx])
        assert "Estimated IV" in text and "2026-12-22" in text and "Retrieved" in text
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    gx.update(available=False,reason='Offline <img src=x>')
    page.locator("#gexRun").click()
    out.get_by_text("Offline",exact=False).first.wait_for()
    assert "$101.00" not in out.inner_text() and not out.locator('img').count()
    gx.update(available=True,chain_source="Yahoo Finance options",volatility_estimated=False,history_lagged=False)
    page.locator("#gexRun").click()
    out.get_by_text("Listed IV",exact=False).first.wait_for()
    assert "Estimated IV" not in out.inner_text() and not errors,errors
    ctx.close()
    print(width,"OCC, freshness, unavailable and Yahoo recovery passed")

if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        for width in (320, 390, 768):
            exercise(browser, width)
        browser.close()
