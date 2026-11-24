(() => {
  "use strict";

  const SERVICIO = "https://routing.openstreetmap.de/routed-car/route/v1/driving/";
  const OPCIONES = "?overview=full&geometries=geojson&steps=false&alternatives=false";
  const INTERVALO_MS = 1100;

  function esPunto(punto) {
    return Array.isArray(punto) && punto.length === 2 && punto.every(Number.isFinite)
      && Math.abs(punto[0]) <= 180 && Math.abs(punto[1]) <= 90;
  }

  const textoCoordenada = punto => punto.join(",");

  function extremos(tramo) {
    const origen = tramo.properties.origen_vial;
    const destino = tramo.geometry.coordinates.at(-1);
    return esPunto(origen) && esPunto(destino) ? [origen, destino] : null;
  }

  function clave(puntos) {
    if (!puntos) return null;
    const [a, b] = puntos.map(textoCoordenada);
    return a === b ? null : a + ";" + b;
  }

  function longitud(a, b) {
    const coseno = Math.cos((a[1] + b[1]) * Math.PI / 360);
    return Math.hypot((b[0] - a[0]) * coseno, b[1] - a[1]);
  }

  function preparar(ruta, origen, destino) {
    const geometria = ruta?.geometry?.coordinates;
    if (ruta?.geometry?.type !== "LineString" || !Array.isArray(geometria)
        || geometria.length < 2 || !geometria.every(esPunto)
        || !Number.isFinite(ruta.distance) || ruta.distance < 0) {
      throw new Error("El servicio no entregó una geometría vial válida.");
    }
    const puntos = [origen, ...geometria, destino];
    const segmentos = [];
    let total = 0;
    for (let i = 1; i < puntos.length; i++) {
      const a = puntos[i - 1];
      const b = puntos[i];
      const largo = longitud(a, b);
      if (!largo) continue;
      const acceso = i === 1 || i === puntos.length - 1;
      segmentos.push({ a, b, largo, desde: total, acceso });
      total += largo;
    }
    return { segmentos, total, metros: ruta.distance, destino };
  }

  function recorrer(ruta, fraccion) {
    const recorrido = ruta.total * Math.max(0, Math.min(1, fraccion));
    let posicion = ruta.destino;
    const vial = [];
    const accesos = [];
    let primerSegmento = true;
    for (const s of ruta.segmentos) {
      if (recorrido >= s.desde + s.largo) continue;
      let punto = s.a;
      if (primerSegmento) {
        const avance = Math.max(0, (recorrido - s.desde) / s.largo);
        punto = s.a.map((n, i) => n + avance * (s.b[i] - n));
        posicion = punto;
        primerSegmento = false;
      }
      if (s.acceso) {
        accesos.push([punto, s.b]);
      } else {
        if (!vial.length) vial.push(punto);
        vial.push(s.b);
      }
    }
    return { posicion, vial: vial.length ? vial : [posicion, posicion], accesos };
  }

  class RutasViales {
    constructor(repintar) {
      this.repintar = repintar;
      this.resultados = new Map();
      this.vigentes = new Map();
      this.ocupada = false;
      this.proximoInicio = 0;
    }

    actualizar(tramos) {
      this.vigentes = new Map(tramos.map(t => extremos(t)).map(p => [clave(p), p]).filter(([k]) => k));
      void this.consultarSiguiente();
    }

    reintentar() {
      for (const clave of this.vigentes.keys()) {
        if (this.resultados.get(clave)?.estado === "sin_ruta") this.resultados.delete(clave);
      }
      void this.consultarSiguiente();
    }

    async consultarSiguiente() {
      if (this.ocupada || !this.vigentes.size) return;
      this.ocupada = true;
      try {
        while (true) {
          if (![...this.vigentes.keys()].some(k => !this.resultados.has(k))) return;
          const espera = this.proximoInicio - Date.now();
          if (espera > 0) await new Promise(resolve => setTimeout(resolve, espera));
          const pendiente = [...this.vigentes].find(([k]) => !this.resultados.has(k));
          if (!pendiente) return;
          const [k, [origen, destino]] = pendiente;
          this.proximoInicio = Date.now() + INTERVALO_MS;
          const control = new AbortController();
          const limite = setTimeout(() => control.abort(), 15000);
          try {
            const respuesta = await fetch(SERVICIO + k + OPCIONES, {
              credentials: "omit", referrerPolicy: "strict-origin", signal: control.signal,
            });
            if (!respuesta.ok) throw new Error("Consulta vial sin respuesta satisfactoria.");
            const datos = await respuesta.json();
            if (datos.code !== "Ok") throw new Error("Sin ruta vial entre los puntos.");
            this.resultados.set(k, { estado: "vial", ruta: preparar(datos.routes?.[0], origen, destino) });
          } catch {
            this.resultados.set(k, { estado: "sin_ruta" });
          } finally {
            clearTimeout(limite);
          }
          if (this.resultados.size > 128) {
            const anterior = [...this.resultados.keys()].find(c => !this.vigentes.has(c));
            if (anterior) this.resultados.delete(anterior);
          }
          this.repintar();
        }
      } finally {
        this.ocupada = false;
      }
    }

    proyectar(datos) {
      const posiciones = new Map();
      const accesos = [];
      const tramos = datos.capas.tramos.features.map(f => {
        const puntos = extremos(f);
        const k = clave(puntos);
        const resultado = this.resultados.get(k);
        const trazado = k ? resultado?.estado || "pendiente" : "aproximado";
        const destino = f.geometry.coordinates.at(-1);
        const propiedades = { ...f.properties, trazado, coordenada_destino: destino };
        if (trazado !== "vial") return { ...f, properties: propiedades };
        const restante = recorrer(resultado.ruta, f.properties.avance);
        posiciones.set(f.properties.movil, restante.posicion);
        restante.accesos.forEach((coordinates, i) => accesos.push({
          type: "Feature", id: `${f.id}-${i}`,
          geometry: { type: "LineString", coordinates },
          properties: { tramo: f.id },
        }));
        return { ...f, geometry: { ...f.geometry, coordinates: restante.vial },
          properties: { ...propiedades, metros_viales: resultado.ruta.metros } };
      });
      const moviles = datos.capas.moviles.features.map(f => {
        const posicion = posiciones.get(f.id);
        return posicion ? { ...f, geometry: { ...f.geometry, coordinates: posicion },
          properties: { ...f.properties, precision: "Avance simulado sobre la ruta vial" } } : f;
      });
      return { ...datos, capas: { ...datos.capas,
        tramos: { ...datos.capas.tramos, features: tramos },
        moviles: { ...datos.capas.moviles, features: moviles },
        accesos: { type: "FeatureCollection", features: accesos },
      } };
    }
  }

  globalThis.RutasViales = RutasViales;
})();
