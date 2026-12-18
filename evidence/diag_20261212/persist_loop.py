"""Por nodo: una sesión abierta una vez (cb_monitor y cb_analytics) consultada cada ronda, más una
conexión nueva por ronda. Coordinador fijo = ese nodo. Solo lectura."""
import json, sys, time
from datetime import UTC, datetime
from pathlib import Path
ROOT = Path(sys.argv[1]); sys.path.insert(0, str(ROOT / "src"))
from coinbase_pipeline import config
config.load_dotenv(ROOT / ".env")
from cassandra import ConsistencyLevel
from cassandra.auth import PlainTextAuthProvider
from cassandra.cluster import Cluster, ExecutionProfile, EXEC_PROFILE_DEFAULT
from cassandra.connection import DefaultEndPoint
from cassandra.policies import HostFilterPolicy, RoundRobinPolicy
BUCKET = datetime(2026, 11, 23, 18, 45, tzinfo=UTC)
def mk(port, role, timeout=6):
    u, p = config.credentials(role)
    prof = ExecutionProfile(load_balancing_policy=HostFilterPolicy(RoundRobinPolicy(), lambda h, port=port: h.endpoint.port == port),
                            consistency_level=ConsistencyLevel.LOCAL_QUORUM, request_timeout=3)
    return Cluster(contact_points=[DefaultEndPoint("127.0.0.1", port)], auth_provider=PlainTextAuthProvider(u, p),
                   execution_profiles={EXEC_PROFILE_DEFAULT: prof}, connect_timeout=timeout, protocol_version=5)
def kind(e):
    m = str(getattr(e, "errors", e))
    return "auth-timeout" if "Unable to perform authentication" in m else "conn-timeout" if "Timed out creating" in m else type(e).__name__
persist = {}
for port in (19041, 19042, 19043):
    for role in ("monitor", "analytics"):
        for _ in range(10):  # abrir la sesión persistente puede requerir varios intentos
            c = mk(port, role)
            try:
                persist[(port, role)] = (c, c.connect()); break
            except Exception:
                c.shutdown(); time.sleep(3)
print(json.dumps({"opened": [f"{p}:{r}" for p, r in persist]}), flush=True)
stmts = {}
for r in range(int(sys.argv[2])):
    row = {"at": datetime.now(UTC).strftime("%H:%M:%S")}
    for port in (19041, 19042, 19043):
        cell = []
        for role, cql, params in (("monitor", "SELECT collector_id FROM crypto.collector_status", None),
                                  ("analytics", "SELECT trade_id FROM crypto.ticks_by_product_bucket WHERE product_id=%s AND bucket_start=%s LIMIT 1", ("BTC-USD", BUCKET))):
            if (port, role) not in persist:
                cell.append(f"{role[0]}:nosess"); continue
            t = time.perf_counter()
            try:
                persist[(port, role)][1].execute(cql, params)
                cell.append(f"{role[0]}:{1000*(time.perf_counter()-t):.0f}")
            except Exception as e:
                cell.append(f"{role[0]}:FAIL-{kind(e)}")
        c = mk(port, "monitor"); t = time.perf_counter()
        try:
            c.connect(); cell.append(f"new:{1000*(time.perf_counter()-t):.0f}")
        except Exception as e:
            cell.append(f"new:FAIL-{kind(e)}")
        finally:
            c.shutdown()
        row[port] = " ".join(cell)
    print(json.dumps(row), flush=True)
    time.sleep(10)
for c, _ in persist.values():
    c.shutdown()
