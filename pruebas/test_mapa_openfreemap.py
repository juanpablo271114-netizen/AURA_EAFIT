"""Pruebas de la integración geográfica, sin red ni Streamlit."""
import copy
import json
import math
import unittest
from aura.datos import Mundo, cargar_servicios
from aura.modelo import PredictorETA
from aura.motor import crear_flota_base, ESTADOS_LIBRES
from aura.turno import Turno
from aura.simulador import cargar_escenarios, iniciar_escenario
from aura.mapa_openfreemap import instantanea, html_mapa, lonlat, coord_zona, posicion_visual, interpolar


class TestMapaOpenFreeMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mundo = Mundo()
        cls.predictor = PredictorETA(cls.mundo)
        cls.esc = cargar_escenarios()
        cls.historico = cargar_servicios()

    def setUp(self):
        self.turno = Turno(self.mundo, self.predictor, '2026-04-20 08:00', crear_flota_base(self.mundo))

    def capa(self, nombre, **kwargs):
        return instantanea(self.turno, **kwargs)['capas'][nombre]['features']

    def ingresar(self):
        self.turno.ingresar({'id':'PRUEBA-01', 'zona':'Z-MED-01-01', 'clase':'01'})

    def test_coordenadas_wgs84(self):
        self.assertEqual(lonlat(6.15098,-75.6136),[-75.6136,6.15098])
        for invalidas in ((-75.6,6.15),(math.nan,-75.6),(6.15,75.6)):
            with self.assertRaises(ValueError): lonlat(*invalidas)

    def test_fuentes_originales(self):
        self.assertEqual(len(self.capa('zonas')),62)
        self.assertEqual(len(self.capa('bases')),8)
        self.assertEqual(len(self.capa('moviles')),26)
        for f in self.capa('bases'):
            b=self.mundo.bases[f['id']]
            self.assertEqual(f['geometry']['coordinates'],[b['lon'],b['lat']])
        for f in self.capa('zonas'):
            self.assertEqual(f['geometry']['coordinates'],coord_zona(self.mundo,f['id']))
        for f in self.capa('moviles'):
            self.assertEqual(f['geometry']['coordinates'],coord_zona(self.mundo,f['properties']['zona']))

    def test_historico_original_sin_impacto_operativo(self):
        h=self.historico[0]
        f=self.capa('historico',historico=h)[0]
        self.assertEqual(f['geometry']['coordinates'],[h['lon_aprox'],h['lat_aprox']])
        self.assertEqual(len(self.turno.servicios),0)
        zonas = self.mundo.zonas.set_index("id_zona")
        self.assertEqual(len(self.historico), 10402)
        self.assertEqual(len({s["id_servicio"] for s in self.historico}), 10402)
        for s in self.historico:
            self.assertEqual(lonlat(s["lat_aprox"], s["lon_aprox"]), [s["lon_aprox"], s["lat_aprox"]])
            zona = zonas.loc[s["id_zona"]]
            self.assertEqual((s["municipio"], s["comuna"]), (zona.municipio, zona.comuna))

    def test_solicitud_y_recomendacion_coinciden(self):
        self.ingresar(); plan=self.turno.proponer('PRUEBA-01')
        self.assertEqual(plan['estado'],'ASIGNAR')
        d=instantanea(self.turno,seleccion='PRUEBA-01',plan=plan)['capas']
        self.assertEqual(d['servicios']['features'][0]['geometry']['coordinates'],coord_zona(self.mundo,'Z-MED-01-01'))
        for f,a in zip(d['recomendacion']['features'],plan['asignaciones']):
            self.assertEqual(f['properties']['movil'],a['movil'])
            self.assertEqual(f['geometry']['coordinates'],[coord_zona(self.mundo,a['origen']),coord_zona(self.mundo,a['destino'])])

    def test_sin_mutacion_del_turno(self):
        self.ingresar(); p=self.turno.proponer('PRUEBA-01')
        antes=copy.deepcopy((self.turno.flota,self.turno.servicios,self.turno.pendientes,self.turno.bitacora,self.turno.ahora))
        instantanea(self.turno,seleccion='PRUEBA-01',plan=p)
        self.assertEqual(antes,(self.turno.flota,self.turno.servicios,self.turno.pendientes,self.turno.bitacora,self.turno.ahora))

    def test_despacho_y_movimiento(self):
        self.ingresar(); p=self.turno.despachar('PRUEBA-01')
        mid=p['asignaciones'][0]['movil']; m=next(m for m in self.turno.flota if m['id']==mid); t=m['tramo']
        self.assertEqual(m['estado'],'EN_RUTA')
        ahora=(t['salida_en']+t['llegada_en'])/2
        self.turno.avanzar(ahora,automatico=False)
        f=next(f for f in self.capa('moviles') if f['id']==mid)
        self.assertEqual(f['geometry']['coordinates'],interpolar(coord_zona(self.mundo,t['origen']),coord_zona(self.mundo,t['destino']),ahora,t['salida_en'],t['llegada_en']))
        self.assertFalse(f['properties']['disponible'])
        self.turno.avanzar(t['llegada_en'],automatico=False)
        self.assertEqual(posicion_visual(m,self.turno)[0],coord_zona(self.mundo,t['destino']))
        if t['centro_en'] > t['fin_sitio_en']:
            self.turno.avanzar((t['centro_en']+t['fin_sitio_en'])/2,automatico=False)
            self.assertEqual(m['estado'],'EN_TRASLADO')
            self.assertEqual(posicion_visual(m,self.turno)[0],interpolar(coord_zona(self.mundo,t['destino']),coord_zona(self.mundo,t['zona_liberacion']),self.turno.ahora,t['fin_sitio_en'],t['centro_en']))
        if math.isfinite(m['libre_en']):
            self.turno.avanzar(m['libre_en'],automatico=False)
            self.assertEqual(m['estado'],'DISPONIBLE')

    def test_direccion_es_extremo_del_despacho_y_origen_del_traslado(self):
        sitio = [-75.573178, 6.245142]
        self.turno.ingresar({"id": "DIRECCION", "zona": "Z-MED-10-01", "clase": "01",
                             "punto_direccion": list(reversed(sitio)), "fuente_direccion": "Prueba",
                             "nombre": "Persona de prueba", "documento": "ID-0001", "telefono": "3000000000", "edad": 22})
        plan = self.turno.proponer("DIRECCION")
        self.assertEqual(self.capa("recomendacion", plan=plan, seleccion="DIRECCION")[0]["geometry"]["coordinates"][-1], sitio)
        self.turno.despachar("DIRECCION")
        tramo = next(t for t in self.turno.tramos if t["tipo"] in ("TAM", "TAB"))
        movil = next(m for m in self.turno.flota if m["id"] == tramo["movil"])
        self.turno.avanzar((tramo["llegada_en"] + tramo["salida_en"]) / 2, automatico=False)
        linea = next(f for f in self.capa("tramos") if f["id"] == movil["id"])
        self.assertEqual(linea["geometry"]["coordinates"][-1], sitio)
        self.assertEqual(linea["properties"]["origen_vial"], coord_zona(self.mundo, tramo["origen"]))
        self.assertAlmostEqual(linea["properties"]["avance"], .5)
        self.assertEqual(self.capa("servicios")[0]["properties"]["situacion"], "EN_RUTA")
        self.turno.avanzar(tramo["llegada_en"], automatico=False)
        self.assertEqual(posicion_visual(movil, self.turno)[0], sitio)
        detalle = self.capa("servicios")[0]["properties"]
        self.assertEqual(detalle["situacion"], "EN_ATENCION")
        self.assertFalse({"nombre", "documento", "telefono", "edad"} & detalle.keys())
        self.turno.avanzar(tramo["fin_sitio_en"], automatico=False)
        traslado = next(f for f in self.capa("tramos") if f["id"] == movil["id"])
        self.assertEqual(traslado["geometry"]["coordinates"][0], sitio)
        self.assertEqual(traslado["geometry"]["coordinates"][-1], coord_zona(self.mundo, tramo["zona_liberacion"]))
        self.assertEqual(traslado["properties"]["origen_vial"], sitio)
        self.assertEqual(traslado["properties"]["avance"], 0)

    def test_validacion_geografica_rechaza_zona_inconsistente(self):
        with self.assertRaisesRegex(ValueError, "Z-MED-10-01"):
            self.turno.ingresar({"id": "INCORRECTA", "zona": "Z-MED-11-03", "clase": "07",
                                 "punto_direccion": (6.245142, -75.573178)})
        self.assertFalse(self.turno.servicios)

    def test_colores_manchester_y_estados_para_iconos(self):
        colores = {"01": "Rojo", "02": "Naranja", "07": "Amarillo", "03": "Verde", "06": "Azul"}
        for clase in colores:
            self.turno.ingresar({"id": clase, "clase": clase, "zona": "Z-MED-10-01"})
        mapa = instantanea(self.turno)["capas"]
        for f in mapa["servicios"]["features"]:
            self.assertEqual(f["properties"]["manchester"], colores[f["id"]])
            self.assertEqual(f["properties"]["situacion"], "EN_COLA")
        amarillo = next(f for f in mapa["servicios"]["features"] if f["id"] == "07")
        self.assertEqual(amarillo["properties"]["color"], "#facc15")
        self.turno.resolver_telefono("06")
        self.turno.cancelar("07")
        situacion = {f["id"]: f["properties"]["situacion"] for f in self.capa("servicios", mostrar_cerradas=True)}
        self.assertEqual((situacion["06"], situacion["07"]), ("ORIENTADA", "CANCELADA"))

    def test_filtros_y_disponibilidad(self):
        fs=self.capa('moviles',tipos=['TAM'],estados=['DISPONIBLE'],territorio='Medellín')
        self.assertTrue(fs)
        self.assertTrue(all(f['properties']['tipo']=='TAM' and f['properties']['disponible'] and f['properties']['municipio']=='Medellín' for f in fs))
        self.assertFalse(self.capa('moviles',tipos=[]))
        self.assertEqual(sum(f['properties']['disponible'] for f in self.capa('moviles')),sum(m['estado'] in ESTADOS_LIBRES and not m['reserva'] for m in self.turno.flota))

    def test_reserva_escenario_y_estado_real(self):
        self.turno=iniciar_escenario(self.mundo,self.predictor,None,self.esc,'ESC-04')
        self.turno.avanzar(0,automatico=False)
        self.turno.despachar(self.turno.cola()[0])
        f=next(f for f in self.capa('moviles') if f['id']=='MOV-013')
        self.assertFalse(f['properties']['disponible'])
        self.assertEqual(f["properties"]["reserva"], "ESC-04-S01")
        self.assertEqual(f["properties"]["estado"], "EN_ATENCION")
        self.assertEqual(f["properties"]["liberacion_min"], 22)
        self.assertEqual([f["id"] for f in self.capa("moviles", estados=["RESERVADA"])], ["MOV-013"])
        linea = self.capa("reservas", estados=["RESERVADA"])[0]
        self.assertEqual(linea["properties"]["solicitud"], "ESC-04-S01")
        self.assertFalse(self.capa("recomendacion", seleccion="ESC-04-S01"))
        self.turno.avanzar(22, automatico=False)
        activada = next(f for f in self.capa("moviles") if f["id"] == "MOV-013")["properties"]
        self.assertEqual((activada["estado"], activada["servicio"], activada["reserva"]),
                         ("EN_RUTA", "ESC-04-S01", None))
        self.assertFalse(self.capa("reservas"))

    def test_14_escenarios_iniciales(self):
        zonas = self.mundo.zonas.set_index("id_zona")
        self.assertEqual(len(self.esc["escenarios"]), 14)
        for s in self.esc["solicitudes"].itertuples(index=False):
            zona = zonas.loc[s.id_zona]
            self.assertEqual((s.municipio, s.comuna), (zona.municipio, zona.comuna))
        for sid in self.esc['escenarios'].id_escenario:
            with self.subTest(sid=sid):
                t=iniciar_escenario(self.mundo,self.predictor,None,self.esc,sid)
                t.avanzar(0,automatico=False)
                d=instantanea(t)
                self.assertEqual(len(d['capas']['moviles']['features']),26)
                originales = self.esc["estado"].loc[self.esc["estado"].id_escenario.eq(sid)]
                z_origen = originales.set_index("id_movil").id_zona_actual.to_dict()
                for f in d["capas"]["moviles"]["features"]:
                    self.assertEqual(f["geometry"]["coordinates"], coord_zona(self.mundo, z_origen[f["id"]]))
                json.dumps(d, allow_nan=False)

    def test_cancelacion_y_reclasificacion(self):
        self.ingresar()
        sid = "PRUEBA-01"
        self.turno.reclasificar(sid, "02")
        self.assertFalse(self.capa("servicios", clases=["01"]))
        self.assertEqual(self.capa("servicios", clases=["02"])[0]["properties"]["clase"], "02")
        a = self.turno.despachar(sid)["asignaciones"][0]
        self.turno.avanzar(3, automatico=False)
        self.turno.cancelar(sid)
        self.assertFalse(self.capa("servicios"))
        cerrado = self.capa("servicios", mostrar_cerradas=True)[0]
        self.assertEqual(cerrado["properties"]["estado"], "CANCELADA")
        f = next(f for f in self.capa("moviles") if f["id"] == a["movil"])
        self.assertTrue(f["properties"]["disponible"])
        self.assertIsNone(f["properties"]["servicio"])
        self.assertFalse(self.capa("tramos"))

    def test_propuesta_respeta_filtros_y_desaparece_al_confirmar(self):
        self.ingresar()
        sid = "PRUEBA-01"
        plan = self.turno.proponer(sid)
        opts = {"seleccion": sid, "plan": plan}
        self.assertTrue(self.capa("recomendacion", **opts))
        self.assertFalse(self.capa("recomendacion", clases=["03"], **opts))
        self.assertFalse(self.capa("recomendacion", tipos=[], **opts))
        self.assertFalse(self.capa("recomendacion", territorio="Sabaneta", **opts))
        self.turno.despachar(sid)
        self.assertFalse(self.capa("recomendacion", **opts))
        self.assertTrue(self.capa("tramos"))

    def test_html_solo_openfreemap_y_json_seguro(self):
        datos=instantanea(self.turno)
        datos['seleccion']='</script><script>alert(1)</script>'
        h=html_mapa(datos)
        self.assertIn('https://tiles.openfreemap.org/styles/liberty',h)
        self.assertNotIn('tile.openstreetmap.org',h)
        self.assertNotIn('api.maptiler.com',h)
        self.assertNotIn('</script><script>alert(1)</script>',h)
        self.assertNotIn('__AURA_DATA__',h)

if __name__=='__main__': unittest.main()
