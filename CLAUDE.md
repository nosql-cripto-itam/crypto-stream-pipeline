@AGENTS.md
@MEMORY.md

## Específico de Claude Code

- `AGENTS.md` y `MEMORY.md` se importan arriba a propósito: en una prueba con Claude Code 2.1.330 (ver `LESSONS.md` L7) un directorio con solo `AGENTS.md` no lo cargó, y `MEMORY.md` nunca se carga solo. Cada import cuesta contexto en cada sesión: mantenerlos cortos.
- Antes de iniciar o reanudar trabajo largo, revisar `LESSONS.md` (no se importa para no gastar contexto).
- Subagentes: solo para tareas acotadas e independientes. Los de investigación son de solo lectura; nunca tocan Docker ni `../labs-setup`.
- Antes de compactar contexto o terminar una sesión, actualizar `MEMORY.md` (estado verificado, decisiones, archivos cambiados, pruebas y resultados, problemas abiertos, siguiente acción exacta).
