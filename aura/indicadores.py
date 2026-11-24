"""Indicadores por política, con cobertura y denominadores explícitos."""

import pandas as pd

from .simulador import resumen

POLITICAS = {"aura": "AURA", "cercania": "Cercanía", "desp": "Despachador"}


def indicadores(resultados):
    solicitudes = resultados["solicitudes"]
    tramos = resultados["tramos"]
    flota = resultados["flota"]
    filas, por_tipo = [], []
    for grupo, solicitudes_g in [("Total", solicitudes), *solicitudes.groupby("escenario")]:
        esc = solicitudes_g.escenario.unique()
        for id_pol, etiqueta in POLITICAS.items():
            sim = solicitudes_g if id_pol != "desp" else solicitudes_g.loc[solicitudes_g.tiene_referencia]
            tr = sim[f"{id_pol}_tr_min"]
            llegan = tr.notna()
            activaciones = sim[f"{id_pol}_espera_critica_min"].dropna()
            criticos = sim.clase.isin(["01", "02"]) | sim.clase_inicial.isin(["01", "02"])
            act = flota.loc[flota.escenario.isin(esc) & flota.politica.eq(id_pol)]
            ts = tramos.loc[tramos.escenario.isin(esc) & tramos.politica.eq(
                "despachador" if id_pol == "desp" else id_pol)]
            desc = ts.get("zonas_descubiertas", pd.Series(dtype=float)).fillna(0)
            grupos_movil = act.groupby(["escenario", "tipo"]).servicios
            cargas = grupos_movil.agg(["mean", "std", "size"]).reset_index()
            cv = cargas["std"].div(cargas["mean"].where(cargas["mean"].gt(0)))
            for g, cv_grupo in zip(cargas.itertuples(index=False), cv, strict=True):
                if grupo == "Total":
                    por_tipo.append({"escenario": g.escenario, "politica": etiqueta, "tipo": g.tipo,
                                     "moviles": g.size, "media_servicios": g.mean, "cv_carga": cv_grupo})
            tiempos_centro = ts.loc[ts.centro_en.gt(ts.fin_sitio_en) & (
                ts.fin_en.isna() | ts.fin_en.ge(ts.centro_en))]
            retenciones = tiempos_centro.fin_en.fillna(tiempos_centro.fin_previsto_en) - tiempos_centro.centro_en
            filas.append({
                "grupo": grupo, "politica": etiqueta, "solicitudes_evaluadas": len(sim),
                "llegadas": int(llegan.sum()), "cumple_pct_de_llegadas": 100 * tr[llegan].le(sim.loc[llegan, "objetivo_min"]).mean(),
                "p90_01_min": tr[sim.clase.eq("01")].quantile(.90), "p90_02_min": tr[sim.clase.eq("02")].quantile(.90),
                "asignacion_critica_mediana_min": activaciones.median(), "casos_criticos": int(criticos.sum()),
                "criticos_asignados_en_2_min": int(activaciones.le(2).sum()),
                "km_promedio_llegadas": sim.loc[llegan, f"{id_pol}_km"].mean(),
                "costo_promedio_llegadas": sim.loc[llegan, f"{id_pol}_costo"].mean(),
                "utilizacion_pct": 100 * act.ocupado_min.sum() / act.horizonte_min.sum() if len(act) else None,
                "cv_carga_medio_por_tipo": cv.mean(),
                "despachos_con_perdida_cobertura": int(desc.gt(0).sum()) if id_pol != "desp" else None,
                "cancelaciones_fuente": int(solicitudes_g.cancelada.sum()),
                "estabilizaciones": int(sim[f"{id_pol}_estabilizacion"].eq(True).sum()),
                "reclasificaciones_fuente": int(solicitudes_g.clase.ne(solicitudes_g.clase_inicial).sum()),
                "retencion_mediana_simulada_min": retenciones.clip(lower=0).median(),
            })
    return pd.DataFrame(filas), pd.DataFrame(por_tipo)


def guardar_resultados(resultados, salida):
    salida.mkdir(parents=True, exist_ok=True)
    for llave, archivo in {
        "solicitudes": "comparacion_por_solicitud.csv", "eventos": "bitacora_eventos.csv",
        "tramos": "tramos.csv", "flota": "uso_flota.csv", "violaciones": "incidencias_r02.csv",
    }.items():
        tabla = resultados[llave]
        if tabla.empty and llave == "violaciones":
            tabla = pd.DataFrame(columns=["escenario", "solicitud", "regla", "minutos", "detalle"])
        tabla.to_csv(salida / archivo, index=False, encoding="utf-8-sig", float_format="%.6f")
    for base, archivo in [("desp", "resumen_por_clase"), ("cercania", "comparacion_cercania")]:
        resumen(resultados["solicitudes"], base).to_csv(
            salida / f"{archivo}.csv", encoding="utf-8-sig", float_format="%.6f"
        )
    tabla, carga = indicadores(resultados)
    tabla.to_csv(salida / "indicadores.csv", index=False, encoding="utf-8-sig", float_format="%.6f")
    carga.to_csv(salida / "carga_por_tipo.csv", index=False, encoding="utf-8-sig", float_format="%.6f")
