"""Medición del error de viaje y de la robustez del entrenamiento de AURA."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn

from aura import modelo
from aura.config import ARCH_SERVICIOS, ARCH_ZONAS, FECHA_CORTE_PRUEBA
from aura.datos import Mundo, cargar_servicios, tabla_viajes, clase_vigente

INICIO_VALIDACION = pd.Timestamp("2026-04-09")
INICIO_PRUEBA = pd.Timestamp(FECHA_CORTE_PRUEBA)
TOLERANCIA_MIN = 5

MATRIZ = "Matriz × tráfico"
AJUSTE = "Matriz + ajuste por tipo/clase"
ML = "Gradient boosting"
REPLICA = "Réplica del equipo"
DESPACHO = "Entradas al asignar"


def metricas(real, predicho):
    """El signo positivo del sesgo corresponde a sobreestimación del ETA."""
    real = np.asarray(real, dtype=float)
    predicho = np.asarray(predicho, dtype=float)
    if real.ndim != 1 or real.shape != predicho.shape or real.size == 0:
        raise ValueError("Se requieren vectores unidimensionales de igual longitud y con observaciones.")
    error = predicho - real
    if not np.isfinite(error).all():
        raise ValueError("Hay tiempos reales o estimados inválidos.")
    absoluto = np.abs(error)
    return {
        "n": real.size,
        "mae_min": absoluto.mean(),
        "rmse_min": np.sqrt(np.mean(error**2)),
        "p90_error_min": np.quantile(absoluto, 0.90),
        "sesgo_min": error.mean(),
        "exactitud_3": np.mean(absoluto <= 3),
        "exactitud_5": np.mean(absoluto <= TOLERANCIA_MIN),
        "exactitud_10": np.mean(absoluto <= 10),
    }


def preparar_entradas_al_asignar(viajes, servicios):
    por_id = {s["id_servicio"]: s for s in servicios}
    auditados = viajes.copy()
    auditados["clase_al_asignar"] = [
        clase_vigente(por_id[r.id_servicio]["clasificaciones"], r.asignacion)
        for r in viajes.itertuples()
    ]
    return auditados


def particiones_temporales(datos, validacion=INICIO_VALIDACION, prueba=INICIO_PRUEBA):
    """Al ajustar, los resultados de viaje usados ya ocurrieron antes del corte."""
    asignacion = datos.asignacion
    llegada = datos.llegada
    return {
        "entrenamiento": datos.loc[(asignacion < validacion) & (llegada < validacion)],
        "validacion": datos.loc[(asignacion >= validacion) & (asignacion < prueba) & (llegada < prueba)],
        "reajuste": datos.loc[(asignacion < prueba) & (llegada < prueba)],
        "prueba": datos.loc[asignacion >= prueba],
    }


def ajuste_por_tipo_clase(X_base, datos):
    errores = datos.viaje_real_min - X_base.eta_matriz.to_numpy()
    return errores.groupby([datos.tipo_movil, datos.clase]).median().to_dict()


def predecir_tres(X, datos, ajuste, estimador):
    base = X.eta_matriz.to_numpy()
    desplazamiento = np.array([
        ajuste.get((r.tipo_movil, r.clase), 0.0) for r in datos.itertuples()
    ])
    return {
        MATRIZ: base,
        AJUSTE: base + desplazamiento,
        ML: np.maximum(1.0, estimador.predict(X)),
    }


def evaluar_reproduccion(mundo, viajes):
    """Recálculo del MAE con el mismo corte, variables y limpieza del código entregado."""
    vivos = viajes.loc[~viajes.atipico & (viajes.salida < INICIO_PRUEBA)]
    prueba = viajes.loc[viajes.salida >= INICIO_PRUEBA]
    X = modelo._matriz_X(mundo, vivos)
    estimador = modelo._nuevo_modelo().fit(X, vivos.viaje_real_min)
    ajuste = ajuste_por_tipo_clase(X, vivos)
    X_test = modelo._matriz_X(mundo, prueba)
    predichos = predecir_tres(X_test, prueba, ajuste, estimador)
    # El script original evalúa el HGB antes de aplicarle el mínimo de 1 min de la app.
    predichos[ML] = estimador.predict(X_test)
    filas = evaluar_muestras(prueba, predichos, REPLICA)
    return filas, {"n_ajuste": len(vivos), "n_iteraciones": int(estimador.n_iter_)}


def evaluar_muestras(prueba, predichos, evaluacion):
    mascaras = {
        "Sin atípicos": (~prueba.atipico).to_numpy(),
        "Con atípicos": np.ones(len(prueba), dtype=bool),
    }
    return [
        {"evaluacion": evaluacion, "muestra": muestra, "modelo": nombre,
         **metricas(prueba.viaje_real_min.to_numpy()[incluido], pred[incluido])}
        for muestra, incluido in mascaras.items()
        for nombre, pred in predichos.items()
    ]


def curva_aprendizaje(estimador, X, tiempos, X_val, tiempos_val):
    """Registra el MAE y el porcentaje dentro de ±5 min tras cada iteración."""
    historial = []
    for etapa, (pred, pred_val) in enumerate(
        zip(estimador.staged_predict(X), estimador.staged_predict(X_val), strict=True), start=1
    ):
        abs_ent = np.abs(tiempos - np.maximum(1.0, pred))
        abs_val = np.abs(tiempos_val - np.maximum(1.0, pred_val))
        historial.append({
            "iteracion": etapa,
            "mae_entrenamiento_min": abs_ent.mean(),
            "mae_validacion_min": abs_val.mean(),
            "exactitud_entrenamiento": (abs_ent <= TOLERANCIA_MIN).mean(),
            "exactitud_validacion": (abs_val <= TOLERANCIA_MIN).mean(),
        })
    return pd.DataFrame(historial)


def evaluar_al_asignar(mundo, viajes):
    conocidos = viajes.loc[viajes.clase_al_asignar.notna()].copy()
    conocidos["clase"] = conocidos.clase_al_asignar
    periodos = particiones_temporales(conocidos)
    ent, val, reajuste, prueba = (periodos[k] for k in ("entrenamiento", "validacion", "reajuste", "prueba"))
    ent, val, reajuste = (d.loc[~d.atipico].copy() for d in (ent, val, reajuste))
    if any(d.empty for d in (ent, val, reajuste, prueba)):
        raise ValueError("Alguna partición temporal quedó vacía. Revise los cortes y los datos.")

    def construir_X(d):
        return modelo._matriz_X(mundo, d.assign(salida=d.asignacion))

    X_ent, X_val, X_reajuste, X_prueba = (construir_X(d) for d in (ent, val, reajuste, prueba))
    ensayo = modelo._nuevo_modelo().set_params(early_stopping=False).fit(X_ent, ent.viaje_real_min)
    curva = curva_aprendizaje(
        ensayo, X_ent, ent.viaje_real_min.to_numpy(), X_val, val.viaje_real_min.to_numpy()
    )
    optimo = curva.loc[curva.mae_validacion_min.idxmin()]
    iteraciones = int(optimo.iteracion)
    final = modelo._nuevo_modelo().set_params(max_iter=iteraciones, early_stopping=False)
    final.fit(X_reajuste, reajuste.viaje_real_min)
    ajuste = ajuste_por_tipo_clase(X_reajuste, reajuste)
    predichos = predecir_tres(X_prueba, prueba, ajuste, final)
    filas = evaluar_muestras(prueba, predichos, DESPACHO)

    detalle = prueba[["clase", "tipo_movil", "viaje_real_min", "atipico"]].copy()
    detalle["franja"] = np.where(X_prueba.factor >= 1.4, "Factor ≥ 1,40", "Factor < 1,40")
    for nombre, pred in predichos.items():
        detalle[nombre] = pred
    segmentos = []
    for dimension in ("clase", "tipo_movil", "franja"):
        for segmento, grupo in detalle.loc[~detalle.atipico].groupby(dimension):
            for nombre in predichos:
                segmentos.append({
                    "dimension": dimension, "segmento": segmento, "modelo": nombre,
                    **metricas(grupo.viaje_real_min, grupo[nombre]),
                })
    resumen = {
        "corte_validacion": INICIO_VALIDACION.isoformat(),
        "corte_prueba": INICIO_PRUEBA.isoformat(),
        "n_entrenamiento_curva": len(ent),
        "n_validacion_curva": len(val),
        "n_reajuste_final": len(reajuste),
        "n_prueba": len(prueba),
        "n_prueba_sin_atipicos": int((~prueba.atipico).sum()),
        "n_llegadas_posteriores_al_corte_excluidas_del_reajuste": int(
            ((conocidos.asignacion < INICIO_PRUEBA) & (conocidos.llegada >= INICIO_PRUEBA)
             & ~conocidos.atipico).sum()
        ),
        "punto_seleccionado": {**optimo.to_dict(), "iteracion": iteraciones},
    }
    return filas, pd.DataFrame(segmentos), curva, resumen


def graficar(curva, n_iteraciones, ruta):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    background = "#F5F7FA"
    navy = "#14263B"
    colores = {"Entrenamiento": "#2364AA", "Validación": "#057E73"}
    fig, (perdida, exactitud) = plt.subplots(1, 2, figsize=(12.6, 5.0), facecolor=background)
    fig.subplots_adjust(left=0.08, right=0.97, top=0.72, bottom=0.24, wspace=0.30)
    fig.text(0.08, 0.91, "Entrenamiento del ETA de AURA", fontsize=20, color=navy, weight="bold")
    fig.text(0.08, 0.84, "Histórico ficticio del reto EstudIA  ·  Cortes cronológicos  ·  Entradas al asignar",
             fontsize=10.5, color="#435871")
    for ax in (perdida, exactitud):
        ax.set_facecolor("#FFFFFF")
        ax.set_axisbelow(True)
        ax.grid(axis="y", alpha=0.20)
        ax.set_xlabel("Iteración de boosting", color=navy, labelpad=8)
        ax.tick_params(colors="#435871")
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color("#BBC7D4")
        ax.axvline(n_iteraciones, color="#A35A21", lw=1.4, ls=(0, (4, 3)))
    perdida.set_title("Pérdida absoluta media (MAE)", loc="left", pad=11, color=navy, weight="bold")
    perdida.set_ylabel("Minutos")
    exactitud.set_title("Exactitud dentro de ±5 minutos", loc="left", pad=11, color=navy, weight="bold")
    exactitud.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    for nombre, sub in [("Entrenamiento", "entrenamiento"), ("Validación", "validacion")]:
        perdida.plot(curva.iteracion, curva[f"mae_{sub}_min"], color=colores[nombre], label=nombre, lw=2)
        exactitud.plot(curva.iteracion, curva[f"exactitud_{sub}"], color=colores[nombre], lw=2)
    fig.legend(loc="lower left", bbox_to_anchor=(0.075, 0.075), ncols=2, frameon=False, labelcolor=navy)
    fig.text(0.53, 0.11, f"Iteración {n_iteraciones} seleccionada por el menor MAE de validación.",
             fontsize=9.5, color="#855224")
    fig.savefig(ruta, dpi=170, facecolor=fig.get_facecolor())
    plt.close(fig)


def ejecutar(salida: Path):
    """Genera resultados reproducibles sin cargar ni sobrescribir un modelo serializado."""
    salida.mkdir(parents=True, exist_ok=True)
    mundo, servicios = Mundo(), cargar_servicios()
    viajes = preparar_entradas_al_asignar(tabla_viajes(mundo, servicios), servicios)
    filas_originales, replica = evaluar_reproduccion(mundo, viajes)
    filas, segmentos, curva, protocolo = evaluar_al_asignar(mundo, viajes)
    metricas_todas = pd.DataFrame([*filas_originales, *filas])
    protocolo["replica_del_equipo"] = replica
    protocolo["datos"] = {
        "servicios_fuente": len(servicios),
        "viajes_primera_participacion_completada": len(viajes),
        "segundas_participaciones_completadas_con_tiempos": sum(
            m["estado"] == "COMPLETADO" and bool(m["fecha_hora_llegada"]) and bool(m["fecha_hora_salida"])
            for s in servicios for m in s["moviles"][1:]
        ),
        "segundas_participaciones_anteriores_a_la_primera": sum(
            len(s["moviles"]) > 1 and all(m["fecha_hora_llegada"] for m in s["moviles"][:2])
            and s["moviles"][1]["fecha_hora_llegada"] < s["moviles"][0]["fecha_hora_llegada"]
            for s in servicios
        ),
        "atipicos": int(viajes.atipico.sum()),
        "liberaciones_antes_de_llegada": int((viajes.liberacion < viajes.llegada).sum()),
        "duracion_no_positiva": int((viajes.viaje_real_min <= 0).sum()),
        "clase_desconocida_al_asignar": int(viajes.clase_al_asignar.isna().sum()),
        "clase_distinta_al_asignar": int(
            (viajes.clase_al_asignar.notna() & viajes.clase.ne(viajes.clase_al_asignar)).sum()
        ),
        "salida_en_otra_hora": int((viajes.salida.dt.floor("h") != viajes.asignacion.dt.floor("h")).sum()),
        "demora_salida_mediana_min": float((viajes.salida - viajes.asignacion).dt.total_seconds().median() / 60),
        "zonas": len(mundo.zonas),
        "pares_de_zonas": len(mundo.tiempo_valle),
        "flota_activa": int(mundo.moviles.activo.sum()),
    }
    protocolo["versiones"] = {
        "scikit-learn": sklearn.__version__, "pandas": pd.__version__, "numpy": np.__version__
    }
    protocolo["entradas_sha256"] = {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in (ARCH_SERVICIOS, ARCH_ZONAS)
    }
    metricas_todas.to_csv(salida / "metricas_eta.csv", index=False, float_format="%.8f")
    segmentos.to_csv(salida / "metricas_segmentos.csv", index=False, float_format="%.8f")
    curva.to_csv(salida / "curvas_eta.csv", index=False, float_format="%.8f")
    (salida / "protocolo_eta.json").write_text(
        json.dumps(protocolo, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    graficar(curva, protocolo["punto_seleccionado"]["iteracion"], salida / "curvas_eta.png")
    print(metricas_todas[["evaluacion", "muestra", "modelo", "n", "mae_min", "exactitud_5"]]
          .to_string(index=False, formatters={"mae_min": "{:.3f}".format, "exactitud_5": "{:.2%}".format}))
