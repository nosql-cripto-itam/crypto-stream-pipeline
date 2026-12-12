import sys, time
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch()
    for url in sys.argv[1:]:
        page = b.new_page(viewport={"width": 1400, "height": 3000})
        page.goto(url); time.sleep(8)
        text = page.inner_text("body")
        print(url, "· «no disponible»:", text.count("no disponible"), "· gráficas plotly:", page.locator(".js-plotly-plot").count())
    b.close()
