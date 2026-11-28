"""Validación de la elección del despachador en el motor y en la mesa."""

from copy import deepcopy
import unittest

from streamlit.testing.v1 import AppTest

from aura.config import POLITICA_CRITERIOS, RAIZ
from aura.mapa_openfreemap import instantanea
from aura.motor import clave_plan
from aura.turno import Turno
from test_despacho import MundoControlado, T0, predictor_matriz, solicitud, unidad


def turno_controlado(flota, tiempos=None):
    mundo = MundoControlado(tiempos or {("BASE", "DESTINO"): 8})
    return Turno(mundo, predictor_matriz(mundo), T0, flota, politica=POLITICA_CRITERIOS)


def alternativas(turno, sid="SERVICIO"):
    return turno.proponer(sid, incluir_alternativas=True)["alternativas"]


def ids(plan):
    return [a["movil"] for a in plan["asignaciones"]]


class TestEleccionManual(unittest.TestCase):
    def test_elegir_otra_tab_aplica_solo_el_plan_elegido_y_deja_bitacora(self):
        turno = turno_controlado([unidad("TAB-1", "TAB"), unidad("TAB-2", "TAB"), unidad("TAM-1", "TAM")])
        turno.ingresar(solicitud("02"))
        principal = turno.proponer("SERVICIO")
        self.assertEqual(ids(principal), ["TAB-1"])
        otra = next(p for p in alternativas(turno).values() if ids(p) == ["TAB-2"])
        aplicado = turno.confirmar_despacho("SERVICIO", clave_plan(otra))
        self.assertEqual(ids(aplicado), ["TAB-2"])
        self.assertEqual(turno.tramos[0]["viaje_min"], otra["asignaciones"][0]["viaje_min"])
        self.assertEqual([(m["id"], m["asignado_a"]) for m in turno.flota],
                         [("TAB-1", None), ("TAB-2", "SERVICIO"), ("TAM-1", None)])
        self.assertEqual(turno.bitacora[-1]["evento"], "DESPACHO_MANUAL")
        self.assertEqual(turno.bitacora[-1]["movil"], "TAB-2")
        self.assertIn("TAB-1", turno.bitacora[-1]["detalle"])
        with self.assertRaisesRegex(ValueError, "ya no está en la cola"):
            turno.confirmar_despacho("SERVICIO", clave_plan(otra))
        self.assertEqual(len(turno.tramos), 1)

    def test_d05_se_mantiene_como_preferencia_y_aviso(self):
        turno = turno_controlado([unidad("TAB", "TAB"), unidad("TAM", "TAM"), unidad("VMD", "VMD")])
        turno.ingresar(solicitud("02"))
        self.assertEqual(ids(turno.proponer("SERVICIO")), ["TAB"])
        self.assertEqual([ids(p) for p in alternativas(turno).values()], [["TAM"]])
        self.assertTrue(any("D05" in aviso for p in alternativas(turno).values() for aviso in p["advertencias"]))

    def test_incompatibles_fuera_servicio_y_comprometidos_quedan_fuera(self):
        turno = turno_controlado([
            unidad("VMD-1", "VMD"), unidad("VMD-2", "VMD", reserva={"sol": {"id": "YA_RESERVADA"}}),
            unidad("VMD-3", "VMD", estado="FUERA_SERVICIO"), unidad("TAB", "TAB"), unidad("TAM", "TAM"),
            unidad("VMD-4", "VMD", estado="EN_ATENCION", libre_en=20),
        ])
        turno.ingresar(solicitud("06"))
        self.assertEqual(ids(turno.proponer("SERVICIO")), ["VMD-1"])
        self.assertFalse(alternativas(turno))
        for mid in ("VMD-2", "VMD-3", "VMD-4", "TAB", "TAM"):
            with self.subTest(mid=mid), self.assertRaisesRegex(ValueError, "ya no está disponible"):
                turno.confirmar_despacho("SERVICIO", ((mid, "DIRECTA", "ATENCION", "06"),))
        self.assertEqual(turno.cola(), ["SERVICIO"])
        self.assertEqual(len(turno.tramos), 0)

    def test_revalida_alternativa_obsoleta_sin_reservar_ni_despachar_otra(self):
        for estado, reserva in (("FUERA_SERVICIO", None), ("DISPONIBLE", {"sol": {"id": "OTRA"}})):
            with self.subTest(estado=estado, reserva=reserva):
                otra = unidad("B", "TAB")
                turno = turno_controlado([unidad("A", "TAB"), otra])
                turno.ingresar(solicitud("02"))
                clave, = alternativas(turno)
                otra.update(estado=estado, reserva=reserva)
                flota_previa = deepcopy(turno.flota)
                with self.assertRaisesRegex(ValueError, "ya no está disponible"):
                    turno.confirmar_despacho("SERVICIO", clave)
                self.assertEqual(turno.flota, flota_previa)
                self.assertEqual(turno.cola(), ["SERVICIO"])
                self.assertEqual(len(turno.tramos), 0)
                self.assertEqual([e["evento"] for e in turno.bitacora], ["SOLICITUD"])

    def test_respeta_prioridad_y_fifo_al_confirmar(self):
        for clases in (("01", "02"), ("02", "02")):
            with self.subTest(clases=clases):
                turno = turno_controlado([unidad("A", "TAB"), unidad("B", "TAB")])
                turno.ingresar(solicitud(clases[0], id="PRIMERA"))
                turno.ingresar(solicitud(clases[1], id="SEGUNDA"))
                clave, = alternativas(turno, "SEGUNDA")
                with self.assertRaisesRegex(ValueError, "PRIMERA tiene prioridad"):
                    turno.confirmar_despacho("SEGUNDA", clave)
                self.assertEqual(turno.cola(), ["PRIMERA", "SEGUNDA"])
                self.assertFalse(turno.tramos)
                clave_anterior = clave_plan(turno.proponer("SEGUNDA"))
                turno.confirmar_despacho("PRIMERA", clave_plan(turno.proponer("PRIMERA")))
                with self.assertRaisesRegex(ValueError, "ya no está disponible"):
                    turno.confirmar_despacho("SEGUNDA", clave_anterior)

    def test_puede_despachar_la_primera_con_plan_si_una_anterior_espera_traslado(self):
        turno = turno_controlado([unidad("VMD", "VMD")])
        turno.ingresar(solicitud("01", id="TRASLADO", es_traslado_reclasificacion=True))
        turno.ingresar(solicitud("06", id="VISITA"))
        transporte = turno.proponer("TRASLADO")
        self.assertEqual(transporte["estado"], "EN_COLA")
        turno.confirmar_despacho("VISITA", clave_plan(turno.proponer("VISITA")))
        self.assertEqual(turno.cola(), ["TRASLADO"])

    def test_preserva_estabilizacion_y_reserva_de_primera_ambulancia(self):
        primero = unidad("PRIMERA-AMB", "TAB", estado="EN_TRASLADO", libre_en=20, asignado_a="EN-CURSO")
        despues = unidad("SEGUNDA-AMB", "TAM", estado="EN_ATENCION", libre_en=25, asignado_a="EN-CURSO-2")
        turno = turno_controlado([primero, despues, unidad("VMD-1", "VMD", "CERCA"),
                                  unidad("VMD-2", "VMD", "MEDIA"), unidad("VMD-3", "VMD", "LEJOS")],
                                 {("BASE", "DESTINO"): 8, ("CERCA", "DESTINO"): 4,
                                  ("MEDIA", "DESTINO"): 12, ("LEJOS", "DESTINO"): 20})
        turno.ingresar(solicitud("01"))
        self.assertEqual(ids(turno.proponer("SERVICIO")), ["VMD-1", "PRIMERA-AMB"])
        alternativa, = alternativas(turno).values()
        self.assertEqual(ids(alternativa), ["VMD-2", "PRIMERA-AMB"])
        self.assertEqual([a["rol"] for a in alternativa["asignaciones"]],
                         ["PRIMER_RESPONDIENTE_ESTABILIZACION", "ATENCION_Y_TRASLADO"])
        turno.confirmar_despacho("SERVICIO", clave_plan(alternativa))
        self.assertEqual(primero["reserva"]["sol"]["id"], "SERVICIO")
        self.assertEqual(primero["asignado_a"], "EN-CURSO")
        self.assertFalse(despues.get("reserva"))
        self.assertEqual(turno.tramos[0]["movil"], "VMD-2")

    def test_agrega_apoyo_d07_si_se_elige_tab_en_emergencia(self):
        turno = turno_controlado([unidad("TAM", "TAM"), unidad("TAB", "TAB"), unidad("VMD", "VMD")])
        turno.ingresar(solicitud("01"))
        self.assertEqual(ids(turno.proponer("SERVICIO")), ["TAM"])
        alternativa, = alternativas(turno).values()
        self.assertEqual(ids(alternativa), ["TAB", "VMD"])
        self.assertEqual([a["rol"] for a in alternativa["asignaciones"]], ["ATENCION_Y_TRASLADO", "APOYO_MEDICO"])
        turno.confirmar_despacho("SERVICIO", clave_plan(alternativa))
        self.assertEqual([a["movil"] for a in turno.tramos], ["TAB", "VMD"])

    def test_alternativa_de_desvio_devuelve_la_consulta_a_la_cola(self):
        tab = unidad("TAB", "TAB")
        turno = turno_controlado([tab])
        turno.ingresar(solicitud("03", id="CONSULTA"))
        turno.despachar("CONSULTA")
        turno.flota.append(unidad("OTRA", "TAB"))
        turno.ingresar(solicitud("02", id="URGENCIA"))
        desvio = next(p for p in (
            turno.proponer("URGENCIA"), *alternativas(turno, "URGENCIA").values()
        ) if p["asignaciones"][0]["tipo_opcion"] == "DESVIO")
        turno.confirmar_despacho("URGENCIA", clave_plan(desvio))
        self.assertEqual(tab["asignado_a"], "URGENCIA")
        self.assertEqual(turno.cola(), ["CONSULTA"])
        self.assertIn("VUELVE_A_COLA", {e["evento"] for e in turno.bitacora})

    def test_reclasificacion_invalida_plan_de_la_prioridad_anterior(self):
        turno = turno_controlado([unidad("TAB", "TAB"), unidad("VMD", "VMD")])
        turno.ingresar(solicitud("02"))
        clave = clave_plan(turno.proponer("SERVICIO"))
        turno.reclasificar("SERVICIO", "06")
        with self.assertRaisesRegex(ValueError, "ya no está disponible"):
            turno.confirmar_despacho("SERVICIO", clave)
        self.assertEqual(ids(turno.proponer("SERVICIO")), ["VMD"])
        self.assertFalse(turno.tramos)


