"""Entrena el ETA y genera las métricas de validación y de prueba temporal."""

import argparse
from datetime import date
from pathlib import Path

from threadpoolctl import threadpool_limits

from aura.config import RAIZ
from aura.entrenamiento import CORTE_PRUEBA, CORTE_VALIDACION, ejecutar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--salida", type=Path, default=RAIZ / "salidas" / "reproduccion")
    parser.add_argument("--modelo", type=Path, help="Destino del modelo generado")
    parser.add_argument("--corte-validacion", type=date.fromisoformat, default=CORTE_VALIDACION.date())
    parser.add_argument("--corte-prueba", type=date.fromisoformat, default=CORTE_PRUEBA.date())
    args = parser.parse_args()
    if args.corte_validacion >= args.corte_prueba:
        parser.error("--corte-validacion debe ser anterior a --corte-prueba.")
    with threadpool_limits(limits=2):
        destino = args.modelo or (args.salida / "eta_modelo.joblib")
        tabla, resumen = ejecutar(args.salida, destino, args.corte_validacion, args.corte_prueba)
    print("Selección por prioridad:", resumen["metodo_por_clase"])
    print(tabla.query("muestra == 'Limpia' and segmento == 'Total'")[
        ["metodo", "n", "mae_min", "exactitud_5"]
    ].to_string(index=False, formatters={"mae_min": "{:.3f}".format, "exactitud_5": "{:.2%}".format}))


if __name__ == "__main__":
    main()
