"""Sugerencias de zonas del reto a partir de referencias y nomenclatura vial."""

from collections import defaultdict
from dataclasses import dataclass
import json
import math
import re
import unicodedata
from urllib.parse import urlencode
from urllib.request import urlopen

from .config import DATA

GEOMEDELLIN = (
    "https://www.medellin.gov.co/servidormapas/rest/services/"
    "mapas_nacionales/VC_Direccion/MapServer/0/query"
)
ESRI = "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates"
VIAS = {
    "CALLE": "CL", "CLL": "CL", "CL": "CL",
    "CARRERA": "CR", "CRA": "CR", "KRA": "CR", "KR": "CR", "CR": "CR",
    "DIAGONAL": "DG", "DIAG": "DG", "DG": "DG",
    "TRANSVERSAL": "TV", "TRANSV": "TV", "TRV": "TV", "TV": "TV",
    "CIRCULAR": "CQ", "CIRC": "CQ", "CQ": "CQ",
    "AVENIDA": "AV", "AVDA": "AV", "AV": "AV",
}
NOMBRE_VIA = {
    "CL": "Calle", "CR": "Carrera", "DG": "Diagonal", "TV": "Transversal",
    "CQ": "Circular", "AV": "Avenida",
}
NUMERO = r"\d{1,3}(?:\s*[A-Z]{1,2}(?![A-Z]))?(?:\s+BIS)?(?:\s+(?:SUR|NORTE|ESTE|OESTE))?"
PATRON_NOMENCLATURA = re.compile(
    rf"^\s*({'|'.join(VIAS)})\.?\s*({NUMERO})"
    rf"(?:\s*(?:\#|N(?:RO|O)\.?|N[°º]|NUMERO)\s*|\s+)"
    rf"({NUMERO})(?:\s*-\s*|\s+)(\d{{1,3}})\b"
)
PATRON_ZONA = re.compile(r"\bZ-(?:MED-\d{2}-\d{2}|[A-Z]{3}-\d{2})\b")
RADIO_TIERRA_M = 6_371_008.8


