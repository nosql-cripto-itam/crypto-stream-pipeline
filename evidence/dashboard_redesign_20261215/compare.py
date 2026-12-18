import sys
from pathlib import Path
import base64
def uri(f): return 'data:image/png;base64,' + base64.b64encode(Path(f).read_bytes()).decode()
from playwright.sync_api import sync_playwright
root = Path(sys.argv[1]).resolve()
titles = {"mercado": "01 Mercado", "resiliencia": "02 Resiliencia", "analitica": "03 Spark", "traza": "04 Trazabilidad"}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=str(Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"))
    pg = b.new_page(viewport={"width": 2000, "height": 700})
    for k, t in titles.items():
        html = f"""<html><body style="margin:0;background:#0B0C0F;color:#F3F0E8;font-family:sans-serif">
<div style="padding:24px 32px 8px;font-size:30px">{t} · antes y después (1920×1080, modo grabado, primera pantalla)</div>
<div style="display:flex;gap:24px;padding:8px 32px 32px">
<figure style="margin:0;flex:1"><figcaption style="font-size:22px;color:#9A9EA7;margin-bottom:8px">Antes (06cdc17)</figcaption><img src="{uri(root / "before" / (k + ".png"))}" style="width:100%;border:1px solid #262A31"></figure>
<figure style="margin:0;flex:1"><figcaption style="font-size:22px;color:#9A9EA7;margin-bottom:8px">Después</figcaption><img src="{uri(root / "after" / (k + ".png"))}" style="width:100%;border:1px solid #262A31"></figure>
</div></body></html>"""
        pg.set_content(html, wait_until="load")
        pg.screenshot(path=str(root / f"comparacion_{k}.png"), full_page=True)
    b.close()
