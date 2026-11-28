"""Proyección cartográfica de solo lectura del turno de AURA."""

import json
import math
from pathlib import Path

from . import motor
from .config import HORAS_CARGA, MANCHESTER
from .direcciones import latlon_area

MAPA_WEB = Path(__file__).with_name("mapa_web")
VERSION_MAPLIBRE = "5.6.2"
ESTILO = "https://tiles.openfreemap.org/styles/liberty"
CDN_MAPLIBRE = f"https://cdn.jsdelivr.net/npm/maplibre-gl@{VERSION_MAPLIBRE}/dist/"
ESTADOS = {
    "DISPONIBLE": ("Disponible", "#15803d"),
    "RETORNANDO": ("Retornando", "#0e7490"),
    "EN_RUTA": ("En ruta", "#1d4ed8"),
    "EN_ATENCION": ("En atención", "#a64b0a"),
    "EN_TRASLADO": ("En traslado", "#7e22ce"),
    "FUERA_SERVICIO": ("Fuera de servicio", "#475569"),
    "RESERVADA": ("Con reserva", "#be185d"),
}
CAPAS = ("zonas", "bases", "moviles", "servicios", "tramos", "reservas", "recomendacion", "historico")
SITUACIONES_SOLICITUD = {
    "EN_COLA": "En cola", "RESERVADA": "Reservada", "ASIGNADA": "Asignada", "EN_RUTA": "Móvil en ruta",
    "EN_ATENCION": "En atención", "EN_TRASLADO": "En traslado", "ATENDIDA": "Atendida",
    "ORIENTADA": "Orientada por teléfono", "CANCELADA": "Cancelada", "SIN ASIGNACIÓN ACTIVA": "Sin asignación activa",
}


def lonlat(lat, lon):
    """Convierte WGS84 al orden GeoJSON y verifica el área de estudio."""
    lat, lon = latlon_area(lat, lon)
    return [lon, lat]


def coord_zona(mundo, zona):
    return lonlat(*mundo.coordenadas[zona])


def _fraccion(ahora, inicio, fin):
    if fin <= inicio:
        return 1.0 if ahora >= fin else 0.0
    return min(1.0, max(0.0, (ahora - inicio) / (fin - inicio)))


def interpolar(a, b, ahora, inicio, fin):
    fraccion = _fraccion(ahora, inicio, fin)
    return [x + fraccion * (y - x) for x, y in zip(a, b, strict=True)]


def _punto_direccion(servicio):
    punto = servicio.get("punto_direccion")
    return lonlat(*punto) if punto is not None else None


def _proyectar_movil(movil, turno, coordenadas):
    tramo = movil.get("tramo")
    estado = movil["estado"]
    if not tramo or estado not in ("EN_RUTA", "EN_ATENCION", "EN_TRASLADO"):
        return coordenadas[movil["zona"]], "Centroide de la zona operativa", None
    punto = _punto_direccion(turno.servicios.get(tramo["solicitud"], {}))
    sitio = punto or coordenadas[tramo["destino"]]
    if estado == "EN_ATENCION":
        return sitio, "Punto de la dirección" if punto else "Centroide de la zona operativa", None
    if estado == "EN_RUTA":
        salida = tramo.get("punto_salida")
        origen, destino = (lonlat(*salida) if salida is not None else coordenadas[tramo["origen"]]), sitio
        inicio, fin = tramo["salida_en"], tramo["llegada_en"]
    else:
        origen, destino = sitio, coordenadas[tramo["zona_liberacion"]]
        inicio, fin = tramo["fin_sitio_en"], tramo["centro_en"]
    precision = "Trayecto simulado con dirección" if punto else "Posición interpolada entre centroides"
    return interpolar(origen, destino, turno.ahora, inicio, fin), precision, (origen, destino, inicio, fin)


def posicion_visual(movil, turno):
    coordenadas = {zona: lonlat(*lat_lon) for zona, lat_lon in turno.mundo.coordenadas.items()}
    posicion, precision, _ = _proyectar_movil(movil, turno, coordenadas)
    return posicion, precision


def _feature(id_, geometria, coords, **propiedades):
    return {"type": "Feature", "id": id_, "geometry": {"type": geometria, "coordinates": coords},
            "properties": propiedades}


def _minutos(valor):
    return round(max(0.0, valor), 2) if math.isfinite(valor) else None


def _estado_servicio(turno, sid, movil_activa, reserva):
    servicio = turno.servicios[sid]
    if servicio["cancelada_en"] is not None:
        return "CANCELADA"
    if servicio["estado_especial"]:
        return servicio["estado_especial"]
    if movil_activa:
        return "ASIGNADA"
    if reserva:
        return "RESERVADA"
    if sid in turno.pendientes:
        return "EN_COLA"
    if any(t["solicitud"] == sid and t.get("llegada_registrada") for t in turno.tramos):
        return "ATENDIDA"
    return "SIN ASIGNACIÓN ACTIVA"


