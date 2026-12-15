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
    vienen de la misma corrida y la frase no se arma (`InvalidSource`).
    """
    if q1 is not None:
        both = (
            by.set_index("product_id")["n_scored"]
            .to_frame()
            .join(q1.set_index("product_id")["n_returns"], how="outer")
        )
        bad = both[
            both["n_scored"].isna()
            | both["n_returns"].isna()
            | (both["n_scored"] > both["n_returns"])
        ]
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
    return f"{fmt_int(cap.gaps)} huecos de trade_id · {fmt_int(cap.duplicates)} duplicados"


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


def trace_stations(sections: dict, etl: dict) -> list[dict[str, str]]:
    """Las estaciones del recorrido del evento verificado, con valores tomados de `docs/TRACE.md`.

    No se calcula nada nuevo: cada valor es texto de una sección de la traza (o de
    `etl_summary.json` para la hora del ETL). Falta una sección → `InvalidSource`.
    """
    import json
    import re

    from dashboard.data import trace_metrics

    for number in (0, 1, 2, 3, 4, 5):
        if number not in sections:
            raise InvalidSource(f"docs/TRACE.md sin la sección {number}")
    raw = json.loads(sections[1].code or "{}")
    journal = json.loads(sections[0].code or "{}")
    prose0 = " ".join(sections[0].prose)
    line = re.search(r"línea (\d+)", prose0)
    lag = re.search(r"Llegó ([\d.]+) ms", prose0)
    cass, silver, gold = sections[2].table, sections[3].table, sections[4].table
    metrics = trace_metrics(sections)
    if not (raw and journal and line and lag and cass and silver and gold) or (
        "share_var_pct" not in metrics or "regime_sma" not in metrics
    ):
        raise InvalidSource("docs/TRACE.md sin los valores del recorrido")
    regime = {1: "alcista", -1: "bajista"}.get(metrics["regime_sma"], str(metrics["regime_sma"]))
    return [
        {
            "key": "coinbase",
            "system": "Coinbase",
            "title": "Evento",
            "value": f'"{raw["price"]}"',
            "detail": f"price en el JSON · {raw['time'][11:]}",
        },
        {
            "key": "journal",
            "system": "Colector",
            "title": "Diario",
            "value": f"+{lag[1]} ms",
            "detail": f"línea {fmt_int(int(line[1]))} · recibido {journal['received_at'][11:26]}",
        },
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
        raise InvalidSource("docs/TRACE.md sin la sección 1")
    raw = json.loads(sections[1].code)
    return (
        f"Sí. Una operación real de {raw['product_id']} (trade_id {raw['trade_id']}), "
        "del JSON de Coinbase a dos métricas de Spark."
    )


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
