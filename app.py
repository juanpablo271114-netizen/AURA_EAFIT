"""AURA. Mesa de despacho y simulación de los casos ficticios de EstudIA."""

import math
from uuid import uuid4
import pandas as pd
import streamlit as st
from streamlit.components.v1 import declare_component

from aura import motor
from aura.config import MANCHESTER, MODELOS, NOMBRE_CLASE, OBJETIVO_MIN, POLITICA_CRITERIOS, RAIZ, ROL_TEXTO
from aura.datos import Mundo, historial_asignaciones, cargar_servicios
from aura.direcciones import UbicadorDirecciones, nomenclatura
from aura.mapa_openfreemap import ESTADOS, MAPA_WEB, instantanea
from aura.indicadores import indicadores
from aura.modelo import PredictorETA
from aura.simulador import cargar_escenarios, evaluar_escenarios, iniciar_escenario, resumen
from aura.turno import Turno

st.set_page_config(page_title="AURA | Despacho", layout="wide", initial_sidebar_state="expanded")
componente_mapa = declare_component("aura_openfreemap", path=str(MAPA_WEB))
st.html("""
<style>
.block-container {max-width: 1320px; padding-top: 2.5rem; padding-bottom: 3rem}
[data-testid="stSidebar"] {border-right: 1px solid #d9e6e9}
[data-testid="stMetric"] {background: #fff; border: 1px solid #d9e6e9; padding: 0.85rem 1rem; border-radius: 12px}
[data-testid="stMetricValue"] {color: #12334a}
[data-testid="stHeadingWithActionElements"] {letter-spacing: -0.02em}
[data-testid="stForm"] {background: #fff; border: 1px solid #d9e6e9; border-radius: 14px}
.st-key-ubicacion {background: #fff; border-radius: 14px}
.prioridad-emi {
    display: inline-flex; align-items: center; gap: .55rem; padding: .32rem .65rem;
    background: #fff; border: 1px solid #d9e6e9; border-radius: 999px;
    font-size: .86rem; font-weight: 650; color: #213a4e;
}
.prioridad-emi b {border-radius: 999px; padding: .08rem .42rem; background: var(--emi); color: var(--tinta)}
</style>
""")


@st.cache_resource
def contexto(version):
    mundo = Mundo()
    predictor = PredictorETA(mundo)
    return mundo, predictor, historial_asignaciones(), cargar_escenarios()

@st.cache_resource
def ubicador(_mundo):
    return UbicadorDirecciones(_mundo)

@st.cache_data
def evaluar(version, caso):
    mundo, predictor, hist, _ = contexto(version)
    return evaluar_escenarios(mundo, predictor, hist, [caso] if caso else None, politica=POLITICA_CRITERIOS)


def hora_turno(turno):
    return (turno.inicio + pd.Timedelta(minutes=turno.ahora)).strftime("%d/%m/%Y · %H:%M")


def formato(numero, decimales=1, unidad=""):
    if pd.isna(numero):
        return "—"
    return f"{numero:,.{decimales}f}".translate(str.maketrans(",.", ".,")) + unidad


def tabla(df, **kwargs):
    st.dataframe(df, hide_index=True, width="stretch", **kwargs)


def elegir_pestana_mesa(nombre):
    st.session_state.pestana_mesa = nombre


def rotulo_prioridad(clase):
    prioridad = MANCHESTER[clase]
    return f"{prioridad['simbolo']} {NOMBRE_CLASE[clase]} · {prioridad['nombre']}"


def ficha_solicitud(sol, mundo):
    prioridad = MANCHESTER[sol["clase"]]
    st.html(f'<span class="prioridad-emi" style="--emi:{prioridad["color"]};--tinta:{prioridad["tinta"]}">'
            f'<b>{sol["clase"]}</b> {prioridad["nombre"]} · {NOMBRE_CLASE[sol["clase"]].split(" - ", 1)[1]}</span>')
    st.caption(mundo.nombre_zona[sol["zona"]])
    if sol.get("direccion"):
        st.text(f"Dirección registrada: {sol['direccion']}")
    if sol.get("referencia"):
        st.text(f"Referencia: {sol['referencia']}")
    if sol.get("punto_direccion"):
        lat, lon = sol["punto_direccion"]
        distancia = sol.get("distancia_zona_m")
        sufijo = f" · {formato(distancia, 0, ' m')} al centroide" if distancia is not None else ""
        st.caption(f"{lat:.6f}, {lon:.6f}{sufijo}")
    campos = [("Nombre", "nombre"), ("Documento / ID", "documento"), ("Teléfono", "telefono"), ("Edad (años)", "edad")]
    visibles = [(etiqueta, sol[clave]) for etiqueta, clave in campos if sol.get(clave) not in (None, "")]
    if visibles:
        for columna, (etiqueta, valor) in zip(st.columns(len(visibles)), visibles, strict=True):
            columna.caption(etiqueta)
            columna.text(str(valor))


