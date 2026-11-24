"""Tiempos históricos de salida, atención, traslado y entrega."""

from dataclasses import dataclass, field


ROLES_TRASLADO = {"ATENCION_Y_TRASLADO", "TRASLADO"}


@dataclass(frozen=True)
class PerfilOperacion:
    salidas: dict = field(default_factory=dict)
    fases: dict = field(default_factory=dict)
    usar_respaldo: bool = True

    def demora_salida(self, tipo):
        return float(self.salidas.get(tipo, 0.0))

    def duracion(self, tipo, clase, rol):
        for clave in (f"{tipo}|{clase}|{rol}", f"{tipo}|*|{rol}"):
            if clave in self.fases:
                return self.fases[clave]
        if not self.usar_respaldo:
            return None
        if rol in ROLES_TRASLADO:
            return {"sitio": 28.0, "traslado": 18.0, "retencion": 25.0}
        return {"sitio": 28.0, "traslado": 0.0, "retencion": 0.0}


def calibrar_perfil(viajes):
    """Calibra medianas con hitos observados antes del corte."""
    salidas = viajes.groupby("tipo_movil").demora_min.median().to_dict()
    fases = {}
    duraciones = viajes.dropna(subset=["sitio_min"]).copy()
    con_hitos = duraciones[["traslado_min", "retencion_min"]].notna().all(axis=1)
    duraciones = duraciones.loc[~duraciones.rol.isin(ROLES_TRASLADO) | con_hitos]
    for columnas in (["tipo_movil", "rol"], ["tipo_movil", "clase", "rol"]):
        for clave, grupo in duraciones.groupby(columnas):
            if len(grupo) < 5:
                continue
            tipo, clase, rol = clave if len(clave) == 3 else (clave[0], "*", clave[1])
            medianas = grupo[["sitio_min", "traslado_min", "retencion_min"]].median()
            fases[f"{tipo}|{clase}|{rol}"] = dict(zip(
                ["sitio", "traslado", "retencion"], map(float, medianas), strict=True
            ))
    return PerfilOperacion(salidas, fases)
