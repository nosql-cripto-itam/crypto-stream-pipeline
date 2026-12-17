"""`sanitize`: oculta el valor completo sin comerse la puntuación que lo rodea."""

from __future__ import annotations

import pytest

from coinbase_pipeline.recording import sanitize


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # La puntuación pegada al final del valor se conserva.
        ("(password=hunter2) en 127.0.0.1", "(password=***) en 127.0.0.1"),
        ("(password=hunter2 en 127.0.0.1)", "(password=*** en 127.0.0.1)"),
        ("token=abc; reintento", "token=***; reintento"),
        ("secret=abc, otro", "secret=***, otro"),
        ("fallo (pwd=abc),", "fallo (pwd=***),"),
        ("pwd=abc),\ntoken=q", "pwd=***),\ntoken=***"),
        # Una coma dentro del valor no lo corta: se oculta todo (ante la duda, de más).
        ("password=ab,cd fin", "password=*** fin"),
        ("password=ab)cd fin", "password=*** fin"),
        # Entre comillas con espacios: completo, también con comillas escapadas o sin cierre.
        ('password: "a b c" y sigue', "password: *** y sigue"),
        ("password = 'x y z'.", "password = ***."),
        ('{"password": "a\\"b c", "user": "u"}', '{"password": ***, "user": "u"}'),
        ('password="sin cierre y más\nsiguiente línea', "password=***\nsiguiente línea"),
    ],
)
def test_sanitize_hides_the_whole_value_and_keeps_surrounding_punctuation(text, expected):
    assert sanitize(text) == expected


@pytest.mark.parametrize(
    ("text", "leak"),
    [
        ("password=ab,cd", "cd"),
        ('password: "p q r"', "q"),
        ('{"password": "x\\" y"}', "y"),
        ("password='abierta y sin cerrar", "cerrar"),
    ],
)
def test_sanitize_never_leaks_part_of_a_value(text, leak):
    assert leak not in sanitize(text)


def test_environment_secret_still_hidden_inside_punctuation(monkeypatch):
    monkeypatch.setenv("CB_INGEST_PASSWORD", "clave-real-9")
    assert sanitize("conexión (clave-real-9) rechazada") == "conexión (***) rechazada"
