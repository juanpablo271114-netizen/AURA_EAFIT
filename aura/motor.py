"""Reglas de elegibilidad, recomendación y estado de las móviles del reto."""

from dataclasses import replace
import math
import unicodedata

import pandas as pd

from .config import (
    COMPAT, PENAL_COMPAT, MOTIVOS_07_CON_TRASLADO, PESOS, OBJETIVO_MIN, COSTO_REF,
    ESPERA_NO_RECOMENDADA, PENAL_DESVIO, UMBRAL_EMPATE_MIN, VENTAJA_VMD_MIN,
    COBERTURA_MIN, HORAS_CARGA, POLITICA_CRITERIOS, ROL_TEXTO,
)
from .perfil import PerfilOperacion, ROLES_TRASLADO

ESTADOS_LIBRES = ("DISPONIBLE", "RETORNANDO")
AMBULANCIAS = ("TAM", "TAB")
CRITICAS = ("01", "02")
ROL_ESTABILIZA = "PRIMER_RESPONDIENTE_ESTABILIZACION"


def crear_flota_base(mundo, carga_inicial=None):
    carga_inicial = carga_inicial or {}
    flota = []
    for r in mundo.moviles.itertuples():
        zona = mundo.bases[r.id_base]["id_zona"]
        flota.append({
            "id": r.id_movil, "tipo": r.tipo_movil, "id_base": r.id_base, "zona_base": zona,
            "zona": zona, "costo_km": float(r.costo_km), "costo_hora": float(r.costo_hora),
            "estado": "DISPONIBLE" if r.activo else "FUERA_SERVICIO",
            "libre_en": 0.0, "llegada_en": 0.0, "asignado_a": None,
            "clase_asignada": None, "sol": None, "carga": int(carga_inicial.get(r.id_movil, 0)),
            "tramo": None, "reserva": None, "carga_historial": None,
        })
    return flota


def _clave_motivo(motivo):
    return "".join(c for c in unicodedata.normalize("NFKD", str(motivo).casefold())
                   if not unicodedata.combining(c)).strip()


def posible_traslado(sol):
    if sol.get("posible_traslado") is not None:
        return bool(sol["posible_traslado"])
    return _clave_motivo(sol.get("motivo", "")) in {
        _clave_motivo(m) for m in MOTIVOS_07_CON_TRASLADO | {"Fracturas", "Deshidratación"}
    }


def posicion_actual(movil, ahora, mundo=None):
    """Aproxima un trayecto por el centroide más próximo si existe geometría."""
    tramo = movil.get("tramo")
    if not tramo or movil["estado"] != "EN_RUTA":
        return movil["zona"]
    if ahora >= tramo["llegada_en"]:
        return tramo["destino"]
    origen = tramo["origen"]
    coords = getattr(mundo, "coordenadas", {})
    if ahora <= tramo["salida_en"] or origen not in coords or tramo["destino"] not in coords:
        return origen
    origen_xy, destino_xy = coords[origen], coords[tramo["destino"]]
    f = (ahora - tramo["salida_en"]) / (tramo["llegada_en"] - tramo["salida_en"])
    lat, lon = (a + f * (b - a) for a, b in zip(origen_xy, destino_xy))
    return min(coords, key=lambda zona: (coords[zona][0] - lat) ** 2 + (coords[zona][1] - lon) ** 2)


def liberar_movil(movil, ahora, mundo=None, causa="TERMINADO"):
    """Cierra el tramo vigente y mantiene una reserva pendiente de activación."""
    tramo = movil.get("tramo")
    if tramo:
        tramo["fin_en"] = float(ahora)
        tramo["causa_fin"] = causa
        movil["zona"] = tramo["zona_liberacion"] if causa == "TERMINADO" else posicion_actual(movil, ahora, mundo)
    movil.update(estado="DISPONIBLE", libre_en=0.0, llegada_en=0.0, asignado_a=None,
                 clase_asignada=None, sol=None, tramo=None, compromiso_previo=False)


