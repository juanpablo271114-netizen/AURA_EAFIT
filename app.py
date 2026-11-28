"""AURA. Mesa de despacho y simulación de los casos ficticios de EstudIA."""

import json
import math
from uuid import uuid4
import pandas as pd
import streamlit as st
from streamlit.components.v1 import declare_component

from aura import motor
from aura.config import HORAS_CARGA, MANCHESTER, MODELOS, NOMBRE_CLASE, OBJETIVO_MIN, POLITICA_CRITERIOS, RAIZ, ROL_TEXTO
from aura.datos import Mundo, historial_asignaciones, cargar_servicios
from aura.direcciones import UbicadorDirecciones, nomenclatura
from aura.mapa_openfreemap import ESTADOS, MAPA_WEB, instantanea
from aura.indicadores import indicadores
from aura.modelo import PredictorETA
from aura.simulador import cargar_escenarios, evaluar_escenarios, iniciar_escenario, resumen
from aura.turno import Turno

MODIFICADORES_TRIAJE = (
    "Embarazo con síntomas asociados",
    "Enfermedad de base de alto riesgo",
    "Evento en vía pública o trauma de alta energía",
    "Dificultad de comunicación o información poco confiable",
)
ESTADOS_TRASLADO = {"Posible": (False, True), "Confirmado": (True, True), "No se prevé": (False, False)}
KPI_RETO = (
    ("01", "Tiempo de respuesta 01 (P90)", "p90_01_min", "llegadas_01", " min"),
    ("02", "Tiempo de respuesta 02 (P90)", "p90_02_min", "llegadas_02", " min"),
    ("03", "Cumplimiento del tiempo objetivo", "cumple_pct_de_llegadas", "llegadas", " %"),
    ("04", "Espera mediana para asignación", "asignacion_mediana_min", "servicios_con_asignacion", " min"),
    ("05", "Utilización de la flota", "utilizacion_pct", "minutos_flota", " %"),
    ("06", "Desbalance medio por tipo (CV)", "cv_carga_medio_por_tipo", "grupos_carga_con_actividad", ""),
    ("07", "Distancia media por servicio con móvil", "km_promedio_con_movil", "servicios_km_estimable", " km"),
    ("08", "Costo medio por servicio con móvil", "costo_promedio_con_movil", "servicios_costo_estimable", " COP"),
    ("09", "Cancelación por el usuario", "cancelaciones_pct", "solicitudes_fuente", " %"),
    ("10", "Estabilización entre los casos críticos", "estabilizaciones_pct_criticos", "casos_criticos", " %"),
    ("11", "Mediana de espera en el centro", "retencion_mediana_simulada_min", "traslados_con_liberacion_estimable", " min"),
    ("12", "Reclasificaciones del escenario", "reclasificaciones_pct", "solicitudes_fuente", " %"),
)
st.set_page_config(page_title="AURA | Despacho", layout="wide")
componente_mapa = declare_component("aura_openfreemap", path=str(MAPA_WEB))
st.html(RAIZ / "aura" / "interfaz.css")


def encabezado(titulo, descripcion):
    with st.container(key="cabecera"):
        st.header(titulo)
        st.caption(descripcion)


@st.cache_resource
def contexto(version):
    mundo = Mundo()
    predictor = PredictorETA(mundo)
    return mundo, predictor, historial_asignaciones(), cargar_escenarios()

@st.cache_resource
def ubicador(_mundo):
    return UbicadorDirecciones(_mundo)


