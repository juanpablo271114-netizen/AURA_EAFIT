"""Reloj y cola compartidos por la mesa de despacho y el replay del reto."""

from collections import defaultdict
from dataclasses import replace
import heapq
import math

import pandas as pd

from . import motor
from .config import ESPERA_NO_RECOMENDADA, HORAS_CARGA, OBJETIVO_MIN, POLITICA_CRITERIOS, PRIORIDAD
from .direcciones import latlon_area, zona_mas_cercana
from .perfil import PerfilOperacion, ROLES_TRASLADO


class Turno:
    def __init__(self, mundo, predictor, inicio, flota, hist=None, politica="aura"):
        self.mundo, self.predictor, self.inicio = mundo, predictor, pd.Timestamp(inicio)
        self.perfil = getattr(predictor, "perfil", PerfilOperacion())
        self.flota, self.politica = flota, politica
        self.ahora = 0.0
        self.servicios, self.pendientes = {}, set()
        self.tramos, self.bitacora = [], []
        self.agenda = []
        self.secuencia = 0
        self.ocupacion_inicial = {
            m["id"]: m["libre_en"] for m in flota if m["estado"] in ("EN_ATENCION", "EN_TRASLADO")
        }
        self.activas_iniciales = {m["id"]: m["tipo"] for m in flota if m["estado"] != "FUERA_SERVICIO"}
        recientes = defaultdict(list)
        if politica == POLITICA_CRITERIOS:
            self.perfil = replace(self.perfil, usar_respaldo=False)
        if politica != POLITICA_CRITERIOS and hist is not None and not hist.empty:
            anteriores = hist.loc[
                hist.asignacion.ge(self.inicio - pd.Timedelta(hours=HORAS_CARGA))
                & hist.asignacion.lt(self.inicio)
            ]
            for r in anteriores.itertuples(index=False):
                recientes[r.id_movil].append((r.asignacion - self.inicio).total_seconds() / 60)
        if politica != POLITICA_CRITERIOS:
            for m in flota:
                m["carga_historial"] = recientes[m["id"]]
        motor.refrescar_cargas(self.flota, self.ahora)

    def log(self, evento, solicitud="", movil="", detalle=""):
        self.bitacora.append({"minuto": self.ahora, "evento": evento, "solicitud": solicitud or "",
                              "movil": movil or "", "detalle": detalle})

    def programar(self, minuto, tipo, datos):
        if minuto < self.ahora:
            raise ValueError("El evento es anterior al minuto actual.")
        self.secuencia += 1
        heapq.heappush(self.agenda, (float(minuto), self.secuencia, tipo, datos))

    def ingresar(self, solicitud):
        sid, clase, zona = (solicitud[k] for k in ("id", "clase", "zona"))
        if sid in self.servicios or clase not in PRIORIDAD or zona not in self.mundo.nombre_zona:
            raise ValueError("Revise el identificador, la prioridad y la zona de la solicitud.")
        punto = solicitud.get("punto_direccion")
        if punto is not None:
            if not isinstance(punto, (tuple, list)) or len(punto) != 2:
                raise ValueError("La ubicación requiere un par de latitud y longitud.")
            punto = latlon_area(*punto)
            cercana, metros = zona_mas_cercana(punto, self.mundo.coordenadas)
            if zona != cercana:
                raise ValueError(f"La zona más cercana a las coordenadas es {cercana}.")
            solicitud = {**solicitud, "punto_direccion": punto, "distancia_zona_m": metros}
        llegada = float(solicitud.get("llegada", self.ahora))
        paso = float(solicitud.get("paso_despacho", self.ahora))
        if not 0 <= llegada <= paso <= self.ahora:
            raise ValueError("La recepción debe ocurrir antes del paso a despacho.")
        self.servicios[sid] = {
            **solicitud, "clase_inicial": clase, "llegada": llegada, "paso_despacho": paso,
            "orden_entrada": len(self.servicios),
            "inicio_critico": paso if clase in motor.CRITICAS else None,
            "cancelada_en": None, "estado_especial": None, "pendiente_sitio": None,
        }
        self.pendientes.add(sid)
        self.log("SOLICITUD", sid, detalle=f"Prioridad {clase} · {zona}")

    def _orden_solicitud(self, sid):
        solicitud = self.servicios[sid]
        return PRIORIDAD[solicitud["clase"]], solicitud["llegada"], solicitud["orden_entrada"]

    def cola(self):
        return sorted(self.pendientes, key=self._orden_solicitud)

    def proponer(self, sid):
        if sid not in self.pendientes:
            raise ValueError("La solicitud debe estar en la cola.")
        return motor.recomendar(self.servicios[sid], self.flota, self.ahora, self.inicio, self.mundo,
                                self.predictor, self.perfil, self.politica)

    def despachar(self, sid):
        plan = self.proponer(sid)
        if plan["estado"] == "EN_COLA":
            return plan
        self._aplicar(sid, plan)
        return plan

    def _aplicar(self, sid, plan):
        sol = self.servicios[sid]
        unidades = {m["id"]: m for m in self.flota}
        for a in plan["asignaciones"]:
            m = unidades[a["movil"]]
            if (m["estado"] == "FUERA_SERVICIO" or m.get("reserva") or
                    a["rol"] in ROLES_TRASLADO and m["tipo"] not in motor.AMBULANCIAS):
                raise RuntimeError(f"Intento de asignación inválida para {sid}: {m['id']}")
            if a["tipo_opcion"] == "DESVIO" and (
                m["estado"] != "EN_RUTA" or m.get("clase_asignada") not in ("03", "06")
                or sol["clase"] not in motor.CRITICAS
            ):
                raise RuntimeError(f"Intento de desvío fuera de R06 en {sid}.")
        rebotes = motor.aplicar_plan(plan, sol, self.flota, self.ahora, mundo=self.mundo)
        self.pendientes.discard(sid)
        for a in plan["asignaciones"]:
            m = unidades[a["movil"]]
            if a["tipo_opcion"] == "PREASIGNACION":
                self.log("RESERVA", sid, m["id"], f"Se conserva el servicio en curso hasta el minuto {m['libre_en']:.1f}.")
            else:
                self.tramos.append(m["tramo"])
                self.log(a["tipo_opcion"], sid, m["id"], f"Llegada prevista {a['llegada_en']:.1f} · {a['rol']}.")
        for rebote in rebotes:
            anterior = rebote["id"]
            if not self._comprometidas(anterior) and not self._llegadas(anterior):
                self.pendientes.add(anterior)
            self.log("VUELVE_A_COLA", anterior, detalle="Desvío a una prioridad crítica.")
        roles = [a["rol"] for a in plan["asignaciones"]]
        if motor.ROL_ESTABILIZA in roles and not any(a["tipo"] in motor.AMBULANCIAS for a in plan["asignaciones"]):
            sol["es_traslado_reclasificacion"] = True
            self.pendientes.add(sid)

    def _comprometidas(self, sid):
        return [m for m in self.flota if m.get("asignado_a") == sid]

    def _llegadas(self, sid):
        return [t for t in self.tramos if t["solicitud"] == sid and t.get("llegada_registrada")]

    def _quitar_reservas(self, sid):
        for m in self.flota:
            reserva = m.get("reserva")
            if reserva and reserva["sol"]["id"] == sid:
                m["reserva"] = None
                self.log("RESERVA_CANCELADA", sid, m["id"])

    def _activar_reservas(self):
        reservas = sorted(
            (m for m in self.flota if m.get("reserva") and m["estado"] in motor.ESTADOS_LIBRES),
            key=lambda m: (*self._orden_solicitud(m["reserva"]["sol"]["id"]), m["id"]),
        )
        for m in reservas:
            reserva = m["reserva"]
            sol, a = reserva["sol"], reserva["opcion"]
            m["reserva"] = None
            orden_reserva = self._orden_solicitud(sol["id"])
            primero = min(map(self._orden_solicitud, self.pendientes), default=orden_reserva)
            anterior = primero < orden_reserva if self.politica == POLITICA_CRITERIOS else primero[0] < orden_reserva[0]
            if anterior:
                if self._comprometidas(sol["id"]):
                    sol["es_traslado_reclasificacion"] = True
                self.pendientes.add(sol["id"])
                self.log("RESERVA_REEVALUADA", sol["id"], m["id"], "Hay una solicitud anterior en el orden de despacho.")
                continue
            tramo = motor.estimar_tramo(
                m, sol, self.ahora, self.inicio, self.mundo, self.predictor, self.perfil, a["rol"],
                origen=m["zona"], listo_en=self.ahora, tipo_opcion="RESERVA_ACTIVADA",
            )
            tramo["reserva_en"] = a["asignacion_en"]
            motor.activar_tramo(m, tramo, sol, self.ahora)
            self.tramos.append(tramo)
            self.log("RESERVA_ACTIVADA", sol["id"], m["id"], f"Salida prevista {tramo['salida_en']:.1f}.")

    def cancelar(self, sid):
        sol = self.servicios[sid]
        if sol["cancelada_en"] is not None:
            return
        sol["cancelada_en"] = self.ahora
        sol["pendiente_sitio"] = None
        self.pendientes.discard(sid)
        self._quitar_reservas(sid)
        for m in self._comprometidas(sid):
            motor.liberar_movil(m, self.ahora, self.mundo, "CANCELACION")
            self.log("CANCELACION_MOVIL", sid, m["id"], f"Queda disponible en {m['zona']}.")
        self.log("CANCELACION", sid)

    def resolver_telefono(self, sid):
        sol = self.servicios[sid]
        if sol["clase"] != "06" or sid not in self.pendientes:
            raise ValueError("La orientación telefónica del reto se registra para una solicitud 06 en cola.")
        self.pendientes.discard(sid)
        sol["estado_especial"] = "ORIENTADA"
        self.log("ORIENTACION_TELEFONICA", sid)

    def moviles_para_liberar(self):
        return [m for m in self.flota if m["estado"] in ("EN_ATENCION", "EN_TRASLADO")
                and (m.get("tramo") or {}).get("rol") != motor.ROL_ESTABILIZA]

    def registrar_liberacion(self, mid):
        movil = next((m for m in self.moviles_para_liberar() if m["id"] == mid), None)
        if movil is None:
            raise ValueError("Seleccione una móvil en servicio que pueda registrar su liberación.")
        sid = movil["asignado_a"]
        if movil.get("compromiso_previo"):
            self.ocupacion_inicial[mid] = min(self.ocupacion_inicial[mid], self.ahora)
        motor.liberar_movil(movil, self.ahora, self.mundo, "LIBERACION_REPORTADA")
        self.log("LIBERACION_REPORTADA", sid, mid, f"Disponible en {movil['zona']}.")
        self._activar_reservas()

    def reclasificar(self, sid, clase, en_sitio=False, requiere_traslado=None):
        sol = self.servicios[sid]
        if clase not in PRIORIDAD:
            raise ValueError(f"Clasificación desconocida: {clase}")
        if sol["cancelada_en"] is not None or sol["estado_especial"]:
            return
        if en_sitio and not self._llegadas(sid):
            sol["pendiente_sitio"] = (clase, requiere_traslado)
            self.log("RECLASIFICACION_EN_ESPERA", sid, detalle="Se aplica al registrar la primera llegada.")
            return
        previa = sol["clase"]
        sol["clase"] = clase
        sol["pendiente_sitio"] = None
        activas = self._comprometidas(sid)
        if previa not in motor.CRITICAS and clase in motor.CRITICAS:
            sol["inicio_critico"] = self.ahora
        for m in activas:
            m["clase_asignada"] = clase
        amb = any(m["tipo"] in motor.AMBULANCIAS for m in activas)
        vmd = [m for m in activas if m["tipo"] == "VMD"]
        conserva_reserva = any(
            m.get("reserva") and m["reserva"]["sol"]["id"] == sid for m in self.flota
        )
        if clase in motor.CRITICAS and (requiere_traslado is not False or not en_sitio):
            if vmd and not amb and not conserva_reserva:
                sol["es_traslado_reclasificacion"] = True
                self.pendientes.add(sid)
                for m in vmd:
                    m["libre_en"] = math.inf
            elif not activas and not self._llegadas(sid) and not conserva_reserva:
                self.pendientes.add(sid)
        elif clase not in motor.CRITICAS:
            self._quitar_reservas(sid)
            sol.pop("es_traslado_reclasificacion", None)
            for m in activas:
                t = m.get("tramo")
                if en_sitio and t and m["estado"] == "EN_ATENCION":
                    fin = max(self.ahora, t["fin_sitio_en"])
                    t.update(centro_en=fin, fin_sitio_en=fin, fin_previsto_en=fin,
                             zona_liberacion=t["destino"], km_traslado=0.0)
                    m["libre_en"] = fin
            if not activas and not self._llegadas(sid):
                self.pendientes.add(sid)
            else:
                self.pendientes.discard(sid)
        self.log("RECLASIFICACION_EN_SITIO" if en_sitio else "RECLASIFICACION_TELEFONICA", sid,
                 detalle=f"{previa} → {clase}")

    def _registrar_llegadas(self):
        nuevas = [t for t in self.tramos if not t.get("llegada_registrada") and t["llegada_en"] <= self.ahora
                  and (t["fin_en"] is None or t["fin_en"] >= t["llegada_en"])]
        for t in sorted(nuevas, key=lambda t: (t["llegada_en"], t["movil"])):
            t["llegada_registrada"] = True
            sid = t["solicitud"]
            self.log("LLEGADA", sid, t["movil"], t["rol"])
            sol = self.servicios[sid]
            if sol["pendiente_sitio"]:
                clase, traslado = sol["pendiente_sitio"]
                self.reclasificar(sid, clase, en_sitio=True, requiere_traslado=traslado)
            if t["tipo"] in motor.AMBULANCIAS:
                for m in self._comprometidas(sid):
                    activo = m.get("tramo")
                    if m["tipo"] == "VMD" and activo and (
                        activo["rol"] == motor.ROL_ESTABILIZA or math.isinf(m["libre_en"])
                    ):
                        motor.liberar_movil(m, self.ahora, self.mundo, "RELEVO_AMBULANCIA")
                        self.log("RELEVO_VMD", sid, m["id"], f"Llega {t['movil']}.")

    def _evento(self, tipo, d):
        sid, mid = d.get("solicitud"), d.get("movil")
        if tipo == "SOLICITUD":
            self.ingresar(d)
        elif tipo == "CANCELACION":
            self.cancelar(sid)
        elif tipo in ("RECLASIFICACION_EN_SITIO", "RECLASIFICACION_TELEFONICA"):
            self.reclasificar(sid, d["clase"], en_sitio=tipo.endswith("EN_SITIO"))
        elif tipo == "MOVIL_LIBERADA":
            movil = next(m for m in self.flota if m["id"] == mid)
            if not sid and movil.get("compromiso_previo"):
                self.ocupacion_inicial[mid] = min(self.ocupacion_inicial[mid], self.ahora)
                motor.liberar_movil(movil, self.ahora, self.mundo)
                self.log("LIBERACION_PREVIA", movil=mid, detalle=d.get("detalle", ""))
            elif sid and self._llegadas(sid):
                for m in self._comprometidas(sid):
                    if m["estado"] == "EN_ATENCION":
                        motor.liberar_movil(m, self.ahora, self.mundo, "LIBERACION_ESCENARIO")
                        self.log("LIBERACION_SERVICIO", sid, m["id"], d.get("detalle", ""))
        elif tipo != "REASIGNACION":
            raise ValueError(f"Evento de escenario desconocido: {tipo}")
        if tipo != "SOLICITUD":
            self.log("EVENTO_FUENTE", sid, mid, f"{tipo} · {d.get('detalle', '')}")

    def _procesar_minuto(self, auto):
        motor.actualizar_flota(self.flota, self.ahora, self.mundo)
        motor.refrescar_cargas(self.flota, self.ahora)
        self._registrar_llegadas()
        while self.agenda and self.agenda[0][0] <= self.ahora:
            _, _, tipo, datos = heapq.heappop(self.agenda)
            self._evento(tipo, datos)
        self._activar_reservas()
        if auto:
            evaluadas = set()
            while True:
                siguiente = next((sid for sid in self.cola() if sid not in evaluadas), None)
                if siguiente is None:
                    break
                evaluadas.add(siguiente)
                self.despachar(siguiente)

    def _siguiente(self):
        tiempos = [self.agenda[0][0]] if self.agenda else []
        for m in self.flota:
            if m["estado"] != "FUERA_SERVICIO":
                tiempos.append(m["libre_en"])
            if m.get("tramo"):
                t = m["tramo"]
                tiempos.extend([t["llegada_en"], t["fin_sitio_en"], t["centro_en"]])
        if self.politica != POLITICA_CRITERIOS:
            for sid in self.pendientes:
                sol = self.servicios[sid]
                if sol["clase"] in ("03", "07"):
                    tiempos.append(sol["llegada"] + ESPERA_NO_RECOMENDADA * OBJETIVO_MIN[sol["clase"]])
        return min((t for t in tiempos if math.isfinite(t) and t > self.ahora), default=math.inf)

    def avanzar(self, hasta=None, *, automatico=True):
        if hasta is not None and hasta < self.ahora:
            raise ValueError("El reloj del turno solo avanza.")
        self._procesar_minuto(automatico)
        while hasta is None or self.ahora < hasta:
            prox = min(self._siguiente(), hasta if hasta is not None else math.inf)
            if not math.isfinite(prox):
                break
            self.ahora = prox
            self._procesar_minuto(automatico)
