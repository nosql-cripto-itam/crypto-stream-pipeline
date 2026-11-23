"""Configuración global de pruebas."""

from hypothesis import HealthCheck, settings

# Las propiedades comprueban corrección, no velocidad: con la máquina cargada (Docker, capturas
# en paralelo) el chequeo `too_slow` y el plazo por ejemplo producían fallos intermitentes que no
# dicen nada del código bajo prueba.
settings.register_profile(
    "proyecto", deadline=None, suppress_health_check=[HealthCheck.too_slow], max_examples=100
)
settings.load_profile("proyecto")