@st.cache_data
def catalogo_motivos():
    with (RAIZ / "data" / "motivos_consulta.json").open(encoding="utf-8") as archivo:
        return json.load(archivo)["motivos"]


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
    territorial = sol.get("zona_territorial")
    if territorial and territorial != sol["zona"]:
        st.caption(f"Referencia territorial · {rotulo_territorial(mundo, territorial)}")
    if sol.get("punto_direccion"):
        lat, lon = sol["punto_direccion"]
        distancia = sol.get("distancia_zona_m")
        sufijo = f" · {formato(distancia, 0, ' m')} al centroide" if distancia is not None else ""
        fuente = sol.get("fuente_direccion") or "Coordenadas registradas"
        st.caption(f"{fuente} · {lat:.6f}, {lon:.6f}{sufijo}")
    if sol.get("motivo"):
        st.text(f"Motivo de consulta: {sol['motivo']}")
    if sol.get("discriminador"):
        st.text(f"Discriminador recibido: {sol['discriminador']}")
    if sol.get("traslado_confirmado"):
        st.caption("Traslado confirmado")
    elif motor.posible_traslado(sol):
        st.caption("Posible traslado")
    if sol.get("modificadores_triaje"):
        st.caption("Factores informados a triaje · " + " · ".join(sol["modificadores_triaje"]))
    campos = [("Nombre", "nombre"), ("Documento / ID", "documento"), ("Teléfono", "telefono"), ("Edad (años)", "edad")]
    visibles = [(etiqueta, sol[clave]) for etiqueta, clave in campos if sol.get(clave) not in (None, "")]
    if visibles:
        for columna, (etiqueta, valor) in zip(st.columns(len(visibles)), visibles, strict=True):
            columna.caption(etiqueta)
            columna.text(str(valor))


def rotulo_territorial(mundo, zona):
    return mundo.nombre_zona[zona].rsplit(" (", 1)[0]


def elegir_otra_coincidencia():
    elegir_pestana_mesa("Solicitudes")
    st.session_state.pop("confirmar_punto_solicitud", None)


def limpiar_sugerencia():
    elegir_otra_coincidencia()
    for clave in ("resultado_direccion", "coincidencia_solicitud"):
        st.session_state.pop(clave, None)


def limpiar_borrador_solicitud():
    if st.session_state.pop("limpiar_solicitud", False):
        for clave in ("direccion", "referencia", "municipio", "nombre", "documento", "telefono",
                      "edad", "motivo", "otro_motivo",
                      "discriminador", "prioridad", "traslado", "espera", "modificadores"):
            st.session_state.pop(f"{clave}_solicitud", None)
        limpiar_sugerencia()


def punto_busqueda(geografia, direccion, municipio):
    numerada = nomenclatura(direccion)
    if not numerada:
        st.caption("Escribe la vía, el cruce y la placa. Ejemplo · Calle 44 # 52-165.")
    elif not municipio:
        st.caption("Selecciona el municipio de la dirección.")
    if st.button("Buscar dirección", disabled=not (numerada and municipio)):
        limpiar_sugerencia()
        try:
            with st.spinner("Buscando dirección"):
                coincidencias = geografia.buscar(direccion, municipio)
        except (OSError, ValueError):
            coincidencias = None
        st.session_state.resultado_direccion = (direccion, municipio, coincidencias)
    resultado = st.session_state.get("resultado_direccion")
    if not resultado or resultado[:2] != (direccion, municipio):
        return None
    coincidencias = resultado[2]
    if coincidencias is None:
        st.warning("El servicio de direcciones no respondió. Vuelve a intentar la búsqueda.")
        return None
    if not coincidencias:
        st.info("No encontramos una coincidencia verificable. Revisa la nomenclatura y el municipio y vuelve a buscar.")
        return None
    if len(coincidencias) > 1:
        def rotulo(i):
            ubicacion = coincidencias[i]
            lat, lon = ubicacion.punto
            tipo = "Punto aproximado en vía" if ubicacion.aproximada else "Punto de dirección"
            return f"{ubicacion.direccion} · {tipo} · {ubicacion.fuente} · {lat:.6f}, {lon:.6f}"

        elegida = st.selectbox(
            "Coincidencia de dirección", range(len(coincidencias)), index=None, key="coincidencia_solicitud",
            placeholder="Selecciona el punto que corresponde", format_func=rotulo, on_change=elegir_otra_coincidencia,
        )
        if elegida is None:
            return None
        punto = coincidencias[elegida]
    else:
        punto = coincidencias[0]
    if punto.aproximada:
        lat, lon = punto.punto
        st.warning(f"El servicio ubicó un punto aproximado en la vía · {lat:.6f}, {lon:.6f}.")
        if not st.checkbox("Confirmo el punto aproximado", key="confirmar_punto_solicitud",
                           on_change=elegir_pestana_mesa, args=("Solicitudes",)):
            return None
    return punto