def refrescar_zona():
    elegir_pestana_mesa("Solicitudes")
    st.session_state.zona_solicitud = None


def limpiar_sugerencia():
    refrescar_zona()
    st.session_state.pop("resultado_direccion", None)
    st.session_state.pop("coincidencia_solicitud", None)


def localizar_solicitud(mundo):
    if st.session_state.pop("limpiar_solicitud", False):
        for clave in ("direccion", "referencia", "nombre", "documento", "telefono", "motivo"):
            st.session_state[f"{clave}_solicitud"] = ""
        for clave in ("edad", "latitud", "longitud"):
            st.session_state[f"{clave}_solicitud"] = None
        st.session_state.municipio_solicitud = None
        st.session_state.coordenadas_manuales = False
        limpiar_sugerencia()
    geografia = ubicador(mundo)
    a, b = st.columns([2, 1])
    direccion = a.text_input(
        "Dirección", placeholder="Calle 44 # 52-165",
        max_chars=200, key="direccion_solicitud", on_change=limpiar_sugerencia,
    ).strip()
    municipio = b.selectbox(
        "Municipio de la solicitud", sorted(geografia.nombres_municipio.values()), index=None,
        key="municipio_solicitud", placeholder="Selecciona un municipio", on_change=limpiar_sugerencia,
    )
    referencia = st.text_input(
        "Barrio / Urbanización / Punto de referencia", placeholder="La Candelaria, portería principal",
        max_chars=200, key="referencia_solicitud", on_change=refrescar_zona,
    ).strip()
    inferidos = {ciudad for texto in (direccion, referencia) if (ciudad := geografia.municipio_en(texto))}
    conflicto = len(inferidos) > 1 or bool(municipio and inferidos and municipio not in inferidos)
    territorio = municipio or (next(iter(inferidos)) if len(inferidos) == 1 else None)
    zonas_texto = list(dict.fromkeys(
        z for texto in (referencia, direccion) if texto and not conflicto for z in geografia.por_texto(texto, territorio)
    ))
    manual = st.toggle("Ingresar latitud y longitud", key="coordenadas_manuales", on_change=refrescar_zona)
    numerada = nomenclatura(direccion) is not None
    if numerada and not territorio and not manual:
        st.caption("Selecciona el municipio para buscar la nomenclatura.")
    if conflicto:
        st.warning("El municipio seleccionado y el texto de la ubicación contienen referencias distintas.")
    if not manual and st.button("Buscar dirección", disabled=not (numerada and territorio and not conflicto),
                                help="Consulta la nomenclatura y el municipio en el servicio cartográfico."):
        elegir_pestana_mesa("Solicitudes")
        try:
            with st.spinner("Buscando dirección"):
                coincidencias = geografia.buscar(direccion, territorio)
            st.session_state.resultado_direccion = (direccion, territorio, coincidencias)
            st.session_state.pop("coincidencia_solicitud", None)
            refrescar_zona()
        except (OSError, ValueError):
            st.session_state.pop("resultado_direccion", None)
            st.warning("El servicio cartográfico no respondió. Puedes confirmar la zona con el catálogo.")
    resultado = st.session_state.get("resultado_direccion")
    vigente = not conflicto and resultado and resultado[:2] == (direccion, territorio)
    coincidencias = resultado[2] if vigente and not manual else []
    punto, pendiente = None, ""
    if manual:
        lat_col, lon_col = st.columns(2)
        lat = lat_col.number_input("Latitud", value=None, format="%.6f", key="latitud_solicitud",
                                   placeholder="6.245142", on_change=refrescar_zona)
        lon = lon_col.number_input("Longitud", value=None, format="%.6f", key="longitud_solicitud",
                                   placeholder="-75.573178", on_change=refrescar_zona)
        if lat is None or lon is None:
            pendiente = "Completa la latitud y la longitud de la dirección."
        else:
            try:
                punto = geografia.desde_coordenadas(lat, lon)
            except ValueError as error:
                pendiente = str(error)
                st.warning(pendiente)
    elif len(coincidencias) > 1:
        elegida = st.selectbox(
            "Coincidencia de dirección", range(len(coincidencias)), index=None, key="coincidencia_solicitud",
            placeholder="Selecciona el punto que corresponde",
            format_func=lambda i: (f"{coincidencias[i].direccion} · {coincidencias[i].punto[0]:.6f}, "
                                   f"{coincidencias[i].punto[1]:.6f}"),
            on_change=refrescar_zona,
        )
        if elegida is None:
            pendiente = "Selecciona la coincidencia de dirección antes de agregar la solicitud."
        else:
            punto = coincidencias[elegida]
    elif coincidencias:
        punto = coincidencias[0]
    elif vigente and not manual:
        st.info("La búsqueda no encontró esa nomenclatura en una zona del reto.")
    if punto:
        lat, lon = punto.punto
        st.success(f"{mundo.nombre_zona[punto.zona]} · {formato(punto.distancia_m, 0, ' m')} al centroide más cercano")
        st.caption(f"{punto.direccion or punto.fuente} · {lat:.6f}, {lon:.6f}")
        if punto.zona_territorial and punto.zona_territorial != punto.zona:
            st.warning(f"La referencia territorial se asocia con {mundo.nombre_zona[punto.zona_territorial]}. "
                       "La zona operativa se selecciona por distancia entre coordenadas.")
        elif (zonas_texto and punto.zona not in zonas_texto) or (
            territorio and geografia.municipios[punto.zona] != territorio
        ):
            st.warning("La zona más cercana al punto difiere de la referencia territorial ingresada.")
        zonas = [punto.zona]
        st.session_state.zona_solicitud = punto.zona
    else:
        if zonas_texto and not pendiente:
            st.caption("Las primeras opciones corresponden al barrio, comuna o código ingresado.")
        if numerada and not pendiente:
            st.caption("Para trazar hasta la dirección, búscala o ingresa sus coordenadas. Con solo la zona se usa el centroide.")
        if len(zonas_texto) == 1 and st.session_state.get("zona_solicitud") is None:
            st.session_state.zona_solicitud = zonas_texto[0]
        catalogo = [z for z, m in geografia.municipios.items() if m == territorio or territorio is None]
        zonas = list(dict.fromkeys([*zonas_texto, *catalogo]))
    ubicacion = {
        "direccion": direccion, "referencia": referencia,
        "punto_direccion": punto.punto if punto else None,
        "fuente_direccion": punto.fuente if punto else None,
    }
    return ubicacion, zonas, pendiente


