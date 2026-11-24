"""
modelo.py - Modelo de Machine Learning que predice el tiempo de viaje de una móvil.

Analogía: la fórmula de la matriz es un mapa de papel. El modelo es un conductor con
experiencia que además sabe que las emergencias llegan más rápido (sirenas) y que cada
tipo de móvil maneja distinto. Aprende esos "ajustes" mirando el histórico.
"""
import os
from pathlib import Path
import tempfile
import warnings

import joblib
import sklearn
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from .config import MODELOS, PRIORIDAD, FECHA_CORTE_PRUEBA
from .perfil import PerfilOperacion

TIPO_NUM = {"TAM": 0, "TAB": 1, "VMD": 2}
FEATURES = ["eta_matriz", "dist_km", "factor", "hora", "dia_semana",
            "tipo_num", "prioridad", "misma_zona"]


def vector_features(mundo, zona_o, zona_d, tipo_movil, clase, ts):
    """Convierte una situación (de dónde, a dónde, qué móvil, qué urgencia, cuándo) en números."""
    return [
        mundo.eta_matriz(zona_o, zona_d, ts),
        mundo.km(zona_o, zona_d),
        mundo.factor(ts),
        ts.hour,
        ts.dayofweek,
        TIPO_NUM[tipo_movil],
        PRIORIDAD[clase],
        int(zona_o == zona_d),
    ]


def _matriz_X(mundo, df):
    filas = [vector_features(mundo, r.zona_origen, r.zona_destino, r.tipo_movil, r.clase, r.salida)
             for r in df.itertuples()]
    return pd.DataFrame(filas, columns=FEATURES)


def _nuevo_modelo():
    # loss="absolute_error": optimiza el error medio en minutos, no se deja arrastrar por extremos.
    return HistGradientBoostingRegressor(loss="absolute_error", max_iter=300,
                                         learning_rate=0.05, random_state=0)


def entrenar_y_evaluar(mundo, df_viajes):
    """
    Entrena con lo ANTERIOR al corte y evalúa con lo POSTERIOR (datos que el modelo no vio).
    Compara tres opciones y devuelve (tabla_resultados, modelo_final_entrenado_con_todo).
    """
    limpio = df_viajes[~df_viajes.atipico].copy()
    entrena = limpio[limpio.salida < FECHA_CORTE_PRUEBA]
    prueba = limpio[limpio.salida >= FECHA_CORTE_PRUEBA]

    # Opción 1: fórmula del README tal cual
    mae_formula = (prueba.viaje_real_min - prueba.eta_matriz).abs().mean()

    # Opción 2: fórmula + corrección promedio por (tipo de móvil, clase)
    ajuste = (entrena.viaje_real_min - entrena.eta_matriz).groupby(
        [entrena.tipo_movil, entrena.clase]).median()
    corr = prueba.apply(lambda r: ajuste.get((r.tipo_movil, r.clase), 0.0), axis=1)
    mae_ajuste = (prueba.viaje_real_min - (prueba.eta_matriz + corr)).abs().mean()

    # Opción 3: Machine Learning
    modelo = _nuevo_modelo().fit(_matriz_X(mundo, entrena), entrena.viaje_real_min)
    pred = modelo.predict(_matriz_X(mundo, prueba))
    mae_ml = np.abs(prueba.viaje_real_min.values - pred).mean()

    tabla = pd.DataFrame({
        "modelo": ["1. Fórmula del README", "2. Fórmula + ajuste por tipo/clase", "3. Machine Learning"],
        "error_medio_min": [mae_formula, mae_ajuste, mae_ml],
    }).round(2)
    info = {"n_entrena": len(entrena), "n_prueba": len(prueba),
            "n_atipicos": int(df_viajes.atipico.sum()), "n_total": len(df_viajes)}

    # Modelo final: se reentrena con TODOS los datos limpios para usarlo en la app.
    final = _nuevo_modelo().fit(_matriz_X(mundo, limpio), limpio.viaje_real_min)
    return tabla, info, final


def guardar(modelo, ruta=MODELOS / "eta_modelo.joblib"):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=ruta.parent, suffix=".joblib", delete=False) as archivo:
        temporal = Path(archivo.name)
    try:
        joblib.dump(modelo, temporal, compress=3)
        os.replace(temporal, ruta)
    finally:
        temporal.unlink(missing_ok=True)


class PredictorETA:
    """Predice el desplazamiento para la hora prevista de salida."""

    def __init__(self, mundo, modelo=None, *, usar_archivo=True, ruta=MODELOS / "eta_modelo.joblib"):
        self.mundo = mundo
        self.perfil = PerfilOperacion()
        self.paquete = None
        self.modo = "Matriz de tiempos"
        ruta = Path(ruta)
        if modelo is None and usar_archivo and ruta.is_file():
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", sklearn.exceptions.InconsistentVersionWarning)
                    modelo = joblib.load(ruta)
            except sklearn.exceptions.InconsistentVersionWarning as error:
                raise ValueError("Instale requirements.txt o vuelva a entrenar el ETA en este entorno.") from error
        if isinstance(modelo, dict):
            if (modelo.get("esquema") != 2 or modelo.get("features") != FEATURES
                    or modelo.get("scikit_learn") != sklearn.__version__):
                raise ValueError("El ETA requiere la versión fijada en requirements.txt. Vuelva a entrenarlo.")
            self.paquete = modelo
            self.perfil = PerfilOperacion(**modelo["perfil"])
            self.modo = "ETA híbrido validado"
            modelo = modelo["hgb"]
        elif modelo is not None:
            self.modo = "Gradient boosting"
        self.modelo = modelo
        self._memoria = {}

    def predecir(self, origen, destino, tipo, clase, ts):
        clave = (origen, destino, tipo, clase, ts.hour, ts.dayofweek, self.mundo.factor(ts))
        if clave not in self._memoria:
            self._memoria[clave] = self._predecir(origen, destino, tipo, clase, ts)
        return self._memoria[clave]

    def _predecir(self, origen, destino, tipo, clase, ts):
        base = self.mundo.eta_matriz(origen, destino, ts)
        if self.paquete:
            metodo = self.paquete["metodo_por_clase"].get(clase, "Matriz")
            if metodo == "Matriz":
                return float(base)
            if metodo == "Mediana aditiva":
                return float(max(1.0, base + self.paquete["ajuste"].get((tipo, clase), 0)))
            if metodo == "Factor por tipo y clase":
                return float(max(1.0, base * self.paquete["factor"].get((tipo, clase), 1)))
        if self.modelo is None:
            return float(base)
        x = pd.DataFrame([vector_features(self.mundo, origen, destino, tipo, clase, ts)], columns=FEATURES)
        return float(max(1.0, self.modelo.predict(x)[0]))
