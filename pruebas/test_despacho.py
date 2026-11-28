"""Pruebas de aceptación sobre las reglas y el simulador incluidos por el equipo."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from aura import motor, simulador
from aura.datos import Mundo
from aura.turno import Turno


T0 = pd.Timestamp("2026-04-14 17:55")


class MundoControlado:
    def __init__(self, tiempos, zonas_alta=()):
        self.tiempos = tiempos
        self.zonas_alta = zonas_alta
        self.nombre_zona = {"DESTINO": "Destino"}

    def eta_matriz(self, origen, destino, ts):
        return self.tiempos.get((origen, destino), 40.0)

    def km(self, origen, destino):
        return 1.0


def predictor_matriz(mundo):
    return SimpleNamespace(predecir=lambda o, d, tipo, clase, ts: mundo.eta_matriz(o, d, ts))


def unidad(id_movil, tipo, zona="BASE", **cambios):
    m = {
        "id": id_movil, "tipo": tipo, "zona": zona, "zona_base": zona, "estado": "DISPONIBLE",
        "libre_en": 0.0, "llegada_en": 0.0, "costo_km": 5000.0, "costo_hora": 60000.0,
        "asignado_a": None, "clase_asignada": None, "sol": None, "carga": 0,
    }
    m.update(cambios)
    return m


def solicitud(clase, **cambios):
    sol = {"id": "SERVICIO", "clase": clase, "zona": "DESTINO", "llegada": 0}
    sol.update(cambios)
    return sol


class TestMotor(unittest.TestCase):
    def recomendar(self, sol, flota, mundo, ahora=0):
        return motor.recomendar(sol, flota, ahora, T0, mundo, predictor_matriz(mundo))

    def test_r02_urgencia_recibe_opcion_directa_si_hay_tab_disponible(self):
        """R02. Una urgencia con TAB disponible puede despacharse de inmediato."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8})
        plan = self.recomendar(solicitud("02"), [unidad("A", "TAB")], mundo)
        self.assertEqual(plan["estado"], "ASIGNAR")
        self.assertEqual(plan["asignaciones"][0]["tipo_opcion"], "DIRECTA")

    def test_r03_traslado_exige_ambulancia(self):
        """R03. El traslado tras reclasificar admite ambulancia y excluye la VMD."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8})
        sol = solicitud("01", es_traslado_reclasificacion=True)
        vmd = unidad("A", "VMD")
        tab = unidad("B", "TAB")
        self.assertEqual(self.recomendar(sol, [vmd], mundo)["estado"], "EN_COLA")
        asignaciones = self.recomendar(sol, [vmd, tab], mundo)["asignaciones"]
        self.assertEqual([(a["movil"], a["rol"]) for a in asignaciones], [("B", "TRASLADO")])

    def test_r04_umbral_de_12_con_ambulancia_libre_lejana(self):
        """R04. Con ambulancia libre y tardía, la VMD debe adelantarla al menos 12 min."""
        flota = [unidad("A", "TAM", "LEJOS"), unidad("B", "VMD", "CERCA")]
        for eta_amb, esperado in [(22.9, "A"), (23.0, "B")]:
            with self.subTest(eta_amb=eta_amb):
                mundo = MundoControlado({("LEJOS", "DESTINO"): eta_amb, ("CERCA", "DESTINO"): 11.0})
                plan = self.recomendar(solicitud("01"), flota, mundo)
                self.assertEqual(plan["asignaciones"][0]["movil"], esperado)

    def test_r04_estabiliza_y_preasigna_si_hay_ventaja(self):
        """R04. La VMD estabiliza y se preasigna ambulancia si la ventaja es superior a 12 min."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8.0})
        flota = [
            unidad("A", "TAM", estado="EN_TRASLADO", libre_en=30),
            unidad("B", "VMD"),
        ]
        plan = self.recomendar(solicitud("01"), flota, mundo)
        self.assertEqual(
            [(a["movil"], a["rol"], a["tipo_opcion"]) for a in plan["asignaciones"]],
            [("B", "PRIMER_RESPONDIENTE_ESTABILIZACION", "DIRECTA"),
             ("A", "ATENCION_Y_TRASLADO", "PREASIGNACION")],
        )

    def test_r04_ocupacion_no_elimina_umbral(self):
        """R04. Una ambulancia ocupada conserva el umbral de 12 min para estabilización."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8.0, ("LEJOS", "DESTINO"): 25.0})
        flota = [
            unidad("A", "TAM", estado="EN_TRASLADO", libre_en=20),
            unidad("B", "VMD", "LEJOS"),
        ]
        plan = self.recomendar(solicitud("01"), flota, mundo)
        self.assertFalse(
            any(a["rol"] == "PRIMER_RESPONDIENTE_ESTABILIZACION" for a in plan["asignaciones"]),
            "Se envía VMD con ventaja de 3 min. El documento 03 exige al menos 12 min.",
        )

    def test_r04_preasignacion_preserva_el_servicio_en_curso(self):
        """R04. Una reserva permite terminar el traslado ya comprometido."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8.0})
        ambulancia = unidad("A", "TAM", estado="EN_TRASLADO", libre_en=25, asignado_a="PREVIO")
        sol = solicitud("01")
        plan = self.recomendar(sol, [ambulancia], mundo)
        self.assertEqual(plan["asignaciones"][0]["tipo_opcion"], "PREASIGNACION")
        motor.aplicar_plan(plan, sol, [ambulancia], 0, {})
        self.assertEqual(
            (ambulancia["estado"], ambulancia["asignado_a"]), ("EN_TRASLADO", "PREVIO"),
            "Confirmar una preasignación pisa el estado y la identificación del traslado vigente.",
        )

    def test_d01_preasignacion_consulta_trafico_a_la_liberacion(self):
        """D01. La preasignación que cruza de hora usa el tráfico al quedar libre."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8.0})
        ts_prediccion = []

        def predecir(origen, destino, tipo, clase, ts):
            ts_prediccion.append(ts)
            return mundo.eta_matriz(origen, destino, ts)

        flota = [unidad("A", "TAM", estado="EN_TRASLADO", libre_en=10)]
        motor.recomendar(solicitud("01"), flota, 0, T0, mundo, SimpleNamespace(predecir=predecir))
        self.assertEqual(ts_prediccion, [pd.Timestamp("2026-04-14 18:05")],
                         "El ETA se calcula al recomendar, aunque la móvil sale en otra franja.")

    def test_r05_excluye_fuera_servicio_y_restringe_clase_06(self):
        """R05 y compatibilidad. Una consulta 06 solo recibe VMD disponible."""
        mundo = MundoControlado({("BASE", "DESTINO"): 10})
        flota = [unidad("A", "VMD", estado="FUERA_SERVICIO"), unidad("B", "VMD"), unidad("C", "TAB")]
        plan = self.recomendar(solicitud("06"), flota, mundo)
        self.assertEqual([o["movil"] for o in plan["ranking"]], ["B"])
        self.assertEqual(self.recomendar(solicitud("06"), [flota[0], flota[2]], mundo)["estado"], "EN_COLA")

    def test_r06_desvio_de_tab_retorna_consulta_a_cola(self):
        """R06. Una TAB en ruta a una consulta puede desviarse a 02 y devuelve el caso anterior."""
        mundo = MundoControlado({("BASE", "DESTINO"): 7})
        previa = solicitud("03", id="PREVIA")
        tab = unidad("A", "TAB", estado="EN_RUTA", clase_asignada="03", sol=previa, libre_en=60)
        sol = solicitud("02")
        plan = self.recomendar(sol, [tab], mundo, ahora=1)
        self.assertEqual(plan["asignaciones"][0]["tipo_opcion"], "DESVIO")
        self.assertEqual(motor.aplicar_plan(plan, sol, [tab], 1, {}), [previa])

    def test_r06_evitar_desvio_desde_atencion_o_urgencia(self):
        """R06. Una urgencia en ruta y una consulta en atención quedan fuera del desvío."""
        mundo = MundoControlado({("BASE", "DESTINO"): 7})
        flota = [
            unidad("A", "TAB", estado="EN_RUTA", clase_asignada="02", libre_en=30),
            unidad("B", "TAB", estado="EN_ATENCION", clase_asignada="03", libre_en=30),
        ]
        plan = self.recomendar(solicitud("01"), flota, mundo)
        self.assertFalse(any(o["tipo_opcion"] == "DESVIO" for o in plan["ranking"]))
        self.assertNotIn("A", [o["movil"] for o in plan["ranking"]])

    def test_d01_posicion_en_ruta_conserva_origen_al_confirmar(self):
        """D01. La posición disponible al confirmar sigue siendo el origen del viaje."""
        mundo = MundoControlado({("BASE", "DESTINO"): 14})
        movil = unidad("A", "VMD")
        sol = solicitud("03")
        plan = self.recomendar(sol, [movil], mundo)
        motor.aplicar_plan(plan, sol, [movil], 0, {})
        self.assertEqual(movil["zona"], "BASE", "La móvil ya figura en el destino al confirmar la salida.")

    def test_d02_en_empate_cercano_prefiere_menor_costo(self):
        """D02. Entre dos alternativas semejantes, se prefiere el costo menor."""
        mundo = MundoControlado({("CERCA", "DESTINO"): 10, ("MEDIA", "DESTINO"): 11.5})
        flota = [unidad("A", "VMD", "CERCA"), unidad("B", "VMD", "MEDIA", costo_km=1500)]
        plan = self.recomendar(solicitud("03"), flota, mundo)
        self.assertEqual(plan["asignaciones"][0]["movil"], "B")

    def test_d03_alerta_solo_zonas_que_pierden_cobertura(self):
        """D03. Las zonas que ya estaban descubiertas no se atribuyen al nuevo despacho."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8}, zonas_alta=("ZONA_SIN_COBERTURA",))
        plan = self.recomendar(solicitud("01"), [unidad("A", "TAM")], mundo)
        self.assertFalse(any(a.startswith("D03:") for a in plan["advertencias"]),
                         "El aviso atribuye a esta asignación una zona que ya estaba descubierta.")

    def test_d04_carga_influye_con_tiempos_y_costos_iguales(self):
        """D04. Entre dos VMD equivalentes, se recomienda la de menor carga."""
        mundo = MundoControlado({("BASE", "DESTINO"): 10})
        flota = [unidad("A", "VMD", carga=6), unidad("B", "VMD", carga=1)]
        self.assertEqual(self.recomendar(solicitud("03"), flota, mundo)["asignaciones"][0]["movil"], "B")

    def test_d05_tab_adecuada_reserva_tam_para_emergencias(self):
        """D05. Con tiempos y costos iguales, una TAB atiende el 02 y la TAM queda libre."""
        mundo = MundoControlado({("BASE", "DESTINO"): 10})
        flota = [unidad("A", "TAM"), unidad("B", "TAB")]
        self.assertEqual(self.recomendar(solicitud("02"), flota, mundo)["asignaciones"][0]["movil"], "B")

    def test_d06_tab_para_07_depende_de_posible_traslado(self):
        """D06. La TAB aparece en 07 cuando el motivo indica posible traslado."""
        mundo = MundoControlado({("BASE", "DESTINO"): 10})
        flota = [unidad("A", "TAB")]
        habilitada = self.recomendar(solicitud("07", motivo="Caídas"), flota, mundo)
        sin_indicio = self.recomendar(solicitud("07", motivo="Hipertensión"), flota, mundo)
        self.assertEqual(habilitada["estado"], "ASIGNAR")
        self.assertEqual(sin_indicio["estado"], "EN_COLA", "TAB sigue elegible para 07 sin indicio de traslado.")

    def test_d07_tab_puede_recibir_apoyo_vmd(self):
        """D07. Una TAB despachada a 01 puede recibir una VMD cercana como apoyo."""
        mundo = MundoControlado({("BASE", "DESTINO"): 10})
        flota = [unidad("A", "TAB"), unidad("B", "VMD")]
        asignaciones = self.recomendar(solicitud("01"), flota, mundo)["asignaciones"]
        self.assertEqual([a["rol"] for a in asignaciones], ["ATENCION_Y_TRASLADO", "APOYO_MEDICO"])

    def test_objetivo_considera_espera_acumulada(self):
        """El aviso de cumplimiento incluye la espera previa a la recomendación."""
        mundo = MundoControlado({("BASE", "DESTINO"): 10})
        plan = self.recomendar(solicitud("03"), [unidad("A", "VMD")], mundo, ahora=85)
        self.assertTrue(any("supera el tiempo objetivo" in a for a in plan["advertencias"]),
                        "Con 85 min de espera y 10 min de viaje se supera el objetivo de 90 min.")