def actualizar_flota(flota, ahora, mundo=None):
    for m in flota:
        if m["estado"] in ("FUERA_SERVICIO", "DISPONIBLE"):
            continue
        if m["estado"] == "RETORNANDO":
            if 0 < m["libre_en"] <= ahora:
                m.update(estado="DISPONIBLE", zona=m["zona_base"], libre_en=0.0)
            continue
        tramo = m.get("tramo")
        if ahora >= m["libre_en"]:
            liberar_movil(m, m["libre_en"], mundo)
        elif tramo and ahora >= tramo["llegada_en"]:
            m["zona"] = tramo["destino"]
            m["estado"] = "EN_ATENCION"
            if tramo["rol"] in ROLES_TRASLADO and ahora >= tramo["fin_sitio_en"]:
                m["estado"] = "EN_TRASLADO"
                if ahora >= tramo["centro_en"]:
                    m["zona"] = tramo["zona_liberacion"]


def zonas_cubiertas(flota, mundo, ts, ahora=0, excluir=None):
    ambulancias = [
        m for m in flota if m["tipo"] in AMBULANCIAS and m["estado"] in ESTADOS_LIBRES
        and not m.get("reserva") and m["id"] != excluir
    ]
    return {zona for zona in mundo.zonas_alta if any(
        mundo.eta_matriz(posicion_actual(m, ahora, mundo), zona, ts) <= COBERTURA_MIN
        for m in ambulancias
    )}


def _costo_servicio(movil, distancia, minutos):
    return movil["costo_km"] * distancia + movil["costo_hora"] * minutos / 60


def estimar_tramo(movil, sol, ahora, ts0, mundo, predictor, perfil, rol, *,
                  origen, listo_en, tipo_opcion="DIRECTA", viaje_fijo=None):
    salida = listo_en + perfil.demora_salida(movil["tipo"])
    ts_salida = ts0 + pd.Timedelta(minutes=salida)
    destino = sol["zona"]
    viaje = viaje_fijo if viaje_fijo is not None else predictor.predecir(
        origen, destino, movil["tipo"], sol["clase"], ts_salida
    )
    llegada = salida + viaje
    fases = perfil.duracion(movil["tipo"], sol["clase"], rol)
    final = destino
    km_traslado = 0.0
    if rol in ROLES_TRASLADO and getattr(mundo, "centros", ()):
        final = min(mundo.centros, key=lambda zona: mundo.km(destino, zona))
        km_traslado = mundo.km(destino, final)
    fin_sitio = llegada + fases["sitio"] if fases is not None else math.inf
    centro = fin_sitio + fases["traslado"] if fases is not None else math.inf
    fin = centro + fases["retencion"] if fases is not None else math.inf
    km_respuesta = mundo.km(origen, destino)
    costo = _costo_servicio(movil, km_respuesta + km_traslado, fin - listo_en) if math.isfinite(fin) else None
    return {
        "movil": movil["id"], "tipo": movil["tipo"], "solicitud": sol["id"], "clase": sol["clase"],
        "rol": rol, "tipo_opcion": tipo_opcion, "zona_origen": origen, "origen": origen, "destino": destino,
        "zona_liberacion": final, "asignacion_en": float(ahora), "activacion_en": float(listo_en),
        "salida_en": float(salida), "llegada_en": float(llegada), "fin_sitio_en": float(fin_sitio),
        "centro_en": float(centro), "fin_previsto_en": float(fin), "fin_en": None, "causa_fin": None,
        "eta_total": float(llegada - ahora), "viaje_min": float(viaje),
        "respuesta_min": float(llegada - sol.get("llegada", ahora)),
        "dist_km": float(km_respuesta + km_traslado), "km_respuesta": float(km_respuesta),
        "km_traslado": float(km_traslado), "costo": costo,
        "costo_llegada": _costo_servicio(movil, km_respuesta, llegada - listo_en),
        "duracion_estimada": fases is not None,
        "costo_km": movil["costo_km"], "costo_hora": movil["costo_hora"], "carga": movil["carga"],
    }


def _rol_por_defecto(sol, tipo):
    if sol.get("es_traslado_reclasificacion"):
        return "TRASLADO"
    if tipo == "VMD":
        return ROL_ESTABILIZA if sol["clase"] in CRITICAS else "ATENCION"
    if sol["clase"] == "01" or posible_traslado(sol):
        return "ATENCION_Y_TRASLADO"
    return "ATENCION"