def vista_mesa(mundo, predictor, hist, esc):
    st.header("Mesa de despacho")
    if "turno" not in st.session_state:
        st.session_state.turno = Turno(mundo, predictor, "2026-04-20 08:00", motor.crear_flota_base(mundo),
                                       hist, POLITICA_CRITERIOS)
    turno = st.session_state.turno
    if "mapa_revision" not in st.session_state:
        st.session_state.mapa_revision = uuid4().hex
    escenarios = esc["escenarios"].set_index("id_escenario").nombre.to_dict()
    id_activo = st.session_state.get("escenario_en_mesa")
    if id_activo:
        st.caption(f"{id_activo} · {escenarios[id_activo]} · Confirmación manual")
    with st.expander("Configurar turno y reloj"):
        with st.form("reloj_manual", enter_to_submit=False):
            a, b, c = st.columns(3)
            fecha = a.date_input("Fecha", value=turno.inicio.date())
            hora = b.time_input("Hora inicial", value=turno.inicio.time())
            minutos = c.number_input("Minutos para avanzar", min_value=1, max_value=240, value=5)
            a, b = st.columns(2)
            avanzar_reloj = a.form_submit_button("Avanzar reloj", width="stretch")
            nuevo_turno = b.form_submit_button("Iniciar un turno nuevo", width="stretch")
        if avanzar_reloj:
            turno.avanzar(turno.ahora + float(minutos), automatico=False)
        if nuevo_turno:
            inicio = pd.Timestamp(f"{fecha} {hora}")
            st.session_state.turno = Turno(mundo, predictor, inicio, motor.crear_flota_base(mundo), hist,
                                           POLITICA_CRITERIOS)
            st.session_state.update(contador=0, escenario_en_mesa=None, limpiar_solicitud=True)
            st.session_state.mapa_revision = uuid4().hex
            st.rerun()

        with st.form("abrir_escenario"):
            a, b = st.columns([2, 1], vertical_alignment="bottom")
            caso = a.selectbox("Escenario para practicar", escenarios, format_func=lambda k: f"{k} · {escenarios[k]}")
            cargar = b.form_submit_button("Cargar escenario", width="stretch")
        if cargar:
            nuevo = iniciar_escenario(mundo, predictor, hist, esc, caso, POLITICA_CRITERIOS)
            nuevo.avanzar(0, automatico=False)
            st.session_state.update(turno=nuevo, contador=0, escenario_en_mesa=caso, limpiar_solicitud=True)
            st.session_state.mapa_revision = uuid4().hex
            st.rerun()
        if st.button("Siguiente evento", disabled=not turno.agenda, width="stretch"):
            turno.avanzar(turno.agenda[0][0], automatico=False)

    m1, m2, m3 = st.columns(3)
    m1.metric("Reloj simulado", hora_turno(turno))
    m2.metric("Móviles disponibles", sum(m["estado"] in motor.ESTADOS_LIBRES and not m["reserva"] for m in turno.flota))
    m3.metric("Solicitudes en cola", len(turno.pendientes))

    accion = st.session_state.pop("accion", None)
    if accion:
        st.success(accion)
    despacho, flota, historial, mapa = st.tabs(
        ["Solicitudes", "Flota y eventos", "Bitácora", "Mapa operativo"],
        default=st.session_state.get("pestana_mesa", "Solicitudes"),
    )

    cola = turno.cola()
    planes = {sid: turno.proponer(sid) for sid in cola}
    seleccion_despacho = None

    with despacho:
        st.subheader("Nueva solicitud")
        with st.container(border=True, key="ubicacion"):
            st.markdown("#### Ubicación")
            ubicacion, zonas, pendiente = localizar_solicitud(mundo)
        with st.form("ingreso", enter_to_submit=False):
            st.markdown("#### Datos de atención")
            a, b = st.columns([1.45, 1])
            nombre = a.text_input("Nombre", max_chars=150, key="nombre_solicitud")
            documento = b.text_input("Documento / ID", max_chars=50, key="documento_solicitud")
            a, b = st.columns([1.45, 1])
            telefono = a.text_input("Teléfono", max_chars=50, key="telefono_solicitud", placeholder="+57")
            edad = b.number_input("Edad (años)", min_value=0, value=None, step=1, key="edad_solicitud")
            st.markdown("#### Prioridad y despacho")
            a, b = st.columns([1.1, 1.5])
            clase = a.selectbox("Prioridad recibida de triaje", NOMBRE_CLASE.keys(), format_func=rotulo_prioridad, index=1)
            zona = b.selectbox("Zona operativa", zonas, index=None, format_func=mundo.nombre_zona.get,
                               placeholder="Confirma o selecciona una zona", key="zona_solicitud",
                               disabled=ubicacion["punto_direccion"] is not None)
            a, b, c = st.columns([1.2, 1, 1])
            motivo = a.text_input("Motivo ficticio (opcional)", key="motivo_solicitud")
            traslado = b.selectbox("Posible traslado", ["Según motivo", "Confirmado", "No se prevé"])
            desde = c.number_input("Minutos desde la solicitud", min_value=0, max_value=max(0, int(turno.ahora)))
            agregar = st.form_submit_button("Agregar a la cola", type="primary")
        if agregar and pendiente:
            st.warning(pendiente)
        elif agregar and zona is None:
            st.warning("Confirma la zona operativa para agregar la solicitud.")
        elif agregar:
            elegir_pestana_mesa("Solicitudes")
            contador = st.session_state.get("contador", 0) + 1
            sid = f"SIM-{contador:03d}"
            try:
                turno.ingresar({
                    "id": sid, "clase": clase, "zona": zona, "motivo": motivo, **ubicacion,
                    "nombre": nombre.strip(), "documento": documento.strip(), "telefono": telefono.strip(), "edad": edad,
                    "posible_traslado": {"Según motivo": None, "Confirmado": True, "No se prevé": False}[traslado],
                    "llegada": turno.ahora - desde,
                })
            except ValueError as error:
                st.error(str(error))
            else:
                st.session_state.contador = contador
                st.session_state.foco_mapa_solicitud = sid
                st.session_state.accion = f"{sid} ingresó a la cola con prioridad {clase} en {mundo.nombre_zona[zona]}."
                st.session_state.limpiar_solicitud = True
                st.rerun()

        st.subheader("Recomendación")
        if not cola:
            st.caption("La cola está vacía.")
        else:
            primera = next((sid for sid in cola if planes[sid]["estado"] == "ASIGNAR"), None)
            sid = st.selectbox("Solicitud en cola", cola,
                               format_func=lambda k: f"{k} · {rotulo_prioridad(turno.servicios[k]['clase'])}",
                               index=cola.index(primera) if primera else 0,
                               on_change=elegir_pestana_mesa, args=("Solicitudes",))
            seleccion_despacho = sid
            sol = turno.servicios[sid]
            plan = planes[sid]
            with st.container(border=True):
                ficha_solicitud(sol, mundo)
            st.caption(f"Objetivo {OBJETIVO_MIN[sol['clase']]} min desde la solicitud · "
                       f"Espera acumulada {formato(turno.ahora - sol['llegada'], 1, ' min')}")
            st.info(plan["explicacion"])
            for aviso in plan["advertencias"]:
                st.warning(aviso)
            seleccion = plan["asignaciones"]
            if seleccion:
                mostrar_alternativas(seleccion, mundo)
                if sid != primera:
                    st.caption(f"{primera} tiene prioridad para el siguiente despacho.")
                if st.button("Confirmar despacho", type="primary", disabled=sid != primera):
                    turno.despachar(sid)
                    elegir_pestana_mesa("Solicitudes")
                    st.session_state.foco_mapa_solicitud = sid
                    st.session_state.accion = f"Despacho de {sid} confirmado."
                    st.rerun()
            if sol["clase"] == "06" and st.button("Registrar orientación telefónica"):
                turno.resolver_telefono(sid)
                elegir_pestana_mesa("Solicitudes")
                st.session_state.accion = f"Orientación de {sid} registrada."
                st.rerun()
            if plan["ranking"]:
                with st.expander("Alternativas elegibles"):
                    mostrar_alternativas(plan["ranking"][:8], mundo)

    with flota:
        vista_flota(turno, mundo)
    with historial:
        if turno.servicios:
            with st.expander("Solicitudes del turno"):
                sid = st.selectbox("Solicitud registrada", list(turno.servicios), index=None,
                                   on_change=elegir_pestana_mesa, args=("Bitácora",))
                if sid:
                    ficha_solicitud(turno.servicios[sid], mundo)
        if turno.bitacora:
            d = pd.DataFrame(turno.bitacora)
            tabla(d.round({"minuto": 2}))
            st.download_button("Descargar bitácora", d.to_csv(index=False).encode("utf-8-sig"), "bitacora_turno.csv")
        else:
            st.caption("La bitácora se actualiza al ingresar solicitudes, despachar o registrar un evento.")

    with mapa:
        vista_mapa(turno, mundo, planes, seleccion_despacho)