def localizar_solicitud(mundo):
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
        "Barrio / Urbanización / Punto de referencia", placeholder="El Danubio, portería principal",
        max_chars=200, key="referencia_solicitud", on_change=elegir_pestana_mesa, args=("Solicitudes",),
    ).strip()
    inferidos = geografia.municipios_en(direccion) | geografia.municipios_en(referencia)
    territorio = municipio or next(iter(inferidos), None)
    punto = None
    if len(inferidos) > 1 or (municipio and inferidos and municipio not in inferidos):
        st.warning("La ubicación menciona municipios distintos. Corrige las referencias o el municipio seleccionado.")
    else:
        punto = punto_busqueda(geografia, direccion, territorio)

    if punto is not None:
        st.markdown("#### Datos de ubicación")
    st.selectbox(
        "Zona operativa", [punto.zona] if punto else [], index=0 if punto else None,
        format_func=mundo.nombre_zona.get, disabled=True, placeholder="Se completa al ubicar la dirección",
    )
    if punto is None:
        return None

    zona = punto.zona
    distancia = formato(punto.distancia_m, 0, " m")
    st.success(f"Zona para estimar tiempo y costo · {mundo.nombre_zona[zona]} · {distancia} al centroide más cercano")
    lat, lon = punto.punto
    if punto.direccion:
        st.text(punto.direccion)
    st.caption(f"{punto.fuente} · {lat:.6f}, {lon:.6f}")
    zonas_texto = {z for texto in (referencia, direccion) if texto for z in geografia.por_texto(texto, territorio)}
    if punto.zona_territorial and punto.zona_territorial != zona:
        etiqueta = "Comuna de la dirección" if punto.zona_territorial.startswith("Z-MED-") else "Municipio de la dirección"
        st.warning(f"{etiqueta} · {rotulo_territorial(mundo, punto.zona_territorial)}. "
                   "La ruta en el mapa termina en la ubicación registrada.")
    elif (zonas_texto and zona not in zonas_texto) or (territorio and geografia.municipios[zona] != territorio):
        st.warning("La referencia ingresada apunta a otra zona. La ruta en el mapa usa el punto registrado.")
    return {
        "zona": zona, "direccion": direccion, "referencia": referencia,
        "punto_direccion": punto.punto,
        "fuente_direccion": punto.fuente,
        "zona_territorial": punto.zona_territorial,
        "ubicacion_aproximada": punto.aproximada,
    }


def prioridades_de_referencia(referencias, discriminador=None):
    return list(dict.fromkeys(
        codigo for codigo, texto in referencias if discriminador is None or texto == discriminador
    ))


def prediligenciar_prioridad(catalogo):
    elegir_pestana_mesa("Solicitudes")
    motivo = st.session_state.get("motivo_solicitud")
    discriminador = st.session_state.get("discriminador_solicitud")
    prioridades = prioridades_de_referencia(catalogo.get(motivo, ()), discriminador)
    st.session_state.prioridad_solicitud = prioridades[0] if len(prioridades) == 1 else None


def cambiar_motivo(catalogo):
    for clave in ("discriminador_solicitud", "otro_motivo_solicitud"):
        st.session_state.pop(clave, None)
    prediligenciar_prioridad(catalogo)


