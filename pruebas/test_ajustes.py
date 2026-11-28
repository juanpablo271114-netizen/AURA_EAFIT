"""Pruebas de geocodificación, decisiones y ocupación sin tiempos fijos."""

import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aura import motor
from aura.config import POLITICA_CRITERIOS
from aura.datos import Mundo
from aura.direcciones import ESRI, GEOMEDELLIN, UbicadorDirecciones, distancia_geografica_m, nomenclatura
from aura.turno import Turno


class TestDirecciones(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geo = UbicadorDirecciones(Mundo())

    def test_barrio_sugiere_tres_zonas_y_codigo_una(self):
        comunal = ["Z-MED-11-01", "Z-MED-11-02", "Z-MED-11-03"]
        self.assertEqual(self.geo.por_texto("Barrio Los Colores, Medellin"), comunal)
        self.assertEqual(self.geo.por_texto("Z-MED-11-03"), [comunal[-1]])
        self.assertEqual(self.geo.por_texto("Calle 12 # 13-14", "Medellín"), [])
        self.assertEqual(self.geo.por_texto("Santa Elena, Medellín"), [])

    def test_normaliza_nomenclatura_y_municipio(self):
        texto = "Cra. 43 A # 38 Sur - 35 Envigado"
        self.assertEqual(nomenclatura(texto), ("CR", "43A", "38 SUR", "35"))
        self.assertEqual(self.geo.municipio_en(texto), "Envigado")
        self.assertEqual(self.geo.por_texto("Cl. 44 # 52-165 Barrio La Candelaria Medellín"),
                         ["Z-MED-10-01", "Z-MED-10-02", "Z-MED-10-03"])

    def test_prioriza_el_centroide_mas_cercano_y_conserva_la_referencia_territorial(self):
        with patch("aura.direcciones.consultar_json", return_value={"features": [
            {"attributes": {"cbml": "11000000000", "direccion": "CL 44 52-165"},
             "geometry": {"x": -75.573178, "y": 6.245142}},
        ]}) as consulta:
            resultados = self.geo.buscar("Calle 44 # 52-165, Medellín", "Medellín")
        self.assertEqual(consulta.call_args.args[0], GEOMEDELLIN)
        self.assertEqual(consulta.call_args.args[1]["where"], "direccion = 'CL 44 52-165'")
        self.assertEqual(len(resultados), 1)
        self.assertEqual(resultados[0].zona, "Z-MED-10-01")
        self.assertEqual(resultados[0].zona_territorial, "Z-MED-11-03")
        self.assertAlmostEqual(resultados[0].distancia_m, 870.7, places=1)

    def test_calcula_cercania_geografica_en_los_62_centroides(self):
        for zona, punto in self.geo.coordenadas.items():
            resultado = self.geo.desde_coordenadas(*punto)
            self.assertEqual(resultado.zona, zona)
            self.assertEqual(resultado.distancia_m, 0.0)
        self.assertAlmostEqual(distancia_geografica_m((0, 0), (0, 1)), 111195.1, places=1)
        for latlon in ((-75.6, 6.2), (6.2, 75.6), ("sin dato", -75.6), (math.inf, -75.6)):
            with self.assertRaises(ValueError):
                self.geo.desde_coordenadas(*latlon)

    def test_rechaza_aproximaciones_con_distinta_numeracion_o_ciudad(self):
        candidata = {"address": "Carrera 43A 38 Sur 35, Alcalá, Envigado, Antioquia",
                     "location": {"x": -75.588958, "y": 6.170249},
                     "attributes": {"Addr_type": "StreetAddress", "City": "Envigado", "Region": "Antioquia"}}
        otra_placa = {**candidata, "address": "Carrera 43A 38B Sur 35, Envigado"}
        otro_municipio = {**candidata, "attributes": {**candidata["attributes"], "City": "Medellín"}}
        with patch("aura.direcciones.consultar_json", return_value={"candidates": [
            otra_placa, otro_municipio, candidata,
        ]}) as consulta:
            resultados = self.geo.buscar("Carrera 43A # 38 Sur - 35", "Envigado")
        self.assertEqual(consulta.call_args.args[0], ESRI)
        self.assertEqual([c.zona for c in resultados], ["Z-ENV-01"])
        self.assertIn("tramo de vía", resultados[0].fuente)

    def test_direccion_fuera_de_comunas_del_reto(self):
        with patch("aura.direcciones.consultar_json", return_value={"features": [{
            "attributes": {"cbml": "80002610001", "direccion": "CL 51 SUR 62E-16"},
            "geometry": {"x": -75.644833, "y": 6.176359},
        }]}) as consulta:
            self.assertEqual(self.geo.buscar("CL 51 SUR 62E-16", "Medellín"), [])
        consulta.assert_called_once()


class TestCriterios(unittest.TestCase):
    def test_desempate_cercano_considera_cobertura_costo_y_carga(self):
        base = {"zona": "Z", "tipo": "TAB", "cumple": True, "regla_compat": "PREFERIDA",
                "zonas_descubiertas": 0, "carga": 0, "costo_llegada": 12500, "llegada_en": 10}
        cobertura = {**base, "movil": "A", "zonas_descubiertas": 1, "costo_llegada": 9900}
        costo = {**base, "movil": "B", "carga": 2, "llegada_en": 11}
        carga = {**costo, "movil": "C", "carga": 1}
        tardia = {**base, "movil": "D", "llegada_en": 14, "costo_llegada": 5000}
        self.assertEqual(motor._elegir_por_criterios([cobertura, costo, carga, tardia])["movil"], "C")

    def test_solicitudes_simultaneas_esperan_liberacion_reportada(self):
        mundo = Mundo()
        flota = motor.crear_flota_base(mundo)
        movil = next(m for m in flota if m["tipo"] == "VMD" and m["estado"] == "DISPONIBLE")
        predictor = SimpleNamespace(predecir=lambda o, d, tipo, clase, ts: 6)
        turno = Turno(mundo, predictor, "2026-04-20 08:00", [movil], politica=POLITICA_CRITERIOS)
        for sid in ("S1", "S2"):
            turno.ingresar({"id": sid, "clase": "06", "zona": "Z-MED-10-01"})
        turno.avanzar(60)
        self.assertEqual(turno.cola(), ["S2"])
        self.assertEqual(movil["asignado_a"], "S1")
        self.assertTrue(math.isinf(movil["libre_en"]))
        self.assertEqual(motor.consumo(turno.tramos[0]), (None, None))
        turno.registrar_liberacion(movil["id"])
        turno.avanzar(turno.ahora)
        self.assertEqual(movil["asignado_a"], "S2")
        self.assertEqual(turno.tramos[0]["fin_en"], turno.tramos[1]["activacion_en"])
        self.assertTrue(math.isfinite(motor.consumo(turno.tramos[0])[1]))
