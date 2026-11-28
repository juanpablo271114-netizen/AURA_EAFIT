"""Pruebas del objetivo de regresión, los cortes y el desempeño en el histórico del reto."""

import unittest

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from aura.config import RAIZ
from aura.datos import Mundo, cargar_servicios, tabla_viajes
from aura.modelo import FEATURES, vector_features
from validacion.eta import (
    AJUSTE, MATRIZ, ML, INICIO_PRUEBA, INICIO_VALIDACION, ajuste_por_tipo_clase, clase_vigente,
    evaluar_al_asignar, evaluar_reproduccion, metricas, particiones_temporales,
    preparar_entradas_al_asignar,
)


class TestMetricasYFechas(unittest.TestCase):
    def test_mae_y_tolerancia_inclusiva(self):
        """MAE y exactitud por tolerancia con errores conocidos."""
        resultado = metricas([10, 10, 10, 10], [7, 10, 15, 16])
        self.assertAlmostEqual(resultado["mae_min"], 3.5)
        self.assertAlmostEqual(resultado["exactitud_3"], 0.50)
        self.assertAlmostEqual(resultado["exactitud_5"], 0.75)
        self.assertAlmostEqual(resultado["exactitud_10"], 1.0)
        self.assertAlmostEqual(resultado["sesgo_min"], 2.0)

    def test_metricas_rechazan_datos_invalidos(self):
        """Las métricas requieren tiempos finitos y pares completos."""
        for reales, predichos in [([], []), ([1, 2], [1]), ([10], [float("nan")])]:
            with self.subTest(reales=reales, predichos=predichos), self.assertRaises(ValueError):
                metricas(reales, predichos)

    def test_clase_vigente_excluye_reclasificaciones_futuras(self):
        """La clasificación a la hora de asignación usa información ya registrada."""
        historial = [
            {"fecha_hora": "2026-04-15 09:00", "secuencia": 1, "codigo": "03"},
            {"fecha_hora": "2026-04-15 09:03", "secuencia": 2, "codigo": "07"},
            {"fecha_hora": "2026-04-15 09:15", "secuencia": 3, "codigo": "02"},
        ]
        self.assertIsNone(clase_vigente(historial, pd.Timestamp("2026-04-15 08:59")))
        self.assertEqual(clase_vigente(historial, pd.Timestamp("2026-04-15 09:03")), "07")
        self.assertEqual(clase_vigente(historial, pd.Timestamp("2026-04-15 09:05")), "07")

    def test_corte_no_usa_llegadas_aun_desconocidas(self):
        """Una llegada posterior al corte queda fuera del ajuste correspondiente."""
        datos = pd.DataFrame({
            "asignacion": pd.to_datetime(["2026-04-08 23:20", "2026-04-08 23:50",
                                          "2026-04-15 23:52", "2026-04-16 00:00"]),
            "llegada": pd.to_datetime(["2026-04-08 23:30", "2026-04-09 00:15",
                                       "2026-04-16 00:01", "2026-04-16 00:20"]),
        })
        grupos = particiones_temporales(datos)
        self.assertEqual(list(grupos["entrenamiento"].index), [0])
        self.assertEqual(list(grupos["reajuste"].index), [0, 1])
        self.assertEqual(list(grupos["prueba"].index), [3])

    def test_ajuste_conserva_orden_de_filas_filtradas(self):
        """La corrección agrupa residuos por móvil y clase después de filtrar filas."""
        datos = pd.DataFrame({"viaje_real_min": [11, 27, 32], "tipo_movil": ["TAB", "VMD", "TAB"],
                             "clase": ["02", "03", "02"]}, index=[4, 10, 11])
        x = pd.DataFrame({"eta_matriz": [10, 30, 27]})
        self.assertEqual(ajuste_por_tipo_clase(x, datos), {("TAB", "02"): 3.0, ("VMD", "03"): -3.0})