def datos_triaje(bloqueado):
    catalogo = catalogo_motivos()
    otro_motivo = "Otro motivo de consulta"
    elegido = st.selectbox(
        "Motivo de consulta", [*catalogo, otro_motivo], index=None, key="motivo_solicitud",
        placeholder="Selecciona si fue informado", disabled=bloqueado, on_change=cambiar_motivo, args=(catalogo,),
    )
    motivo = elegido or ""
    discriminador = None
    referencias = catalogo.get(elegido, [])
    if elegido == otro_motivo:
        motivo = st.text_input("Describe el otro motivo de consulta", max_chars=240, key="otro_motivo_solicitud",
                               disabled=bloqueado, on_change=elegir_pestana_mesa, args=("Solicitudes",)).strip()
    elif len(referencias) > 1:
        opciones = {texto: codigo for codigo, texto in referencias}
        discriminador = st.selectbox(
            "Discriminador recibido de triaje", list(opciones), index=None, key="discriminador_solicitud",
            placeholder="Selecciona si fue informado", disabled=bloqueado, on_change=prediligenciar_prioridad,
            args=(catalogo,),
            format_func=lambda texto: f"{texto} · {opciones[texto]}",
            help="Criterio específico informado por triaje para este motivo.",
        )

    clases_referencia = prioridades_de_referencia(referencias, discriminador)
    if clases_referencia and not bloqueado:
        rotulos = " / ".join(NOMBRE_CLASE[codigo] for codigo in clases_referencia)
        if len(clases_referencia) > 1:
            st.caption(f"Prioridades de referencia del ejercicio · {rotulos}. "
                       "Elige el discriminador informado para completar la prioridad.")
        else:
            st.caption(f"Prioridad de referencia del ejercicio · {rotulos}")
    clase = st.selectbox(
        "Prioridad recibida de triaje", list(NOMBRE_CLASE), index=None, format_func=rotulo_prioridad,
        key="prioridad_solicitud", placeholder="Selecciona la prioridad que informó triaje", disabled=bloqueado,
        on_change=elegir_pestana_mesa, args=("Solicitudes",),
        help="AURA completa este campo cuando hay una sola prioridad de referencia. Ajústalo según lo informado por triaje.",
    )
    return clase, motivo, discriminador, elegido == otro_motivo and not motivo


def formulario_solicitud(turno, mundo, ubicacion):
    bloqueado = ubicacion is None
    with st.container(border=True, key="atencion"):
        st.markdown("#### Datos de atención")
        if bloqueado:
            st.info("Ubica la solicitud para habilitar los datos de atención.")
        a, b = st.columns([1.45, 1])
        nombre = a.text_input("Nombre", max_chars=150, key="nombre_solicitud", disabled=bloqueado)
        documento = b.text_input("Documento / ID", max_chars=50, key="documento_solicitud", disabled=bloqueado)
        a, b = st.columns([1.45, 1])
        telefono = a.text_input("Teléfono", max_chars=50, key="telefono_solicitud", placeholder="+57", disabled=bloqueado)
        edad = b.number_input("Edad (años)", min_value=0, value=None, step=1, key="edad_solicitud", disabled=bloqueado)
        st.markdown("#### Prioridad y despacho")
        clase, motivo, discriminador, falta_motivo = datos_triaje(bloqueado)
        with st.expander("Factores que triaje puede revisar"):
            factores = st.multiselect(
                "Modificadores informados", MODIFICADORES_TRIAJE,
                placeholder="Selecciona los factores informados", key="modificadores_solicitud", disabled=bloqueado,
                on_change=elegir_pestana_mesa, args=("Solicitudes",),
            )
        if edad is not None and (edad < 1 or edad > 75):
            factores = ["Edad menor de 1 año o mayor de 75", *factores]
        if factores and not bloqueado:
            st.warning("Informa estos factores a triaje para que revise la prioridad recibida.")
        a, b = st.columns(2)
        traslado = a.selectbox("Estado del traslado", ["Según motivo", *ESTADOS_TRASLADO],
                                key="traslado_solicitud", disabled=bloqueado,
                                on_change=elegir_pestana_mesa, args=("Solicitudes",))
        confirmado, posible = ESTADOS_TRASLADO.get(traslado, (False, None))
        if confirmado and clase == "06":
            st.warning("El traslado confirmado requiere una revisión de la prioridad 06 por triaje.")
        desde = b.number_input("Minutos desde la solicitud", min_value=0, max_value=max(0, int(turno.ahora)),
                               key="espera_solicitud", disabled=bloqueado)
        if falta_motivo and not bloqueado:
            st.caption("Escribe el otro motivo para agregar la solicitud.")
        listo = not bloqueado and clase is not None and not falta_motivo
        agregar = st.button("Agregar a la cola", type="primary", disabled=not listo)
        if not (agregar and listo):
            return

    elegir_pestana_mesa("Solicitudes")
    contador = st.session_state.get("contador", 0) + 1
    sid = f"SIM-{contador:03d}"
    try:
        turno.ingresar({
            "id": sid, "clase": clase, "motivo": motivo, "discriminador": discriminador, **ubicacion,
            "nombre": nombre.strip(), "documento": documento.strip(), "telefono": telefono.strip(), "edad": edad,
            "posible_traslado": posible, "traslado_confirmado": confirmado, "modificadores_triaje": factores,
            "llegada": turno.ahora - desde,
        })
    except ValueError as error:
        st.error(str(error))
        return
    st.session_state.contador = contador
    st.session_state.foco_mapa_solicitud = sid
    st.session_state.accion = f"{sid} ingresó a la cola con prioridad {clase} en {mundo.nombre_zona[ubicacion['zona']]}."
    st.session_state.limpiar_solicitud = True
    st.rerun()


