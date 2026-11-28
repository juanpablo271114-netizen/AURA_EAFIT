"""Prueba de la mesa, los escenarios y las métricas desde Streamlit."""

import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from aura.config import RAIZ
from aura.mapa_openfreemap import instantanea


class TestApp(unittest.TestCase):
    def setUp(self):
        self.app = AppTest.from_file(str(RAIZ / "app.py"), default_timeout=40).run()
        self.verificar()

    def boton(self, label):
        return next(w for w in self.app.button if w.label == label)

    def selector(self, label):
        return next(w for w in self.app.selectbox if w.label == label)

    def verificar(self):
        self.assertEqual([e.message for e in self.app.exception], [])

    def campo(self, label):
        return next(w for w in self.app.text_input if w.label == label)

    def priorizar(self, prioridad="02"):
        self.selector("Prioridad recibida de triaje").set_value(prioridad).run()

    def buscar(self, respuesta):
        with patch("aura.direcciones.consultar_json", return_value=respuesta):
            self.boton("Buscar dirección").click().run()
        self.verificar()

    def ubicar_direccion(self, direccion="Calle 44 # 52-165, Medellín"):
        self.campo("Dirección").set_value(direccion).run()
        self.buscar({"features": [{
            "attributes": {"direccion": "CL 44 52-165", "cbml": "10100030004"},
            "geometry": {"x": -75.573178, "y": 6.245142},
        }]})
        self.verificar_zona("Z-MED-10-01")

    def verificar_zona(self, esperada):
        zona = self.selector("Zona operativa")
        self.assertTrue(zona.disabled)
        self.assertEqual(zona.value, esperada)
        self.assertEqual(len(zona.options), 0 if esperada is None else 1)
        self.assertEqual(self.campo("Nombre").disabled, esperada is None)
        self.assertEqual(self.selector("Motivo de consulta").disabled, esperada is None)
        self.assertEqual(self.selector("Prioridad recibida de triaje").disabled, esperada is None)

    def test_ingresa_y_confirma_una_solicitud_manual(self):
        self.ubicar_direccion()
        self.priorizar()
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        self.boton("Confirmar despacho").click().run()
        self.verificar()
        self.assertTrue(any("Despacho de SIM-001 confirmado" in m.value for m in self.app.success))
        self.boton("Avanzar reloj").click().run()
        self.verificar()
        self.assertEqual(self.app.session_state.turno.ahora, 5)

    def test_zona_en_blanco_no_envia_solicitud(self):
        self.assertNotIn("Ubicar por", [w.label for w in self.app.radio])
        self.assertFalse({"Latitud", "Longitud"} & {w.label for w in self.app.number_input})
        self.verificar_zona(None)
        self.assertTrue(self.boton("Agregar a la cola").disabled)
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        self.assertFalse(self.app.session_state.turno.servicios)
        self.assertTrue(any("Ubica la solicitud" in w.value for w in self.app.info))

    def test_direccion_consultada_ubica_la_solicitud_en_el_mapa(self):
        self.ubicar_direccion()
        self.assertTrue(any("Zona para estimar tiempo y costo" in w.value and "Z-MED-10-01" in w.value
                            for w in self.app.success))
        self.assertIsNone(self.selector("Prioridad recibida de triaje").value)
        self.selector("Motivo de consulta").set_value("Diabetes").run()
        self.assertEqual(self.selector("Prioridad recibida de triaje").value, "02")
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        turno = self.app.session_state.turno
        self.assertEqual(turno.servicios["SIM-001"]["direccion"], "Calle 44 # 52-165, Medellín")
        mapa = instantanea(turno)["capas"]["servicios"]["features"][0]
        self.assertEqual(mapa["geometry"]["coordinates"], [-75.573178, 6.245142])
        self.assertEqual(mapa["properties"]["zona"], "Z-MED-10-01")
        self.verificar_zona(None)
        self.boton("Confirmar despacho").click().run()
        self.verificar()
        datos = instantanea(turno)["capas"]
        self.assertTrue(datos["tramos"]["features"])
        self.assertTrue(all(t["geometry"]["coordinates"][-1] == [-75.573178, 6.245142]
                            for t in datos["tramos"]["features"]))

    def test_cambio_de_direccion_descarta_la_zona_sugerida(self):
        self.ubicar_direccion()
        self.campo("Dirección").set_value("Calle 43 # 90A-56").run()
        self.verificar_zona(None)
        self.assertTrue(self.boton("Buscar dirección").disabled)
        self.selector("Municipio de la solicitud").set_value("Medellín").run()
        self.buscar({"features": [{
            "attributes": {"direccion": "CL 43 90A-56", "cbml": "12070650001"},
            "geometry": {"x": -75.609056, "y": 6.252597},
        }]})
        self.verificar_zona("Z-MED-13-03")
        self.selector("Municipio de la solicitud").set_value("Envigado").run()
        self.verificar_zona(None)

    def test_datos_del_afiliado_y_direccion_se_guardan_y_el_formulario_se_limpia(self):
        textos = {
            "Nombre": "Persona de prueba", "Documento / ID": "000102-A", "Teléfono": "+57 300 000 0000",
            "Barrio / Urbanización / Punto de referencia": "Barrio Los Colores, Medellín",
            "Dirección": "Calle 44 # 52-165",
        }
        referencia = "Barrio / Urbanización / Punto de referencia"
        self.campo(referencia).set_value(textos[referencia])
        self.ubicar_direccion(textos["Dirección"])
        self.assertTrue(any("Z-MED-10-01" in w.value for w in self.app.success))
        self.assertTrue(any("apunta a otra zona" in w.value for w in self.app.warning))
        for etiqueta in ("Nombre", "Documento / ID", "Teléfono"):
            next(w for w in self.app.text_input if w.label == etiqueta).set_value(textos[etiqueta])
        next(w for w in self.app.number_input if w.label == "Edad (años)").set_value(0)
        self.selector("Prioridad recibida de triaje").set_value("07")
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        sol = self.app.session_state.turno.servicios["SIM-001"]
        self.assertEqual(sol["nombre"], textos["Nombre"])
        self.assertEqual(sol["documento"], "000102-A")
        self.assertEqual(sol["telefono"], textos["Teléfono"])
        self.assertEqual(sol["edad"], 0)
        self.assertEqual(sol["clase"], "07")
        self.assertEqual(sol["referencia"], textos["Barrio / Urbanización / Punto de referencia"])
        for w in self.app.text_input:
            if w.label in textos:
                self.assertEqual(w.value, "")
        self.assertIsNone(self.selector("Prioridad recibida de triaje").value)

    def test_municipios_en_conflicto_bloquean_el_alta(self):
        self.ubicar_direccion()
        self.priorizar()
        self.campo("Dirección").set_value("Calle 43 # 90A-56, Medellín, Bello").run()
        self.verificar_zona(None)
        self.assertTrue(any("menciona municipios distintos" in w.value for w in self.app.warning))
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        self.assertFalse(self.app.session_state.turno.servicios)

    def test_punto_de_tramo_requiere_confirmacion(self):
        self.campo("Dirección").set_value("Carrera 43A # 38 Sur-35, Envigado").run()
        with patch("aura.direcciones.consultar_json", return_value={"candidates": [{
            "address": "Carrera 43A 38 Sur 35, Alcalá, Envigado, Antioquia",
            "attributes": {"Addr_type": "StreetAddress", "City": "Envigado", "Region": "Antioquia"},
            "location": {"x": -75.588958, "y": 6.170249},
        }]}):
            self.boton("Buscar dirección").click().run()
        self.verificar_zona(None)
        confirmar = next(w for w in self.app.checkbox if w.label == "Confirmo el punto aproximado")
        confirmar.set_value(True).run()
        self.verificar_zona("Z-ENV-01")
        self.priorizar()
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        turno = self.app.session_state.turno
        self.assertTrue(turno.servicios["SIM-001"]["ubicacion_aproximada"])
        detalle = instantanea(turno)["capas"]["servicios"]["features"][0]["properties"]
        self.assertIn("Punto aproximado en vía", detalle["precision"])

    def test_leyendas_y_mapa_del_danubio(self):
        self.campo("Dirección").set_value("Calle 43 # 90A-56, Medellín").run()
        with patch("aura.direcciones.consultar_json", return_value={"features": [{
            "attributes": {"direccion": "CL 43 90A-56", "cbml": "12070650001"},
            "geometry": {"x": -75.609056, "y": 6.252597},
        }]}):
            self.boton("Buscar dirección").click().run()
        self.assertTrue(any("Zona para estimar tiempo y costo" in w.value and "371 m" in w.value
                            for w in self.app.success))
        self.assertTrue(any("Comuna de la dirección" in w.value and "La América" in w.value
                            for w in self.app.warning))
        self.priorizar()
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        turno = self.app.session_state.turno
        detalle = instantanea(turno)["capas"]["servicios"]["features"][0]
        self.assertEqual(detalle["properties"]["zona"], "Z-MED-13-03")
        self.assertIn("La América", detalle["properties"]["referencia_territorial"])
        self.assertEqual(detalle["geometry"]["coordinates"], [-75.609056, 6.252597])

    def test_motivo_multiclase_y_prioridad_confirmada(self):
        self.ubicar_direccion()
        self.selector("Motivo de consulta").set_value("Disnea en adulto").run()
        self.assertIsNone(self.selector("Prioridad recibida de triaje").value)
        self.assertTrue(any("01 -" in w.value and "02 -" in w.value and "07 -" in w.value for w in self.app.caption))
        criterio = "Dificultad respiratoria marcada"
        self.selector("Discriminador recibido de triaje").set_value(criterio).run()
        self.assertTrue(any("Prioridad de referencia del ejercicio · 02 -" in w.value for w in self.app.caption))
        self.assertEqual(self.selector("Prioridad recibida de triaje").value, "02")
        self.priorizar("01")
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        sol = self.app.session_state.turno.servicios["SIM-001"]
        self.assertEqual((sol["motivo"], sol["discriminador"], sol["clase"]), ("Disnea en adulto", criterio, "01"))
        self.assertIsNone(self.selector("Motivo de consulta").value)
        self.assertIsNone(self.selector("Prioridad recibida de triaje").value)

    def test_otro_motivo_vacio_y_cambio_de_motivo(self):
        self.ubicar_direccion()
        self.priorizar()
        self.selector("Motivo de consulta").set_value("Otro motivo de consulta").run()
        self.assertIsNone(self.selector("Prioridad recibida de triaje").value)
        self.priorizar("06")
        self.campo("Describe el otro motivo de consulta").set_value("   ").run()
        self.assertTrue(self.boton("Agregar a la cola").disabled)
        self.campo("Describe el otro motivo de consulta").set_value("Caso ficticio de prueba").run()
        self.assertFalse(self.boton("Agregar a la cola").disabled)
        self.boton("Agregar a la cola").click().run()
        self.verificar()
        self.assertEqual(self.app.session_state.turno.servicios["SIM-001"]["motivo"], "Caso ficticio de prueba")

    def test_multiples_coincidencias_requieren_elegir_el_punto(self):
        self.campo("Dirección").set_value("Calle 44 # 52-165, Medellín").run()
        self.buscar({"features": [
            {"attributes": {"direccion": "CL 44 52-165", "cbml": "10100030004"},
             "geometry": {"x": -75.573178, "y": 6.245142}},
            {"attributes": {"direccion": "CL 44 52-165", "cbml": "12070650001"},
             "geometry": {"x": -75.609056, "y": 6.252597}},
        ]})
        self.verificar_zona(None)
        self.selector("Coincidencia de dirección").set_value(1).run()
        self.verificar_zona("Z-MED-13-03")
        self.selector("Coincidencia de dirección").set_value(0).run()
        self.verificar_zona("Z-MED-10-01")

    def test_busqueda_fallida_deja_vacia_la_zona(self):
        self.ubicar_direccion()
        self.buscar({})
        self.verificar_zona(None)
        self.assertTrue(any("No encontramos una coincidencia" in w.value for w in self.app.info))
        with patch("aura.direcciones.consultar_json", side_effect=OSError):
            self.boton("Buscar dirección").click().run()
        self.verificar()
        self.verificar_zona(None)
        self.assertTrue(any("servicio de direcciones no respondió" in w.value for w in self.app.warning))

    def test_replay_manual_conserva_reserva_hasta_liberar(self):
        self.selector("Escenario para practicar").set_value("ESC-04").run()
        self.boton("Cargar escenario").click().run()
        self.verificar()
        self.boton("Confirmar despacho").click().run()
        self.verificar()
        tam = next(m for m in self.app.session_state.turno.flota if m["id"] == "MOV-013")
        self.assertEqual(tam["reserva"]["sol"]["id"], "ESC-04-S01")
        self.assertTrue(tam["compromiso_previo"])
        for _ in range(2):
            self.boton("Siguiente evento").click().run()
            self.verificar()
        self.assertEqual(self.app.session_state.turno.ahora, 22)
        self.assertEqual(tam["asignado_a"], "ESC-04-S01")

    def test_comparador_y_validacion_eta(self):
        self.app.sidebar.radio[0].set_value("Escenarios").run()
        self.verificar()
        self.assertTrue(any(m.value == "56 / 58" for m in self.app.metric))
        self.selector("Escenario").set_value("ESC-04").run()
        self.selector("Comparar AURA con").set_value("Política de cercanía").run()
        self.verificar()
        self.app.sidebar.radio[0].set_value("Validación ETA").run()
        self.verificar()
        self.assertGreaterEqual(len(self.app.dataframe), 2)
