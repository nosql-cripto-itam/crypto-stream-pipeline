"""Observación acotada: cada 15 s, una conexión autenticada nueva por nodo (cb_monitor)."""
import json, sys, time
from datetime import UTC, datetime
from pathlib import Path
ROOT = Path(sys.argv[1]); sys.path.insert(0, str(ROOT / "src"))
from coinbase_pipeline import config
config.load_dotenv(ROOT / ".env")
from cassandra.auth import PlainTextAuthProvider
from cassandra.cluster import Cluster, ExecutionProfile, EXEC_PROFILE_DEFAULT
from cassandra.connection import DefaultEndPoint
from cassandra.policies import HostFilterPolicy, RoundRobinPolicy
rounds = int(sys.argv[2])
u, p = config.credentials("monitor")
for r in range(rounds):
    row = {"at": datetime.now(UTC).strftime("%H:%M:%S")}
    for port in (19041, 19042, 19043):
        prof = ExecutionProfile(load_balancing_policy=HostFilterPolicy(RoundRobinPolicy(), lambda h, port=port: h.endpoint.port == port), request_timeout=3)
        c = Cluster(contact_points=[DefaultEndPoint("127.0.0.1", port)], auth_provider=PlainTextAuthProvider(u, p),
                    execution_profiles={EXEC_PROFILE_DEFAULT: prof}, connect_timeout=6, protocol_version=5)
        t = time.perf_counter()
        try:
            s = c.connect(); s.execute("SELECT collector_id FROM crypto.collector_status")
            row[port] = f"ok {1000*(time.perf_counter()-t):.0f}"
        except Exception as e:
            msg = str(getattr(e, "errors", e))
            kind = "auth-timeout" if "Unable to perform authentication" in msg else "conn-timeout" if "Timed out creating" in msg else type(e).__name__
            row[port] = f"FAIL {kind} {1000*(time.perf_counter()-t):.0f}"
        finally:
            c.shutdown()
    print(json.dumps(row), flush=True)
    time.sleep(max(0, 15 - (time.perf_counter() % 1)))