def rotulo_plan(plan):
    return " + ".join(f"{a['movil']} ({a['tipo']})" for a in plan["asignaciones"])


def confirmar_despacho(sid, clave, eleccion_manual, selector):
    elegir_pestana_mesa("Solicitudes")
    if selector is not None and st.session_state.get(selector) != clave:
        st.session_state.aviso_despacho = "La selección cambió. Revisa el plan y vuelve a confirmar."
        return
    try:
        plan = st.session_state.turno.confirmar_despacho(sid, clave)
    except ValueError as error:
        st.session_state.aviso_despacho = str(error)
        return
    st.session_state.foco_mapa_solicitud = sid
    mensaje = f"Despacho de {sid} confirmado."
    if eleccion_manual:
        mensaje += f" Selección manual · {rotulo_plan(plan)}."
    st.session_state.accion = mensaje


def mostrar_plan_despacho(sid, principal, primera, mundo):
    clave_principal = motor.clave_plan(principal)
    planes = {clave_principal: principal, **principal["alternativas"]}
    rotulos = {clave: rotulo_plan(plan) for clave, plan in planes.items()}
    rotulos[clave_principal] = "Recomendación de AURA · " + rotulos[clave_principal]
    alcance = f"{st.session_state.mapa_revision}_{sid}"

    elegida = clave_principal
    selector = None
    if sid == primera and len(planes) > 1:
        selector = f"plan_despacho_{alcance}"
        elegida = st.selectbox(
            "Plan para confirmar", list(planes), format_func=rotulos.get, key=selector,
            on_change=elegir_pestana_mesa, args=("Solicitudes",),
        )
    plan = planes[elegida]
    st.info(plan["explicacion"])
    for aviso in plan["advertencias"]:
        st.warning(aviso)
    mostrar_alternativas(plan["asignaciones"], mundo)
    if sid != primera:
        st.caption(f"{primera} tiene prioridad para el siguiente despacho.")
    st.button(
        "Confirmar despacho", type="primary", disabled=sid != primera, key=f"confirmar_despacho_{alcance}",
        on_click=confirmar_despacho, args=(sid, elegida, elegida != clave_principal, selector),
    )
    if len(planes) > 1:
        with st.expander("Comparar planes elegibles"):
            tabla(pd.DataFrame([{
                "Plan": rotulos[clave],
                "Primera llegada desde la solicitud (min)": round(min(a["respuesta_min"] for a in p["asignaciones"]), 1),
                "Costo acumulado hasta las llegadas (COP)": round(sum(a["costo_llegada"] for a in p["asignaciones"])),
                "Zonas que pierden cobertura": sum(a["zonas_descubiertas"] for a in p["asignaciones"]),
            } for clave, p in planes.items()]))
    return plan


