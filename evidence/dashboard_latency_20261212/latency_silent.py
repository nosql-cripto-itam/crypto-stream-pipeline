import importlib.util, os, socket, sys, time
from pathlib import Path
ROOT = Path(sys.argv[1]); sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "src"))
socks = []
for _ in range(3):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(64); socks.append(s)
os.environ["CB_CASSANDRA_HOSTS"] = ",".join(f"127.0.0.1:{s.getsockname()[1]}" for s in socks)
spec = importlib.util.spec_from_file_location("dashboard.old_data", sys.argv[2])
old = importlib.util.module_from_spec(spec); sys.modules["dashboard.old_data"] = old; spec.loader.exec_module(old)
from dashboard import live
oc, nc = old.LiveClient(), live.LiveClient()
for r in range(6):
    t = time.perf_counter()
    for fn in (oc.status, oc.latest):
        try: fn()
        except Exception: pass
    told = time.perf_counter() - t
    t = time.perf_counter(); s = nc.observe(live.probe_nodes()); tnew = time.perf_counter() - t
    print(f"refresco {r}: anterior {told:.2f} s · nuevo {tnew:.2f} s ({'conectando' if s.connecting else s.status_error})", flush=True)
    time.sleep(5)
nc.close()