def _candidatas(sol, flota, ahora, ts0, mundo, predictor, perfil, politica):
    clase = sol["clase"]
    ts = ts0 + pd.Timedelta(minutes=ahora)
    objetivo = OBJETIVO_MIN[clase]
    espera = max(0.0, ahora - sol.get("llegada", ahora))
    cobertura_actual = zonas_cubiertas(flota, mundo, ts, ahora)
    opciones = []
    for m in flota:
        tipo = m["tipo"]
        if m["estado"] == "FUERA_SERVICIO" or m.get("reserva"):
            continue
        if sol.get("es_traslado_reclasificacion") and tipo not in AMBULANCIAS:
            continue
        compat = COMPAT[clase][tipo]
        if compat == "NO_PERMITIDA" or (clase == "07" and tipo in AMBULANCIAS and not posible_traslado(sol)):
            continue
        if (politica != POLITICA_CRITERIOS and compat == "NO_RECOMENDADA"
                and espera < objetivo * ESPERA_NO_RECOMENDADA):
            continue

        opcion, listo = "DIRECTA", ahora
        origen = posicion_actual(m, ahora, mundo)
        if m["estado"] not in ESTADOS_LIBRES:
            if clase not in CRITICAS:
                continue
            if m["estado"] == "EN_RUTA" and m.get("clase_asignada") in ("03", "06"):
                opcion = "DESVIO"
            elif tipo in AMBULANCIAS and math.isfinite(m["libre_en"]) and (
                m["estado"] in ("EN_ATENCION", "EN_TRASLADO") or m.get("tramo")
            ):
                opcion, listo = "PREASIGNACION", max(ahora, m["libre_en"])
                origen = (m.get("tramo") or {}).get("zona_liberacion", origen)
            else:
                continue

        item = estimar_tramo(m, sol, ahora, ts0, mundo, predictor, perfil, _rol_por_defecto(sol, tipo),
                             origen=origen, listo_en=listo, tipo_opcion=opcion)
        if opcion == "DESVIO" and item["eta_total"] > objetivo:
            continue
        nuevas = cobertura_actual - zonas_cubiertas(flota, mundo, ts, ahora, excluir=m["id"]) if (
            tipo in AMBULANCIAS and opcion == "DIRECTA"
        ) else set()
        item.update(regla_compat=compat, nuevas_zonas=sorted(nuevas), zonas_descubiertas=len(nuevas),
                    cumple=item["respuesta_min"] <= objetivo)
        if politica != POLITICA_CRITERIOS:
            pesos = PESOS[clase]
            item["puntaje"] = (pesos["tiempo"] * item["respuesta_min"] / objetivo
                               + pesos["costo"] * item["costo"] / COSTO_REF + pesos["carga"] * m["carga"] / 5
                               + pesos["cobertura"] * len(nuevas) + PENAL_COMPAT.get(compat, 0)
                               + (PENAL_DESVIO if opcion == "DESVIO" else 0))
        opciones.append(item)
    if politica == POLITICA_CRITERIOS:
        return sorted(opciones, key=lambda a: (not a["cumple"], a["llegada_en"], a["movil"]))
    return sorted(opciones, key=(
        (lambda a: (a["llegada_en"], a["movil"])) if politica == "cercania" else
        (lambda a: (not a["cumple"], a["puntaje"], a["llegada_en"], a["movil"]))
    ))


def _elegir_por_criterios(opciones):
    """Entre llegadas comparables prioriza cobertura, costo y carga del mismo tipo."""
    cumplen = [a for a in opciones if a["cumple"]]
    comparables = cumplen or opciones
    recomendadas = [a for a in comparables if a["regla_compat"] != "NO_RECOMENDADA"]
    comparables = recomendadas or comparables
    primera_llegada = min(a["llegada_en"] for a in comparables)
    cercanas = [a for a in comparables if a["llegada_en"] - primera_llegada < UMBRAL_EMPATE_MIN]
    mejor = min(cercanas, key=lambda a: (a["zonas_descubiertas"], a["costo_llegada"], a["llegada_en"], a["movil"]))
    equivalentes = [a for a in cercanas if a["tipo"] == mejor["tipo"]
                    and a["zonas_descubiertas"] == mejor["zonas_descubiertas"]
                    and a["costo_llegada"] == mejor["costo_llegada"]]
    return min(equivalentes, key=lambda a: (a["carga"], a["llegada_en"], a["movil"]))