def vista_mesa(mundo, predictor, hist, esc):
    encabezado("Mesa de despacho", "Registra solicitudes, revisa los móviles disponibles y confirma cada despacho.")
    if "turno" not in st.session_state:
        st.session_state.turno = Turno(mundo, predictor, "2026-04-20 08:00", motor.crear_flota_base(mundo),
                                       hist, POLITICA_CRITERIOS)
    turno = st.session_state.turno
    if "mapa_revision" not in st.session_state:
        st.session_state.mapa_revision = uuid4().hex
    escenarios = esc["escenarios"].set_index("id_escenario").nombre.to_dict()
    id_activo = st.session_state.get("escenario_en_mesa")
    detalle_escenario = st.empty()
    if id_activo:
        detalle_escenario.caption(f"{id_activo} · {escenarios[id_activo]} · Confirmación manual")
    indicadores_turno = st.container(key="indicadores_turno")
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

    m1, m2, m3 = indicadores_turno.columns(3)
    m1.metric("Reloj simulado", hora_turno(turno))
    m2.metric("Móviles disponibles", sum(m["estado"] in motor.ESTADOS_LIBRES and not m["reserva"] for m in turno.flota))
    m3.metric("Solicitudes en cola", len(turno.pendientes))

    accion = st.session_state.pop("accion", None)
    if accion:
        st.success(accion)
    aviso_despacho = st.session_state.pop("aviso_despacho", None)
    if aviso_despacho:
        st.warning(aviso_despacho)
    despacho, flota, historial, mapa = st.tabs(
        ["Solicitudes", "Flota y eventos", "Bitácora", "Mapa operativo"],
        default=st.session_state.get("pestana_mesa", "Solicitudes"),
    )

    cola = turno.cola()
    planes = {sid: turno.proponer(sid, incluir_alternativas=True) for sid in cola}
    seleccion_despacho = None

    with despacho:
        # Una cola activa pone el despacho pendiente al principio de la pestaña.
        espacio_despacho = st.container()
        if cola:
            recomendacion = espacio_despacho.container(key="recomendacion", border=True)
        st.subheader("Nueva solicitud")
        limpiar_borrador_solicitud()
        with st.container(key="registro"):
            izquierda, derecha = st.columns(2, gap="medium")
            with izquierda.container(border=True, key="ubicacion"):
                st.markdown("#### Buscar ubicación")
                ubicacion = localizar_solicitud(mundo)
            with derecha:
                formulario_solicitud(turno, mundo, ubicacion)
        if not cola:
            recomendacion = st.container(key="recomendacion", border=True)

    with recomendacion:
        st.subheader("Recomendación")
        if not cola:
            st.caption("La cola está vacía. Aquí verás la recomendación cuando agregues una solicitud.")
        else:
            primera = next((sid for sid in cola if planes[sid]["estado"] == "ASIGNAR"), None)
            sid = st.selectbox("Solicitud en cola", cola,
                               format_func=lambda k: f"{k} · {rotulo_prioridad(turno.servicios[k]['clase'])}",
                               index=cola.index(primera) if primera else 0,
                               on_change=elegir_pestana_mesa, args=("Solicitudes",))
            seleccion_despacho = sid
            sol = turno.servicios[sid]
            plan = planes[sid]
            with st.container(border=True, key="solicitud_seleccionada"):
                ficha_solicitud(sol, mundo)
                for aviso in sol.get("avisos_reclasificacion", []):
                    st.warning(aviso)
            st.caption(f"Objetivo {OBJETIVO_MIN[sol['clase']]} min desde la solicitud · "
                       f"Espera acumulada {formato(turno.ahora - sol['llegada'], 1, ' min')}")
            if plan["estado"] == "ASIGNAR":
                planes[sid] = mostrar_plan_despacho(sid, plan, primera, mundo)
            else:
                st.info(plan["explicacion"])
                for aviso in plan["advertencias"]:
                    st.warning(aviso)
            if sol["clase"] == "06" and st.button(
                "Registrar orientación telefónica", disabled=sol.get("traslado_confirmado", False)
            ):
                turno.resolver_telefono(sid)
                elegir_pestana_mesa("Solicitudes")
                st.session_state.accion = f"Orientación de {sid} registrada."
                st.rerun()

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
    st.caption("Para el despacho, AURA estima los minutos y el costo entre zonas. La distancia vial describe el trazo del mapa.")
    a, b, c = st.columns(3)
    a.button("Mapa: +1 minuto", width="stretch", on_click=avanzar_desde_mapa, args=(1,))
    b.button("Mapa: +5 minutos", width="stretch", on_click=avanzar_desde_mapa, args=(5,))
    c.button("Mapa: siguiente hito", disabled=not math.isfinite(turno._siguiente()),
             width="stretch", on_click=avanzar_desde_mapa)

    with st.expander("Filtros del mapa"):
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
        "Respuesta total (min)": round(a["respuesta_min"], 1), "Km de la matriz": round(a["dist_km"], 2),
        "Costo hasta llegada (COP)": round(a["costo_llegada"]),
        "Costo total estimado (COP)": round(a["costo"]) if a["costo"] is not None else None,
        f"Asignaciones últimas {HORAS_CARGA} h": a["carga"],
        "Zonas que pierden cobertura": a.get("zonas_descubiertas", 0),
    } for a in opciones]))


