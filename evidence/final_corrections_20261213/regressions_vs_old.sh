#!/usr/bin/env bash
# Corre las pruebas nuevas de C01–C03 contra el código ANTERIOR (ec9d9fa = código final de R01–R10;
# tests/conftest.py, scripts/disposable_cluster.py y dashboard/live.py no cambiaron hasta d419e0d).
# Todo en copias de `git archive` dentro de un directorio temporal: el directorio de trabajo no se toca.
#
# Sin tráfico por construcción:
#   C01: dobles de Docker y de pytest (`_fake_runner`, `_Recorder`); nada llama a Docker ni a pytest real.
#   C02: la sesión interna carga un paquete `cassandra` DOBLE (sin sockets) en lugar del driver; los
#        hilos tardíos se niegan a llamar si `Cluster` no es ese doble.
#   C03: sesiones y futuros dobles (`FakeSession`); nunca hay un Cluster real.
#
# Uso: bash evidence/final_corrections_20261213/regressions_vs_old.sh [REV_ANTERIOR]
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OLD="${1:-ec9d9fa}"
PY="$ROOT/.venv/bin/python"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/cb-c0x-old-XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
cd "$ROOT" || exit 1
git archive "$OLD" | tar -x -C "$WORK"
echo "código anterior: $(git rev-parse --short "$OLD") · pruebas nuevas: árbol de trabajo $(git rev-parse --short HEAD)"

echo
echo "=== C01: tests/unit/test_disposable_cluster.py (nuevo) contra scripts/disposable_cluster.py de $OLD ==="
cp tests/unit/test_disposable_cluster.py "$WORK/tests/unit/test_c01.py"
# El módulo anterior no tiene EXPECTED_TESTS: la prueba copiada recibe la misma lista (el contrato nuevo).
"$PY" - "$WORK/tests/unit/test_c01.py" <<'EOF'
import sys
from pathlib import Path
p = Path(sys.argv[1]); s = p.read_text(encoding="utf-8")
s = s.replace("SUITE = sorted(name for _, name in dc.EXPECTED_TESTS)", """SUITE = sorted([
    "test_roundtrip_preserva_decimales_y_es_idempotente", "test_analytics_no_puede_escribir_ni_borrar",
    "test_monitor_solo_lee_collector_status", "test_ingest_no_puede_leer_ticks",
    "test_sin_credenciales_o_superusuario_por_defecto_rechazado"])""")
p.write_text(s, encoding="utf-8")
EOF
(cd "$WORK" && "$PY" -m pytest -q -p no:cacheprovider -o addopts="" -rf tests/unit/test_c01.py \
    -k "five_expected or complete_suite or retarget" 2>&1 | grep -E "^FAILED|passed|failed")

echo
echo "=== C02: tests/unit/test_connection_guard.py (nuevo) contra tests/conftest.py de $OLD ==="
mkdir -p "$WORK/c02"
mkdir -p "$WORK/c02/tests"
cp "$WORK/tests/conftest.py" "$WORK/c02/tests/conftest.py"
sed 's|^ROOT = Path(__file__).resolve().parents\[2\]|ROOT = Path(__file__).resolve().parent|' \
    tests/unit/test_connection_guard.py > "$WORK/c02/test_c02.py"
(cd "$WORK/c02" && "$PY" -m pytest -q -p no:cacheprovider -p pytester -o addopts="" -rf \
    --rootdir="$WORK/c02" test_c02.py -k "late_thread or keeps_its_window" 2>&1 \
    | grep -E "^E   |^FAILED|passed|failed")

echo
echo "=== C03: tests/dashboard/test_live.py (nuevo) contra dashboard/live.py de $OLD ==="
cp tests/dashboard/test_live.py "$WORK/tests/dashboard/test_live.py"
(cd "$WORK" && "$PY" -m pytest -q -p no:cacheprovider -o addopts="" -rf tests/dashboard/test_live.py \
    -k "expired_waiting or after_its_deadline" 2>&1 | grep -E "^E   |^FAILED|passed|failed")

echo
echo "=== C03: cuántas consultas CQL envía el pedido vencido (repro de Codex, reloj falso) ==="
for tree in "$WORK" "$ROOT"; do
  (cd "$tree" && "$PY" - <<'EOF'
import sys, threading, time
from concurrent.futures import Future
sys.path.insert(0, ".")
from dashboard import live, data
sys.path.insert(0, "tests/dashboard")
import test_live as t  # dobles: _ticks_session, FakeClock

class MP:  # monkeypatch mínimo para _client_with
    def setattr(self, obj, name, value=None):
        if value is None and isinstance(obj, str):
            return
        setattr(obj, name, value)
    def setenv(self, k, v):
        import os; os.environ[k] = v
    def delenv(self, k, raising=True):
        import os; os.environ.pop(k, None)

session = t._ticks_session(10)
client = t._client_with(MP(), {"analytics": (session.cluster, session)})
clock = t.FakeClock()
real_time, real_wait = live.time, live.wait
live.time = clock
prev = Future(); client._chart_job, client._chart_deadline = prev, clock.now + 10
def finishes(fs, timeout=None):
    if prev.done():
        return real_wait(fs, timeout=timeout)
    clock.now += 1.5          # el plazo de B (1 s) vence esperando...
    prev.set_result((None, False))  # ...y entonces termina la gráfica de A
    return real_wait(fs, timeout=0)
live.wait = finishes
try:
    client.recent_ticks("BTC-USD", budget_s=1.0)
    print("  sin error")
except data.SourceMissing as exc:
    print(f"  SourceMissing: {exc}")
job = client._chart_job
if job is not prev:
    try:
        job.result(timeout=2)
    except BaseException:
        pass
print(f"  {live.__file__.split('/')[-3]}: trabajo nuevo encolado = {job is not prev}; consultas CQL enviadas = {len(session.sent)}")
live.time, live.wait = real_time, real_wait
client.close(wait_s=1)
EOF
  )
done
