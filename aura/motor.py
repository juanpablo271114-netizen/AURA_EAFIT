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
from .direcciones import zona_mas_cercana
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
    if sol.get("traslado_confirmado"):
        return True
    if sol.get("posible_traslado") is not None:
        return bool(sol["posible_traslado"])
    return _clave_motivo(sol.get("motivo", "")) in {
        _clave_motivo(m) for m in MOTIVOS_07_CON_TRASLADO | {"Fracturas", "Deshidratación"}
    }


def punto_en_ruta(movil, ahora, mundo):
    """Interpola la posición simulada hacia el punto registrado del servicio."""
    tramo = movil.get("tramo")
    coords = getattr(mundo, "coordenadas", {})
    if not tramo or movil["estado"] != "EN_RUTA" or not coords:
        return None
    origen = tramo.get("punto_salida") or coords.get(tramo["origen"])
    destino = (movil.get("sol") or {}).get("punto_direccion") or coords.get(tramo["destino"])
    if origen is None or destino is None:
        return None
    duracion = tramo["llegada_en"] - tramo["salida_en"]
    fraccion = min(1.0, max(0.0, (ahora - tramo["salida_en"]) / duracion)) if duracion > 0 else 1.0
    return tuple(a + fraccion * (b - a) for a, b in zip(origen, destino, strict=True))


def posicion_actual(movil, ahora, mundo=None):
    """Devuelve la zona operativa de la posición estimada."""
    tramo = movil.get("tramo")
    if not tramo or movil["estado"] != "EN_RUTA":
        return movil["zona"]
    if ahora >= tramo["llegada_en"]:
        return tramo["destino"]
    punto = punto_en_ruta(movil, ahora, mundo)
    return zona_mas_cercana(punto, mundo.coordenadas)[0] if punto is not None else tramo["origen"]


def liberar_movil(movil, ahora, mundo=None, causa="TERMINADO"):
    """Cierra el tramo vigente y mantiene una reserva pendiente de activación."""
    tramo = movil.get("tramo")
    if tramo:
        tramo["fin_en"] = float(ahora)
        tramo["causa_fin"] = causa
        movil["zona"] = tramo["zona_liberacion"] if causa == "TERMINADO" else posicion_actual(movil, ahora, mundo)
    movil.update(estado="DISPONIBLE", libre_en=0.0, llegada_en=0.0, asignado_a=None,
                 clase_asignada=None, sol=None, tramo=None, compromiso_previo=False, espera_relevo=False)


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


def _fases_atencion(movil, sol, mundo, perfil, rol, llegada, ahora=0.0):
    duracion = perfil.duracion(movil["tipo"], sol["clase"], rol)
    destino = sol["zona"]
    final = destino
    km_traslado = 0.0
    if rol in ROLES_TRASLADO and getattr(mundo, "centros", ()):
        final = min(mundo.centros, key=lambda zona: mundo.km(destino, zona))
        km_traslado = mundo.km(destino, final)
    fin_sitio = max(ahora, llegada + duracion["sitio"]) if duracion is not None else math.inf
    centro = fin_sitio + duracion["traslado"] if duracion is not None else math.inf
    fin = centro + duracion["retencion"] if duracion is not None else math.inf
    return {
        "fin_sitio_en": float(fin_sitio), "centro_en": float(centro), "fin_previsto_en": float(fin),
        "zona_liberacion": final, "km_traslado": float(km_traslado), "duracion_estimada": duracion is not None,
    }


def estimar_tramo(movil, sol, ahora, ts0, mundo, predictor, perfil, rol, *,
                  origen, listo_en, tipo_opcion="DIRECTA", viaje_fijo=None):
    salida = listo_en + perfil.demora_salida(movil["tipo"])
    ts_salida = ts0 + pd.Timedelta(minutes=salida)
    destino = sol["zona"]
    viaje = viaje_fijo if viaje_fijo is not None else predictor.predecir(
        origen, destino, movil["tipo"], sol["clase"], ts_salida
    )
    llegada = salida + viaje
    fases = _fases_atencion(movil, sol, mundo, perfil, rol, llegada)
    fin = fases["fin_previsto_en"]
    km_respuesta = mundo.km(origen, destino)
    distancia = km_respuesta + fases["km_traslado"]
    costo = _costo_servicio(movil, distancia, fin - listo_en) if math.isfinite(fin) else None
    return {
        "movil": movil["id"], "tipo": movil["tipo"], "solicitud": sol["id"], "clase": sol["clase"],
        "rol": rol, "tipo_opcion": tipo_opcion, "zona_origen": origen, "origen": origen, "destino": destino,
        **fases, "asignacion_en": float(ahora), "activacion_en": float(listo_en),
        "salida_en": float(salida), "llegada_en": float(llegada), "fin_en": None, "causa_fin": None,
        "eta_total": float(llegada - ahora), "viaje_min": float(viaje),
        "respuesta_min": float(llegada - sol.get("llegada", ahora)),
        "dist_km": float(distancia), "km_respuesta": float(km_respuesta), "costo": costo,
        "costo_llegada": _costo_servicio(movil, km_respuesta, llegada - listo_en),
        "costo_km": movil["costo_km"], "costo_hora": movil["costo_hora"], "carga": movil["carga"],
    }


