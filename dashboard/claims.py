"""Frases con cifras que el tablero afirma, derivadas de `results/` y `evidence/`.

Cada función recibe los datos ya cargados y devuelve texto plano (sin HTML): las vistas solo lo
colocan. Así una cifra no puede quedar escrita a mano y desfasada de su fuente, y las pruebas fijan
qué se afirma con qué dato (`tests/dashboard/test_claims.py`).
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from dashboard.data import InvalidSource


def short(product: str) -> str:
    return product.split("-")[0]


def fmt_int(value: int | float) -> str:
    return f"{int(value):,}".replace(",", " ")


def span_text(seconds: float) -> str:
    """Duración legible: «12 min», «11 min 40 s», «45 s»."""
    total = round(seconds)
    minutes, secs = divmod(total, 60)
    if not minutes:
        return f"{secs} s"
    return f"{minutes} min" if not secs else f"{minutes} min {secs} s"


# --- Analítica (results/) ---------------------------------------------------------------------


def window_text(etl: dict) -> tuple[datetime, float]:
    """Inicio y duración (s) de la ventana de eventos que leyó Spark."""
    window = etl["event_time_window_utc"]
    start = datetime.fromisoformat(window["min"])
    end = datetime.fromisoformat(window["max"])
    return start, (end - start).total_seconds()


def analytics_banner(etl: dict) -> str:
    start, _ = window_text(etl)
    return (
        f"Resultados de Spark {etl['spark_version']} sobre la captura del {start:%Y-%m-%d}, "
        "leídos tal cual de results/."
    )


def analytics_limit(etl: dict) -> str:
    _, seconds = window_text(etl)
    return (
        f"Ventana de {span_text(seconds)} de un solo día (barras de {etl['bar_seconds']} s): "
        "las cifras describen esta captura, no un régimen de mercado."
    )


def outside_rows(etl: dict) -> str:
    """Filas leídas de Cassandra que no son de la captura analizada, por corrida."""
    others = {
        run: n
        for run, n in etl["rows_by_ingest_run_in_source"].items()
        if run != etl["ingest_run_id"]
    }
    if not others:
        return "Todas las filas leídas son de la captura analizada."
    parts = [f"{fmt_int(n)} de {run}" for run, n in sorted(others.items(), key=lambda kv: -kv[1])]
    return f"Fuera del análisis: {fmt_int(sum(others.values()))} filas de otras corridas ({', '.join(parts)})."


def thinnest(frame: pd.DataFrame, column: str) -> tuple[str, int]:
    row = frame.loc[frame[column].idxmin()]
    return str(row["product_id"]), int(row[column])


def q1_note(q1: pd.DataFrame, meta: dict) -> str:
    product, n = thinnest(q1, "n_returns")
    return (
        f"La σ anualizada que aparece al pasar el cursor (√(segundos por año / {meta['bar_seconds']}) × σ) es solo "
        f"ilustrativa: extrapola minutos a un año suponiendo retornos i.i.d. {short(product)} "
        f"tiene n = {n} retornos porque cotiza poco."
    )


def q2_note(corr: pd.DataFrame, pair_n: pd.DataFrame) -> str:
    """Par más correlacionado (fuera de la diagonal) y el par con menos observaciones."""
    order = list(corr.index)
    pairs = [(a, b) for i, a in enumerate(order) for b in order[i + 1 :]]
    best = max(pairs, key=lambda ab: corr.loc[ab[0], ab[1]])
    worst_n = min(pairs, key=lambda ab: pair_n.loc[ab[0], ab[1]])
    n_min = int(pair_n.loc[worst_n[0], worst_n[1]])
    n_max = int(max(pair_n.loc[a, b] for a, b in pairs))
    thin = [p for p in order if all(pair_n.loc[p, q] == n_min for q in order if q != p)]
    who = f"Los pares con {short(thin[0])}" if thin else "El par con menos datos"
    return (
        f"{short(best[0])}–{short(best[1])} es el par más correlacionado "
        f"({corr.loc[best[0], best[1]]:.2f}, n = {int(pair_n.loc[best[0], best[1]])}). "
        f"{who} usan solo n = {n_min} barras (frente a {n_max}): su error es amplio. "
        "A 10 s el efecto Epps tiende a subestimar la correlación; no se midió a otras frecuencias."
    )


def q3_counts(by: pd.DataFrame, q1: pd.DataFrame | None = None) -> dict[str, int | None]:
    """Retornos evaluados por Q3 frente al total de Q1 (los demás no tenían historia suficiente).

    Con Q1, cada activo debe tener a lo más tantos evaluados como retornos: si no, Q3 y Q1 no
    vienen de la misma corrida y la frase no se arma (`InvalidSource`). Un activo de Q1 sin fila
    en Q3 tiene 0 evaluados: Spark agrupa Q3 solo sobre los retornos con z, así que un activo con
    retornos observados pero ninguno evaluable no aparece ahí. Un activo de Q3 que falta en Q1 sí
    es una incoherencia.
    """
    if by.empty:
        # Ningún retorno evaluado (`data.nothing_scored`): no hay nada que cruzar con Q1.
        total = int(q1["n_returns"].sum()) if q1 is not None else None
        return {"scored": 0, "total": total, "unscored": total, "exceeded": 0}
    if q1 is not None:
        both = (
            by.set_index("product_id")["n_scored"]
            .to_frame()
            .join(q1.set_index("product_id")["n_returns"], how="outer")
        )
        bad = both[both["n_returns"].isna() | (both["n_scored"].fillna(0) > both["n_returns"])]
        if not bad.empty:
            raise InvalidSource(
                f"Q3 y Q1 no cuadran por activo (evaluados > retornos o activo faltante): {sorted(bad.index)}"
            )
    scored = int(by["n_scored"].sum())
    total = int(q1["n_returns"].sum()) if q1 is not None else None
    return {
        "scored": scored,
        "total": total,
        "unscored": total - scored if total is not None else None,
        "exceeded": int(by["n_abs_z_gt_3"].sum()),
    }


def q3_kpis(by: pd.DataFrame, meta: dict, q1: pd.DataFrame | None = None) -> dict[str, str]:
    threshold = f"{meta['threshold']:g}"
    counts = q3_counts(by, q1)
    worst = by.loc[by["max_abs_z"].idxmax()]
    product, n = thinnest(by, "n_scored")
    of_total = f"de {fmt_int(counts['total'])} · " if counts["total"] is not None else ""
    return {
        "events_label": f"Eventos |z| > {threshold}",
        "events_value": str(counts["exceeded"]),
        "events_sub": f"entre los retornos evaluados de los {len(by)} activos",
        "max_value": f"{worst['max_abs_z']:.2f}",
        "max_sub": str(worst["product_id"]),
        "scored_value": fmt_int(counts["scored"]),
        "scored_sub": f"{of_total}{short(product)}: {n} (pocos datos)",
    }


def q3_note(by: pd.DataFrame, meta: dict, q1: pd.DataFrame | None = None) -> str:
    """Conclusión de Q3 acotada a la muestra evaluada: no a todos los retornos de la captura."""
    c = q3_counts(by, q1)
    threshold = f"{meta['threshold']:g}"
    window = (
        f"la media y la desviación de sus retornos previos (ventana de hasta "
        f"{meta['window_rows']}, mínimo {meta['min_obs']})"
    )
    if c["total"] is not None:
        sample = (
            f"De los {fmt_int(c['total'])} retornos de 10 s (Q1), {fmt_int(c['scored'])} tenían "
            f"historia suficiente y se compararon con {window}"
        )
        rest = (
            f" Los otros {fmt_int(c['unscored'])} no se evaluaron: no hay conclusión sobre ellos."
            if c["unscored"]
            else ""
        )
    else:
        sample = f"Se evaluaron {fmt_int(c['scored'])} retornos de 10 s contra {window}"
        rest = ""
    if c["exceeded"] == 0:
        return (
            f"Resultado negativo legítimo, acotado a la muestra evaluada. {sample}; ninguno superó "
            f"|z| > {threshold}.{rest} No se inventan alertas."
        )
    return f"{sample}; {fmt_int(c['exceeded'])} superaron |z| > {threshold}.{rest}"


def q3_range(z: pd.Series, threshold: float) -> tuple[float, float]:
    """Rango simétrico del eje: siempre muestra el umbral y nunca recorta un z observado."""
    top = max(threshold * 1.2, 1.1 * float(z.abs().max()) if len(z) else 0.0)
    return -top, top


def q4_note(q4: pd.DataFrame, last_close: dict[str, float]) -> str:
    row = q4.loc[q4["median_bps"].idxmin()]
    product = str(row["product_id"])
    text = f"{short(product)} tiene el spread más ajustado: mediana {row['median_bps']:.4f} bps."
    close = last_close.get(product)
    if close:
        usd = row["median_bps"] * 1e-4 * close
        text += (
            f" Sobre su último cierre (~{close:,.0f} USD) equivale a unos {usd:.2f} USD "
            "(aproximación calculada por el tablero)."
        )
    return text + f" La relación spread–volatilidad entre activos es descriptiva: n = {len(q4)}."


# --- Resiliencia (evidence/) ------------------------------------------------------------------


def reconcile_claims(rec: pd.DataFrame, exp2_pending: int | None) -> dict[str, str]:
    """Subtítulos de la reconciliación: cada igualdad se afirma solo si los datos la cumplen."""
    before = int(rec["missing_before"].sum())
    after = int(rec["missing_after"].sum())
    journal = int(rec["journal"].sum())
    cassandra_after = int(rec["cassandra_after"].sum())
    if exp2_pending is None:
        before_sub = "pendientes registrados en el diario"
    elif exp2_pending == before:
        before_sub = "= pendientes al final del experimento 2"
    else:
        before_sub = f"el experimento 2 terminó con {fmt_int(exp2_pending)} pendientes"
    matches = bool((rec["cassandra_after"] == rec["journal"]).all())
    after_sub = (
        f"diario {fmt_int(journal)} = Cassandra {fmt_int(cassandra_after)} en los {len(rec)} productos"
        if matches
        else f"diario {fmt_int(journal)} · Cassandra {fmt_int(cassandra_after)}"
    )
    return {
        "before": fmt_int(before),
        "before_sub": before_sub,
        "after": fmt_int(after),
        "after_sub": after_sub,
        "journal": fmt_int(journal),
        "flow": f"{fmt_int(before)} pendientes → {fmt_int(after)} tras replay",
    }


def step_basis(nodetool: list, kind: str) -> str:
    """De dónde sale el estado de los nodos en un paso del experimento."""
    if nodetool:
        return "nodetool status en este paso"
    if kind in ("stop", "start"):
        return "según el comando docker de este paso"
    return "sin nodetool en este paso: estado supuesto a partir del paso anterior"


def fault_summary(steps: list) -> dict:
    """Nodos caídos, segundos caído y pendientes máximos de un experimento (pasos parseados)."""
    stop = next((s for s in steps if s.kind == "stop" and s.at), None)
    start = next((s for s in steps if s.kind == "start" and s.at), None)
    down = max((sum(v == "down" for v in s.node_state.values()) for s in steps), default=0)
    pending = [s.counters["pending"] for s in steps if s.counters]
    return {
        "down": down,
        "down_s": (start.at - stop.at).total_seconds() if stop and start else None,
        "max_pending": max(pending, default=None),
        "end_pending": pending[-1] if pending else None,
    }


def resilience_headline(one: dict, two: dict, missing_after: int, rf: int, quorum: int) -> str:
    """La conclusión de los experimentos en una frase; cada parte depende de su cifra."""
    first = (
        f"Con {one['down']} de {rf} nodos caído la ingesta siguió escribiendo sin pendientes"
        if one["max_pending"] == 0
        else f"Con {one['down']} de {rf} nodos caído quedaron {fmt_int(one['max_pending'])} pendientes"
    )
    second = (
        f"con {two['down']} caídos ya no hay {quorum} réplicas para LOCAL_QUORUM: las escrituras "
        f"se rechazaron y el diario guardó {fmt_int(two['end_pending'] or 0)} tickers"
    )
    tail = (
        ", que cb replay llevó después a Cassandra (0 faltantes)."
        if missing_after == 0
        else f"; tras cb replay faltan {fmt_int(missing_after)}."
    )
    return f"{first}; {second}{tail}"


# --- Rediseño de presentación: frases y cifras de las vistas principales ----------------------


def market_answer(cap) -> str:
    """Respuesta de la portada en una frase. Las cifras grandes (tickers, ventana, ev/s) van en el
    riel de la página; aquí solo cuántos activos y de dónde, para no repetirlas."""
    return (
        f"Cada ticker de {len(cap.by_product)} criptoactivos, leído del WebSocket público de "
        "Coinbase y guardado en Cassandra. Así se movieron durante la captura."
    )


def capture_integrity(cap) -> str:
    """Integridad del flujo capturado: huecos y duplicados de trade_id según el colector."""
    gaps = "hueco" if cap.gaps == 1 else "huecos"
    dups = "duplicado" if cap.duplicates == 1 else "duplicados"
    return f"{fmt_int(cap.gaps)} {gaps} de trade_id · {fmt_int(cap.duplicates)} {dups}"


def asset_share(cap) -> dict[str, float]:
    """Participación (%) de cada activo en los tickers de silver; suma 100 sobre esos conteos."""
    total = sum(cap.by_product.values())
    if not total:
        raise InvalidSource("silver_by_product suma 0 tickers")
    return {product: n * 100 / total for product, n in cap.by_product.items()}


def activity_note(bar_seconds: int) -> str:
    """Cómo leer la franja de actividad: qué cuenta cada barra y qué barras son incompletas."""
    return (
        f"Ticks por barra de {bar_seconds} s, por hora del evento. Las primeras barras solo traen "
        "el snapshot de la suscripción y la última es parcial; una barra sin ticks queda vacía."
    )


def scenario_cards(exps: list) -> list[dict]:
    """Tres escenarios comparables a partir de los pasos registrados: antes, 1 y 2 nodos caídos.

    Cada cifra sale de un paso concreto de `evidence/cassandra_*_down.txt`; los segundos son de
    `docker stop` a `docker start` (nodo detenido), no tiempo de recuperación.
    """
    if len(exps) < 2:
        raise InvalidSource("faltan experimentos de falla para comparar escenarios")
    one, two = exps[0], exps[1]
    base = next((s for s in one.steps if s.kind == "baseline" and s.counters), None)
    if base is None:
        raise InvalidSource(f"{one.source}: sin paso «antes» con contador")
    cards = [
        {
            "key": "normal",
            "title": "Operación normal",
            "up": base.nodes_up,
            "total": len(base.node_state),
            "quorum": base.quorum_ok,
            "pending": base.counters["pending"],
            "written": base.counters["written"],
            "at": base.counters_at,
            # El primer paso no tiene nodetool ni paso anterior: se dice que es supuesto, sin más.
            "basis": "sin nodetool en este paso: estado supuesto"
            if not base.nodetool
            else step_basis(base.nodetool, base.kind),
            "down_s": None,
        }
    ]
    for key, title, exp in (("one", "Un nodo caído", one), ("two", "Dos nodos caídos", two)):
        summary = fault_summary(exp.steps)
        worst = min(exp.steps, key=lambda s: s.nodes_up if s.node_state else 99)
        cards.append(
            {
                "key": key,
                "title": title,
                "up": worst.nodes_up,
                "total": len(worst.node_state),
                "quorum": worst.quorum_ok,
                "pending": summary["end_pending"],
                "written": None,
                "at": worst.at,
                "basis": step_basis(worst.nodetool, worst.kind),
                "down_s": summary["down_s"],
                "state": dict(worst.node_state),
            }
        )
    cards[0]["state"] = dict(base.node_state)
    return cards


def scenario_count(card: dict) -> str:
    """«2 de 3 nodos arriba» y, si hubo falla, «detenido N s» (de docker stop a docker start)."""
    text = f"{card['up']} de {card['total']} nodos arriba"
    if card.get("down_s") is not None:
        text += f" · detenido {card['down_s']:.0f} s"
    return text


def scenario_verdict(card: dict) -> str:
    """Lo que ocurrió con las escrituras en ese escenario, según sus cifras registradas."""
    if card["quorum"]:
        pending = card["pending"]
        tail = "sin pendientes" if pending == 0 else f"{fmt_int(pending)} pendientes"
        return f"Hay quórum: se escribe, {tail}"
    return (
        f"Sin quórum: las escrituras fallan y {fmt_int(card['pending'] or 0)} tickers esperan "
        "en el diario"
    )


def q3_scope(by: pd.DataFrame, meta: dict, q1: pd.DataFrame | None = None) -> str:
    """Alcance de Q3 en una línea: cuántos retornos se evaluaron y cuántos no."""
    c = q3_counts(by, q1)
    window = f"ventana de hasta {meta['window_rows']}, mínimo {meta['min_obs']}"
    if c["total"] is None:
        return f"{fmt_int(c['scored'])} retornos evaluados ({window})."
    rest = f"; los otros {fmt_int(c['unscored'])} no se evaluaron" if c["unscored"] else ""
    return (
        f"{fmt_int(c['scored'])} de {fmt_int(c['total'])} retornos tenían historia suficiente "
        f"({window}){rest}."
    )


JOURNAL_ABSENT = "sin dato"  # corto: el riel lo dibuja en serif como los demás valores


def trace_stations(
    sections: dict, etl: dict, *, journal_optional: bool = False
) -> list[dict[str, str]]:
    """Las estaciones del recorrido del evento verificado, con valores tomados de `TRACE.md`.

    No se calcula nada nuevo: cada valor es texto de una sección de la traza (o de
    `etl_summary.json` para la hora del ETL). Falta una sección → `InvalidSource`.

    Con `journal_optional=True` (la vista), una traza sin la sección 0 (la línea del diario: no
    siempre se genera, p. ej. la de la captura de 1 h) deja la estación «Diario» marcada como
    ausente en lugar de tumbar todo el recorrido; las otras cinco siguen siendo obligatorias.
    """
    import json
    import re

    from dashboard.data import trace_metrics

    has_journal = 0 in sections or not journal_optional
    for number in (0, 1, 2, 3, 4, 5) if has_journal else (1, 2, 3, 4, 5):
        if number not in sections:
            raise InvalidSource(f"TRACE.md sin la sección {number}")
    raw = json.loads(sections[1].code or "{}")
    cass, silver, gold = sections[2].table, sections[3].table, sections[4].table
    metrics = trace_metrics(sections)
    journal, line, lag = {}, None, None
    if has_journal:
        journal = json.loads(sections[0].code or "{}")
        prose0 = " ".join(sections[0].prose)
        line = re.search(r"línea (\d+)", prose0)
        lag = re.search(r"Llegó ([\d.]+) ms", prose0)
    if (
        not (raw and cass and silver and gold)
        or (has_journal and not (journal and line and lag))
        or ("share_var_pct" not in metrics or "regime_sma" not in metrics)
    ):
        raise InvalidSource("TRACE.md sin los valores del recorrido")
    journal_station = (
        {
            "key": "journal",
            "system": "Colector",
            "title": "Diario",
            "value": f"+{lag[1]} ms",
            "detail": f"línea {fmt_int(int(line[1]))} · recibido {journal['received_at'][11:26]}",
        }
        if has_journal
        else {
            "key": "journal",
            "system": "Colector",
            "title": "Diario",
            "value": JOURNAL_ABSENT,
            "detail": "TRACE.md sin la sección 0 · (la línea del diario)",
        }
    )
    regime = {1: "alcista", -1: "bajista"}.get(metrics["regime_sma"], str(metrics["regime_sma"]))
    return [
        {
            "key": "coinbase",
            "system": "Coinbase",
            "title": "Evento",
            "value": f'"{raw["price"]}"',
            "detail": f"price en el JSON · {raw['time'][11:]}",
        },
        journal_station,
        {
            "key": "cassandra",
            "system": "Cassandra",
            "title": "Fila",
            "value": f"{cass['product_id']} · {cass['bucket_start'][11:16]}",
            "detail": f"partición de 15 min · event_time {cass['event_time'][11:23]} (ms)",
        },
        {
            "key": "silver",
            "system": "Spark",
            "title": "Silver",
            "value": silver["price"],
            "detail": "decimal(38,18), sin pasar por float",
        },
        {
            "key": "gold",
            "system": "Spark",
            "title": "Gold",
            # bar_start es el inicio de la barra; el cierre lo fija este evento (18:52:49.937).
            "value": f"barra {gold['bar_start'][11:19]}",
            "detail": f"de {etl['bar_seconds']} s; el evento es su cierre · {gold['n_ticks']} ticks · cobertura {gold['coverage']}",
        },
        {
            "key": "result",
            "system": "Resultado",
            "title": "Métricas",
            "value": f"{metrics['share_var_pct']:.2f} %",
            "detail": f"de la varianza de BTC (Q1) · régimen {regime} (Q5)",
        },
    ]


def trace_answer(sections: dict) -> str:
    """Respuesta de la página de trazabilidad, con el producto y el trade_id del JSON de la traza."""
    import json

    if 1 not in sections or not sections[1].code:
        raise InvalidSource("TRACE.md sin la sección 1")
    raw = json.loads(sections[1].code)
    event = f"una operación real de {raw['product_id']} (trade_id {raw['trade_id']})"
    if 0 not in sections:
        # Sin la sección 0 la traza empieza en el JSON guardado en Cassandra: el tramo del diario
        # no está probado aquí y la respuesta no puede decir «de punta a punta» sin matiz.
        return (
            f"Sí, desde Cassandra: {event}, del JSON guardado a dos métricas de Spark; la línea "
            "del diario no está en esta traza."
        )
    return f"Sí. {event[0].upper()}{event[1:]}, del JSON de Coinbase a dos métricas de Spark."


def layer_cards(etl: dict) -> tuple[list[dict[str, str]], list[str]]:
    """Capas del lago y la transformación de cada conector, desde `etl_summary.json`.

    Las filas que no pasan de Cassandra a bronze deben ser exactamente las de otras corridas
    (`rows_by_ingest_run_in_source`); si no cuadran, no se dibuja una resta que no se sostiene.
    """
    counts = etl["counts"]
    outside = int(counts["bronze_all_runs"]) - int(counts["bronze"])
    others = sum(
        n for run, n in etl["rows_by_ingest_run_in_source"].items() if run != etl["ingest_run_id"]
    )
    if outside != others:
        raise InvalidSource(
            f"etl_summary.json: bronze_all_runs − bronze = {outside}, pero otras corridas suman {others}"
        )
    layers = [
        {
            "name": "Cassandra",
            "value": fmt_int(counts["bronze_all_runs"]),
            "unit": "filas, todas las corridas",
            "note": f"lectura con SCC {etl['scc_version']} · LOCAL_QUORUM",
        },
        {
            "name": "Bronze",
            "value": fmt_int(counts["bronze"]),
            "unit": "filas de la captura",
            "note": "sin transformar",
        },
        {
            "name": "Silver",
            "value": fmt_int(counts["silver"]),
            "unit": "filas limpias",
            "note": f"{fmt_int(counts['duplicates_removed'])} duplicados · {fmt_int(counts['quarantine'])} en cuarentena",
        },
        {
            "name": "Gold",
            "value": fmt_int(counts["gold_bars"]),
            "unit": f"barras de {etl['bar_seconds']} s",
            "note": f"{fmt_int(counts['gold_empty_bars'])} vacías quedan en null",
        },
    ]
    links = [
        f"−{fmt_int(outside)} de otras corridas",
        "decimal(38,18) · dedup · banderas",
        f"agregación · por barra de {etl['bar_seconds']} s",
    ]
    return layers, links


def spark_answer(etl: dict) -> str:
    """Respuesta de la página de Spark: las tres capas con sus cifras, desde `etl_summary.json`."""
    c = etl["counts"]
    return (
        f"En tres capas: bronze toma las {fmt_int(c['bronze'])} filas de la captura, silver las tipa "
        f"en decimal y las limpia ({fmt_int(c['duplicates_removed'])} duplicados, "
        f"{fmt_int(c['quarantine'])} en cuarentena) y gold las agrega en {fmt_int(c['gold_bars'])} "
        f"barras de {etl['bar_seconds']} s, de donde salen las cinco consultas."
    )


# --- Vista Spark por pregunta (Q1–Q5 y los análisis adicionales x1–x6) ------------------------
# Lenguaje acotado a la ventana grabada (12 min o 1 h): «en esta ventana», nunca causalidad ni
# predicción. Con datos insuficientes la frase lo dice («insuficiente»); nunca rellena con 0.

INSUFFICIENT = "insuficiente"
# n mínimo para nombrar un par o un activo en una conclusión: el mismo mínimo que usan las
# ventanas móviles de analytics_extra.py (ROLL_MIN_OBS) y el z de Q3.
MIN_N = 20


def fmt_rho(value: float) -> str:
    """Coeficiente de correlación con dos decimales: el mismo texto en el mapa y en la frase."""
    return f"{value:.2f}"


def fmt_bps(value: float) -> str:
    """bps con las cifras que importan: 0.0033 para BTC, 3.50 para DOGE."""
    return f"{value:.4f}" if abs(value) < 0.1 else f"{value:.2f}"


def pair_label(a: str, b: str) -> str:
    return f"{short(a)}–{short(b)}"


def scope_line(etl: dict, label: str = "") -> str:
    """Qué corrida y qué ventana respaldan la página, con las barras de gold (`etl_summary.json`)."""
    start, seconds = window_text(etl)
    end = datetime.fromisoformat(etl["event_time_window_utc"]["max"])
    c = etl["counts"]
    parts = [label] if label else []
    parts += [
        etl["ingest_run_id"],
        f"eventos {start:%Y-%m-%d %H:%M:%S}–{end:%H:%M:%S} UTC ({span_text(seconds)})",
        f"{fmt_int(c['gold_bars'])} barras de {etl['bar_seconds']} s",
        f"Spark {etl['spark_version']}",
    ]
    return " · ".join(parts)


def _n_or_none(value) -> int | None:
    """n de un par tal cual; nulo queda None («sin dato»), nunca 0."""
    return int(value) if pd.notna(value) else None


def fmt_n(value) -> str:
    """Conteo con separador de miles; un nulo se escribe «sin dato», nunca 0 ni «nan»."""
    return "sin dato" if value is None or pd.isna(value) else fmt_int(value)


def fmt_num(value, spec: str, suffix: str = "") -> str:
    """Cifra con formato `spec` (y sufijo); un nulo se escribe «sin dato», nunca «nan»."""
    if value is None or pd.isna(value):
        return "sin dato"
    return f"{format(value, spec)}{suffix}"


def fmt_hhmm(value) -> str:
    """Hora HH:MM de una marca de tiempo; nula, «sin dato» (NaT no se puede formatear)."""
    return "sin dato" if value is None or pd.isna(value) else f"{pd.Timestamp(value):%H:%M}"


def matrix_pairs(
    corr: pd.DataFrame, pair_n: pd.DataFrame
) -> list[tuple[str, str, float, int | None]]:
    """Pares fuera de la diagonal (a, b, ρ, n) en el orden del CSV, leídos de la celda (fila a,
    columna b) tal cual: no se promedia con la celda simétrica. ρ nulo queda NaN; n nulo, None."""
    order = list(corr.index)
    out = []
    for i, a in enumerate(order):
        for b in order[i + 1 :]:
            rho, n = corr.loc[a, b], pair_n.loc[a, b]
            out.append((a, b, float(rho) if pd.notna(rho) else float("nan"), _n_or_none(n)))
    return out


def freq_pairs(by_freq: pd.DataFrame, freq: int) -> list[tuple[str, str, float, int | None]]:
    """Pares (a, b, ρ, n) de x4 a la frecuencia `freq` (s), en el orden del CSV; n nulo, None."""
    rows = by_freq[by_freq["freq_s"] == freq]
    return [
        (str(r.product_a), str(r.product_b),
         float(r.corr) if pd.notna(r.corr) else float("nan"),
         _n_or_none(r.n_obs))
        for r in rows.itertuples(index=False)
    ]  # fmt: skip


def _usable(pairs, min_n: int):
    return [p for p in pairs if not pd.isna(p[2]) and p[3] is not None and p[3] >= min_n]


def extreme_pairs(pairs, min_n: int = MIN_N):
    """(más correlacionado, menos correlacionado) entre los pares con n ≥ `min_n`; None si hay < 2."""
    ok = _usable(pairs, min_n)
    if len(ok) < 2:
        return None
    return max(ok, key=lambda p: p[2]), min(ok, key=lambda p: p[2])


def _pair_text(p) -> str:
    return f"{pair_label(p[0], p[1])} (ρ = {fmt_rho(p[2])}, n = {fmt_int(p[3])})"


def _find_pair(pairs, a: str, b: str):
    return next((p for p in pairs if {p[0], p[1]} == {a, b}), None)


def corr_answer(
    corr: pd.DataFrame,
    pair_n: pd.DataFrame,
    by_freq: pd.DataFrame | None = None,
    *,
    bar_s: int = 10,
    min_n: int = MIN_N,
) -> str:
    """Conclusión de Q2: par más y menos correlacionado con su n y, si existe x4, el par más
    correlacionado a cada frecuencia, lado a lado (sin restar ni promediar coeficientes)."""
    ext = extreme_pairs(matrix_pairs(corr, pair_n), min_n)
    if ext is None:
        return (
            f"Datos {INSUFFICIENT}s en esta ventana: menos de dos pares con al menos {min_n} "
            "barras comunes; no se nombra un par más ni menos correlacionado."
        )
    hi, lo = ext
    text = (
        f"En esta ventana, con retornos de {bar_s} s, {_pair_text(hi)} es el par más "
        f"correlacionado y {_pair_text(lo)} el menos."
    )
    if by_freq is not None and not by_freq.empty:
        text += " " + freq_clause(by_freq, hi[0], hi[1], min_n=min_n)
    return text


def freq_clause(by_freq: pd.DataFrame, a: str, b: str, *, min_n: int = MIN_N) -> str:
    """El mismo par a cada frecuencia de x4, lado a lado; bajo `min_n` se dice «insuficiente»."""
    parts = []
    for freq in sorted(int(f) for f in by_freq["freq_s"].unique()):
        p = _find_pair(freq_pairs(by_freq, freq), a, b)
        if p is None or pd.isna(p[2]) or p[3] is None or p[3] < min_n:
            n = "sin dato" if p is None or p[3] is None else f"n = {fmt_int(p[3])} < {min_n}"
            parts.append(f"{freq} s {INSUFFICIENT} ({n})")
        else:
            parts.append(f"{freq} s {fmt_rho(p[2])} (n = {fmt_int(p[3])})")
    return f"Por frecuencia (x4), {pair_label(a, b)}: " + " · ".join(parts) + "."


def freq_answer(by_freq: pd.DataFrame, freq: int, *, min_n: int = MIN_N) -> str:
    """Conclusión del mapa a una frecuencia de x4: extremos con su n, o «insuficiente»."""
    pairs = freq_pairs(by_freq, freq)
    ext = extreme_pairs(pairs, min_n)
    if ext is None:
        known = [p[3] for p in pairs if p[3] is not None]
        top = f"máximo n = {fmt_int(max(known))}" if known else "n sin dato"
        return (
            f"A {freq} s los datos son {INSUFFICIENT}s en esta ventana: menos de dos pares tienen "
            f"n ≥ {min_n} ({top}); el mapa se muestra solo como referencia."
        )
    hi, lo = ext
    thin = [p for p in pairs if p[3] is None or p[3] < min_n]
    tail = f" {len(thin)} pares tienen n < {min_n} y no se comparan." if thin else ""
    return (
        f"En esta ventana, con cubetas de {freq} s, {_pair_text(hi)} es el par más correlacionado "
        f"y {_pair_text(lo)} el menos.{tail}"
    )


def rolling_corr_answer(
    sub: pd.DataFrame, a: str, b: str, *, window_text_: str = "5 min", min_obs: int = MIN_N
) -> str:
    """Correlación móvil (x2) de un par: ventanas evaluadas, su rango y las que quedan en hueco."""
    total = len(sub)
    ok = sub[sub["corr"].notna()]
    if ok.empty:
        return (
            f"{pair_label(a, b)}: {INSUFFICIENT} en esta ventana; ninguna ventana de "
            f"{window_text_} reúne {min_obs} barras con retorno de ambos activos."
        )
    return (
        f"En esta ventana, {pair_label(a, b)} tiene {fmt_int(len(ok))} de {fmt_int(total)} "
        f"ventanas de {window_text_} con al menos {min_obs} barras comunes; en ellas ρ móvil va de "
        f"{fmt_rho(ok['corr'].min())} a {fmt_rho(ok['corr'].max())}. Las demás quedan como hueco."
    )


def vol_answer(q1: pd.DataFrame, *, bar_s: int = 10, min_n: int = MIN_N) -> str:
    """Conclusión de Q1: activo con mayor y menor σ de retornos, con su n.

    Solo compiten los activos con al menos `min_n` retornos (la regla de las demás conclusiones):
    una σ de 3 retornos de un tramo de la ventana no se compara con otra de toda la ventana.
    """
    measured = q1[q1["std_10s"].notna() & q1["n_returns"].notna()]
    ok = measured[measured["n_returns"] >= min_n]
    if len(ok) < 2:
        # Solo el n máximo: con empates (varios activos con n = 12) nombrar uno sería arbitrario.
        top = f" (máximo n = {fmt_int(measured['n_returns'].max())})" if len(measured) else ""
        return (
            f"Datos {INSUFFICIENT}s en esta ventana: menos de dos activos con al menos {min_n} "
            f"retornos de {bar_s} s{top}; no se nombra el de mayor ni el de menor variación."
        )
    hi = ok.loc[ok["std_10s"].idxmax()]
    lo = ok.loc[ok["std_10s"].idxmin()]

    def one(row) -> str:
        return (
            f"{short(row['product_id'])} (σ = {row['std_10s'] * 1e4:.2f} bps, "
            f"n = {fmt_int(row['n_returns'])})"
        )

    left_out = measured[measured["n_returns"] < min_n]
    tail = (
        " Fuera de la comparación por tener menos de "
        f"{min_n} retornos: "
        + ", ".join(
            f"{short(r.product_id)} (n = {fmt_int(r.n_returns)})" for r in left_out.itertuples()
        )
        + "."
        if not left_out.empty
        else ""
    )
    return (
        f"En esta ventana, {one(hi)} tuvo la mayor variación entre barras de {bar_s} s y "
        f"{one(lo)} la menor.{tail}"
    )


def rolling_coverage(frame: pd.DataFrame, column: str) -> tuple[int, int]:
    """(ventanas con valor, ventanas totales) de una serie móvil: el resto son huecos, no ceros."""
    return int(frame[column].notna().sum()), len(frame)


def activity_answer(x5: pd.DataFrame) -> str:
    """x5: mensajes ticker por barra frente a |retorno|. Es actividad del feed, nunca volumen."""
    ok = x5[x5["corr_ticks_absret"].notna()]
    if ok.empty:
        return (
            f"Mensajes ticker por barra frente a |retorno|: {INSUFFICIENT} en esta ventana "
            f"(ningún activo con {MIN_N} barras con retorno)."
        )
    hi = ok.loc[ok["corr_ticks_absret"].idxmax()]
    lo = ok.loc[ok["corr_ticks_absret"].idxmin()]
    missing = len(x5) - len(ok)
    tail = f" {missing} activos sin barras suficientes." if missing else ""
    return (
        "Mensajes ticker por barra frente a |retorno| (correlación por activo, descriptiva): de "
        f"{fmt_rho(lo['corr_ticks_absret'])} ({short(lo['product_id'])}) a "
        f"{fmt_rho(hi['corr_ticks_absret'])} ({short(hi['product_id'])}) en esta ventana. "
        f"Es actividad del feed, no volumen.{tail}"
    )


def last_index(x1: pd.DataFrame) -> dict[str, tuple[float, object]]:
    """Último índice 100 no nulo de cada activo y su barra (filtrar y ordenar; no se recalcula)."""
    out = {}
    for product, sub in x1[x1["index_100"].notna()].groupby("product_id", sort=False):
        row = sub.sort_values("bar_start").iloc[-1]
        out[str(product)] = (float(row["index_100"]), row["bar_start"])
    return out


def perf_answer(x1: pd.DataFrame, x6: pd.DataFrame | None = None) -> str:
    """x1 (y x6): quién terminó más arriba y más abajo con base 100, y la caída máxima más honda."""
    ends = last_index(x1)
    if len(ends) < 2:
        return (
            f"Datos {INSUFFICIENT}s en esta ventana: menos de dos activos con cierres para comparar "
            "con base 100."
        )
    hi = max(ends, key=lambda p: ends[p][0])
    lo = min(ends, key=lambda p: ends[p][0])
    text = (
        f"En esta ventana, con base 100 en el primer cierre de cada activo, {short(hi)} terminó "
        f"más arriba ({ends[hi][0]:.2f}) y {short(lo)} más abajo ({ends[lo][0]:.2f})."
    )
    if x6 is not None and not x6.empty and x6["max_drawdown_pct"].notna().any():
        row = x6.loc[x6["max_drawdown_pct"].idxmin()]
        text += (
            f" La caída máxima más honda fue la de {short(row['product_id'])}: "
            f"{row['max_drawdown_pct']:.2f} % (de {fmt_hhmm(row['peak_bar_start'])} a "
            f"{fmt_hhmm(row['trough_bar_start'])} UTC)."
        )
    return text


def liquidity_answer(q4: pd.DataFrame) -> str:
    """Q4: spread mediano más ajustado y más amplio, con su n de cotizaciones."""
    ok = q4[q4["median_bps"].notna() & (q4["n_quotes"] > 0)]
    if len(ok) < 2:
        return (
            f"Datos {INSUFFICIENT}s en esta ventana: menos de dos activos con cotizaciones bid/ask."
        )
    lo = ok.loc[ok["median_bps"].idxmin()]
    hi = ok.loc[ok["median_bps"].idxmax()]
    return (
        f"En esta ventana, {short(lo['product_id'])} tuvo el spread mediano más ajustado "
        f"({fmt_bps(lo['median_bps'])} bps, n = {fmt_int(lo['n_quotes'])} cotizaciones) y "
        f"{short(hi['product_id'])} el más amplio ({fmt_bps(hi['median_bps'])} bps, "
        f"n = {fmt_int(hi['n_quotes'])})."
    )


def abrupt_answer(by: pd.DataFrame, meta: dict, q1: pd.DataFrame | None = None) -> str:
    """Q3 con la distinción explícita entre retornos evaluados (con z) y no evaluados."""
    c = q3_counts(by, q1)
    threshold = f"{meta['threshold']:g}"
    why = f"sin {meta['min_obs']} retornos previos o con σ previa 0"
    if c["scored"] == 0:
        return (
            f"{INSUFFICIENT.capitalize()} en esta ventana: ningún retorno tuvo historia "
            f"suficiente para calcular z ({why})."
        )
    rest = ""
    if c["unscored"]:
        rest = f" Otros {fmt_int(c['unscored'])} retornos no se evaluaron ({why}): sobre ellos no hay conclusión."
    if c["exceeded"] == 0:
        return (
            f"En esta ventana, ninguno de los {fmt_int(c['scored'])} retornos evaluados superó "
            f"|z| > {threshold}: resultado negativo, no una falla.{rest}"
        )
    worst = by.loc[by["max_abs_z"].idxmax()]
    return (
        f"En esta ventana, {fmt_int(c['exceeded'])} de {fmt_int(c['scored'])} retornos evaluados "
        f"superaron |z| > {threshold} (el mayor, |z| = {worst['max_abs_z']:.2f} en "
        f"{short(worst['product_id'])}).{rest}"
    )


def abrupt_asset_counts(
    by: pd.DataFrame, q1: pd.DataFrame | None, product: str
) -> dict[str, int | float | None]:
    """Evaluados, no evaluados (Q1 − Q3), eventos y máximo |z| de un activo; None si no se sabe.

    Un activo sin fila en Q3 (ningún retorno suyo evaluado; o Q3 entero vacío) tiene 0 evaluados
    y 0 eventos, y su máximo |z| no existe (None): todos sus retornos observados quedan como no
    evaluados.
    """
    if by.empty or product not in set(by["product_id"]):
        row = pd.Series({"n_scored": 0, "n_abs_z_gt_3": 0, "max_abs_z": float("nan")})
    else:
        row = by.set_index("product_id").loc[product]
    scored = int(row["n_scored"])
    total = None
    if q1 is not None:
        q = q1.set_index("product_id")
        total = int(q.loc[product, "n_returns"]) if product in q.index else None
    return {
        "scored": scored,
        "total": total,
        "unscored": None if total is None else total - scored,
        "exceeded": int(row["n_abs_z_gt_3"]),
        "max_abs_z": float(row["max_abs_z"]) if pd.notna(row["max_abs_z"]) else None,
    }


def trend_answer(cross: pd.DataFrame, meta: dict, product: str, kind: str = "SMA") -> str:
    """Q5 para un activo: cruces de la media rápida y la lenta, sin anticipar nada."""
    row = cross.set_index("product_id").loc[product]
    fast, slow = meta["fast"], meta["slow"]
    if int(row["n_regime_bars"]) == 0:
        return (
            f"{short(product)}: {INSUFFICIENT} en esta ventana; no llegó a {slow} cierres para "
            f"definir un régimen {kind}{fast}/{kind}{slow}."
        )
    if kind == "EMA":
        detail = f"{fmt_int(row['ema_crossovers'])} veces"
    else:
        detail = (
            f"{fmt_int(row['sma_crossovers'])} veces ({fmt_int(row['sma_up'])} al alza, "
            f"{fmt_int(row['sma_down'])} a la baja)"
        )
    return (
        f"En esta ventana, en {short(product)} la {kind}{fast} cruzó a la {kind}{slow} {detail} en "
        f"{fmt_int(row['n_regime_bars'])} barras con régimen. Describe la serie grabada; no "
        "anticipa el siguiente movimiento."
    )


def spark_questions_answer(etl: dict) -> str:
    """Respuesta de la página de Spark por preguntas: las tres capas con sus cifras."""
    c = etl["counts"]
    return (
        f"Bronze lee de Cassandra las {fmt_int(c['bronze'])} filas de la corrida, "
        f"silver las tipa en decimal y las limpia ({fmt_int(c['duplicates_removed'])} duplicados, "
        f"{fmt_int(c['quarantine'])} en cuarentena) y gold las agrega en {fmt_int(c['gold_bars'])} "
        f"barras de {etl['bar_seconds']} s, de donde salen las preguntas (spread y correlación por "
        "frecuencia, de silver)."
    )


def rolling_by_asset(frame: pd.DataFrame, column: str) -> dict[str, dict]:
    """Por activo de una serie móvil (x2/x3): ventanas con valor, totales, última ventana con valor
    y el n_obs máximo. Solo cuenta y filtra; un activo sin ninguna ventana queda con ok = 0."""
    out = {}
    for product, sub in frame.groupby("product_id", sort=False):
        ok = sub[sub[column].notna()]
        out[str(product)] = {
            "ok": len(ok),
            "total": len(sub),
            "last": ok["bar_start"].max() if len(ok) else None,
            "max_n_obs": _n_or_none(sub["n_obs"].max()) if "n_obs" in sub else None,
        }
    return out


def rolling_none_line(
    frame: pd.DataFrame, column: str, *, window_text_: str = "5 min", min_obs: int = MIN_N
) -> str:
    """Una sola línea cuando NINGÚN activo tiene ventana válida: el n máximo de cada uno."""
    tops = ", ".join(
        f"{short(p)} {'sin dato' if c['max_n_obs'] is None else fmt_int(c['max_n_obs'])}"
        for p, c in rolling_by_asset(frame, column).items()
    )
    return (
        f"Ningún activo tiene una ventana de {window_text_} con n_obs ≥ {min_obs} (máximo por "
        f"activo: {tops}): no hay líneas móviles; se muestra la σ de toda la ventana (Q1)."
    )


def rolling_gap_lines(
    frame: pd.DataFrame, column: str, *, window_text_: str = "5 min", min_obs: int = MIN_N
) -> list[str]:
    """Una línea por activo SIN ninguna ventana válida: por qué no tiene línea (nunca un 0)."""
    lines = []
    for product, c in rolling_by_asset(frame, column).items():
        if c["ok"]:
            continue
        top = "" if c["max_n_obs"] is None else f" (máximo {fmt_int(c['max_n_obs'])})"
        lines.append(
            f"{short(product)}: ninguna ventana de {window_text_} con n_obs ≥ {min_obs}{top}; "
            "sin línea, hueco completo."
        )
    return lines