def vista_flota(turno, mundo):
    st.subheader("Estado de la flota")
    st.caption(f"La carga combina el histórico y las asignaciones activadas durante las últimas {HORAS_CARGA} horas del reloj simulado.")
    tabla(pd.DataFrame([{
        "Móvil": m["id"], "Tipo": m["tipo"], "Estado": m["estado"],
        "Posición aproximada": mundo.nombre_zona[motor.posicion_actual(m, turno.ahora, mundo)],
        "Servicio activo": m["asignado_a"], "Reserva": m["reserva"]["sol"]["id"] if m["reserva"] else None,
        f"Asignaciones últimas {HORAS_CARGA} h": m["carga"],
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
    sol = turno.servicios[sid]
    with st.expander("Datos de la solicitud"):
        ficha_solicitud(sol, mundo)
    for aviso in sol.get("avisos_reclasificacion", []):
        st.warning(aviso)
    if sid in turno.pendientes and sol.get("es_traslado_reclasificacion"):
        if sol["clase"] == "06":
            st.warning("Traslado confirmado con prioridad 06. Solicita revisión a triaje.")
        else:
            st.info("Hay un traslado pendiente. Revisa el plan en Solicitudes.")
    a, b, c = st.columns(3)
    clave_actualizacion = f"{st.session_state.mapa_revision}_{sid}_{sol['clase']}"
    clase = a.selectbox("Nueva prioridad", list(NOMBRE_CLASE), index=list(NOMBRE_CLASE).index(sol["clase"]),
                        key=f"actualizar_prioridad_{clave_actualizacion}", format_func=rotulo_prioridad, **mantener_flota)
    origen = b.selectbox("Origen del cambio", ["Telefónico", "En sitio"], **mantener_flota)
    traslado = c.selectbox("Actualizar traslado", ["Conservar estado", *ESTADOS_TRASLADO],
                           key=f"actualizar_traslado_{clave_actualizacion}", **mantener_flota)
    a, b = st.columns(2)
    if a.button("Registrar reclasificación"):
        elegir_pestana_mesa("Flota y eventos")
        confirmado, posible = ESTADOS_TRASLADO.get(traslado, (None, None))
        turno.reclasificar(sid, clase, en_sitio=origen == "En sitio",
                           requiere_traslado=confirmado, posible_traslado=posible)
        turno.avanzar(turno.ahora, automatico=False)
        st.session_state.accion = (f"Reclasificación de {sid} pendiente de la primera llegada."
                                   if sol["pendiente_sitio"] else f"Reclasificación de {sid} registrada.")
        st.rerun()
    if b.button("Cancelar solicitud"):
        elegir_pestana_mesa("Flota y eventos")
        turno.cancelar(sid)
        st.session_state.accion = f"Cancelación de {sid} registrada."
        st.rerun()


def vista_indicadores(resultados, caso):
    kpis, carga = indicadores(resultados)
    kpis = kpis.loc[kpis.grupo.eq(caso or "Total")].set_index("politica")
    politica = st.selectbox(
        "Política para ver los indicadores", list(kpis.index),
        on_change=elegir_pestana_escenarios, args=("Indicadores",),
    )
    fila = kpis.loc[politica]
    unidades_base = {"05": " min de flota", "06": " grupos escenario y tipo", "11": " traslados"}
    tabla(pd.DataFrame([{
        "Código": f"KPI-{codigo}", "Indicador": nombre, "Resultado": formato(fila[col], 2, unidad),
        "Base de cálculo": formato(fila[base], 0, unidades_base.get(codigo, " solicitudes")),
    } for codigo, nombre, col, base, unidad in KPI_RETO]))
    st.caption("Fuente de las definiciones · 07_indicadores.xlsx. Los costos y kilómetros usan los servicios con móvil "
               "y datos estimables. La utilización y el balance se miden durante la duración publicada del escenario.")
    if politica == "Despachador":
        st.caption("La referencia del despachador aporta decisiones de asignación. La ocupación de la flota se observa en las simulaciones.")
    else:
        detalle = carga.loc[carga.politica.eq(politica)]
        if caso:
            detalle = detalle.loc[detalle.escenario.eq(caso)]
        with st.expander("Carga y utilización por tipo de móvil"):
            st.caption("El CV divide la desviación estándar entre el promedio de servicios por móvil del mismo tipo. "
                       "Un grupo sin asignaciones queda sin CV.")
            tabla(detalle.drop(columns="politica").rename(columns={
                "escenario": "Escenario", "tipo": "Tipo", "moviles": "Móviles", "media_servicios": "Servicios por móvil",
                "cv_carga": "CV de carga", "utilizacion_pct": "Utilización (%)", "minutos_flota": "Minutos de flota",
            }).round(2))
    st.caption(f"Meta de asignación crítica en dos minutos · {int(fila.criticos_asignados_en_2_min)} de "
               f"{int(fila.casos_criticos)} casos con prioridad 01 o 02.")
    if politica == "AURA" and not resultados["violaciones"].empty:
        st.caption("Solicitudes fuera de la meta de asignación en dos minutos")
        tabla(resultados["violaciones"].round(2))


def elegir_pestana_escenarios(nombre):
    st.session_state.pestana_escenarios = nombre


def vista_escenarios(version, esc):
    encabezado("Escenarios de referencia", "Compara la respuesta de AURA con las decisiones del ejercicio o con la política de cercanía.")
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
    comparativo, detalle, eventos, kpis = st.tabs(
        ["Comparativo", "Solicitudes", "Eventos", "Indicadores"],
        default=st.session_state.get("pestana_escenarios", "Comparativo"),
    )
    with comparativo:
        columnas = {"clase": "Prioridad", "solicitudes": "Solicitudes", "pareadas": "Pareadas",
                    "aura_p90": "P90 AURA (min)", f"{ref}_p90": "P90 referencia (min)",
                    "aura_cumple_pct": "Cumple AURA (%)", f"{ref}_cumple_pct": "Cumple referencia (%)",
                    "pares_km": "Pares con kilómetros",
                    "aura_km": "Km AURA", f"{ref}_km": "Km referencia",
                    "pares_costo": "Pares con costo",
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
        simulador = st.radio(
            "Bitácora", ["aura", "cercania"], format_func=lambda k: k.capitalize(), horizontal=True,
            on_change=elegir_pestana_escenarios, args=("Eventos",),
        )
        tabla(d["eventos"].query("politica == @simulador").round({"minuto": 2}), height=420)
    with kpis:
        vista_indicadores(d, caso)


def vista_modelo():
    encabezado("Validación del ETA", "Consulta cuánto se acerca la estimación al tiempo de viaje observado en los datos del ejercicio.")
    ruta = RAIZ / "salidas" / "entrenamiento"
    if not all((ruta / nombre).is_file() for nombre in ("metricas_eta.csv", "seleccion_por_clase.csv")):
        st.error("Faltan archivos de validación del ETA. Comprueba que salidas/entrenamiento esté en el repositorio.")
        return
    d = pd.read_csv(ruta / "metricas_eta.csv", dtype={"segmento": str})
    muestra = st.radio("Muestra", d.muestra.unique(), horizontal=True)
    g = d.loc[d.muestra.eq(muestra) & d.segmento.eq("Total")].copy()
    g["exactitud_5"] *= 100
    st.subheader("Error en los viajes de prueba")
    st.caption("MAE es el error promedio en minutos. La exactitud ±5 min indica cuántos viajes quedaron a cinco minutos o menos del tiempo observado.")
    tabla(g[["metodo", "n", "mae_min", "p90_error_min", "exactitud_5"]].rename(columns={
        "metodo": "Estimador", "n": "Viajes", "mae_min": "MAE (min)",
        "p90_error_min": "P90 del error (min)", "exactitud_5": "Exactitud ±5 min (%)",
    }).round(2))
    seleccion = pd.read_csv(ruta / "seleccion_por_clase.csv", dtype={"clase": str})
    st.subheader("Método seleccionado por prioridad")
    tabla(seleccion.loc[seleccion.seleccionado, ["clase", "metodo", "mae_min"]].rename(columns={
        "clase": "Prioridad", "metodo": "Método elegido en validación", "mae_min": "MAE de validación (min)",
    }).round(2))
    png = ruta / "curvas_eta.png"
    if png.is_file():
        st.subheader("Evolución durante el entrenamiento")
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
