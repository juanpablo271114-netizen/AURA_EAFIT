"""Regresiones de las mejoras operativas derivadas de la auditoría."""

from datetime import date
import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from aura import motor, simulador
from aura.calendario import festivos_colombia
from aura.config import POLITICA_CRITERIOS, RAIZ
from aura.datos import Mundo
from aura.indicadores import indicadores
from aura.mapa_openfreemap import instantanea
from aura.perfil import PerfilOperacion, ROLES_TRASLADO
from aura.turno import Turno

from test_despacho import MundoControlado, T0, predictor_matriz, solicitud, unidad


class TestOperacionAuditada(unittest.TestCase):
    def turno(self, flota, tiempos=None, hist=None, matriz_historica=False):
        mundo = MundoControlado(tiempos or {("BASE", "DESTINO"): 8.0})
        predictor = predictor_matriz(mundo)
        if matriz_historica:
            predictor.perfil = PerfilOperacion(fases={
                "VMD|*|ATENCION": {"sitio": 20, "traslado": 0, "retencion": 0},
                "VMD|*|PRIMER_RESPONDIENTE_ESTABILIZACION": {"sitio": 20, "traslado": 0, "retencion": 0},
                "TAB|*|ATENCION_Y_TRASLADO": {"sitio": 12, "traslado": 6, "retencion": 10},
                "TAB|*|TRASLADO": {"sitio": 4, "traslado": 6, "retencion": 10},
                "TAB|*|ATENCION": {"sitio": 15, "traslado": 0, "retencion": 0},
            })
        return Turno(mundo, predictor, T0, flota, hist, POLITICA_CRITERIOS)

    def test_historial_y_costo_distinto_aun_permiten_balancear_mismo_tipo(self):
        hist = pd.DataFrame({
            "id_movil": ["A", "A", "B", "B"],
            "asignacion": [T0 - pd.Timedelta(minutes=480), T0 - pd.Timedelta(minutes=1),
                           T0 - pd.Timedelta(minutes=481), T0 + pd.Timedelta(minutes=1)],
        })
        a = unidad("A", "VMD", "CERCA", costo_km=1000)
        b = unidad("B", "VMD", "MEDIA", costo_km=1500)
        turno = self.turno([a, b], {("CERCA", "DESTINO"): 8, ("MEDIA", "DESTINO"): 9}, hist)
        turno.ingresar(solicitud("03"))
        plan = turno.proponer("SERVICIO")
        self.assertEqual((a["carga"], b["carga"]), (2, 0))
        self.assertEqual(plan["asignaciones"][0]["movil"], "B")
        turno.avanzar(480, automatico=False)
        self.assertEqual((a["carga"], b["carga"]), (0, 0))
        self.assertEqual(turno.proponer("SERVICIO")["asignaciones"][0]["movil"], "A")

    def test_vmd_es_elegible_para_posible_y_ambulancia_para_confirmado_07(self):
        flota = [unidad("A", "TAB"), unidad("V", "VMD")]
        turno = self.turno(flota)
        turno.ingresar(solicitud("07", id="POSIBLE", motivo="Caídas", posible_traslado=True))
        turno.ingresar(solicitud("07", id="CONFIRMADO", traslado_confirmado=True))
        self.assertEqual({p["tipo"] for p in turno.proponer("POSIBLE")["ranking"]}, {"VMD", "TAB"})
        plan = turno.proponer("CONFIRMADO")
        self.assertEqual([(a["movil"], a["rol"]) for a in plan["asignaciones"]], [("A", "ATENCION_Y_TRASLADO")])
        self.assertEqual({p["tipo"] for p in plan["ranking"]}, {"TAB"})

    def test_traslado_06_espera_revision_y_no_se_cierra_por_telefono(self):
        turno = self.turno([unidad("A", "TAB"), unidad("V", "VMD")])
        turno.ingresar(solicitud("06", traslado_confirmado=True))
        plan = turno.despachar("SERVICIO")
        self.assertEqual(plan["estado"], "EN_COLA")
        self.assertIn("revise la prioridad", plan["advertencias"][0])
        with self.assertRaisesRegex(ValueError, "traslado confirmado"):
            turno.resolver_telefono("SERVICIO")
        turno.reclasificar("SERVICIO", "07")
        self.assertEqual(turno.despachar("SERVICIO")["asignaciones"][0]["movil"], "A")

    def test_bloquea_saltear_prioridad_y_llegada_tambien_en_despachar(self):
        turno = self.turno([unidad("A", "VMD"), unidad("B", "VMD")])
        turno.ingresar(solicitud("03", id="PRIMERA"))
        turno.ingresar(solicitud("03", id="SEGUNDA"))
        with self.assertRaisesRegex(ValueError, "PRIMERA tiene prioridad"):
            turno.despachar("SEGUNDA")
        self.assertEqual(turno.cola(), ["PRIMERA", "SEGUNDA"])
        turno.avanzar(0)
        self.assertEqual([t["solicitud"] for t in turno.tramos], ["PRIMERA", "SEGUNDA"])

    def test_reclasificacion_en_ruta_libera_incompatible_y_reabre_cola(self):
        tab = unidad("A", "TAB")
        turno = self.turno([tab], matriz_historica=True)
        turno.ingresar(solicitud("02"))
        turno.despachar("SERVICIO")
        turno.avanzar(2, automatico=False)
        turno.reclasificar("SERVICIO", "06")
        self.assertEqual(tab["estado"], "DISPONIBLE")
        self.assertEqual(turno.cola(), ["SERVICIO"])
        self.assertEqual(turno.tramos[0]["causa_fin"], "RECLASIFICACION")
        self.assertIn("incompatible", turno.servicios["SERVICIO"]["avisos_reclasificacion"][0])
        self.assertIn("REVISAR_MOVIL_RECLASIFICADA", {e["evento"] for e in turno.bitacora})

    def test_reclasificacion_en_sitio_confirma_ambulancia_y_conserva_vmd_hasta_relevo(self):
        vmd, tab = unidad("V", "VMD"), unidad("A", "TAB")
        turno = self.turno([vmd, tab], matriz_historica=True)
        turno.ingresar(solicitud("03"))
        turno.despachar("SERVICIO")
        turno.avanzar(8, automatico=False)
        turno.reclasificar("SERVICIO", "07", en_sitio=True, requiere_traslado=True)
        self.assertEqual(vmd["estado"], "EN_ATENCION")
        self.assertNotIn(vmd, turno.moviles_para_liberar())
        self.assertEqual(turno.cola(), ["SERVICIO"])
        plan = turno.despachar("SERVICIO")
        self.assertEqual([(a["movil"], a["rol"]) for a in plan["asignaciones"]], [("A", "TRASLADO")])
        turno.avanzar(plan["asignaciones"][0]["llegada_en"], automatico=False)
        self.assertEqual(vmd["estado"], "DISPONIBLE")
        self.assertEqual(tab["asignado_a"], "SERVICIO")

    def test_ambulancia_en_atencion_puede_adoptar_traslado_confirmado(self):
        tab = unidad("A", "TAB")
        turno = self.turno([tab], matriz_historica=True)
        turno.ingresar(solicitud("02"))
        a = turno.despachar("SERVICIO")["asignaciones"][0]
        self.assertEqual(a["rol"], "ATENCION")
        turno.avanzar(a["llegada_en"], automatico=False)
        turno.reclasificar("SERVICIO", "02", en_sitio=True, requiere_traslado=True)
        self.assertEqual(tab["tramo"]["llegada_en"], a["llegada_en"])
        self.assertIn(tab["tramo"]["rol"], ROLES_TRASLADO)
        self.assertFalse(turno.cola())
        turno.reclasificar("SERVICIO", "02", en_sitio=True, requiere_traslado=False)
        self.assertEqual(tab["tramo"]["rol"], "ATENCION")
        self.assertEqual(tab["tramo"]["km_traslado"], 0)

    def test_desvio_conserva_punto_de_salida_hacia_nueva_direccion(self):
        mundo = Mundo()
        predictor = predictor_matriz(mundo)
        zona_inicial = "Z-MED-10-01"
        zona_destino = "Z-MED-10-02"
        tab = next(m for m in motor.crear_flota_base(mundo) if m["tipo"] == "TAB")
        tab["zona"] = zona_destino
        turno = Turno(mundo, predictor, "2026-04-20 08:00", [tab], politica=POLITICA_CRITERIOS)
        turno.ingresar({"id": "PREVIA", "clase": "03", "zona": zona_inicial,
                        "punto_direccion": (6.245142, -75.573178)})
        a = turno.despachar("PREVIA")["asignaciones"][0]
        self.assertEqual(a["tipo_opcion"], "DIRECTA")
        turno.avanzar((a["salida_en"] + a["llegada_en"]) / 2, automatico=False)
        punto = motor.punto_en_ruta(tab, turno.ahora, mundo)
        turno.ingresar({"id": "URGENCIA", "clase": "02", "zona": zona_destino})
        plan = turno.proponer("URGENCIA")
        seleccion = instantanea(turno, seleccion="URGENCIA", plan=plan)["capas"]["recomendacion"]["features"][0]
        self.assertEqual(plan["asignaciones"][0]["tipo_opcion"], "DESVIO")
        self.assertEqual(plan["asignaciones"][0]["punto_salida"], punto)
        self.assertEqual(seleccion["geometry"]["coordinates"][0], list(reversed(punto)))
        turno.despachar("URGENCIA")
        tramo = instantanea(turno)["capas"]["tramos"]["features"][0]
        self.assertEqual(tramo["properties"]["origen_vial"], list(reversed(punto)))
        self.assertEqual(tramo["geometry"]["coordinates"][-1], list(reversed(mundo.coordenadas[zona_destino])))


