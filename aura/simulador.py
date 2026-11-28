"""Carga de escenarios y comparación entre simulaciones académicas."""

import json
import math

import pandas as pd

from . import motor
from .config import ARCH_ESCENARIOS, MODELOS, OBJETIVO_MIN, PRIORIDAD
from .perfil import ROLES_TRASLADO, PerfilOperacion
from .turno import Turno


def cargar_duraciones():
    ruta = MODELOS / "duraciones.json"
    if not ruta.exists():
        return {}
    with ruta.open(encoding="utf-8") as f:
        return {tuple(k.split("|")): float(v) for k, v in json.load(f).items()}


def normalizar_clase(valor):
    if pd.isna(valor) or str(valor).strip() == "":
        return None
    codigo = str(valor).strip().removesuffix(".0").zfill(2)
    if codigo not in PRIORIDAD:
        raise ValueError(f"Clasificación desconocida: {valor}")
    return codigo


def cargar_escenarios():
    with pd.ExcelFile(ARCH_ESCENARIOS) as libro:
        nombres = {"escenarios": "escenarios", "estado": "estado_inicial_moviles",
                   "solicitudes": "solicitudes", "eventos": "eventos", "referencia": "decision_despachador"}
        hojas = {k: libro.parse(v) for k, v in nombres.items()}
    hojas["solicitudes"]["clasificacion_inicial"] = hojas["solicitudes"].clasificacion_inicial.map(normalizar_clase)
    hojas["eventos"] = hojas["eventos"].sort_values("minuto", kind="stable")
    hojas["eventos"]["nueva_clasificacion"] = hojas["eventos"].nueva_clasificacion.map(normalizar_clase)
    return hojas


def flota_de_escenario(mundo, df_estado, carga_inicial=None):
    flota = motor.crear_flota_base(mundo, carga_inicial)
    por_id = {m["id"]: m for m in flota}
    for r in df_estado.itertuples(index=False):
        m = por_id[r.id_movil]
        m["estado"] = r.estado if m["estado"] != "FUERA_SERVICIO" else m["estado"]
        if pd.notna(r.id_zona_actual):
            m["zona"] = r.id_zona_actual
        demora = r.min_para_liberarse
        m["libre_en"] = float(demora) if pd.notna(demora) else math.inf
        m["compromiso_previo"] = m["estado"] in ("EN_ATENCION", "EN_TRASLADO")
    return flota


def _caso(escenarios, key, id_escenario):
    return escenarios[key].loc[escenarios[key].id_escenario.eq(id_escenario)]


def _solicitudes(esc, id_esc):
    return [{
        "id": r.id_solicitud, "zona": r.id_zona, "clase": r.clasificacion_inicial, "llegada": float(r.minuto_llegada),
        "motivo": getattr(r, "motivo_consulta", ""), "discriminador": getattr(r, "discriminador", ""),
    } for r in _caso(esc, "solicitudes", id_esc).itertuples(index=False)]


def _agenda_turno(esc, id_esc):
    for s in _solicitudes(esc, id_esc):
        yield s["llegada"], "SOLICITUD", s
    for e in _caso(esc, "eventos", id_esc).itertuples(index=False):
        yield e.minuto, e.tipo_evento, {
            "solicitud": e.id_solicitud if pd.notna(e.id_solicitud) else None,
            "movil": e.id_movil if pd.notna(e.id_movil) else None,
            "clase": e.nueva_clasificacion, "detalle": e.detalle,
        }


def iniciar_escenario(mundo, predictor, hist, esc, id_esc, politica="aura"):
    e = _caso(esc, "escenarios", id_esc).iloc[0]
    flota = flota_de_escenario(mundo, _caso(esc, "estado", id_esc))
    turno = Turno(mundo, predictor, e.fecha_hora_inicio, flota, hist, politica)
    for minuto, tipo, d in _agenda_turno(esc, id_esc):
        turno.programar(minuto, tipo, d)
    return turno


def _atencion(tramos):
    completan = [
        t for t in tramos if (
            (t["fin_en"] is None or t["fin_en"] >= t["llegada_en"])
            and t.get("llegada_registrada", True)
        )
    ]
    return min(completan, key=lambda t: (t["llegada_en"], t["movil"]), default=None), completan


