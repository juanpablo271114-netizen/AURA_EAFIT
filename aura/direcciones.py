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
CARDINALES = "SUR|NORTE|ESTE|OESTE"
NUMERO = rf"\d{{1,3}}(?:\s*[A-Z]{{1,2}}(?![A-Z]))?(?:\s+BIS)?(?:\s*(?:{CARDINALES}))?"
GUIONES = str.maketrans(dict.fromkeys("–—−‑‐﹣－", "-"))
MARCA_NUMERO = re.compile(r"(?<=\s)(?:N\s*\.?\s*[°º]\.?|N(?:RO|O)\.?|NUMERO)\s*(?=\d)")
PATRON_NOMENCLATURA = re.compile(
    rf"^\s*({'|'.join(VIAS)})\.?\s*({NUMERO})"
    rf"(?:\s*\#\s*|\s+)"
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
    if not isinstance(texto, str):
        return ""
    return " ".join(re.findall(r"[a-z0-9]+", sin_tildes(texto.casefold())))


def _parsing_vial(texto):
    cadena = sin_tildes(texto.upper()).translate(GUIONES) if isinstance(texto, str) else ""
    cadena = MARCA_NUMERO.sub("#", cadena)
    resultado = PATRON_NOMENCLATURA.match(cadena)
    if resultado and re.match(r"\s*(?:[-/.]\s*)?\d", cadena[resultado.end():]):
        resultado = None
    return cadena, resultado


def nomenclatura(texto):
    _, coincidencia = _parsing_vial(texto)
    if not coincidencia:
        return None
    tipo, via, cruce, placa = coincidencia.groups()

    def numero_via(numero):
        limpio = re.sub(r"(?<=\d)\s+(?=[A-Z]{1,2}\b)", "", " ".join(numero.split()))
        limpio = re.sub(rf"(?<=\d)(?=(?:{CARDINALES})$)", " ", limpio)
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
    aproximada: bool = False


def _objetos(respuesta, campo):
    filas = respuesta.get(campo) if isinstance(respuesta, dict) else None
    return [fila for fila in filas if isinstance(fila, dict)] if isinstance(filas, list) else []


def _punto_wgs84(ubicacion):
    try:
        return latlon_area(ubicacion["y"], ubicacion["x"])
    except (KeyError, TypeError, ValueError):
        return None


def _coincidencias_unicas(coincidencias):
    """Agrupa duplicados al nivel de detalle mostrado en el formulario."""
    unicas = {}
    for coincidencia in sorted(coincidencias, key=lambda c: c.aproximada):
        clave = tuple(round(v, 6) for v in coincidencia.punto)
        unicas.setdefault(clave, coincidencia)
    return list(unicas.values())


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
                for alias in (nombre, fila.comuna, f"comuna {fila.comuna}",
                              f"comuna {int(codigo)}", f"comuna {codigo}"):
                    self.alias[normalizar(alias)].add(grupo)
        self.nombres_municipio = {normalizar(n): n for n in self.municipios.values()}
        if archivo_barrios.is_file():
            barrios = json.loads(archivo_barrios.read_text(encoding="utf-8"))
            for municipio, codigo, barrio in barrios["barrios"]:
                if (municipio, codigo) in self.grupos and normalizar(barrio):
                    self.alias[normalizar(barrio)].add((municipio, codigo))

    def municipios_en(self, texto):
        cadena, numerada = _parsing_vial(texto)
        resto = cadena[numerada.end():] if numerada else cadena
        encontrados = {self.municipios[z] for z in PATRON_ZONA.findall(cadena) if z in self.municipios}
        for parte in re.split(r"[,;]", resto):
            limpio = re.sub(r"(?:\s+(?:antioquia|colombia))+$", "", normalizar(parte))
            if limpio in self.nombres_municipio:
                encontrados.add(self.nombres_municipio[limpio])
            elif numerada:
                encontrados.update(m for clave, m in self.nombres_municipio.items()
                                   if limpio.endswith(f" {clave}"))
        return encontrados

    def municipio_en(self, texto):
        encontrados = self.municipios_en(texto)
        return next(iter(encontrados)) if len(encontrados) == 1 else None

    def por_texto(self, texto, municipio=None):
        """Devuelve las zonas compatibles con un código, barrio o comuna."""
        inferidos = self.municipios_en(texto)
        if len(inferidos) > 1 or (municipio and inferidos and municipio not in inferidos):
            return []
        territorio = municipio or next(iter(inferidos), None)
        codigos = [z for z in PATRON_ZONA.findall(texto.upper())
                   if z in self.municipios and territorio in (None, self.municipios[z])]
        if codigos:
            return sorted(set(codigos))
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

    def _punto(self, punto, direccion, fuente, grupo, *, aproximada=False):
        zona, distancia = zona_mas_cercana(punto, self.coordenadas)
        territorial, _ = zona_mas_cercana(
            punto, {z: self.coordenadas[z] for z in self.grupos[grupo]},
        )
        return Coincidencia(zona, direccion, fuente, punto, distancia, territorial, aproximada)

    def _buscar_medellin(self, partes):
        tipo, via, cruce, placa = partes
        direccion = f"{tipo} {via} {cruce}-{placa}"
        try:
            respuesta = consultar_json(GEOMEDELLIN, {
                "f": "json", "where": f"direccion = '{direccion}'", "outFields": "direccion,cbml",
                "outSR": 4326, "resultRecordCount": 15,
            })
        except (OSError, ValueError):
            return [], False
        sugerencias = []
        fuera_del_reto = False
        for fila in _objetos(respuesta, "features"):
            atributos = fila.get("attributes")
            if not isinstance(atributos, dict) or nomenclatura(atributos.get("direccion")) != partes:
                continue
            punto = _punto_wgs84(fila.get("geometry"))
            if punto is None:
                continue
            cbml = str(atributos.get("cbml") or "").strip()
            grupo = ("Medellín", cbml[:2])
            if grupo in self.grupos:
                sugerencias.append(self._punto(punto, atributos["direccion"], "GeoMedellín", grupo))
            elif re.fullmatch(r"\d{10,11}", cbml):
                # La dirección catastral está fuera de las comunas del simulador.
                fuera_del_reto = True
        return _coincidencias_unicas(sugerencias), fuera_del_reto

    def _grupo_esri(self, municipio, atributos, direccion):
        if municipio != "Medellín":
            return (municipio, "")
        grupos = {g for campo in ("District", "Neighborhood")
                  for g in self.alias.get(normalizar(atributos.get(campo)), ()) if g[0] == municipio}
        if not grupos:
            zonas = set(self.por_texto(direccion, municipio))
            grupos = {g for g, codigos in self.grupos.items() if zonas.intersection(codigos)}
        return next(iter(grupos)) if len(grupos) == 1 else None

    def _buscar_esri(self, partes, municipio):
        tipo, via, cruce, placa = partes
        nombre = f"{NOMBRE_VIA[tipo]} {via} # {cruce}-{placa}"
        respuesta = consultar_json(ESRI, {
            "f": "json", "SingleLine": f"{nombre}, {municipio}, Antioquia, Colombia",
            "countryCode": "COL", "outFields": "Addr_type,City,District,Neighborhood,Region",
            "maxLocations": 5, "forStorage": "false", "outSR": 4326,
        })
        sugerencias = []
        for fila in _objetos(respuesta, "candidates"):
            atributos = fila.get("attributes")
            if not isinstance(atributos, dict):
                continue
            tipo_resultado = atributos.get("Addr_type")
            direccion = fila.get("address")
            if (tipo_resultado not in ("PointAddress", "Subaddress", "StreetAddress")
                    or self.nombres_municipio.get(normalizar(atributos.get("City"))) != municipio
                    or normalizar(atributos.get("Region")) != "antioquia"
                    or nomenclatura(direccion) != partes):
                continue
            punto = _punto_wgs84(fila.get("location"))
            grupo = self._grupo_esri(municipio, atributos, direccion)
            if punto is None or grupo not in self.grupos:
                continue
            aproximada = tipo_resultado == "StreetAddress"
            fuente = "Esri · tramo de vía" if aproximada else "Esri"
            sugerencias.append(self._punto(punto, direccion, fuente, grupo, aproximada=aproximada))
        return _coincidencias_unicas(sugerencias)

    def buscar(self, texto, municipio):
        """Consulta únicamente la nomenclatura y el municipio de la búsqueda."""
        partes = nomenclatura(texto)
        if not partes or municipio not in self.nombres_municipio.values():
            raise ValueError("Indica el municipio y una nomenclatura como Calle 44 # 52-165.")
        if self.municipios_en(texto) - {municipio}:
            raise ValueError("Revisa el municipio de la dirección antes de buscar.")
        if municipio == "Medellín":
            sugerencias, fuera_del_reto = self._buscar_medellin(partes)
            if sugerencias or fuera_del_reto:
                return sugerencias
        return self._buscar_esri(partes, municipio)