class TestCalendarioAuditado(unittest.TestCase):
    def test_festivos_fijos_trasladados_y_semana_santa(self):
        dias = festivos_colombia(2026)
        for esperado in (date(2026, 3, 23), date(2026, 4, 2), date(2026, 4, 3),
                         date(2026, 5, 1), date(2026, 5, 18), date(2026, 6, 8), date(2026, 6, 15)):
            self.assertIn(esperado, dias)
        self.assertNotIn(date(2026, 3, 19), dias)
        fecha = pd.Timestamp("2026-05-01 07:00")
        self.assertEqual(Mundo().factor(fecha), 1)
        self.assertEqual(Mundo(usar_festivos=False).factor(fecha), 1.65)


class TestMedicionAuditada(unittest.TestCase):
    def test_datos_fuente_y_denominadores_comparables(self):
        mundo = Mundo()
        salida = simulador.evaluar_escenarios(mundo, predictor_matriz(mundo), None, politica=POLITICA_CRITERIOS)
        kpis, grupos = indicadores(salida)
        general = kpis.loc[kpis.grupo.eq("Total")].set_index("politica")
        self.assertEqual(general.loc["AURA", "minutos_flota"], general.loc["Cercanía", "minutos_flota"])
        self.assertTrue(pd.isna(general.loc["Despachador", "utilizacion_pct"]))
        self.assertEqual(list(general.cancelaciones_fuente), [2, 2, 2])
        self.assertEqual(list(general.solicitudes_fuente), [58, 58, 58])
        self.assertEqual(list(general.reclasificaciones_fuente), [3, 3, 3])
        self.assertTrue(grupos.loc[grupos.media_servicios.eq(0), "cv_carga"].isna().all())
        self.assertTrue(general.servicios_km_estimable.le(general.servicios_con_movil).all())
        self.assertTrue(general.servicios_costo_estimable.le(general.servicios_con_movil).all())


