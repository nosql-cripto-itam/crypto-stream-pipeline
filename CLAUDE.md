@AGENTS.md
@MEMORY.md

## Específico de Claude Code

- `AGENTS.md` se importa arriba a propósito: Claude Code solo lee `AGENTS.md` por sí mismo cuando **no** existe `CLAUDE.md`. `MEMORY.md` (raíz del proyecto) no se carga automáticamente, por eso también se importa; mantenerlo corto.
- Antes de iniciar o reanudar trabajo largo, revisar `LESSONS.md` (no se importa para no gastar contexto).
- Subagentes: solo para tareas acotadas e independientes. Los de investigación son de solo lectura; nunca tocan Docker ni `../labs-setup`.
- Antes de compactar contexto o terminar una sesión, actualizar `MEMORY.md` (estado verificado, decisiones, archivos cambiados, pruebas y resultados, problemas abiertos, siguiente acción exacta).
