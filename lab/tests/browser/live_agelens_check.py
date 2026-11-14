"""Real-site check (uses the live AgeLens site and one model call per case).

usage: python tests/browser/live_agelens_check.py <project dir> DEMO-C01,DEMO-C02
"""
import sys, time
sys.path.insert(0, sys.argv[1])
import demo_data
from playwright.sync_api import sync_playwright
CV = dict((c[0], c[2]) for c in demo_data.CVS); AD = dict((a[0], a[2]) for a in demo_data.ADS)
cases = [c for c in demo_data.CASES if c[0] in sys.argv[2].split(",")]
with sync_playwright() as pw:
    br = pw.chromium.launch()
    for case_id, cv, ad, gold, reason in cases:
        pg = br.new_page()
        pg.goto("https://agelens-sepol425.onrender.com/#/seeker", timeout=120000)
        pg.wait_for_selector("#f-adtext", timeout=60000)
        pg.fill("#f-adtext", AD[ad])
        pg.fill("#f-quick", CV[cv][:1000])
        pg.click("text=Fill in for me")
        pg.wait_for_timeout(1500)
        said = pg.inner_text("#quick-said") if pg.locator("#quick-said").count() else ""
        vals = pg.eval_on_selector_all("input:not([type=file]):not([type=checkbox]), select",
                                       "els => els.filter(e => e.value).map(e => e.id + '=' + e.value)")
        t = time.time()
        pg.click("text=Check this ad")
        pg.wait_for_function("() => !/Building your answer|Checking…/.test(document.querySelector('main').innerText)", timeout=90000)
        pg.wait_for_timeout(1500)
        full = pg.inner_text("main")
        i = full.find("Fill in an example question")
        main = full[i + 27:]
        i = 0
        print(f"===== {case_id}  CV {cv} + {ad}  gold={gold} ({reason})  answer in {time.time()-t:.1f}s")
        print("quick fill said:", said.strip()[:200])
        print("filled:", vals)
        print(main[i: i + 2200] if i >= 0 else main[:2200])
        pg.close()
    br.close()