@st.cache_data
def indice_historico_mapa():
    campos = ("id_servicio", "id_zona", "lat_aprox", "lon_aprox", "clasificacion_inicial", "municipio", "comuna")
    return {s["id_servicio"]: {k: s[k] for k in campos} for s in cargar_servicios()}


def avanzar_desde_mapa(minutos=None):
    elegir_pestana_mesa("Mapa operativo")
    turno = st.session_state.turno
    hasta = turno._siguiente() if minutos is None else turno.ahora + minutos
    if math.isfinite(hasta):
        turno.avanzar(hasta, automatico=False)


def vista_mapa(turno, mundo, planes, seleccion_despacho):
    st.subheader("Mapa operativo")
    st.caption("OpenFreeMap · Trayectos confirmados por calles · Avance con el reloj simulado")
    a, b, c = st.columns(3)
    a.button("Mapa: +1 minuto", width="stretch", on_click=avanzar_desde_mapa, args=(1,))
    b.button("Mapa: +5 minutos", width="stretch", on_click=avanzar_desde_mapa, args=(5,))
    c.button("Mapa: siguiente hito", disabled=not math.isfinite(turno._siguiente()),
             width="stretch", on_click=avanzar_desde_mapa)

    a, b, c = st.columns(3)
    mantener_mapa = {"on_change": elegir_pestana_mesa, "args": ("Mapa operativo",)}
    municipio = a.selectbox("Municipio del mapa", ["Todos", *sorted(mundo.zonas.municipio.unique())], **mantener_mapa)
    tipos = b.multiselect("Tipos de móvil", ["TAM", "TAB", "VMD"], default=["TAM", "TAB", "VMD"],
                           **mantener_mapa)
    estados = c.multiselect("Estados de móvil y reservas", list(ESTADOS), default=list(ESTADOS),
                           format_func=lambda k: ESTADOS[k][0], **mantener_mapa)
    a, b = st.columns([2, 1])
    clases = a.multiselect("Prioridades del mapa", list(NOMBRE_CLASE), default=list(NOMBRE_CLASE),
                           format_func=rotulo_prioridad, **mantener_mapa)
    cerradas = b.checkbox("Mostrar solicitudes cerradas", **mantener_mapa)
    territorio = None if municipio == "Todos" else municipio

    a, b = st.columns(2)
    opciones = {"actual": "Selección de la mesa", None: "Sin enfoque"}
    activas = {m["asignado_a"] for m in turno.flota if m["asignado_a"]}
    activas.update(m["reserva"]["sol"]["id"] for m in turno.flota if m["reserva"])
    opciones.update({s: f"{s} · {rotulo_prioridad(sol['clase'])}" for s, sol in turno.servicios.items()
                     if s in planes or s in activas or cerradas})
    seleccion = a.selectbox("Solicitud en el mapa", opciones, format_func=opciones.get, **mantener_mapa)
    if seleccion == "actual":
        reciente = st.session_state.get("foco_mapa_solicitud")
        seleccion = seleccion_despacho or (reciente if reciente in opciones else None)
    plan = planes.get(seleccion)
    consulta = b.text_input("Consultar ID histórico", placeholder="SRV-000001", **mantener_mapa).strip().upper()
    referencia = indice_historico_mapa().get(consulta) if consulta else None
    if consulta and referencia is None:
        st.warning("ID no encontrado en el histórico.")
    if referencia:
        st.caption(f"{consulta} · Lat {referencia['lat_aprox']} · Lon {referencia['lon_aprox']} · "
                   f"{referencia['municipio']} · {referencia['id_zona']}")
        if (territorio and referencia["municipio"] != territorio) or referencia["clasificacion_inicial"] not in clases:
            st.info("La referencia histórica está fuera de los filtros activos.")
    if plan:
        st.caption(f"{plan['explicacion']} El despacho se confirma en Solicitudes.")
    try:
        datos = instantanea(
            turno, tipos=tipos, estados=estados, clases=clases, territorio=territorio, seleccion=seleccion,
            mostrar_cerradas=cerradas, historico=referencia, plan=plan,
            revision=st.session_state.mapa_revision,
        )
    except (KeyError, ValueError) as error:
        st.error(f"Hay una referencia geográfica inválida en la vista del mapa. {error}")
        return
    componente_mapa(datos=datos, key="aura_mapa_operativo", default=None)