class TestMesaEleccion(unittest.TestCase):
    def setUp(self):
        self.app = AppTest.from_file(str(RAIZ / "app.py"), default_timeout=40).run()
        self.turno = self.app.session_state.turno
        self.turno.ingresar({
            "id": "SIM-001", "clase": "02", "zona": "Z-MED-10-01", "direccion": "Calle 44 # 52-165",
            "punto_direccion": (6.245142, -75.573178),
        })
        self.app.run()
        self.assertFalse(self.app.exception)

    def elegir_alternativa(self):
        plan = self.turno.proponer("SIM-001", incluir_alternativas=True)
        lista = next(w for w in self.app.selectbox if w.label == "Plan para confirmar")
        self.assertEqual(lista.value, clave_plan(plan))
        self.assertIn("Recomendación de AURA", lista.options[0])
        clave = next(k for k, p in plan["alternativas"].items() if p["asignaciones"][0]["tipo"] == "TAB")
        lista.set_value(clave).run()
        self.assertFalse(self.app.exception)
        self.assertIn(clave[0][0], "".join(w.value for w in self.app.info))
        return clave[0][0]

    def confirmar(self):
        next(w for w in self.app.button if w.label == "Confirmar despacho").click().run()
        self.assertFalse(self.app.exception)

    def test_alternativa_confirmada_usa_su_movil_en_bitacora_y_mapa(self):
        elegido = self.elegir_alternativa()
        self.confirmar()
        self.assertTrue(any(f"Selección manual · {elegido}" in e.value for e in self.app.success))
        self.assertEqual(self.turno.tramos[0]["movil"], elegido)
        self.assertEqual(self.turno.bitacora[-1]["evento"], "DESPACHO_MANUAL")
        tramo, = instantanea(self.turno)["capas"]["tramos"]["features"]
        self.assertEqual(tramo["properties"]["movil"], elegido)
        self.assertEqual(tramo["geometry"]["coordinates"][-1], [-75.573178, 6.245142])

    def test_click_con_una_opcion_desactualizada_muestra_aviso_y_no_despacha(self):
        elegido = self.elegir_alternativa()
        next(m for m in self.turno.flota if m["id"] == elegido)["estado"] = "FUERA_SERVICIO"
        self.confirmar()
        self.assertTrue(any("El plan seleccionado ya no está disponible" in e.value for e in self.app.warning))
        self.assertEqual(self.turno.cola(), ["SIM-001"])
        self.assertFalse(self.turno.tramos)

    def test_cambio_de_selector_y_confirmacion_en_misma_actualizacion(self):
        clave = next(iter(alternativas(self.turno, "SIM-001")))
        next(w for w in self.app.selectbox if w.label == "Plan para confirmar").set_value(clave)
        self.confirmar()
        self.assertTrue(any("La selección cambió" in e.value for e in self.app.warning))
        self.assertFalse(self.turno.tramos)
        self.confirmar()
        self.assertEqual(self.turno.tramos[0]["movil"], clave[0][0])


if __name__ == "__main__":
    unittest.main()
