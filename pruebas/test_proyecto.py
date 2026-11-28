"""Regresión del entrenamiento nuevo y del replay sobre los archivos del reto."""

import unittest

import pandas as pd

from aura import motor, simulador
from aura.config import HORAS_CARGA, PRIORIDAD
from aura.datos import Mundo, cargar_servicios, historial_asignaciones, tabla_tramos
from aura.entrenamiento import CORTE_PRUEBA, CORTE_VALIDACION, particionar
from aura.modelo import PredictorETA
from aura.turno import Turno


class TestProyecto(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mundo = Mundo()
        cls.predictor = PredictorETA(cls.mundo)
        cls.servicios = cargar_servicios()
        cls.hist = historial_asignaciones(cls.servicios)
        cls.hojas = simulador.cargar_escenarios()
        cls.salida = simulador.evaluar_escenarios(cls.mundo, cls.predictor, cls.hist)

    def test_agrupa_tramos_y_corta_por_disponibilidad_de_etiqueta(self):
        datos = tabla_tramos(self.mundo, self.servicios)
        grupos = particionar(datos)
        train, val, test = [grupos[k] for k in ("entrenamiento", "validacion", "prueba")]
        self.assertTrue(train.llegada.lt(CORTE_VALIDACION).all())
        self.assertTrue(val.llegada.lt(CORTE_PRUEBA).all())
        self.assertTrue(set(train.id_servicio).isdisjoint(val.id_servicio))
        self.assertTrue(set(grupos["reajuste"].id_servicio).isdisjoint(test.id_servicio))
        self.assertGreater(test.orden.gt(1).sum(), 0)
        self.assertTrue(test.cronologia_valida.all())

    def test_hibrido_predice_con_el_artefacto_empaquetado(self):
        predictor = self.predictor
        self.assertEqual(set(predictor.paquete["metodo_por_clase"]), set(PRIORIDAD))
        self.assertEqual(predictor.modo, "ETA híbrido validado")
        zonas = list(self.mundo.nombre_zona)[:2]
        for clase in PRIORIDAD:
            tiempo = predictor.predecir(*zonas, "TAB", clase, pd.Timestamp("2026-04-20 08:00"))
            self.assertGreater(tiempo, 0)

    def test_eventos_y_referencias_completos(self):
        solicitudes = self.salida["solicitudes"]
        self.assertEqual(solicitudes.solicitud.nunique(), 58)
        self.assertEqual(solicitudes.escenario.nunique(), 14)
        self.assertEqual(solicitudes.desp_movil_asignada.notna().sum(), 57)
        self.assertEqual(len(self.salida["tramos"].query("politica == 'despachador'")), 64)
        for politica in ["aura", "cercania"]:
            eventos = self.salida["eventos"].query("politica == @politica and evento == 'EVENTO_FUENTE'")
            self.assertEqual(len(eventos), len(self.hojas["eventos"]))
        cancelada = solicitudes.set_index("solicitud").loc["ESC-14-S01"]
        self.assertTrue(cancelada.tiene_referencia)
        self.assertTrue(pd.isna(cancelada.desp_tr_min))

    def test_liberaciones_iniciales_y_reserva_real(self):
        estado = self.hojas["estado"]
        for escenario, inicial in estado.groupby("id_escenario"):
            por_id = {m["id"]: m for m in simulador.flota_de_escenario(self.mundo, inicial)}
            for r in inicial.loc[inicial.min_para_liberarse.gt(0)].itertuples(index=False):
                self.assertEqual(por_id[r.id_movil]["libre_en"], r.min_para_liberarse)
        turno = simulador.iniciar_escenario(self.mundo, self.predictor, self.hist, self.hojas, "ESC-04")
        turno.avanzar(0)
        tam = next(m for m in turno.flota if m["id"] == "MOV-013")
        self.assertTrue(tam["compromiso_previo"])
        self.assertEqual(tam["reserva"]["sol"]["id"], "ESC-04-S01")
        turno.avanzar(21)
        self.assertEqual(tam["estado"], "EN_ATENCION")
        turno.avanzar(22)
        self.assertEqual(tam["asignado_a"], "ESC-04-S01")
        self.assertEqual(tam["tramo"]["activacion_en"], 22)
        self.assertGreater(tam["tramo"]["salida_en"], 22)

    def test_no_hay_solapamiento_de_tramos_y_traslado_usa_ambulancia(self):
        salida = self.salida["tramos"].query("politica != 'despachador'")
        self.assertFalse((salida.tipo.eq("VMD") & salida.rol.isin(motor.ROLES_TRASLADO)).any())
        for _, g in salida.groupby(["escenario", "politica", "movil"]):
            g = g.sort_values("activacion_en")
            previo = g.fin_en.shift().dropna()
            self.assertTrue(g.activacion_en.loc[previo.index].ge(previo - 1e-7).all())
        self.assertTrue(self.salida["flota"].utilizacion.between(0, 1).all())

    def test_carga_vence_y_fifo_de_prioridad_igual(self):
        t0 = pd.Timestamp("2026-04-20 10:00")
        mid = self.mundo.moviles.iloc[0].id_movil
        hist = pd.DataFrame({"id_movil": [mid, mid, mid], "asignacion": [
            t0 - pd.Timedelta(hours=HORAS_CARGA), t0 - pd.Timedelta(minutes=10), t0,
        ]})
        flota = motor.crear_flota_base(self.mundo)
        turno = Turno(self.mundo, self.predictor, t0, flota, hist)
        zona = next(iter(self.mundo.nombre_zona))
        self.assertEqual(flota[0]["carga"], 2)
        for sid, clase in [("Z", "03"), ("U", "01"), ("A", "03")]:
            turno.ingresar({"id": sid, "clase": clase, "zona": zona})
        self.assertEqual(turno.cola(), ["U", "Z", "A"])
        turno.avanzar(1, automatico=False)
        self.assertEqual(flota[0]["carga"], 1)