def mostrar_alternativas(opciones, mundo):
    tabla(pd.DataFrame([{
        "Móvil": a["movil"], "Tipo": a["tipo"], "Acción": a["tipo_opcion"],
        "Rol": ROL_TEXTO[a["rol"]], "Posición de salida": mundo.nombre_zona[a["origen"]],
        "Llegada desde ahora (min)": round(a["eta_total"], 1),
        "Respuesta total (min)": round(a["respuesta_min"], 1), "Km estimados": round(a["dist_km"], 2),
        "Costo hasta llegada (COP)": round(a["costo_llegada"]),
        "Costo total estimado (COP)": round(a["costo"]) if a["costo"] is not None else None,
        "Servicios asignados": a["carga"],
        "Zonas que pierden cobertura": a.get("zonas_descubiertas", 0),
    } for a in opciones]))


def vista_flota(turno, mundo):
    st.subheader("Estado de la flota")
    tabla(pd.DataFrame([{
        "Móvil": m["id"], "Tipo": m["tipo"], "Estado": m["estado"],
        "Posición aproximada": mundo.nombre_zona[motor.posicion_actual(m, turno.ahora, mundo)],
        "Servicio activo": m["asignado_a"], "Reserva": m["reserva"]["sol"]["id"] if m["reserva"] else None,
        "Servicios asignados": m["carga"],
        "Liberación (min)": (formato(m["libre_en"] - turno.ahora, 1) if math.isfinite(m["libre_en"])
                             else "Por confirmar") if m["estado"] in ("EN_ATENCION", "EN_TRASLADO", "EN_RUTA") else "—",
    } for m in turno.flota]), height=335)

    en_servicio = [m["id"] for m in turno.moviles_para_liberar()]
    if en_servicio:
        with st.form("movil_liberada", enter_to_submit=False):
            a, b = st.columns([2, 1], vertical_alignment="bottom")
            mid = a.selectbox("Móvil que reportó disponibilidad", en_servicio, index=None)
            liberar = b.form_submit_button("Registrar liberación")
        if liberar and mid is None:
            st.warning("Selecciona la móvil que reportó disponibilidad.")
        elif liberar:
            turno.registrar_liberacion(mid)
            elegir_pestana_mesa("Flota y eventos")
            st.session_state.accion = f"Liberación de {mid} registrada."
            st.rerun()

    activas = [sid for sid, sol in turno.servicios.items()
               if sol["cancelada_en"] is None and not sol["estado_especial"]
               and (sid in turno.pendientes or any(m["asignado_a"] == sid for m in turno.flota)
                    or any(m["reserva"] and m["reserva"]["sol"]["id"] == sid for m in turno.flota))]
    if not activas:
        return
    st.subheader("Actualizar una solicitud")
    mantener_flota = {"on_change": elegir_pestana_mesa, "args": ("Flota y eventos",)}
    sid = st.selectbox("Solicitud activa", activas, **mantener_flota)
    with st.expander("Datos de la solicitud"):
        ficha_solicitud(turno.servicios[sid], mundo)
    a, b, c = st.columns(3)
    clase = a.selectbox("Nueva prioridad", NOMBRE_CLASE, format_func=rotulo_prioridad, **mantener_flota)
    origen = b.selectbox("Origen del cambio", ["Telefónico", "En sitio"], **mantener_flota)
    traslado = c.checkbox("Traslado indicado en el escenario", value=True, **mantener_flota)
    a, b = st.columns(2)
    if a.button("Registrar reclasificación"):
        elegir_pestana_mesa("Flota y eventos")
        turno.reclasificar(sid, clase, en_sitio=origen == "En sitio", requiere_traslado=traslado)
        turno.avanzar(turno.ahora, automatico=False)
        st.session_state.accion = f"Reclasificación de {sid} registrada."
        st.rerun()
    if b.button("Cancelar solicitud"):
        elegir_pestana_mesa("Flota y eventos")
        turno.cancelar(sid)
        st.session_state.accion = f"Cancelación de {sid} registrada."
        st.rerun()


