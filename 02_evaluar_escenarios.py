"""Compara el despacho de AURA con las decisiones del reto y con una política de cercanía."""

import argparse
from pathlib import Path

from aura.config import POLITICA_CRITERIOS, RAIZ
from aura.datos import Mundo, historial_asignaciones
from aura.indicadores import guardar_resultados
from aura.modelo import PredictorETA
from aura.simulador import evaluar_escenarios, resumen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("escenarios", nargs="*", metavar="ESC-XX")
    parser.add_argument("--sin-modelo", action="store_true", help="Usa la matriz de tiempos en todo el replay.")
    parser.add_argument("--salida", type=Path, default=RAIZ / "salidas" / "despacho")
    args = parser.parse_args()
    mundo = Mundo()
    predictor = PredictorETA(mundo, usar_archivo=not args.sin_modelo)
    datos = evaluar_escenarios(mundo, predictor, historial_asignaciones(), args.escenarios, politica=POLITICA_CRITERIOS)
    guardar_resultados(datos, args.salida)
    solicitudes = datos["solicitudes"]
    print(f"{len(solicitudes)} solicitudes · {int(solicitudes.tiene_referencia.sum())} con decisiones de referencia.")
    print(f"Estimador: {predictor.modo}. Resultados de una simulación académica.")
    columnas = ["pareadas", "aura_media", "desp_media", "aura_p90", "desp_p90",
                "aura_cumple_pct", "desp_cumple_pct"]
    print(resumen(solicitudes)[columnas].round(2).to_string())
    print(f"Resultados en {args.salida}")


if __name__ == "__main__":
    main()