def _resumir_tramos(tramos):
    primero, llegan = _atencion(tramos)
    km_costo = [motor.consumo(t) for t in tramos]
    costos_completos = all(c is not None for _, c in km_costo)
    costos_respuesta = []
    for t in tramos:
        limite = t["llegada_en"] if t["fin_en"] is None else min(t["llegada_en"], t["fin_en"])
        _, costo = motor.consumo({**t, "fin_en": limite})
        costos_respuesta.append(costo)
    ambulancia = min((t["llegada_en"] for t in llegan if t["tipo"] in motor.AMBULANCIAS), default=None)
    return {
        "movil": primero["movil"] if primero else None,
        "llegada": primero["llegada_en"] if primero else None,
        "ambulancia": ambulancia,
        "asignacion": min((t.get("reserva_en", t["asignacion_en"]) for t in tramos), default=None),
        "con_movil": bool(tramos),
        "costo": sum(c for _, c in km_costo) if costos_completos else None,
        "km": sum(k for k, _ in km_costo) if costos_completos else None,
        "costo_respuesta": sum(costos_respuesta),
        "estabilizacion": any(t.get("rol_inicial", t["rol"]) == motor.ROL_ESTABILIZA for t in tramos),
    }


def _referencia(mundo, predictor, turno, esc, id_esc):
    """Recalcula el viaje de las decisiones del Excel con el mismo ETA de AURA."""
    unidades = {m["id"]: m for m in turno.flota}
    perfil = getattr(predictor, "perfil", PerfilOperacion())
    eventos = _caso(esc, "eventos", id_esc)
    por_sol = {}
    tramos_ref = []
    for sid, filas in _caso(esc, "referencia", id_esc).groupby("id_solicitud"):
        sol = turno.servicios[sid]
        eventos_sol = eventos.loc[eventos.id_solicitud.eq(sid)]
        estandar, originales = [], []
        for r in filas.sort_values("orden_movil").itertuples(index=False):
            cambios = eventos_sol.loc[eventos_sol.nueva_clasificacion.notna() &
                                       eventos_sol.minuto.le(r.minuto_asignacion)]
            clase = cambios.iloc[-1].nueva_clasificacion if not cambios.empty else sol["clase_inicial"]
            previsto = motor.estimar_tramo(
                unidades[r.id_movil], {**sol, "clase": clase}, r.minuto_asignacion, turno.inicio,
                mundo, predictor, perfil, r.rol, origen=r.zona_origen_movil, listo_en=r.minuto_asignacion,
            )
            # Los minutos de la hoja son tal como fueron publicados, desde la asignación.
            previsto["eta_archivo_min"] = float(r.tiempo_estimado_llegada_min)
            original = {**previsto, "llegada_en": float(r.minuto_asignacion + r.tiempo_estimado_llegada_min)}
            fin = eventos_sol.loc[
                eventos_sol.minuto.ge(r.minuto_asignacion)
                & (eventos_sol.tipo_evento.eq("CANCELACION")
                   | (eventos_sol.tipo_evento.eq("REASIGNACION") & eventos_sol.id_movil.eq(r.id_movil))
                   | (eventos_sol.tipo_evento.eq("MOVIL_LIBERADA") & eventos_sol.id_movil.eq(r.id_movil))), "minuto"
            ].min()
            if pd.notna(fin):
                previsto["fin_en"] = float(min(fin, previsto["fin_previsto_en"]))
                original["fin_en"] = float(fin)
            estandar.append(previsto)
            originales.append(original)
        estandar_por_sol = _resumir_tramos(estandar)
        primera_original, _ = _atencion(originales)
        por_sol[sid] = estandar_por_sol | {
            "llegada_archivo": primera_original["llegada_en"] if primera_original else None,
            "tramos": estandar,
        }
        tramos_ref.extend(estandar)
    return por_sol, tramos_ref


def _espera_critica(tramos, inicio_critico):
    if inicio_critico is None:
        return None
    asignacion = min((t["activacion_en"] for t in tramos if t["clase"] in motor.CRITICAS or (
        t["tipo"] in motor.AMBULANCIAS and t["activacion_en"] <= inicio_critico and
        (t["fin_en"] is None or t["fin_en"] > inicio_critico)
    )), default=None)
    return max(0.0, asignacion - inicio_critico) if asignacion is not None else None