def vista_escenarios(version, esc):
    st.header("Escenarios de referencia")
    nombres = esc["escenarios"].set_index("id_escenario").nombre.to_dict()
    a, b = st.columns([1.25, 1])
    caso = a.selectbox("Escenario", ["", *nombres], format_func=lambda k: "Todos los escenarios" if not k else f"{k} · {nombres[k]}")
    base = b.selectbox("Comparar AURA con", ["Despachador del ejercicio", "Política de cercanía"])
    ref = "desp" if base.startswith("Despachador") else "cercania"
    if caso:
        st.write(esc["escenarios"].set_index("id_escenario").loc[caso, "descripcion"])
    d = evaluar(version, caso)
    solicitudes = d["solicitudes"]
    r = resumen(solicitudes, ref)
    total = r.loc["Total"]
    c1, c2, c3 = st.columns(3)
    c1.metric("Solicitudes con llegada en ambos", f"{int(total.pareadas)} / {len(solicitudes)}")
    c2.metric("Respuesta media AURA", formato(total.aura_media, 1, " min"),
              formato(total.aura_media - total[f"{ref}_media"], 1, " min"), delta_color="inverse")
    c3.metric("Cumplimiento AURA", formato(total.aura_cumple_pct, 1, " %"),
              formato(total.aura_cumple_pct - total[f"{ref}_cumple_pct"], 1, " pp"))
    st.caption("Métricas pareadas con el mismo estimador de viaje. La llegada se mide desde la solicitud.")
    comparativo, detalle, eventos, kpis = st.tabs(["Comparativo", "Solicitudes", "Eventos", "Indicadores"])
    with comparativo:
        columnas = {"clase": "Prioridad", "solicitudes": "Solicitudes", "pareadas": "Pareadas",
                    "aura_p90": "P90 AURA (min)", f"{ref}_p90": "P90 referencia (min)",
                    "aura_cumple_pct": "Cumple AURA (%)", f"{ref}_cumple_pct": "Cumple referencia (%)",
                    "aura_km": "Km AURA", f"{ref}_km": "Km referencia",
                    "aura_costo": "COP AURA", f"{ref}_costo": "COP referencia"}
        tabla(r.reset_index()[list(columnas)].rename(columns=columnas).round(2))
    with detalle:
        cols = ["escenario", "solicitud", "clase", "aura_estado", "aura_movil", "aura_tr_min",
                "aura_ambulancia_min", f"{ref}_movil", f"{ref}_tr_min"]
        if ref == "desp":
            cols += ["desp_movil_asignada", "desp_eta_asignada_archivo_min"]
        tabla(solicitudes[cols].round(2))
        st.download_button("Descargar comparación por solicitud",
                           solicitudes.to_csv(index=False).encode("utf-8-sig"), "comparacion_por_solicitud.csv")
    with eventos:
        simulador = st.radio("Bitácora", ["aura", "cercania"], format_func=lambda k: k.capitalize(), horizontal=True)
        tabla(d["eventos"].query("politica == @simulador").round({"minuto": 2}), height=420)
    with kpis:
        k, _ = indicadores(d)
        tabla(k.loc[k.grupo.eq(caso or "Total")].round(2))
        if not d["violaciones"].empty:
            st.caption("Solicitudes fuera de la meta de asignación en dos minutos")
            tabla(d["violaciones"].round(2))