class TestSimulador(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mundo = Mundo()
        cls.predictor = predictor_matriz(cls.mundo)

    def test_r01_reintenta_primero_la_consulta_mas_antigua_al_liberar(self):
        """R01. En cola, una solicitud antigua precede a una nueva de igual prioridad."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8})
        flota = [unidad("V", "VMD", estado="EN_ATENCION", libre_en=3)]
        turno = Turno(mundo, predictor_matriz(mundo), T0, flota)
        turno.programar(0, "SOLICITUD", solicitud("03", id="ANTERIOR"))
        turno.programar(3, "SOLICITUD", solicitud("03", id="NUEVA", llegada=3))
        turno.avanzar(3)
        self.assertEqual(flota[0]["asignado_a"], "ANTERIOR")
        self.assertEqual(turno.cola(), ["NUEVA"])

    def test_d08_esc04_importa_minutos_para_liberar(self):
        """ESC-04. La TAM de Castilla permanece ocupada hasta el minuto 22."""
        esc = simulador.cargar_escenarios()
        estado = esc["estado"].loc[esc["estado"].id_escenario.eq("ESC-04")]
        flota = simulador.flota_de_escenario(self.mundo, estado)
        tam = next(m for m in flota if m["id"] == "MOV-013")
        motor.actualizar_flota(flota, 1)
        self.assertEqual((tam["estado"], tam["libre_en"]), ("EN_ATENCION", 22.0),
                         "min_para_liberarse llega a cero y libera la TAM antes de tiempo.")

    def test_d01_esc02_conserva_ubicacion_de_retorno(self):
        """ESC-02. Una móvil retornando comienza en la posición reportada por el escenario."""
        estado = simulador.cargar_escenarios()["estado"]
        flota = simulador.flota_de_escenario(self.mundo, estado.loc[estado.id_escenario.eq("ESC-02")])
        vmd = next(m for m in flota if m["id"] == "MOV-015")
        motor.actualizar_flota(flota, 0)
        self.assertEqual(vmd["zona"], "Z-MED-05-01",
                         "Al arrancar el escenario, la móvil en retorno se mueve a su base.")

    def test_d04_replay_precarga_historial_reciente(self):
        """D04. El simulador considera los servicios asignados en las 8 horas previas."""
        hist = pd.DataFrame([
            ["MOV-003", pd.Timestamp("2026-03-17 08:00")],
            ["MOV-003", pd.Timestamp("2026-03-17 09:00")],
            ["MOV-003", pd.Timestamp("2026-03-16 09:00")],
        ], columns=["id_movil", "asignacion"])
        cargas = []
        recomendar = motor.recomendar

        def espiar(sol, flota, *args):
            cargas.append(next(m["carga"] for m in flota if m["id"] == "MOV-003"))
            return recomendar(sol, flota, *args)

        with patch.object(motor, "recomendar", side_effect=espiar):
            simulador.correr_todo(self.mundo, self.predictor, {}, hist, ["ESC-01"])
        self.assertEqual(cargas[0], 2, "El parámetro hist llega al simulador, pero la flota comienza en cero.")

    def test_r07_esc06_alza_en_sitio_dispara_revaluacion(self):
        """ESC-06. La reclasificación en sitio genera una nueva evaluación de traslado."""
        with patch.object(motor, "recomendar", wraps=motor.recomendar) as evaluar:
            simulador.correr_todo(self.mundo, self.predictor, {}, None, ["ESC-06"])
        self.assertTrue(any(c.args[0].get("es_traslado_reclasificacion") for c in evaluar.call_args_list),
                        "El escenario contiene una reclasificación en sitio sin nueva evaluación de traslado.")

    def test_r07_esc07_reclasificacion_telefonica_aplica_nueva_prioridad(self):
        """ESC-07. La reclasificación telefónica eleva S01 de 07 a 02."""
        clases = []
        recomendar = motor.recomendar

        def espiar(sol, *args):
            if sol["id"] == "ESC-07-S01":
                clases.append(sol["clase"])
            return recomendar(sol, *args)

        with patch.object(motor, "recomendar", side_effect=espiar):
            simulador.correr_todo(self.mundo, self.predictor, {}, None, ["ESC-07"])
        self.assertIn("02", clases, "S01 solo se evalúa con su prioridad inicial 07.")

    def test_esc14_cancelacion_libera_unidad(self):
        """ESC-14. La móvil de S01 sigue en ruta hasta la cancelación del minuto 9."""
        esc = simulador.cargar_escenarios()
        turno = simulador.iniciar_escenario(self.mundo, self.predictor, None, esc, "ESC-14")
        turno.avanzar(8)
        movil = next(m for m in turno.flota if m["asignado_a"] == "ESC-14-S01")
        self.assertEqual(movil["estado"], "EN_RUTA")
        turno.avanzar(9)
        self.assertNotEqual(movil["asignado_a"], "ESC-14-S01")
        tramo = next(t for t in turno.tramos if t["solicitud"] == "ESC-14-S01")
        self.assertEqual((tramo["fin_en"], tramo["causa_fin"]), (9, "CANCELACION"))

    def test_comparacion_lee_hoja_decision_despachador(self):
        """Los casos con referencia deben tener móvil y tiempo del despachador en la salida."""
        datos, _ = simulador.correr_todo(self.mundo, self.predictor, {}, None)
        xls = pd.read_excel(simulador.ARCH_ESCENARIOS, sheet_name="decision_despachador")
        ids = set(xls.id_solicitud)
        con_referencia = datos.loc[datos.solicitud.isin(ids)]
        self.assertEqual(len(con_referencia), len(ids))
        con_despachador = con_referencia[["desp_movil_asignada", "desp_eta_asignada_archivo_min"]].notna().all(axis=1).sum()
        self.assertEqual(con_despachador, len(ids),
                         f"El comparador recupera {con_despachador} de {len(ids)} referencias con móvil y tiempo.")


class TestPrioridadReserva(unittest.TestCase):
    def test_reserva_reingresa_a_cola_ante_prioridad_superior(self):
        """R01. La ambulancia liberada se evalúa si apareció un 01 durante una reserva de 02."""
        mundo = MundoControlado({("BASE", "DESTINO"): 8})
        ambulancia = unidad("TAB-1", "TAB", estado="EN_TRASLADO", libre_en=10)
        turno = Turno(mundo, predictor_matriz(mundo), T0, [ambulancia])
        turno.programar(0, "SOLICITUD", solicitud("02", id="URGENCIA"))
        turno.programar(1, "SOLICITUD", solicitud("01", id="EMERGENCIA", llegada=1))
        turno.avanzar(5)
        self.assertEqual(ambulancia["reserva"]["sol"]["id"], "URGENCIA")
        turno.avanzar(10)
        self.assertEqual(ambulancia["asignado_a"], "EMERGENCIA")
        self.assertEqual(ambulancia["reserva"]["sol"]["id"], "URGENCIA")
        self.assertTrue(any(e["evento"] == "RESERVA_REEVALUADA" for e in turno.bitacora))


if __name__ == "__main__":
    unittest.main()
