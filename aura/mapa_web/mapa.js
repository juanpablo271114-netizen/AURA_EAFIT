(() => {
  "use strict";

  const STYLE = "https://tiles.openfreemap.org/styles/liberty";
  const BASE = [-75.58, 6.245];
  const MAP_ASSETS = document.documentElement.dataset.biblioteca;
  const LABELS = {
    zonas: "Zonas", bases: "Bases", moviles: "Móviles", servicios: "Solicitudes",
    tramos: "Trayectos confirmados", reservas: "Reservas confirmadas",
    recomendacion: "Propuestas", historico: "Histórico",
  };
  const LINEAS = {
    referencias: { fuente: "tramos", color: ["get", "color"], ancho: 3, patron: [2, 2],
      filtro: ["!=", ["get", "trazado"], "vial"] },
    tramos: { color: ["get", "color"], ancho: 4, filtro: ["==", ["get", "trazado"], "vial"] },
    accesos: { grupo: "tramos", color: "#52677a", ancho: 2, patron: [2, 2] },
    reservas: { color: "#be185d", ancho: 3, patron: [1, 2] },
    recomendacion: { color: "#087f8c", ancho: 4, patron: [2, 2] },
  };
  const POINTS = ["servicios", "moviles", "historico", "bases", "zonas"];
  const OPCIONES = { DIRECTA: "Despacho directo", DESVIO: "Desvío", PREASIGNACION: "Preasignación" };
  const ROLES = {
    ATENCION: "Atención", ATENCION_Y_TRASLADO: "Atención y traslado", TRASLADO: "Traslado",
    APOYO_MEDICO: "Apoyo médico", PRIMER_RESPONDIENTE_ESTABILIZACION: "Estabilización",
  };
  const ICONOS = {
    ambulancia: '<svg viewBox="0 0 32 26" aria-hidden="true"><path fill="currentColor" d="M2 5h18v15H2zM20 10h6l4 6v4H20z"/><path d="M7 11h9M11.5 6.5v9" stroke="#fff" stroke-width="2.6"/><path fill="#fff" d="M22 12h3l2 4h-5z"/><circle cx="8" cy="21" r="3" fill="#14263c"/><circle cx="24" cy="21" r="3" fill="#14263c"/></svg>',
    vmd: '<svg viewBox="0 0 32 26" aria-hidden="true"><path fill="currentColor" d="M3 15l5-8h13l6 8h3v6H2v-6z"/><path fill="#fff" d="M11 9h8l4 6H7z"/><path d="M12 17h8M16 13v8" stroke="#fff" stroke-width="2"/><circle cx="8" cy="21" r="3" fill="#14263c"/><circle cx="24" cy="21" r="3" fill="#14263c"/></svg>',
  };
  const TRAZOS_ESTADO = {
    DISPONIBLE: '<path d="m5 12 4 4L19 6"/><circle cx="12" cy="12" r="10" opacity=".35"/>',
    RETORNANDO: '<path d="M9 10H4V5m0 5a8 8 0 1 1 .9 7"/>',
    EN_COLA: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    RESERVADA: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4m8-4v4M4 10h16m-11 5 2 2 4-4"/>',
    ASIGNADA: '<rect x="5" y="4" width="14" height="16" rx="2"/><path d="m8 12 3 3 5-5M9 4h6"/>',
    EN_RUTA: '<path d="m3 10 18-7-7 18-3-8z"/><path d="m11 13 4-4"/>',
    EN_ATENCION: '<rect x="3" y="3" width="18" height="18" rx="5"/><path d="M8 12h8m-4-4v8"/>',
    EN_TRASLADO: '<path d="M3 14h16l2 3H3zM5 14V9l5 3h7m-11 5v2m12-2v2"/><circle cx="7" cy="7" r="1.7"/>',
    FUERA_SERVICIO: '<circle cx="12" cy="12" r="9"/><path d="M6 18 18 6"/>',
    ATENDIDA: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    ORIENTADA: '<path d="M5 4h4l2 4-2 2a12 12 0 0 0 5 5l2-2 4 2v4c-7 2-17-8-15-15Z"/>',
    CANCELADA: '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6m0-6-6 6"/>',
  };
  const LEYENDA_SOLICITUDES = {
    EN_COLA: "En cola", RESERVADA: "Reservada", ASIGNADA: "Asignada", EN_RUTA: "Móvil en ruta", EN_ATENCION: "En atención",
    EN_TRASLADO: "En traslado", ATENDIDA: "Atendida", ORIENTADA: "Orientada", CANCELADA: "Cancelada",
  };

  const byId = id => document.getElementById(id);
  const element = (tag, text) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const tiene = (obj, k) => Object.hasOwn(obj, k);
  const distancia = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 0 });
  const km = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });
  const vacia = () => ({ type: "FeatureCollection", features: [] });
  const minutos = valor => valor == null ? "Sin estimación" : `${valor} min`;
  const integrado = window.parent !== window && !byId("aura-data").textContent.trim();
  const CLAVE_VISTA = "aura-mapa-operativo-v1";
  function leerVista() {
    if (integrado) {
      try { return JSON.parse(sessionStorage.getItem(CLAVE_VISTA)); }
      catch { return null; }
    }
    return null;
  }
  let vistaGuardada = leerVista();
  const visible = Object.fromEntries(Object.keys(LABELS).map(k => [k, vistaGuardada?.visible?.[k] !== false]));
  const controles = {};
  const rutas = new RutasViales(proyectarRutas);
  let datosTurno = null;
  let datos = null;
  let mapa = null;
  let capasMontadas = false;
  let iniciando = false;
  let pintados = [];
  let popup = null;
  let detallesActivos = [];
  let errores = new Set();
  let timeoutMapa;
  let seleccionVista;
  let frameAltura = 0;

  function mensaje(texto, estado, reintento = false) {
    byId("status-text").textContent = texto;
    byId("status").dataset.estado = estado;
    byId("retry").hidden = !reintento;
  }

  function cargarArchivo(tag, ruta) {
    return new Promise((resolve, reject) => {
      const node = document.createElement(tag);
      const timer = setTimeout(() => fallo(), 12000);
      function fallo() {
        clearTimeout(timer);
        node.remove();
        reject(new Error(`No se pudo cargar ${ruta.split("/").at(-1)}`));
      }
      node.onload = () => { clearTimeout(timer); resolve(); };
      node.onerror = fallo;
      if (tag === "script") node.src = ruta;
      else { node.rel = "stylesheet"; node.href = ruta; }
      document.head.append(node);
    });
  }

  async function biblioteca() {
    if (!document.querySelector("link[data-maplibre]")) {
      await cargarArchivo("link", MAP_ASSETS + "maplibre-gl.css");
      document.querySelector('link[href$="maplibre-gl.css"]').dataset.maplibre = "true";
    }
    if (!window.maplibregl) await cargarArchivo("script", MAP_ASSETS + "maplibre-gl.js");
    if (!window.maplibregl) throw new Error("MapLibre no se inicializó.");
  }

  function solicitudesCartografia(url) {
    const u = new URL(url, STYLE);
    if (u.protocol !== "https:" || u.hostname !== "tiles.openfreemap.org") {
      throw new Error("La cartografía solo admite recursos de tiles.openfreemap.org.");
    }
    return { url: u.href, credentials: "omit" };
  }

  function guardarVista() {
    if (!integrado || !capasMontadas) return;
    vistaGuardada = {
      alcance: seleccionVista, centro: mapa.getCenter().toArray(), zoom: mapa.getZoom(), visible,
    };
    try { sessionStorage.setItem(CLAVE_VISTA, JSON.stringify(vistaGuardada)); }
    catch { /* El iframe conserva su estado mientras siga abierto. */ }
  }

  function centrados() {
    const pts = POINTS.flatMap(k => visible[k] ? datos.capas[k].features : []);
    if (!pts.length) {
      mapa.jumpTo({ center: BASE, zoom: 11 });
      return;
    }
    const limites = new maplibregl.LngLatBounds();
    pts.forEach(f => limites.extend(f.geometry.coordinates));
    mapa.fitBounds(limites, { padding: 52, maxZoom: 14, duration: 0 });
  }

  function enfocar(k, f) {
    if (!capasMontadas || !f) return;
    mostrar([{ k, f }]);
    mapa.easeTo({ center: f.geometry.coordinates, zoom: Math.max(mapa.getZoom(), 14), duration: 280 });
  }

  function fila(dl, etiqueta, valor) {
    const grupo = element("div");
    grupo.append(element("dt", etiqueta), element("dd", valor));
    dl.append(grupo);
  }

  function detalle(item) {
    const { f, k } = item;
    const p = f.properties;
    const head = element("div");
    head.className = "entry-head";
    if (k === "moviles" || k === "servicios") {
      const icono = iconoEstado(p.situacion || p.estado);
      icono.style.color = p.clase === "07" ? "#886600" : p.color;
      head.append(icono);
    } else {
      const dot = element("i");
      dot.style.backgroundColor = p.color || (k === "reservas" ? "#be185d" : "#465b71");
      head.append(dot);
    }
    head.append(element("strong", f.id));
    const dl = element("dl");
    if (k === "moviles") {
      fila(dl, "Móvil", `${p.tipo} · ${p.etiqueta}`);
      fila(dl, "Disponible para despacho", p.disponible ? "Sí" : "No");
      fila(dl, "Servicio activo", p.servicio || "—");
      fila(dl, "Reserva", p.reserva || "—");
      fila(dl, "Servicios asignados", p.periodo_carga ? `${p.carga} · ${p.periodo_carga}` : p.carga);
      if (!p.disponible && p.estado !== "FUERA_SERVICIO") {
        fila(dl, "Liberación estimada", p.liberacion_min == null ? "Por confirmar" : minutos(p.liberacion_min));
      }
    }
    if (k === "servicios") {
      fila(dl, "Solicitud", `${p.clase} · ${p.manchester} · ${p.etiqueta}`);
      if (p.direccion) fila(dl, "Dirección", p.direccion);
      if (p.referencia) fila(dl, "Referencia", p.referencia);
      if (p.referencia_territorial) fila(dl, "Referencia territorial", p.referencia_territorial);
      if (p.distancia_zona_m != null) fila(dl, "Distancia al centroide", `${distancia.format(p.distancia_zona_m)} m`);
      fila(dl, "Espera", minutos(p.espera_min));
      if (p.moviles.length) fila(dl, "Móviles activas", p.moviles.join(", "));
      if (p.reservas.length) fila(dl, "Móviles reservadas", p.reservas.join(", "));
      if (p.en_cola && p.estado !== "EN_COLA") fila(dl, "Cola", "Pendiente de otra móvil");
    }
    if (k === "bases") fila(dl, "Base", p.nombre);
    if (k === "zonas") fila(dl, "Demanda", p.demanda);
    if (k === "historico") fila(dl, "Histórico", `Prioridad ${p.clase} · consulta de referencia`);

    if (f.geometry.type === "Point") {
      const [lon, lat] = f.geometry.coordinates;
      const coordenadas = k === "historico" ? [lat, lon] : [lat.toFixed(6), lon.toFixed(6)];
      fila(dl, "Zona operativa", `${p.municipio} · ${p.comuna} · ${p.zona}`);
      fila(dl, "WGS84", `Lat ${coordenadas[0]} · Lon ${coordenadas[1]}`);
      if (p.precision) fila(dl, "Precisión", p.precision);
    } else {
      fila(dl, LABELS[k], p.solicitud);
      fila(dl, "Móvil", p.movil);
      fila(dl, "Rol", ROLES[p.rol] || p.rol);
      if (p.tipo_opcion) fila(dl, "Acción", OPCIONES[p.tipo_opcion] || p.tipo_opcion);
      if (p.km_matriz != null) fila(dl, "Distancia del tramo según matriz", `${km.format(p.km_matriz)} km`);
      if (k === "tramos") {
        const tiposTrazo = {
          vial: "Ruta vehicular por calles · OSRM",
          pendiente: "Consultando ruta vial · segmento provisional",
          sin_ruta: "Ruta vial no disponible · segmento aproximado",
          aproximado: "Segmento aproximado",
        };
        fila(dl, "Trazado", tiposTrazo[p.trazado]);
        if (p.metros_viales != null) fila(dl, "Distancia del trazo por calles", `${km.format(p.metros_viales / 1000)} km`);
      }
      if (p.destino) {
        const [lon, lat] = p.coordenada_destino || f.geometry.coordinates.at(-1);
        fila(dl, "Destino del tramo", p.destino);
        fila(dl, "Coordenadas del destino", `Lat ${lat.toFixed(6)} · Lon ${lon.toFixed(6)}`);
      }
      fila(dl, p.alcance_eta || "Tiempo simulado restante en el tramo", minutos(p.eta_min));
      if (k === "reservas") fila(dl, "Liberación actual estimada", minutos(p.liberacion_min));
    }
    const box = element("article");
    box.className = "entry";
    box.append(head, dl);
    return box;
  }

  function documentos(items) {
    const contenedor = element("div");
    for (const item of items) contenedor.append(detalle(item));
    return contenedor;
  }

  function mostrar(items, xy) {
    detallesActivos = items.map(({ k, f }) => [k, f.id]);
    byId("details").replaceChildren(documentos(items));
    if (popup) popup.remove();
    if (xy) {
      popup = new maplibregl.Popup({ maxWidth: "360px", offset: 16 })
        .setLngLat(xy).setDOMContent(documentos(items)).addTo(mapa);
    }
    ajustarAltura();
  }

  function puntosVisibles() {
    return POINTS.flatMap(k => visible[k] ? datos.capas[k].features.map(f => ({ k, f })) : []);
  }

  function agrupar(items) {
    const grupos = [];
    const radio = { moviles: 29, historico: 13, servicios: 20, bases: 12, zonas: 7 };
    for (const item of items) {
      const xy = mapa.project(item.f.geometry.coordinates);
      const grupo = grupos.find(([a]) =>
        Math.hypot(a.xy.x - xy.x, a.xy.y - xy.y) <= Math.max(radio[a.k], 17) + radio[item.k] + 2);
      const punto = { ...item, xy };
      if (grupo) grupo.push(punto);
      else grupos.push([punto]);
    }
    return grupos;
  }

  function iconoEstado(estado) {
    const icono = element("span");
    icono.className = "icono-estado";
    icono.dataset.estado = estado;
    icono.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${TRAZOS_ESTADO[estado] || TRAZOS_ESTADO.ASIGNADA}</svg>`;
    return icono;
  }

  function rotuloMarcador({ k, f }) {
    const p = f.properties;
    if (k === "servicios") return `Solicitud ${f.id} · ${p.clase} ${p.manchester} · ${p.etiqueta}`;
    if (k === "moviles") return `Móvil ${f.id} · ${p.tipo} · ${p.etiqueta}${p.reserva ? " · Con reserva" : ""}`;
    return `${LABELS[k]} ${f.id}`;
  }

  function iconoVehiculo(movil) {
    const icono = element("span");
    icono.className = "icono-vehiculo";
    icono.innerHTML = movil.tipo === "VMD" ? ICONOS.vmd : ICONOS.ambulancia;
    return icono;
  }

  function marcador(grupo) {
    const { f, k } = grupo[0];
    const p = f.properties;
    const btn = element("button");
    btn.type = "button";
    btn.className = "marker";
    btn.dataset.ids = grupo.map(a => a.f.id).join(" ");
    btn.setAttribute("aria-label", grupo.map(rotuloMarcador).join(", "));
    btn.style.setProperty("--marker-color", p.color || "#344b60");
    btn.dataset.capa = k;
    if (grupo.some(item => item.f.properties.seleccionado)) btn.classList.add("marker--seleccionado");
    if (k === "moviles") {
      btn.classList.add("marker--movil");
      btn.append(iconoVehiculo(p), element("span", p.tipo), iconoEstado(p.estado));
    } else if (k === "servicios") {
      btn.classList.add("marker--solicitud");
      btn.style.setProperty("--marker-tinta", p.tinta);
      btn.append(iconoEstado(p.situacion), element("span", p.clase));
      const movil = grupo.find(item => item.k === "moviles")?.f.properties;
      if (movil) {
        const icono = iconoVehiculo(movil);
        icono.classList.add("marker-movil-agrupado");
        icono.style.color = movil.color;
        btn.append(icono);
      }
    } else if (grupo.length === 1 && k === "zonas") {
      btn.classList.add("marker--zona");
    } else if (grupo.length === 1) {
      if (k === "historico") btn.classList.add("marker--historico");
      btn.textContent = k === "historico" ? "H" : "B";
    }
    if (grupo.length > 1) {
      btn.classList.add("marker--grupo");
      const contador = element("span", String(grupo.length));
      contador.className = "marker-cantidad";
      btn.append(contador);
    }
    if (grupo.some(a => a.f.properties.reserva)) {
      const insignia = element("span", "R");
      insignia.className = "marker-reserva";
      insignia.title = "Con reserva";
      btn.append(insignia);
    }
    btn.onclick = event => {
      event.stopPropagation();
      mostrar(grupo, f.geometry.coordinates);
    };
    return new maplibregl.Marker({ element: btn, anchor: "center" })
      .setLngLat(f.geometry.coordinates).addTo(mapa);
  }

  function dibujarMarcadores() {
    if (!capasMontadas || !byId("map").clientWidth) return;
    pintados.forEach(m => m.remove());
    pintados = agrupar(puntosVisibles()).map(marcador);
  }

  function detallesActualizados() {
    if (!detallesActivos.length) return;
    const presentes = detallesActivos.flatMap(([k, id]) => {
      const f = visible[k] && datos.capas[k].features.find(a => a.id === id);
      return f ? [{ k, f }] : [];
    });
    if (popup) popup.remove();
    byId("details").replaceChildren(presentes.length ? documentos(presentes) :
      document.createTextNode("El punto seleccionado quedó fuera de la vista o de los filtros."));
    if (!presentes.length) detallesActivos = [];
  }

  function dibujarPlanes() {
    const rotulos = { recomendacion: "Propuesta", reservas: "Reserva", tramos: "Trayecto" };
    const botones = Object.keys(rotulos).filter(k => visible[k]).flatMap(k =>
      datos.capas[k].features.map(f => {
        const p = f.properties;
        const b = element("button", `${rotulos[k]} · ${p.movil} · ${minutos(p.eta_min)}`);
        b.dataset.capa = k;
        b.type = "button";
        b.onclick = () => {
          if (k === "tramos") {
            const limites = new maplibregl.LngLatBounds();
            f.geometry.coordinates.forEach(punto => limites.extend(punto));
            limites.extend(p.coordenada_destino);
            mostrar([{ f, k }]);
            mapa.fitBounds(limites, { padding: 55, maxZoom: 16, duration: 0 });
          } else {
            mostrar([{ f, k }], f.geometry.coordinates[0]);
          }
        };
        return b;
      }));
    byId("plans").replaceChildren(...botones);
    byId("plans").hidden = botones.length === 0;
  }

  function actualizarControles() {
    for (const [k, c] of Object.entries(controles)) {
      c.text.textContent = `${LABELS[k]} (${datos.capas[k].features.length})`;
    }
    byId("clock").textContent = `Minuto ${datos.minuto}`;
    byId("focus-history").hidden = !datos.capas.historico.features.length || !visible.historico;
    byId("focus-request").hidden = !datos.seleccion || !visible.servicios
      || !datos.capas.servicios.features.some(f => f.id === datos.seleccion);
    const tramos = datos.capas.tramos.features;
    const pendientes = tramos.some(f => f.properties.trazado === "pendiente");
    const erroresRuta = tramos.some(f => f.properties.trazado === "sin_ruta");
    const mensajes = [];
    if (tramos.some(f => f.properties.trazado === "vial")) mensajes.push("Línea continua: ruta por calles.");
    if (datos.capas.accesos.features.length) mensajes.push("Punteado gris: acceso aproximado.");
    if (pendientes) mensajes.push("Consultando rutas por calles.");
    if (erroresRuta) mensajes.push("Ruta vial no disponible. Se muestra una referencia directa.");
    byId("rutas-estado").textContent = mensajes.join(" ");
    byId("rutas-ayuda").hidden = !visible.tramos || !mensajes.length;
    byId("retry-routes").hidden = !erroresRuta;
  }

  function dibujarLeyenda() {
    const prioridades = (datos.prioridades || []).map(p => {
      const item = element("span", `${p.codigo} · ${p.nombre}`);
      const punto = element("i");
      punto.style.backgroundColor = p.color;
      item.prepend(punto);
      return item;
    });
    byId("priorities").replaceChildren(...prioridades);
    const itemEstado = (estado, nombre, color) => {
      const item = element("span");
      const icono = iconoEstado(estado);
      if (color) icono.style.color = color;
      item.append(icono, element("span", nombre));
      return item;
    };
    byId("mobile-legend").replaceChildren(...(datos.estados_moviles || []).map(p =>
      itemEstado(p.estado, p.nombre, p.color)));
    byId("request-legend").replaceChildren(...Object.entries(LEYENDA_SOLICITUDES).map(([estado, nombre]) =>
      itemEstado(estado, nombre)));
  }

  function actualizarCapas() {
    if (!capasMontadas) return;
    const fuentes = new Set();
    for (const [k, linea] of Object.entries(LINEAS)) {
      const fuente = linea.fuente || k;
      if (!fuentes.has(fuente)) {
        mapa.getSource("aura-" + fuente).setData(datos.capas[fuente]);
        fuentes.add(fuente);
      }
      mapa.setLayoutProperty("aura-" + k, "visibility", visible[linea.grupo || fuente] ? "visible" : "none");
    }
    actualizarControles();
    dibujarPlanes();
    detallesActualizados();
    dibujarMarcadores();
    ajustarAltura();
    consultarRutasVisibles();
  }

  function consultarRutasVisibles() {
    const mostrar = capasMontadas && visible.tramos && byId("map").clientWidth > 0;
    rutas.actualizar(mostrar ? datosTurno.capas.tramos.features : []);
  }

  function proyectarRutas() {
    datos = rutas.proyectar(datosTurno);
    actualizarCapas();
  }

  function construirControles() {
    for (const k of Object.keys(LABELS)) {
      const etiqueta = element("label");
      const input = element("input");
      input.type = "checkbox";
      input.checked = visible[k];
      input.dataset.capa = k;
      input.onchange = () => {
        visible[k] = input.checked;
        actualizarCapas();
        guardarVista();
      };
      const text = element("span", LABELS[k]);
      controles[k] = { input, text };
      etiqueta.append(input, text);
      byId("toggles").append(etiqueta);
    }
    byId("fit").onclick = () => centrados();
    byId("focus-history").onclick = () => enfocar("historico", datos.capas.historico.features[0]);
    byId("focus-request").onclick = () => enfocar("servicios", datos.capas.servicios.features.find(f => f.id === datos.seleccion));
    byId("retry").onclick = () => iniciarMapa();
    byId("retry-routes").onclick = () => {
      rutas.reintentar();
      proyectarRutas();
    };
  }

  function montarCapas(instancia) {
    for (const [k, valor] of Object.entries(LINEAS)) {
      const fuente = valor.fuente || k;
      if (!instancia.getSource("aura-" + fuente)) {
        instancia.addSource("aura-" + fuente, { type: "geojson", data: vacia() });
      }
      instancia.addLayer({
        id: "aura-" + k, type: "line", source: "aura-" + fuente,
        ...(valor.filtro ? { filter: valor.filtro } : {}),
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": valor.color, "line-width": valor.ancho,
          ...(valor.patron ? { "line-dasharray": valor.patron } : {}) },
      });
      instancia.on("click", "aura-" + k, evento => {
        const hit = evento.features[0];
        const grupo = valor.grupo || fuente;
        const f = datos.capas[grupo].features.find(x => x.id === (hit?.properties?.tramo || hit?.id));
        if (f) mostrar([{ f, k: grupo }], evento.lngLat);
      });
    }
  }

  function categoriaError(error) {
    const texto = [error?.message, error?.url].filter(Boolean).join(" ");
    if (/webgl|context lost|gpu/i.test(texto)) return "WebGL";
    if (/glyph|\/fonts\//i.test(texto)) return "fuentes de etiquetas";
    if (/sprite/i.test(texto)) return "iconos del estilo";
    if (/\.pbf|tile|planet/i.test(texto) && !/styles\/liberty/i.test(texto)) return "recursos de cartografía";
    return "estilo Liberty";
  }

  async function iniciarMapa() {
    if (!datos || iniciando) return;
    iniciando = true;
    clearTimeout(timeoutMapa);
    if (mapa) mapa.remove();
    mapa = null;
    capasMontadas = false;
    pintados = [];
    popup = null;
    errores = new Set();
    byId("map-actions").hidden = true;
    mensaje("Cargando MapLibre y OpenFreeMap…", "cargando");
    try {
      await biblioteca();
    } catch (err) {
      iniciando = false;
      mensaje(`${err.message}. Comprueba el acceso a ${MAP_ASSETS.startsWith("https:") ? "jsDelivr" : "los archivos del proyecto"}.`,
        "error", true);
      return;
    }
    try {
      const instancia = new maplibregl.Map({
        container: "map", style: STYLE, center: BASE, zoom: 11, maxZoom: 18,
        attributionControl: false, renderWorldCopies: false, transformRequest: solicitudesCartografia,
      });
      mapa = instancia;
      instancia.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      instancia.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
      instancia.addControl(new maplibregl.AttributionControl({
        compact: true,
        customAttribution: '<a href="https://map.project-osrm.org/about.html" target="_blank" rel="noopener">Rutas OSRM</a> · <a href="https://www.openstreetmap.org/fixthemap" target="_blank" rel="noopener">Corregir mapa</a>',
      }), "bottom-right");
      const canvas = instancia.getCanvas();
      canvas.addEventListener("webglcontextlost", () => mensaje("El navegador perdió el contexto WebGL. Reintenta o revisa la aceleración gráfica.", "error", true));
      canvas.addEventListener("webglcontextrestored", () => mensaje("Recuperando la cartografía…", "cargando"));
      instancia.on("error", evento => {
        errores.add(categoriaError(evento.error));
        mensaje(`OpenFreeMap: no se pudo cargar ${[...errores].join(", ")}. Revisa Internet, WebGL y el acceso al proveedor.`,
          capasMontadas ? "parcial" : "error", true);
      });
      instancia.once("load", () => {
        try {
          const vistaInicial = vistaGuardada?.alcance === seleccionVista ? vistaGuardada : null;
          montarCapas(instancia);
          capasMontadas = true;
          byId("map-actions").hidden = false;
          instancia.resize();
          actualizarCapas();
          if (vistaInicial) {
            instancia.jumpTo({ center: vistaInicial.centro, zoom: vistaInicial.zoom });
          } else {
            centrados();
          }
          guardarVista();
        } catch (error) {
          mensaje(`Las capas de AURA no se pudieron cargar: ${error.message}`, "error", true);
        }
      });
      instancia.on("idle", () => {
        if (!capasMontadas || !instancia.isStyleLoaded()) return;
        const capaVias = instancia.getStyle().layers.filter(l =>
          l.type === "line" && l["source-layer"] === "transportation").map(l => l.id);
        const calles = capaVias.length > 0 && instancia.queryRenderedFeatures({ layers: capaVias }).length > 0;
        if (errores.size) return;
        if (calles) {
          clearTimeout(timeoutMapa);
          mensaje("OpenFreeMap · calles y capas operativas cargadas", "listo");
        } else if (instancia.getZoom() < 9) {
          clearTimeout(timeoutMapa);
          mensaje("OpenFreeMap · acerca el mapa para ver las calles", "listo");
        }
      });
      instancia.on("moveend", () => {
        dibujarMarcadores();
        guardarVista();
      });
      instancia.on("resize", dibujarMarcadores);
      timeoutMapa = setTimeout(() => {
        if (!errores.size) {
          mensaje("La cartografía no terminó de dibujarse. Revisa Internet, el acceso a OpenFreeMap y WebGL.",
            "parcial", true);
        }
      }, 26000);
    } catch (err) {
      mensaje("No se pudo iniciar el mapa. Comprueba WebGL y la aceleración gráfica del navegador.",
        "error", true);
    } finally {
      iniciando = false;
    }
  }

  function cargar(nuevos) {
    if (!nuevos?.capas || !Object.keys(LABELS).every(k => tiene(nuevos.capas, k))) return;
    const alcance = JSON.stringify([nuevos.revision, nuevos.territorio]);
    const distinto = alcance !== seleccionVista;
    seleccionVista = alcance;
    datosTurno = nuevos;
    datos = rutas.proyectar(datosTurno);
    actualizarControles();
    dibujarLeyenda();
    if (mapa) {
      actualizarCapas();
      if (distinto && capasMontadas) centrados();
    } else if (byId("status").dataset.estado !== "error") {
      iniciarMapa();
    }
  }

  function enviar(tipo, data) {
    window.parent.postMessage({ isStreamlitMessage: true, type: tipo, ...data }, window.location.origin);
  }

  function ajustarAltura() {
    if (!integrado) return;
    const height = Math.max(460, Math.ceil(document.querySelector("main").getBoundingClientRect().height));
    if (height !== frameAltura || window.innerHeight < height) {
      frameAltura = height;
      enviar("streamlit:setFrameHeight", { height });
    }
  }

  construirControles();
  new ResizeObserver(() => {
    if (mapa && byId("map").clientWidth > 0) mapa.resize();
    consultarRutasVisibles();
    ajustarAltura();
  }).observe(document.querySelector("main"));
  if (integrado) {
    window.addEventListener("message", event => {
      if (event.source === window.parent && event.origin === window.location.origin && event.data?.type === "streamlit:render") {
        cargar(event.data.args?.datos);
        requestAnimationFrame(ajustarAltura);
      }
    });
    enviar("streamlit:componentReady", { apiVersion: 1 });
    ajustarAltura();
  } else {
    cargar(JSON.parse(byId("aura-data").textContent || "null"));
  }
})();