def vista_modelo():
    st.header("Validación del ETA")
    ruta = RAIZ / "salidas" / "entrenamiento"
    if not all((ruta / nombre).is_file() for nombre in ("metricas_eta.csv", "seleccion_por_clase.csv")):
        st.error("Faltan archivos de validación del ETA. Comprueba que salidas/entrenamiento esté en el repositorio.")
        return
    d = pd.read_csv(ruta / "metricas_eta.csv", dtype={"segmento": str})
    muestra = st.radio("Muestra", d.muestra.unique(), horizontal=True)
    g = d.loc[d.muestra.eq(muestra) & d.segmento.eq("Total")].copy()
    g["exactitud_5"] *= 100
    tabla(g[["metodo", "n", "mae_min", "p90_error_min", "exactitud_5"]].rename(columns={
        "metodo": "Estimador", "n": "Viajes", "mae_min": "MAE (min)",
        "p90_error_min": "P90 del error (min)", "exactitud_5": "Exactitud ±5 min (%)",
    }).round(2))
    seleccion = pd.read_csv(ruta / "seleccion_por_clase.csv", dtype={"clase": str})
    tabla(seleccion.loc[seleccion.seleccionado, ["clase", "metodo", "mae_min"]].rename(columns={
        "clase": "Prioridad", "metodo": "Método elegido en validación", "mae_min": "MAE de validación (min)",
    }).round(2))
    png = ruta / "curvas_eta.png"
    if png.is_file():
        st.image(str(png), caption="Curvas de entrenamiento y validación de gradient boosting.", width="stretch")


modelo_path = MODELOS / "eta_modelo.joblib"
version = modelo_path.stat().st_mtime_ns if modelo_path.is_file() else None
mundo, predictor, hist, esc = contexto(version)
st.sidebar.title("AURA")
st.sidebar.caption("Reto EAFIT · Simulación académica")
seccion = st.sidebar.radio("Navegación", ["Mesa de despacho", "Escenarios", "Validación ETA"], label_visibility="collapsed")
st.sidebar.divider()
st.sidebar.caption(predictor.modo)
st.sidebar.caption("Datos ficticios por zona.")
if seccion == "Mesa de despacho":
    vista_mesa(mundo, predictor, hist, esc)
elif seccion == "Escenarios":
    vista_escenarios(version, esc)
else:
    vista_modelo()