def _elegir(opciones, politica):
    if not opciones:
        return None
    mejor = opciones[0]
    if politica == "cercania":
        return mejor
    if politica == POLITICA_CRITERIOS:
        return _elegir_por_criterios(opciones)
    comparables = [
        a for a in opciones if a["cumple"] == mejor["cumple"] and a["regla_compat"] == mejor["regla_compat"]
        and abs(a["eta_total"] - mejor["eta_total"]) < UMBRAL_EMPATE_MIN
        and a["zonas_descubiertas"] <= mejor["zonas_descubiertas"]
    ]
    return min(comparables, key=lambda a: (a["costo"], a["puntaje"], a["movil"]))


def recomendar(sol, flota, ahora, ts0, mundo, predictor, perfil=None, politica="aura"):
    """Sugiere una primera respuesta y, cuando aplica, una reserva de ambulancia."""
    clase = sol["clase"]
    objetivo = OBJETIVO_MIN[clase]
    perfil = perfil or getattr(predictor, "perfil", PerfilOperacion())
    if politica == POLITICA_CRITERIOS and perfil.usar_respaldo:
        perfil = replace(perfil, usar_respaldo=False)
    opciones = _candidatas(sol, flota, ahora, ts0, mundo, predictor, perfil, politica)
    ambulancias = [a for a in opciones if a["tipo"] in AMBULANCIAS]
    vmds = [a for a in opciones if a["tipo"] == "VMD" and a["tipo_opcion"] != "PREASIGNACION"]
    avisos, plan = [], []

    def con_rol(opcion, rol):
        if opcion["rol"] == rol:
            return opcion
        m = next(m for m in flota if m["id"] == opcion["movil"])
        tramo = estimar_tramo(m, sol, ahora, ts0, mundo, predictor, perfil, rol,
                              origen=opcion["origen"], listo_en=opcion["activacion_en"],
                              tipo_opcion=opcion["tipo_opcion"])
        return {**opcion, **tramo}

    if sol.get("es_traslado_reclasificacion"):
        elegida = _elegir(ambulancias, politica)
        if elegida:
            plan.append(elegida)
    elif clase in CRITICAS:
        mas_rapida = min(ambulancias, key=lambda a: a["llegada_en"], default=None)
        vmd_rapida = min(vmds, key=lambda a: a["llegada_en"], default=None)
        estabilizar = vmd_rapida is not None and (mas_rapida is None or (
            not mas_rapida["cumple"] and mas_rapida["eta_total"] - vmd_rapida["eta_total"] >= VENTAJA_VMD_MIN
        ))
        if estabilizar:
            plan.append(vmd_rapida)
            avisos.append("R04 · Envío de VMD para estabilización y seguimiento de ambulancia.")
            if ambulancias:
                primera_libre = min(ambulancias, key=lambda a: (a["activacion_en"], a["llegada_en"], a["movil"]))
                plan.append(con_rol(primera_libre, "ATENCION_Y_TRASLADO"))
            else:
                avisos.append("La ambulancia queda pendiente de disponibilidad.")
        elif ambulancias:
            preferido = "TAB" if clase == "02" else "TAM"
            adecuadas = [a for a in ambulancias if a["tipo"] == preferido and a["cumple"]]
            elegida = _elegir(adecuadas if politica != "cercania" and adecuadas else ambulancias, politica)
            plan.append(elegida)
            if (clase == "01" and elegida["tipo"] == "TAB" and vmd_rapida
                    and vmd_rapida["cumple"] and vmd_rapida["tipo_opcion"] == "DIRECTA"):
                plan.append(con_rol(vmd_rapida, "APOYO_MEDICO"))
                avisos.append("D07 · Se sugiere apoyo médico con VMD.")
    else:
        elegida = _elegir(opciones, politica)
        if elegida:
            plan.append(elegida)

    for a in plan:
        if politica == POLITICA_CRITERIOS and not a["duracion_estimada"]:
            avisos.append(f"{a['movil']} · Hora de liberación por confirmar.")
        if a["tipo_opcion"] == "DESVIO":
            avisos.append(f"R06 · {a['movil']} se desvía y devuelve su solicitud previa a la cola.")
        if a["zonas_descubiertas"]:
            avisos.append("D03 · Pierden cobertura " + ", ".join(a["nuevas_zonas"]) + ".")
    if not plan:
        return {"estado": "EN_COLA", "asignaciones": [], "ranking": opciones,
                "explicacion": "La solicitud queda en cola hasta disponer de una móvil compatible.",
                "advertencias": avisos}

    primero = min(plan, key=lambda a: a["llegada_en"])
    if primero["respuesta_min"] > objetivo:
        avisos.append(f"La primera llegada supera el tiempo objetivo de {objetivo} min desde la solicitud.")
    return {
        "estado": "ASIGNAR", "asignaciones": plan, "ranking": opciones,
        "explicacion": (f"{primero['movil']} ({primero['tipo']}) · {ROL_TEXTO[primero['rol']]} · "
                       f"{primero['eta_total']:.1f} min desde ahora y {primero['respuesta_min']:.1f} min "
                       "desde la solicitud."),
        "advertencias": avisos,
    }


