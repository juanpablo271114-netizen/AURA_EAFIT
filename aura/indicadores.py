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
            criticos = sim.inicio_critico_fuente.notna()
            con_movil = sim.loc[sim[f"{id_pol}_con_movil"]]
            km = con_movil[f"{id_pol}_km"].dropna()
            costo = con_movil[f"{id_pol}_costo"].dropna()
            act = flota.loc[flota.escenario.isin(esc) & flota.politica.eq(id_pol)]
            ts = tramos.loc[tramos.escenario.isin(esc) & tramos.politica.eq(
                "despachador" if id_pol == "desp" else id_pol)]
            desc = ts.get("zonas_descubiertas", pd.Series(dtype=float)).fillna(0)
            cargas = act.groupby(["escenario", "tipo"]).agg(
                media=("servicios", "mean"), desv=("servicios", lambda s: s.std(ddof=0)),
                moviles=("movil", "size"), ocupado=("ocupado_min", "sum"), ventana=("horizonte_min", "sum"),
            ).reset_index()
            cv = cargas.desv.div(cargas.media.where(cargas.media.gt(0)))
            for g, cv_grupo in zip(cargas.itertuples(index=False), cv, strict=True):
                if grupo == "Total":
                    por_tipo.append({"escenario": g.escenario, "politica": etiqueta, "tipo": g.tipo,
                                     "moviles": g.moviles, "media_servicios": g.media, "cv_carga": cv_grupo,
                                     "utilizacion_pct": 100 * g.ocupado / g.ventana, "minutos_flota": g.ventana})
            liberacion = ts.fin_en.fillna(ts.fin_previsto_en)
            retenciones = (liberacion - ts.centro_en).loc[
                ts.centro_en.gt(ts.fin_sitio_en) & liberacion.ge(ts.centro_en)
            ].replace(float("inf"), float("nan")).dropna()
            estabilizaciones = int(sim.loc[criticos, f"{id_pol}_estabilizacion"].eq(True).sum())
            canceladas = int(solicitudes_g.cancelada.sum())
            reclasificadas = int(solicitudes_g.reclasificada.sum())
            n_fuente = len(solicitudes_g)
            filas.append({
                "grupo": grupo, "politica": etiqueta, "solicitudes_evaluadas": len(sim),
                "solicitudes_fuente": n_fuente,
                "llegadas": int(llegan.sum()), "cumple_pct_de_llegadas": 100 * tr[llegan].le(sim.loc[llegan, "objetivo_min"]).mean(),
                "p90_01_min": tr[sim.clase.eq("01")].quantile(.90), "p90_02_min": tr[sim.clase.eq("02")].quantile(.90),
                "llegadas_01": int((llegan & sim.clase.eq("01")).sum()),
                "llegadas_02": int((llegan & sim.clase.eq("02")).sum()),
                "asignacion_mediana_min": sim[f"{id_pol}_asignacion_min"].median(),
                "servicios_con_asignacion": int(sim[f"{id_pol}_asignacion_min"].notna().sum()),
                "asignacion_critica_mediana_min": activaciones.median(), "casos_criticos": int(criticos.sum()),
                "criticos_asignados_en_2_min": int(activaciones.le(2).sum()),
                "servicios_con_movil": len(con_movil), "servicios_km_estimable": len(km),
                "km_promedio_con_movil": km.mean(),
                "servicios_costo_estimable": len(costo), "costo_promedio_con_movil": costo.mean(),
                "utilizacion_pct": 100 * act.ocupado_min.sum() / act.horizonte_min.sum() if len(act) else None,
                "minutos_flota": act.horizonte_min.sum() if len(act) else None,
                "grupos_carga_con_actividad": int(cv.notna().sum()) if len(act) else None,
                "cv_carga_medio_por_tipo": cv.mean(),
                "despachos_con_perdida_cobertura": int(desc.gt(0).sum()) if id_pol != "desp" else None,
                "cancelaciones_fuente": canceladas,
                "cancelaciones_pct": 100 * canceladas / n_fuente if n_fuente else None,
                "estabilizaciones": estabilizaciones,
                "estabilizaciones_pct_criticos": 100 * estabilizaciones / criticos.sum() if criticos.any() else None,
                "reclasificaciones_fuente": reclasificadas,
                "reclasificaciones_pct": 100 * reclasificadas / n_fuente if n_fuente else None,
                "traslados_con_liberacion_estimable": len(retenciones),
                "retencion_mediana_simulada_min": retenciones.median(),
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