class TestEntrenamientoEnHistorico(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mundo = Mundo()
        servicios = cargar_servicios()
        cls.viajes = preparar_entradas_al_asignar(tabla_viajes(cls.mundo, servicios), servicios)
        with threadpool_limits(limits=2):
            cls.replica, _ = evaluar_reproduccion(cls.mundo, cls.viajes)
            cls.resultados, cls.segmentos, cls.curva, cls.protocolo = evaluar_al_asignar(cls.mundo, cls.viajes)

    def test_rutas_y_vector_entrada(self):
        """Los pares de zonas están cubiertos y el vector cambia con el tráfico de la hora."""
        zonas = list(self.mundo.zonas.id_zona)
        self.assertSetEqual(set(self.mundo.tiempo_valle), {(o, d) for o in zonas for d in zonas})
        origen, destino = zonas[:2]
        valle = vector_features(self.mundo, origen, destino, "TAB", "02", pd.Timestamp("2026-04-15 03:00"))
        pico = vector_features(self.mundo, origen, destino, "TAB", "02", pd.Timestamp("2026-04-15 18:00"))
        self.assertEqual(len(valle), len(FEATURES))
        self.assertTrue(np.isfinite([valle, pico]).all())
        self.assertGreater(pico[FEATURES.index("eta_matriz")], valle[FEATURES.index("eta_matriz")])

    def test_limpieza_y_separacion_cronologica(self):
        """El histórico tiene etiquetas positivas y ningún servicio se repite en los cortes."""
        self.assertTrue(self.viajes.id_servicio.is_unique)
        self.assertTrue((self.viajes.viaje_real_min > 0).all())
        self.assertTrue(self.viajes.clase_al_asignar.notna().all())
        coherentes = self.viajes.loc[~self.viajes.atipico]
        self.assertTrue((coherentes.liberacion >= coherentes.llegada).all())
        g = particiones_temporales(coherentes)
        ids = [set(g[k].id_servicio) for k in ("entrenamiento", "validacion", "prueba")]
        self.assertFalse((ids[0] & ids[1]) | (ids[1] & ids[2]) | (ids[0] & ids[2]))
        self.assertLess(g["entrenamiento"].llegada.max(), INICIO_VALIDACION)
        self.assertLess(g["reajuste"].llegada.max(), INICIO_PRUEBA)
        self.assertGreaterEqual(g["prueba"].asignacion.min(), INICIO_PRUEBA)

    def test_replica_mae_del_equipo(self):
        """Las referencias coinciden al redondear y la réplica HGB difiere menos de 0,02 min."""
        prueba = [fila for fila in self.replica if fila["muestra"] == "Sin atípicos"]
        publicado = pd.read_csv(RAIZ / "pruebas" / "datos" / "resultados_modelo_equipo.csv").error_medio_min.tolist()
        self.assertEqual([r["modelo"] for r in prueba], [MATRIZ, AJUSTE, ML])
        self.assertEqual([round(r["mae_min"], 2) for r in prueba[:2]], publicado[:2])
        self.assertAlmostEqual(prueba[2]["mae_min"], publicado[2], delta=0.02)

    def test_validacion_selecciona_iteracion_con_menor_mae(self):
        """La iteración se elige con 300 mediciones de validación antes de consultar la prueba."""
        self.assertEqual(self.curva.iteracion.tolist(), list(range(1, 301)))
        self.assertTrue(np.isfinite(self.curva.to_numpy()).all())
        optimo = self.protocolo["punto_seleccionado"]
        self.assertEqual(optimo["mae_validacion_min"], self.curva.mae_validacion_min.min())
        self.assertLess(optimo["mae_validacion_min"], self.curva.iloc[0].mae_validacion_min)

    def test_hgb_supera_las_referencias_en_muestra_limpia(self):
        """En este histórico, HGB mejora el MAE y la exactitud ±5 de las dos referencias."""
        limpio = {r["modelo"]: r for r in self.resultados if r["muestra"] == "Sin atípicos"}
        bruto = next(r for r in self.resultados if r["muestra"] == "Con atípicos" and r["modelo"] == ML)
        for comparador in (MATRIZ, AJUSTE):
            self.assertLess(limpio[ML]["mae_min"], limpio[comparador]["mae_min"])
            self.assertGreater(limpio[ML]["exactitud_5"], limpio[comparador]["exactitud_5"])
        self.assertGreater(bruto["n"], limpio[ML]["n"])
        self.assertGreater(bruto["mae_min"], limpio[ML]["mae_min"])


if __name__ == "__main__":
    unittest.main()