def _resumen_turno(turno, id_esc, horizonte, nombre):
    flota = turno.flota
    filas = []
    for mid, tipo in turno.activas_iniciales.items():
        tramos = [t for t in turno.tramos if t["movil"] == mid and t["activacion_en"] < horizonte]
        ocupado = min(horizonte, turno.ocupacion_inicial.get(mid, 0.0)) + sum(
            max(0.0, min(horizonte, t["fin_en"] if t["fin_en"] is not None else turno.ahora) -
                t["activacion_en"]) for t in tramos
        )
        filas.append({"escenario": id_esc, "politica": nombre, "movil": mid, "tipo": tipo,
                      "ocupado_min": ocupado, "horizonte_min": horizonte, "utilizacion": ocupado / horizonte,
                      "servicios": len(tramos),
                      "estado_final": next(m["estado"] for m in flota if m["id"] == mid)})
    return filas


def comparar_escenario(mundo, predictor, hist, esc, id_esc, politica="aura"):
    turno = iniciar_escenario(mundo, predictor, hist, esc, id_esc, politica)
    cerca = iniciar_escenario(mundo, predictor, hist, esc, id_esc, politica="cercania")
    horizonte = float(_caso(esc, "escenarios", id_esc).iloc[0].duracion_min)
    for sim in (turno, cerca):
        sim.avanzar(horizonte)
        sim.avanzar()
        for m in sim.flota:
            if m["tramo"] and math.isinf(m["libre_en"]) and m["tramo"]["duracion_estimada"]:
                m["tramo"]["fin_previsto_en"] = max(sim.ahora, m["tramo"]["llegada_en"])
    desp, tramos_ref = _referencia(mundo, predictor, turno, esc, id_esc)
    eventos = _caso(esc, "eventos", id_esc)
    filas = []
    ids_fuente = set(desp)
    for sid, sol in turno.servicios.items():
        cambios = eventos.loc[eventos.id_solicitud.eq(sid) & eventos.nueva_clasificacion.notna()]
        clase_kpi = cambios.iloc[-1].nueva_clasificacion if not cambios.empty else sol["clase_inicial"]
        marca_critico = sol["paso_despacho"] if sol["clase_inicial"] in motor.CRITICAS else None
        if marca_critico is None:
            crit = cambios.loc[cambios.nueva_clasificacion.isin(motor.CRITICAS), "minuto"]
            marca_critico = float(crit.min()) if len(crit) else None
        referencia = desp.get(sid)
        fila = {
            "escenario": id_esc, "solicitud": sid, "clase_inicial": sol["clase_inicial"], "clase": clase_kpi,
            "zona": sol["zona"], "llegada_solicitud": sol["llegada"], "objetivo_min": OBJETIVO_MIN[clase_kpi],
            "cancelada": sol["cancelada_en"] is not None, "tiene_referencia": sid in ids_fuente,
            "reclasificada": not cambios.empty, "inicio_critico_fuente": marca_critico,
        }
        for nombre, sim in (("aura", turno), ("cercania", cerca)):
            tramos = [t for t in sim.tramos if t["solicitud"] == sid]
            r = _resumir_tramos(tramos)
            reserva = min((e["minuto"] for e in sim.bitacora if e["solicitud"] == sid and e["evento"] == "RESERVA"),
                          default=None)
            if reserva is not None and (r["asignacion"] is None or reserva < r["asignacion"]):
                r["asignacion"] = reserva
            fila.update(_campos_comparacion(nombre, r, sol, tramos, sim.servicios[sid]["inicio_critico"]))
            if nombre == "aura":
                fila["aura_estado"] = ("CANCELADA" if sol["cancelada_en"] is not None else
                                       "CON_LLEGADA" if r["llegada"] is not None else "SIN_LLEGADA")
        fila.update(_campos_comparacion("desp", referencia, sol, (referencia or {}).get("tramos", []),
                                        marca_critico))
        ref_tramos = (referencia or {}).get("tramos", [])
        primera_decision = min(ref_tramos, key=lambda t: t["asignacion_en"], default=None)
        fila["desp_movil_asignada"] = primera_decision["movil"] if primera_decision else None
        fila["desp_eta_asignada_archivo_min"] = primera_decision["eta_archivo_min"] if primera_decision else None
        crudo = (referencia or {}).get("llegada_archivo")
        fila["desp_tr_archivo_min"] = crudo - sol["llegada"] if crudo is not None else None
        filas.append(fila)

    bitacora = [{"escenario": id_esc, "politica": nombre, **log}
                for nombre, sim in (("aura", turno), ("cercania", cerca)) for log in sim.bitacora]
    tramos = [{"escenario": id_esc, "politica": nombre, **t}
              for nombre, lista in (("aura", turno.tramos), ("cercania", cerca.tramos), ("despachador", tramos_ref))
              for t in lista]
    flotas = [*_resumen_turno(turno, id_esc, horizonte, "aura"),
              *_resumen_turno(cerca, id_esc, horizonte, "cercania")]
    incidencias = []
    for f in filas:
        sol = turno.servicios[f["solicitud"]]
        if sol["inicio_critico"] is None:
            continue
        espera = f["aura_espera_critica_min"]
        if espera is None or espera > 2:
            incidencias.append({
                "escenario": id_esc, "solicitud": f["solicitud"], "regla": "R02",
                "minutos": espera, "detalle": "Primera asignación crítica fuera de los 2 minutos.",
            })
    return {"solicitudes": filas, "eventos": bitacora, "tramos": tramos, "flota": flotas,
            "violaciones": incidencias}


