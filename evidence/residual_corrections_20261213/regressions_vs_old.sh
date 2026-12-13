#!/usr/bin/env bash
# Corre las pruebas nuevas de los tres residuos de C01–C03 contra el código ANTERIOR (f12cde7: el
# HEAD que revisó Codex; su código es el de ec2102f). Todo en copias de `git archive` dentro de un
# directorio temporal: el directorio de trabajo no se toca.
#
# Sin tráfico por construcción:
#   C01: dobles de Docker y de pytest (`_fake_runner`, `_Recorder`); el único pytest real escribe un
#        informe JUnit de cinco pruebas vacías en un directorio temporal (sin red ni Docker).
#   C02: la sesión interna carga un paquete `cassandra` DOBLE (sin sockets) en lugar del driver; el
#        hilo se niega a llamar si `Cluster` no es ese doble. Destino 127.0.0.1:9, nunca un clúster.
#   C03: sesiones y futuros dobles (`FakeSession`) y reloj falso; nunca hay un Cluster real.
#
# Uso: bash evidence/residual_corrections_20261213/regressions_vs_old.sh [REV_ANTERIOR]
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OLD="${1:-f12cde7}"
PY="$ROOT/.venv/bin/python"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/cb-residual-old-XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
cd "$ROOT" || exit 1
git archive "$OLD" | tar -x -C "$WORK"
echo "código anterior: $(git rev-parse --short "$OLD") · pruebas nuevas: árbol de trabajo $(git rev-parse --short HEAD)"

echo
echo "=== C01: tests/unit/test_disposable_cluster.py (nuevo) contra scripts/disposable_cluster.py de $OLD ==="
# El módulo anterior no tiene JUNIT_OUTCOMES (lo usa el armador de informes de la prueba).
sed 's/dc\.JUNIT_OUTCOMES/("skipped", "failure", "error")/' \
    tests/unit/test_disposable_cluster.py > "$WORK/tests/unit/test_c01.py"
(cd "$WORK" && "$PY" -m pytest -q -p no:cacheprovider -o addopts="" -rf tests/unit/test_c01.py \
    -k "contradictory or unexpected_report or malformed or supported_pytest" 2>&1 \
    | grep -E "^FAILED|(passed|failed).* in [0-9.]+s")

echo
echo "=== C02: tests/unit/test_connection_guard.py (nuevo) contra tests/conftest.py de $OLD ==="
mkdir -p "$WORK/c02/tests"
cp "$WORK/tests/conftest.py" "$WORK/c02/tests/conftest.py"
sed 's|^ROOT = Path(__file__).resolve().parents\[2\]|ROOT = Path(__file__).resolve().parent|' \
    tests/unit/test_connection_guard.py > "$WORK/c02/test_c02.py"
(cd "$WORK/c02" && "$PY" -m pytest -q -p no:cacheprovider -p pytester -o addopts="" -rf \
    --rootdir="$WORK/c02" test_c02.py -k "resumed_after_its_window" 2>&1 \
    | grep -E "^E   |^FAILED|(passed|failed).* in [0-9.]+s")

echo
echo "=== C03: tests/dashboard/test_live.py (nuevo) contra dashboard/live.py de $OLD ==="
cp tests/dashboard/test_live.py "$WORK/tests/dashboard/test_live.py"
(cd "$WORK" && "$PY" -m pytest -q -p no:cacheprovider -o addopts="" -rf tests/dashboard/test_live.py \
    -k "inspecting_the_previous" 2>&1 | grep -E "^E   |^FAILED|(passed|failed).* in [0-9.]+s")

echo
echo "=== Las mismas pruebas contra el árbol de trabajo ==="
"$PY" -m pytest -q -p no:cacheprovider -o addopts="" \
    tests/unit/test_disposable_cluster.py tests/unit/test_connection_guard.py tests/dashboard/test_live.py \
    -k "contradictory or unexpected_report or malformed or supported_pytest or resumed_after_its_window or inspecting_the_previous" \
    2>&1 | grep -E "^FAILED|(passed|failed).* in [0-9.]+s"
