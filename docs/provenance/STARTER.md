# Procedencia del starter

Este repositorio parte de un paquete inicial entregado como ZIP. Este documento registra de dónde viene, qué contenía y cómo se incorporó, para que cualquier diferencia posterior pueda atribuirse con precisión.

## Origen

| Campo | Valor |
|---|---|
| Archivo | `coinbase_migration_starter.zip` |
| SHA-256 | `3422cf6a7d4b263da4c66a793edb19a72f26327f759a9004f2bf6d454723b9dc` |
| Tamaño | 11 574 bytes |
| Fecha de los archivos internos | 2026-11-19 |
| Incorporado | 2026-11-23 |
| Commit baseline | etiqueta local `starter-baseline` |

Para ver el starter tal como llegó: `git show starter-baseline --stat` o `git checkout starter-baseline -- <ruta>`.

## Inventario (6 archivos y 6 directorios, el único directorio vacío es `data/probe/`)

| Ruta | SHA-256 |
|---|---|
| `.gitignore` | `885000bfdc382707db73b3fda561b0e28e0a9abc46266d80f27b33e3af34e294` |
| `README.md` | `02578123af9dfe9ab89e1dbdaa6c3c6a865f67b15661fd4fadb3d15e1e23d97a` |
| `docs/plan_de_migracion.md` | `f962c509e899dac545951aed11d72cddf5aeadff0e4348b90bd2aa8b4433d088` |
| `requirements.txt` | `ec896769f2f9c5e550b344484f2cc84da175b5f182bcacdd32c4d4c2751ee9b8` |
| `scripts/probe_coinbase.py` | `7c4eb8155e127c513f8dd600a06d1c453c0197f53fee78e718b87555c64abd16` |
| `tests/test_probe.py` | `bbf8dcb515997078cd708d0bd6cf09186e3e61bf7a73d975670b2e263381cbd3` |

`data/probe/` está vacío y Git no versiona directorios vacíos, por lo que no aparece en el commit.

## Cómo se incorporó

1. El ZIP se inspeccionó antes de extraerlo (sin rutas absolutas ni `..`).
2. Se extrajo en un directorio temporal aparte y se comparó byte a byte (`diff -r`) con la copia colocada en el repositorio.
3. El contenido se confirmó sin cambios en el commit `starter-baseline`; todo cambio posterior es trabajo nuevo.

## Resultado real de las pruebas del starter (antes de cualquier refactor)

Ejecutadas en Python 3.12.3 con `unittest` de la biblioteca estándar:

| Condición | Resultado |
|---|---|
| `python3 -m unittest discover -s tests -v` desde la raíz del starter | **5 pruebas, 5 OK** |
| La misma orden desde otro directorio de trabajo | **falla** (`ModuleNotFoundError: No module named 'scripts'`) |
| Con `python3 -I` (aislado, sin el cwd en `sys.path`) | **falla** con el mismo error |

Las 5 pruebas solo ejercitan `validate_ticker` con el ejemplo de la documentación de Coinbase (no un evento capturado). No hay pruebas de red, de la lógica de reconexión ni de la escritura del diario NDJSON. «5 pruebas verdes» describe la validación de un único mensaje de ejemplo, no un pipeline.

## Discrepancias detectadas en el paquete

- El `README.md` del starter indica que se mide «al menos 10 claves por evento», pero el conteo incluye la clave de protocolo `type`.
- El `README.md` del starter advierte que el handoff es del 12-10-2026 y puede estar desactualizado. Se verificó con `gh` (solo lectura): el repositorio `nosql-cripto-itam/crypto-stream-pipeline` contiene hoy únicamente un `README.md` específico de Binance (4 commits, todos de otra integrante del equipo).
- `docs/plan_de_migracion.md` cita `Proyecto Final(1).pdf` como fuente; en este equipo solo existe `Proyecto Final.pdf` (128 070 bytes, 2026-11-19), que es el que se usó como referencia.
