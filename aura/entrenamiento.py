"""Entrenamiento del ETA y elección del método por prioridad con cortes temporales."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import sklearn

from . import modelo
from .config import ARCH_FLOTA, ARCH_SERVICIOS, ARCH_ZONAS, PRIORIDAD
from .datos import Mundo, cargar_servicios, tabla_tramos
from .perfil import calibrar_perfil
from validacion.eta import curva_aprendizaje, graficar, metricas

CORTE_VALIDACION = pd.Timestamp("2026-04-09")
CORTE_PRUEBA = pd.Timestamp("2026-04-16")
METODOS = ("Matriz", "Mediana aditiva", "Factor por tipo y clase", "Gradient boosting")
MIN_MEJORA_MIN = 0.05


def particionar(datos, validacion=CORTE_VALIDACION, prueba=CORTE_PRUEBA):
    """Agrupa tramos por solicitud y usa etiquetas conocidas antes de cada corte de ajuste."""
    limpio = datos.loc[datos.cronologia_valida & ~datos.atipico & datos.viaje_real_min.gt(0)].copy()
    return {
        "entrenamiento": limpio.loc[limpio.solicitud.lt(validacion) & limpio.llegada.lt(validacion)],
        "validacion": limpio.loc[limpio.solicitud.ge(validacion) & limpio.solicitud.lt(prueba) & limpio.llegada.lt(prueba)],
        "reajuste": limpio.loc[limpio.solicitud.lt(prueba) & limpio.llegada.lt(prueba)],
        "prueba": limpio.loc[limpio.solicitud.ge(prueba)],
    }


def caracteristicas(mundo, datos, perfil):
    demora = datos.tipo_movil.map(perfil.demora_salida)
    salida_prevista = datos.asignacion + pd.to_timedelta(demora, unit="min")
    return modelo._matriz_X(mundo, datos.assign(salida=salida_prevista))


def calibrar_referencias(df, X):
    matriz = X.eta_matriz.to_numpy()
    datos = df[["tipo_movil", "clase", "viaje_real_min"]].copy()
    datos["residuo"] = datos.viaje_real_min - matriz
    datos["razon"] = datos.viaje_real_min / matriz
    robustas = datos.groupby(["tipo_movil", "clase"]).agg(
        ajuste=("residuo", "median"), factor=("razon", "median"), n=("razon", "size")
    )
    robustas = robustas.loc[robustas.n.ge(5)]
    return robustas.ajuste.to_dict(), robustas.factor.to_dict()


def predicciones(X, df, estimador, referencias):
    aditiva, factor = referencias
    base = X.eta_matriz.to_numpy()
    grupos = list(zip(df.tipo_movil, df.clase, strict=True))
    return {
        METODOS[0]: base,
        METODOS[1]: np.maximum(1, base + [aditiva.get(k, 0.0) for k in grupos]),
        METODOS[2]: np.maximum(1, base * [factor.get(k, 1.0) for k in grupos]),
        METODOS[3]: np.maximum(1, estimador.predict(X)),
    }


def elegir_metodos(val, preds):
    """Escoge el método más simple cuyo MAE queda a 0,05 min del mejor."""
    seleccion, detalle = {}, []
    for clase in PRIORIDAD:
        mask = val.clase.eq(clase).to_numpy()
        if not mask.any():
            seleccion[clase] = METODOS[0]
            continue
        real = val.viaje_real_min.to_numpy()[mask]
        filas = [{"clase": clase, "metodo": nombre, **metricas(real, pred[mask])}
                 for nombre, pred in preds.items()]
        mejor = min(f["mae_min"] for f in filas)
        seleccion[clase] = next(f["metodo"] for f in filas if f["mae_min"] <= mejor + MIN_MEJORA_MIN)
        detalle.extend(dict(f, seleccionado=f["metodo"] == seleccion[clase]) for f in filas)
    return seleccion, detalle


def _resultados(prueba, predichos, poblacion):
    filas = []
    for clave, mask in [
        ("Total", np.ones(len(prueba), dtype=bool)),
        *[(clase, prueba.clase.eq(clase).to_numpy()) for clase in PRIORIDAD],
        ("Móvil inicial", prueba.orden.eq(1).to_numpy()),
        ("Móvil adicional", prueba.orden.gt(1).to_numpy()),
    ]:
        if mask.any():
            real = prueba.viaje_real_min.to_numpy()[mask]
            filas.extend({"muestra": poblacion, "segmento": clave, "metodo": m, **metricas(real, p[mask])}
                         for m, p in predichos.items())
    return filas


def ejecutar(salida: Path, ruta_modelo: Path, validacion=CORTE_VALIDACION, prueba=CORTE_PRUEBA):
    validacion, prueba = pd.Timestamp(validacion), pd.Timestamp(prueba)
    if validacion >= prueba:
        raise ValueError("El comienzo de validación debe ser anterior al comienzo de prueba.")
    # Reproduce el perfil de tráfico con el que se obtuvo el artefacto publicado.
    mundo = Mundo(usar_festivos=False)
    datos = tabla_tramos(mundo, cargar_servicios())
    if datos.empty:
        raise ValueError("El histórico no contiene viajes completos con clasificación conocida.")
    partes = particionar(datos, validacion, prueba)
    train, val, ajuste, test = (partes[k] for k in ("entrenamiento", "validacion", "reajuste", "prueba"))
    if any(d.empty for d in (train, val, ajuste, test)):
        raise ValueError("Alguna partición temporal quedó sin datos.")
    perfil = calibrar_perfil(train.loc[train.liberacion.lt(validacion)])
    X_train, X_val = (caracteristicas(mundo, d, perfil) for d in (train, val))
    hgb = modelo._nuevo_modelo().set_params(early_stopping=False).fit(X_train, train.viaje_real_min)
    curva = curva_aprendizaje(hgb, X_train, train.viaje_real_min.to_numpy(),
                              X_val, val.viaje_real_min.to_numpy())
    n = int(curva.loc[curva.mae_validacion_min.idxmin(), "iteracion"])
    hgb = modelo._nuevo_modelo().set_params(max_iter=n, early_stopping=False).fit(X_train, train.viaje_real_min)
    referencias = calibrar_referencias(train, X_train)
    seleccion, val_detalle = elegir_metodos(val, predicciones(X_val, val, hgb, referencias))

    perfil = calibrar_perfil(ajuste.loc[ajuste.liberacion.lt(prueba)])
    X_ajuste = caracteristicas(mundo, ajuste, perfil)
    referencias = calibrar_referencias(ajuste, X_ajuste)
    hgb.fit(X_ajuste, ajuste.viaje_real_min)

    def evaluar(d, muestra):
        pred = predicciones(caracteristicas(mundo, d, perfil), d, hgb, referencias)
        pred["AURA híbrido"] = np.array([pred[seleccion[c]][i] for i, c in enumerate(d.clase)])
        return _resultados(d, pred, muestra)

    incluyendo = datos.loc[datos.solicitud.ge(prueba) & datos.viaje_real_min.gt(0)]
    filas = [*evaluar(test, "Limpia"), *evaluar(incluyendo, "Incluye registros marcados")]
    resumen = {
        "corte_validacion": str(validacion.date()), "corte_prueba": str(prueba.date()),
        "particiones": {k: len(v) for k, v in partes.items()},
        "tramos_historicos": len(datos), "tramos_adicionales": int(datos.orden.gt(1).sum()),
        "tramos_marcados_en_prueba": len(incluyendo) - len(test),
        "iteraciones_ml": n, "criterio_empate_mae_min": MIN_MEJORA_MIN,
        "metodo_por_clase": seleccion,
        "python": platform.python_version(), "scikit_learn": sklearn.__version__,
        "fuentes_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in (ARCH_SERVICIOS, ARCH_ZONAS, ARCH_FLOTA)},
    }
    salida.mkdir(parents=True, exist_ok=True)
    tabla = pd.DataFrame(filas)
    tabla.to_csv(salida / "metricas_eta.csv", index=False, encoding="utf-8-sig", float_format="%.8f")
    pd.DataFrame(val_detalle).to_csv(salida / "seleccion_por_clase.csv", index=False, encoding="utf-8-sig")
    curva.to_csv(salida / "curvas_eta.csv", index=False)
    graficar(curva, n, salida / "curvas_eta.png")
    (salida / "protocolo_eta.json").write_text(json.dumps(resumen, indent=2, ensure_ascii=False), encoding="utf-8")
    modelo.guardar({
        "esquema": 2, "scikit_learn": sklearn.__version__, "features": modelo.FEATURES,
        "hgb": hgb, "metodo_por_clase": seleccion, "ajuste": referencias[0],
        "factor": referencias[1], "perfil": asdict(perfil),
    }, ruta_modelo)
    return tabla, resumen