def espera_relevo(movil):
    tramo = movil.get("tramo")
    return movil["tipo"] == "VMD" and tramo is not None and (
        movil.get("espera_relevo", False) or tramo["rol"] == ROL_ESTABILIZA
    )


def actualizar_atencion(movil, sol, ahora, mundo, perfil, rol):
    """Ajusta la atención futura sin cambiar el viaje ni los hitos cumplidos."""
    tramo = movil["tramo"]
    tramo.setdefault("rol_inicial", tramo["rol"])
    tramo.update(_fases_atencion(movil, sol, mundo, perfil, rol, tramo["llegada_en"], ahora), rol=rol)
    distancia = tramo["km_respuesta"] + tramo["km_traslado"]
    fin = tramo["fin_previsto_en"]
    tramo.update(dist_km=distancia, costo=_costo_servicio(movil, distancia, fin - tramo["activacion_en"])
                 if math.isfinite(fin) else None)
    movil.update(libre_en=fin, espera_relevo=False)


def _rol_por_defecto(sol, tipo):
    if sol.get("es_traslado_reclasificacion"):
        return "TRASLADO"
    if tipo == "VMD":
        return ROL_ESTABILIZA if sol["clase"] in CRITICAS else "ATENCION"
    if sol["clase"] == "01" or posible_traslado(sol):
        return "ATENCION_Y_TRASLADO"
    return "ATENCION"


def compatibilidad(sol, tipo):
    clase = sol["clase"]
    if sol.get("es_traslado_reclasificacion") and tipo not in AMBULANCIAS:
        return "NO_PERMITIDA"
    if sol.get("traslado_confirmado") and clase not in CRITICAS and tipo not in AMBULANCIAS:
        return "NO_PERMITIDA"
    if clase == "07" and tipo in AMBULANCIAS and not posible_traslado(sol):
        return "NO_PERMITIDA"
    return COMPAT[clase][tipo]


def _candidatas(sol, flota, ahora, ts0, mundo, predictor, perfil, politica):
    clase = sol["clase"]
    ts = ts0 + pd.Timedelta(minutes=ahora)
    objetivo = OBJETIVO_MIN[clase]
    espera = max(0.0, ahora - sol.get("llegada", ahora))
    cobertura_actual = zonas_cubiertas(flota, mundo, ts, ahora)
    opciones = []
    for m in flota:
        tipo = m["tipo"]
        if m["estado"] == "FUERA_SERVICIO" or m.get("reserva") or m["asignado_a"] == sol["id"]:
            continue
        compat = compatibilidad(sol, tipo)
        if compat == "NO_PERMITIDA":
            continue
        if (politica != POLITICA_CRITERIOS and compat == "NO_RECOMENDADA"
                and not sol.get("traslado_confirmado")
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
        if opcion == "DESVIO":
            if item["eta_total"] > objetivo:
                continue
            punto = punto_en_ruta(m, ahora, mundo)
            if punto is not None:
                item["punto_salida"] = punto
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
                    and a.get("nuevas_zonas") == mejor.get("nuevas_zonas")]
    return min(equivalentes, key=lambda a: (a["carga"], a["costo_llegada"], a["llegada_en"], a["movil"]))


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


def clave_plan(plan):
    return tuple((a["movil"], a["tipo_opcion"], a["rol"], a["clase"]) for a in plan["asignaciones"])


def _resumir_plan(asignaciones, opciones, objetivo, politica, avisos):
    for a in asignaciones:
        if politica == POLITICA_CRITERIOS and not a["duracion_estimada"]:
            avisos.append(f"{a['movil']} · Hora de liberación por confirmar.")
        if a["tipo_opcion"] == "DESVIO":
            avisos.append(f"R06 · {a['movil']} se desvía y devuelve su solicitud previa a la cola.")
        if a["zonas_descubiertas"]:
            avisos.append("D03 · Pierden cobertura " + ", ".join(a["nuevas_zonas"]) + ".")
    if not asignaciones:
        return {"estado": "EN_COLA", "asignaciones": [], "ranking": opciones,
                "explicacion": "La solicitud queda en cola hasta disponer de una móvil compatible.",
                "advertencias": avisos}

    primero = min(asignaciones, key=lambda a: a["llegada_en"])
    if primero["respuesta_min"] > objetivo:
        avisos.append(f"La primera llegada supera el tiempo objetivo de {objetivo} min desde la solicitud.")
    return {
        "estado": "ASIGNAR", "asignaciones": asignaciones, "ranking": opciones,
        "explicacion": (f"{primero['movil']} ({primero['tipo']}) · {ROL_TEXTO[primero['rol']]} · "
                       f"{primero['eta_total']:.1f} min desde ahora y {primero['respuesta_min']:.1f} min "
                       "desde la solicitud."),
        "advertencias": avisos,
    }