def latlon_area(lat, lon):
    """Valida el par WGS84 en el orden latitud, longitud."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError) as error:
        raise ValueError("Ingresa una latitud y una longitud válidas.") from error
    if not (5.8 <= lat <= 6.7 and -76 <= lon <= -75):
        raise ValueError("Las coordenadas están fuera del área del mapa de AURA.")
    return lat, lon


def distancia_geografica_m(punto, centroide):
    """Distancia de círculo máximo entre dos pares de latitud y longitud."""
    lat, lon = map(math.radians, punto)
    lat_c, lon_c = map(math.radians, centroide)
    a = math.sin((lat_c - lat) / 2) ** 2 + math.cos(lat) * math.cos(lat_c) * math.sin((lon_c - lon) / 2) ** 2
    return 2 * RADIO_TIERRA_M * math.asin(math.sqrt(min(1.0, a)))


def zona_mas_cercana(punto, coordenadas):
    metros, zona = min((distancia_geografica_m(punto, centroide), zona) for zona, centroide in coordenadas.items())
    return zona, metros


def sin_tildes(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c))


def normalizar(texto):
    return " ".join(re.findall(r"[a-z0-9]+", sin_tildes(texto.casefold())))


def _parsing_vial(texto):
    cadena = sin_tildes(texto.upper()).replace("–", "-").replace("−", "-")
    return cadena, PATRON_NOMENCLATURA.match(cadena)


def nomenclatura(texto):
    _, coincidencia = _parsing_vial(texto)
    if not coincidencia:
        return None
    tipo, via, cruce, placa = coincidencia.groups()

    def numero_via(numero):
        limpio = re.sub(r"(?<=\d)\s+(?=[A-Z]{1,2}\b)", "", " ".join(numero.split()))
        return re.sub(r"^0+(?=\d)", "", limpio)

    return VIAS[tipo], numero_via(via), numero_via(cruce), str(int(placa))


def consultar_json(url, parametros):
    with urlopen(f"{url}?{urlencode(parametros)}", timeout=8) as respuesta:
        resultado = json.load(respuesta)
    if not isinstance(resultado, dict) or resultado.get("error"):
        raise ValueError("El servicio cartográfico rechazó la consulta.")
    return resultado


@dataclass(frozen=True)
class Coincidencia:
    zona: str
    direccion: str
    fuente: str
    punto: tuple[float, float]
    distancia_m: float
    zona_territorial: str | None = None


class UbicadorDirecciones:
    def __init__(self, mundo, archivo_barrios=DATA / "referencias_barrio.json"):
        self.coordenadas = mundo.coordenadas
        self.grupos = defaultdict(list)
        self.municipios = {}
        self.alias = defaultdict(set)
        for fila in mundo.zonas.itertuples(index=False):
            codigo, _, nombre = fila.comuna.partition(" - ")
            grupo = (fila.municipio, codigo if nombre else "")
            self.grupos[grupo].append(fila.id_zona)
            self.municipios[fila.id_zona] = fila.municipio
            if nombre:
                for alias in (nombre, f"comuna {int(codigo)}", f"comuna {codigo}"):
                    self.alias[normalizar(alias)].add(grupo)
        self.nombres_municipio = {normalizar(n): n for n in self.municipios.values()}
        if archivo_barrios.is_file():
            barrios = json.loads(archivo_barrios.read_text(encoding="utf-8"))
            for municipio, codigo, barrio in barrios["barrios"]:
                if (municipio, codigo) in self.grupos and normalizar(barrio):
                    self.alias[normalizar(barrio)].add((municipio, codigo))

    def municipio_en(self, texto):
        partes = [normalizar(p) for p in re.split(r"[,;]", texto)]
        encontrados = {self.nombres_municipio[p] for p in partes if p in self.nombres_municipio}
        if len(encontrados) == 1:
            return encontrados.pop()
        cadena, numerada = _parsing_vial(texto)
        if numerada:
            resto = re.sub(r"(?:\s+(?:antioquia|colombia))+$", "", normalizar(cadena[numerada.end():]))
            nombres = [m for clave, m in self.nombres_municipio.items() if f" {resto}".endswith(f" {clave}")]
            if len(nombres) == 1:
                return nombres[0]
        codigo = PATRON_ZONA.search(texto.upper())
        return self.municipios.get(codigo[0]) if codigo else None

    def por_texto(self, texto, municipio=None):
        """Devuelve las zonas compatibles con un código, barrio o comuna."""
        codigos = [z for z in PATRON_ZONA.findall(texto.upper())
                   if z in self.municipios and municipio in (None, self.municipios[z])]
        if codigos:
            return sorted(set(codigos))
        territorio = municipio or self.municipio_en(texto)
        # Usar primero las referencias territoriales de la dirección, sin tomar la numeración como barrio.
        cadena, numerada = _parsing_vial(texto)
        referencia = cadena[numerada.end():] if numerada else texto
        partes = re.split(r"[,;]|\bbarrio\b", referencia, flags=re.IGNORECASE)
        grupos = set()
        for parte in partes:
            palabras = normalizar(parte)
            if not palabras or palabras in self.nombres_municipio:
                continue
            encontrados = {alias: ubicaciones for alias, ubicaciones in self.alias.items()
                           if f" {alias} " in f" {palabras} "}
            for alias, ubicaciones in encontrados.items():
                if any(f" {alias} " in f" {otro} " for otro in encontrados if otro != alias):
                    continue
                grupos.update(g for g in ubicaciones if territorio in (None, g[0]))
        zonas = [z for grupo in grupos for z in self.grupos[grupo]]
        if not zonas and territorio and normalizar(texto) in self.nombres_municipio:
            zonas = [z for z, muni in self.municipios.items() if muni == territorio]
        return sorted(zonas)

    def desde_coordenadas(self, lat, lon):
        punto = latlon_area(lat, lon)
        zona, distancia = zona_mas_cercana(punto, self.coordenadas)
        return Coincidencia(zona, "", "Coordenadas ingresadas", punto, distancia)

    def _punto(self, ubicacion, direccion, fuente, grupo):
        zonas = self.grupos.get(grupo)
        if not zonas:
            return None
        try:
            punto = latlon_area(ubicacion["y"], ubicacion["x"])
        except (KeyError, TypeError, ValueError):
            return None
        zona, distancia = zona_mas_cercana(punto, self.coordenadas)
        territorial, _ = zona_mas_cercana(punto, {z: self.coordenadas[z] for z in zonas})
        return Coincidencia(zona, direccion, fuente, punto, distancia, territorial)

    def buscar(self, texto, municipio):
        """Consulta solo la nomenclatura y el municipio. El resultado se confirma en la mesa."""
        partes = nomenclatura(texto)
        if not partes or municipio not in self.nombres_municipio.values():
            raise ValueError("Indica el municipio y una nomenclatura como Calle 44 # 52-165.")
        tipo, via, cruce, placa = partes
        nombre = f"{NOMBRE_VIA[tipo]} {via} # {cruce}-{placa}"
        sugerencias = []
        if municipio == "Medellín":
            direccion = f"{tipo} {via} {cruce}-{placa}"
            try:
                respuesta = consultar_json(GEOMEDELLIN, {
                    "f": "json", "where": f"direccion = '{direccion}'", "outFields": "direccion,cbml",
                    "outSR": 4326, "resultRecordCount": 15,
                })
            except (OSError, ValueError):
                respuesta = {}
            filas = respuesta.get("features", [])
            for fila in filas:
                atributos = fila.get("attributes", {})
                comuna = str(atributos.get("cbml") or "")[:2]
                sugerencias.append(self._punto(fila.get("geometry", {}), atributos.get("direccion") or nombre,
                                               "GeoMedellín", (municipio, comuna)))
            if filas:
                return list(dict.fromkeys(s for s in sugerencias if s is not None))

        respuesta = consultar_json(ESRI, {
            "f": "json", "SingleLine": f"{nombre}, {municipio}, Antioquia, Colombia",
            "countryCode": "COL", "outFields": "Addr_type,City,District,Region",
            "maxLocations": 5, "forStorage": "false",
        })
        for fila in respuesta.get("candidates", []):
            atributos = fila.get("attributes", {})
            tipo_resultado = atributos.get("Addr_type")
            direccion = fila.get("address") or ""
            if (tipo_resultado not in ("PointAddress", "Subaddress", "StreetAddress")
                    or self.nombres_municipio.get(normalizar(atributos.get("City") or "")) != municipio
                    or normalizar(atributos.get("Region") or "") != "antioquia"
                    or nomenclatura(direccion) != partes):
                continue
            if municipio == "Medellín":
                grupos = {g for g in self.alias.get(normalizar(atributos.get("District") or ""), ())
                          if g[0] == municipio}
                if len(grupos) != 1:
                    continue
                grupo = next(iter(grupos))
            else:
                grupo = (municipio, "")
            fuente = "Esri · tramo de vía" if tipo_resultado == "StreetAddress" else "Esri"
            sugerencias.append(self._punto(fila.get("location", {}), direccion, fuente, grupo))
        return list(dict.fromkeys(s for s in sugerencias if s is not None))