def _linea_plan(id_, a, coordenadas, solicitud, servicio, **extras):
    punto = a.get("punto_salida")
    origen = lonlat(*punto) if punto is not None else coordenadas[a["origen"]]
    return _feature(
        id_, "LineString", [origen, _punto_direccion(servicio) or coordenadas[a["destino"]]],
        movil=a["movil"], solicitud=solicitud, rol=a["rol"], tipo_opcion=a["tipo_opcion"],
        eta_min=_minutos(a["eta_total"]), respuesta_min=_minutos(a["respuesta_min"]),
        km_matriz=round(a["km_respuesta"], 2), **extras,
    )


def instantanea(turno, *, tipos=None, estados=None, clases=None, territorio=None, seleccion=None,
                mostrar_cerradas=False, historico=None, plan=None, revision=0):
    """Construye GeoJSON de la misma flota y del reloj vigente."""
    mundo = turno.mundo
    ahora = turno.ahora
    zonas = {r.id_zona: r for r in mundo.zonas.itertuples(index=False)}
    coordenadas = {z: lonlat(*mundo.coordenadas[z]) for z in zonas}

    def info(z):
        r = zonas[z]
        return {"zona": z, "comuna": str(r.comuna), "municipio": str(r.municipio)}

    def incluido(z):
        return territorio is None or zonas[z].municipio == territorio

    capas = {k: [] for k in CAPAS}
    for z, r in zonas.items():
        if incluido(z):
            capas["zonas"].append(_feature(z, "Point", coordenadas[z], **info(z), demanda=str(r.demanda_relativa)))
    for bid, base in mundo.bases.items():
        z = base["id_zona"]
        if base["municipio"] != zonas[z].municipio:
            raise ValueError(f"Municipio de la base {bid} incompatible con la zona {z}.")
        if incluido(z):
            capas["bases"].append(_feature(
                bid, "Point", lonlat(base["lat"], base["lon"]), **info(z), nombre=base["nombre_base"]
            ))

    activas, reservas, elegibles = {}, {}, set()
    for movil in turno.flota:
        mid, tipo, estado = (movil[k] for k in ("id", "tipo", "estado"))
        reserva = movil.get("reserva")
        sid_reserva = reserva["sol"]["id"] if reserva else None
        if movil["asignado_a"]:
            activas.setdefault(movil["asignado_a"], []).append(movil)
        if sid_reserva:
            reservas.setdefault(sid_reserva, []).append(mid)
        coincide_estado = estados is None or estado in estados or (sid_reserva is not None and "RESERVADA" in estados)
        if (tipos is not None and tipo not in tipos) or not coincide_estado:
            continue
        elegibles.add(mid)
        z = motor.posicion_actual(movil, ahora, mundo)
        if not incluido(z):
            continue
        xy, precision, desplazamiento = _proyectar_movil(movil, turno, coordenadas)
        etiqueta, color = ESTADOS[estado]
        liberacion = (_minutos(movil["libre_en"] - ahora)
                      if estado not in (*motor.ESTADOS_LIBRES, "FUERA_SERVICIO") else None)
        capas["moviles"].append(_feature(
            mid, "Point", xy, **info(z), tipo=tipo, estado=estado, etiqueta=etiqueta, color=color,
            disponible=estado in motor.ESTADOS_LIBRES and not reserva, servicio=movil["asignado_a"],
            reserva=sid_reserva, carga=int(movil["carga"]), liberacion_min=liberacion, precision=precision,
            periodo_carga=f"Últimas {HORAS_CARGA} horas",
        ))
        if desplazamiento is not None and (clases is None or movil["clase_asignada"] in clases):
            origen, destino, inicio, fin = desplazamiento
            tramo = movil["tramo"]
            sol = turno.servicios.get(tramo["solicitud"], {})
            zona_destino = tramo["destino"] if estado == "EN_RUTA" else tramo["zona_liberacion"]
            etiqueta_destino = mundo.nombre_zona[zona_destino]
            if estado == "EN_RUTA" and sol.get("punto_direccion") is not None:
                etiqueta_destino = sol.get("direccion") or "Punto de la solicitud"
            capas["tramos"].append(_feature(
                mid, "LineString", [xy, destino], color=color, estado=etiqueta,
                movil=mid, solicitud=tramo["solicitud"], rol=tramo["rol"], destino=etiqueta_destino,
                eta_min=_minutos(fin - ahora), origen_vial=origen, avance=_fraccion(ahora, inicio, fin),
                km_matriz=round(tramo["km_respuesta"] if estado == "EN_RUTA" else tramo["km_traslado"], 2),
            ))

    visibles = set()
    for sid, servicio in turno.servicios.items():
        z, clase = servicio["zona"], servicio["clase"]
        if not incluido(z) or (clases is not None and clase not in clases):
            continue
        equipos = activas.get(sid, [])
        estado = _estado_servicio(turno, sid, equipos, reservas.get(sid))
        if not mostrar_cerradas and estado not in ("EN_COLA", "ASIGNADA", "RESERVADA"):
            continue
        visibles.add(sid)
        punto = _punto_direccion(servicio)
        fuente = servicio.get("fuente_direccion") or "Coordenadas registradas"
        tipo_punto = "Punto aproximado en vía" if servicio.get("ubicacion_aproximada") else "Punto de la dirección"
        precision = f"{tipo_punto} · {fuente}" if punto else "Centroide de la zona de la solicitud"
        zona_territorial = servicio.get("zona_territorial")
        territorial = zonas.get(zona_territorial) if zona_territorial != z else None
        referencia_territorial = None
        if territorial:
            referencia_territorial = territorial.comuna if territorial.municipio == "Medellín" else territorial.municipio
        estados_moviles = {m["estado"] for m in equipos}
        situacion = next((e for e in ("EN_TRASLADO", "EN_ATENCION", "EN_RUTA") if e in estados_moviles), estado)
        prioridad = MANCHESTER[clase]
        capas["servicios"].append(_feature(
            sid, "Point", punto or coordenadas[z], **info(z),
            clase=clase, estado=estado, situacion=situacion, etiqueta=SITUACIONES_SOLICITUD[situacion],
            manchester=prioridad["nombre"], color=prioridad["color"], tinta=prioridad["tinta"],
            seleccionado=sid == seleccion, espera_min=_minutos(ahora - servicio["llegada"]),
            en_cola=sid in turno.pendientes, moviles=[m["id"] for m in equipos], reservas=reservas.get(sid, []),
            precision=precision, direccion=servicio.get("direccion") or None,
            referencia=servicio.get("referencia") or None, distancia_zona_m=servicio.get("distancia_zona_m"),
            referencia_territorial=referencia_territorial,
        ))

    for movil in turno.flota:
        reserva = movil.get("reserva")
        if reserva and movil["id"] in elegibles and reserva["sol"]["id"] in visibles:
            sid = reserva["sol"]["id"]
            restante = _minutos(movil["libre_en"] - ahora)
            capas["reservas"].append(_linea_plan(
                movil["id"], reserva["opcion"], coordenadas, sid, turno.servicios[sid], liberacion_min=restante,
                alcance_eta="Estimación al confirmar la reserva",
            ))

    if seleccion in visibles and seleccion in turno.pendientes and plan and plan["estado"] == "ASIGNAR":
        for a in plan["asignaciones"]:
            if a["movil"] in elegibles:
                capas["recomendacion"].append(_linea_plan(
                    a["movil"], a, coordenadas, seleccion, turno.servicios[seleccion],
                    alcance_eta="Llegada estimada desde el minuto actual",
                ))
    if historico:
        z = historico["id_zona"]
        datos_zona = info(z)
        for k in ("municipio", "comuna"):
            if k in historico and historico[k] != datos_zona[k]:
                raise ValueError(f"Referencia histórica territorial incompatible con {z}.")
        clase = historico["clasificacion_inicial"]
        if incluido(z) and (clases is None or clase in clases):
            capas["historico"].append(_feature(
                historico["id_servicio"], "Point", lonlat(historico["lat_aprox"], historico["lon_aprox"]),
                **datos_zona, clase=clase, precision="Coordenadas aproximadas originales del histórico",
            ))

    return {
        "minuto": round(ahora, 2), "revision": revision, "territorio": territorio, "seleccion": seleccion,
        "prioridades": [{"codigo": c, "nombre": p["nombre"], "color": p["color"]} for c, p in MANCHESTER.items()],
        "estados_moviles": [{"estado": e, "nombre": n, "color": c} for e, (n, c) in ESTADOS.items()],
        "capas": {k: {"type": "FeatureCollection", "features": fs} for k, fs in capas.items()},
    }


def html_mapa(datos):
    """Genera la vista previa portátil con el mismo renderizador y el CDN fijado."""
    plantilla = (MAPA_WEB / "index.html").read_text(encoding="utf-8")
    payload = json.dumps(datos, ensure_ascii=True, allow_nan=False)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    css = (MAPA_WEB / "mapa.css").read_text(encoding="utf-8")
    rutas = (MAPA_WEB / "rutas.js").read_text(encoding="utf-8")
    js = (MAPA_WEB / "mapa.js").read_text(encoding="utf-8")
    return (plantilla
            .replace('<link rel="stylesheet" href="mapa.css">', f"<style>{css}</style>")
            .replace('<script src="rutas.js" defer></script>', f"<script>{rutas}</script>")
            .replace('<script src="mapa.js" defer></script>', f"<script>{js}</script>")
            .replace('data-biblioteca="vendor/"', f'data-biblioteca="{CDN_MAPLIBRE}"')
            .replace('id="aura-data" type="application/json"></script>',
                     f'id="aura-data" type="application/json">{payload}</script>'))