def recomendar(sol, flota, ahora, ts0, mundo, predictor, perfil=None, politica="aura", *,
               incluir_alternativas=False):
    """Sugiere un plan y puede incluir otros planes completos para despacho manual."""
    clase = sol["clase"]
    objetivo = OBJETIVO_MIN[clase]
    perfil = perfil or getattr(predictor, "perfil", PerfilOperacion())
    if politica == POLITICA_CRITERIOS and perfil.usar_respaldo:
        perfil = replace(perfil, usar_respaldo=False)
    opciones = _candidatas(sol, flota, ahora, ts0, mundo, predictor, perfil, politica)
    ambulancias = [a for a in opciones if a["tipo"] in AMBULANCIAS]
    vmds = [a for a in opciones if a["tipo"] == "VMD" and a["tipo_opcion"] != "PREASIGNACION"]

    def con_rol(opcion, rol):
        if opcion["rol"] == rol:
            return opcion
        m = next(m for m in flota if m["id"] == opcion["movil"])
        tramo = estimar_tramo(m, sol, ahora, ts0, mundo, predictor, perfil, rol,
                              origen=opcion["origen"], listo_en=opcion["activacion_en"],
                              tipo_opcion=opcion["tipo_opcion"])
        return {**opcion, **tramo}

    candidatas = opciones
    complementos, avisos_base = [], []
    apoyo_medico = None
    preferidas = []
    if sol.get("es_traslado_reclasificacion"):
        candidatas = ambulancias
        elegida = _elegir(ambulancias, politica)
    elif clase in CRITICAS:
        mas_rapida = min(ambulancias, key=lambda a: a["llegada_en"], default=None)
        vmd_rapida = min(vmds, key=lambda a: a["llegada_en"], default=None)

        def puede_estabilizar(vmd):
            return mas_rapida is None or (
                not mas_rapida["cumple"] and mas_rapida["eta_total"] - vmd["eta_total"] >= VENTAJA_VMD_MIN
            )

        if vmd_rapida is not None and puede_estabilizar(vmd_rapida):
            candidatas = [vmd for vmd in vmds if puede_estabilizar(vmd)]
            elegida = vmd_rapida
            avisos_base.append("R04 · Envío de VMD para estabilización y seguimiento de ambulancia.")
            if ambulancias:
                primera_libre = min(ambulancias, key=lambda a: (a["activacion_en"], a["llegada_en"], a["movil"]))
                complementos.append(con_rol(primera_libre, "ATENCION_Y_TRASLADO"))
            else:
                avisos_base.append("La ambulancia queda pendiente de disponibilidad.")
        else:
            candidatas = ambulancias
            preferido = "TAB" if clase == "02" else "TAM"
            preferidas = [a for a in ambulancias if a["tipo"] == preferido and a["cumple"]]
            elegida = _elegir(preferidas if politica != "cercania" and preferidas else ambulancias, politica)
            if clase == "01" and vmd_rapida and vmd_rapida["cumple"] and vmd_rapida["tipo_opcion"] == "DIRECTA":
                apoyo_medico = vmd_rapida
    else:
        elegida = _elegir(opciones, politica)

    def completar(opcion):
        avisos = avisos_base.copy()
        if opcion is None:
            if sol.get("traslado_confirmado"):
                if clase == "06":
                    avisos.append("Traslado confirmado con prioridad 06. Solicita a triaje que revise la prioridad.")
                else:
                    avisos.append("Traslado confirmado. Hace falta una ambulancia compatible.")
            return _resumir_plan([], opciones, objetivo, politica, avisos)
        asignaciones = [opcion, *complementos]
        if apoyo_medico and opcion["tipo"] == "TAB":
            asignaciones.append(con_rol(apoyo_medico, "APOYO_MEDICO"))
            avisos.append("D07 · Se sugiere apoyo médico con VMD.")
        if clase == "02" and preferidas and opcion is not elegida and opcion["tipo"] == "TAM":
            avisos.append("D05 · Hay una TAB que cumple el objetivo. Este plan ocupa una TAM.")
        return _resumir_plan(asignaciones, opciones, objetivo, politica, avisos)

    plan = completar(elegida)
    if incluir_alternativas:
        alternativas = (completar(a) for a in candidatas if a is not elegida)
        plan["alternativas"] = {clave_plan(alternativa): alternativa for alternativa in alternativas}
    return plan


def activar_tramo(movil, tramo, sol, ahora):
    movil.update(estado="EN_RUTA", zona=tramo["origen"], asignado_a=sol["id"],
                 clase_asignada=sol["clase"], sol=sol, tramo=tramo, llegada_en=tramo["llegada_en"],
                 libre_en=tramo["fin_previsto_en"], compromiso_previo=False, espera_relevo=False)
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
