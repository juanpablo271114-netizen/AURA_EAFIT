"use strict";

const assert = require("node:assert/strict");
const { test } = require("node:test");
require("../aura/mapa_web/rutas.js");

const inicio = [-75.58, 6.25];
const llegada = [-75.56, 6.26];
const calle = [[-75.5799, 6.25], [-75.575, 6.25], [-75.575, 6.2599], [-75.56, 6.2599]];
const mover = (avance = 0) => ({
  id: "MOV-001", type: "Feature",
  geometry: { type: "LineString", coordinates: [inicio, llegada] },
  properties: { movil: "MOV-001", origen_vial: inicio, avance },
});
const coleccion = features => ({ type: "FeatureCollection", features });
const datos = tramo => ({
  capas: {
    tramos: coleccion([tramo]),
    moviles: coleccion([{
      id: "MOV-001", type: "Feature", geometry: { type: "Point", coordinates: inicio }, properties: {},
    }]),
  },
});
const servidor = () => ({
  ok: true,
  async json() {
    return { code: "Ok", routes: [{ distance: 2979.4, geometry: { type: "LineString", coordinates: calle } }] };
  },
});

test("dibuja los vértices viales, conserva la dirección y mueve el marcador sin nuevas consultas", async t => {
  const cambios = Promise.withResolvers();
  const solicitud = t.mock.method(globalThis, "fetch", async url => {
    assert.match(url, /route\/v1\/driving\/-75\.58,6\.25;-75\.56,6\.26\?/);
    return servidor();
  });
  const rutas = new RutasViales(cambios.resolve);
  const tramo = mover();
  assert.equal(rutas.proyectar(datos(tramo)).capas.tramos.features[0].properties.trazado, "pendiente");
  rutas.actualizar([tramo]);
  await cambios.promise;
  const inicial = rutas.proyectar(datos(tramo)).capas;
  assert.deepEqual(inicial.tramos.features[0].geometry.coordinates, calle);
  assert.deepEqual(inicial.tramos.features[0].properties.coordenada_destino, llegada);
  assert.deepEqual(inicial.accesos.features.at(-1).geometry.coordinates.at(-1), llegada);
  const avanzado = mover(0.5);
  rutas.actualizar([avanzado]);
  const mitad = rutas.proyectar(datos(avanzado)).capas;
  assert.notDeepEqual(mitad.moviles.features[0].geometry.coordinates, inicio);
  assert.deepEqual(mitad.moviles.features[0].geometry.coordinates,
                  mitad.tramos.features[0].geometry.coordinates[0]);
  assert.ok(mitad.tramos.features[0].geometry.coordinates.length < calle.length);
  const fin = rutas.proyectar(datos(mover(1))).capas;
  assert.deepEqual(fin.moviles.features[0].geometry.coordinates, llegada);
  assert.deepEqual(fin.accesos.features, []);
  assert.equal(solicitud.mock.callCount(), 1);
});

test("distingue el fallo del servicio y permite un reintento explícito", { timeout: 5000 }, async t => {
  let intentos = 0;
  let cambio = Promise.withResolvers();
  const solicitudes = t.mock.method(globalThis, "fetch", async () => ++intentos === 1 ? { ok: false } : servidor());
  const rutas = new RutasViales(() => cambio.resolve());
  const tramo = mover();
  rutas.actualizar([tramo]);
  await cambio.promise;
  const fallida = rutas.proyectar(datos(tramo)).capas.tramos.features[0];
  assert.equal(fallida.properties.trazado, "sin_ruta");
  assert.deepEqual(fallida.geometry.coordinates, [inicio, llegada]);
  rutas.actualizar([mover(.25)]);
  assert.equal(solicitudes.mock.callCount(), 1);
  cambio = Promise.withResolvers();
  rutas.reintentar();
  await cambio.promise;
  assert.equal(solicitudes.mock.callCount(), 2);
  assert.equal(rutas.proyectar(datos(tramo)).capas.tramos.features[0].properties.trazado, "vial");
});