def activar_tramo(movil, tramo, sol, ahora):
    movil.update(estado="EN_RUTA", zona=tramo["origen"], asignado_a=sol["id"],
                 clase_asignada=sol["clase"], sol=sol, tramo=tramo, llegada_en=tramo["llegada_en"],
                 libre_en=tramo["fin_previsto_en"], compromiso_previo=False)
    if tramo["rol"] == ROL_ESTABILIZA:
        movil["libre_en"] = math.inf
    historial = movil.get("carga_historial")
    if historial is not None:
        historial.append(ahora)
        refrescar_cargas([movil], ahora)
    else:
        movil["carga"] += 1


def refrescar_cargas(flota, ahora):
    for m in flota:
        if m.get("carga_historial") is not None:
            m["carga_historial"][:] = [t for t in m["carga_historial"] if ahora - HORAS_CARGA * 60 <= t <= ahora]
            m["carga"] = len(m["carga_historial"])


def aplicar_plan(plan, sol, flota, ahora, duraciones=None, mundo=None):
    """Aplica reservas y salidas. El tramo original persiste hasta que se libera su móvil."""
    devueltos = []
    for a in plan["asignaciones"]:
        m = next(x for x in flota if x["id"] == a["movil"])
        if a["tipo_opcion"] == "PREASIGNACION":
            m["reserva"] = {"sol": sol, "opcion": a}
            continue
        if m["estado"] == "EN_RUTA" and m.get("sol"):
            anterior = m["sol"]
            liberar_movil(m, ahora, mundo, "DESVIO")
            devueltos.append(anterior)
        tramo = a.copy()
        leg = (m["tipo"], sol["clase"])
        if duraciones and leg in duraciones:
            tramo["fin_previsto_en"] = tramo["llegada_en"] + duraciones[leg]
        activar_tramo(m, tramo, sol, ahora)
    return devueltos


def consumo(tramo):
    """Costo y km del tramo completado o de la parte recorrida al interrumpirlo."""
    fin = tramo["fin_en"] if tramo["fin_en"] is not None else tramo["fin_previsto_en"]
    if not math.isfinite(fin):
        return None, None
    if not tramo.get("duracion_estimada", True) and tramo["rol"] in ROLES_TRASLADO and fin > tramo["llegada_en"]:
        return None, None
    fraccion = min(1.0, max(0.0, (fin - tramo["salida_en"]) / max(tramo["viaje_min"], 0.01)))
    traslado = (min(1.0, max(0.0, (fin - tramo["fin_sitio_en"]) /
                              (tramo["centro_en"] - tramo["fin_sitio_en"])))
                if tramo["centro_en"] > tramo["fin_sitio_en"] else 0.0)
    km = tramo["km_respuesta"] * fraccion + tramo["km_traslado"] * traslado
    minutos = max(0.0, fin - tramo["activacion_en"])
    return km, _costo_servicio(tramo, km, minutos)