def _campos_comparacion(prefijo, r, sol, tramos, marca_critico):
    r = r or {}
    tr = r.get("llegada")
    amb = r.get("ambulancia")
    asig = r.get("asignacion")
    return {
        f"{prefijo}_movil": r.get("movil"),
        f"{prefijo}_tr_min": tr - sol["llegada"] if tr is not None else None,
        f"{prefijo}_ambulancia_min": amb - sol["llegada"] if amb is not None else None,
        f"{prefijo}_asignacion_min": asig - sol["paso_despacho"] if asig is not None else None,
        f"{prefijo}_con_movil": r.get("con_movil", False),
        f"{prefijo}_espera_critica_min": _espera_critica(tramos, marca_critico),
        f"{prefijo}_km": r.get("km"), f"{prefijo}_costo": r.get("costo"),
        f"{prefijo}_costo_respuesta": r.get("costo_respuesta"),
        f"{prefijo}_estabilizacion": r.get("estabilizacion"),
    }


def evaluar_escenarios(mundo, predictor, hist, ids_filtro=None, *, politica="aura"):
    esc = cargar_escenarios()
    ids = list(esc["escenarios"].id_escenario)
    ids = list(ids_filtro) if ids_filtro else ids
    if set(ids) - set(esc["escenarios"].id_escenario):
        raise ValueError("Hay identificadores de escenario fuera del archivo 06.")
    resultados = [comparar_escenario(mundo, predictor, hist, esc, id_esc, politica) for id_esc in ids]
    return {
        llave: pd.DataFrame([fila for res in resultados for fila in res[llave]])
        for llave in ("solicitudes", "eventos", "tramos", "flota", "violaciones")
    }


def correr_todo(mundo, predictor, duraciones, hist, ids_filtro=None):
    """Punto de entrada compatible con la evaluación anterior."""
    datos = evaluar_escenarios(mundo, predictor, hist, ids_filtro)
    return datos["solicitudes"], datos["violaciones"].to_dict("records")


def resumen(df, referencia="desp"):
    """Presenta cobertura y desempeño pareado, con denominadores explícitos."""
    filas = []
    for clase, g in [("Total", df), *df.groupby("clase")]:
        par = g.loc[g.aura_tr_min.notna() & g[f"{referencia}_tr_min"].notna()]
        km = par.dropna(subset=["aura_km", f"{referencia}_km"])
        costos = par.dropna(subset=["aura_costo", f"{referencia}_costo"])
        fila = {
            "clase": clase, "solicitudes": len(g), "con_referencia": int(g.tiene_referencia.sum()),
            "llegadas_aura": int(g.aura_tr_min.notna().sum()), "llegadas_referencia": int(g[f"{referencia}_tr_min"].notna().sum()),
            "pareadas": len(par), "pares_km": len(km), "pares_costo": len(costos), "canceladas": int(g.cancelada.sum()),
        }
        for nombre in ("aura", referencia):
            tr = par[f"{nombre}_tr_min"]
            fila.update({
                f"{nombre}_p90": tr.quantile(.90),
                f"{nombre}_media": tr.mean(),
                f"{nombre}_cumple_pct": 100 * tr.le(par.objetivo_min).mean(),
                f"{nombre}_km": km[f"{nombre}_km"].mean(),
                f"{nombre}_costo": costos[f"{nombre}_costo"].mean(),
                f"{nombre}_costo_respuesta": par[f"{nombre}_costo_respuesta"].mean(),
            })
        filas.append(fila)
    return pd.DataFrame(filas).set_index("clase")