class TestFormularioAuditado(unittest.TestCase):
    def test_alerta_de_edad_traslado_confirmado_y_reclasificacion_en_la_mesa(self):
        app = AppTest.from_file(str(RAIZ / "app.py"), default_timeout=40).run()
        campo = lambda ws, etiqueta: next(w for w in ws if w.label == etiqueta)
        campo(app.text_input, "Dirección").set_value("Calle 44 # 52-165, Medellín").run()
        with patch("aura.direcciones.consultar_json", return_value={"features": [{
            "attributes": {"direccion": "CL 44 52-165", "cbml": "10100030004"},
            "geometry": {"x": -75.573178, "y": 6.245142},
        }]}):
            campo(app.button, "Buscar dirección").click().run()
        campo(app.number_input, "Edad (años)").set_value(76).run()
        campo(app.selectbox, "Prioridad recibida de triaje").set_value("06").run()
        self.assertTrue(any("Informa estos factores a triaje" in w.value for w in app.warning))
        campo(app.selectbox, "Estado del traslado").set_value("Confirmado").run()
        campo(app.button, "Agregar a la cola").click().run()
        turno = app.session_state.turno
        sol = turno.servicios["SIM-001"]
        self.assertTrue(sol["traslado_confirmado"])
        self.assertEqual(len(sol["modificadores_triaje"]), 1)
        self.assertTrue(campo(app.button, "Registrar orientación telefónica").disabled)
        campo(app.selectbox, "Nueva prioridad").set_value("07").run()
        campo(app.button, "Registrar reclasificación").click().run()
        self.assertEqual(sol["clase"], "07")
        self.assertTrue(sol["traslado_confirmado"])
        self.assertTrue(all(p["tipo"] in motor.AMBULANCIAS for p in turno.proponer("SIM-001")["ranking"]))
        self.assertFalse(app.exception)
