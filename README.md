# AURA · Versión validada tras la auditoría funcional

Simulador académico de asignación de móviles del reto EstudIA EAFIT. El paquete incluye la aplicación Streamlit, el mapa, los datos ficticios del reto, el estimador de viaje entrenado y las salidas de validación.

## Ejecutar en Windows

Abre CMD en la carpeta descomprimida donde están `app.py` y `requirements.txt`. La versión verificada de Python es 3.12.

```bat
python --version
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m streamlit run app.py
```

Abre la URL local que muestra Streamlit. Para el mapa y el buscador se requiere acceso a sus proveedores. Los escenarios del reto se pueden practicar desde **Mesa de despacho → Configurar turno y reloj**.

## Actualizar el despliegue

Copia el contenido del ZIP a la carpeta del repositorio de AURA y conserva sus rutas. Deben quedar `app.py`, `requirements.txt` y las carpetas `.streamlit`, `aura`, `data`, `modelos` y `salidas` en la raíz. En GitHub, confirma los archivos en la rama que usa Streamlit, normalmente `main`. En Streamlit Community Cloud, el punto de entrada es `app.py` y la versión de Python recomendada es 3.12.

## Probar el despacho

1. En **Solicitudes**, busca la dirección con su nomenclatura y municipio. Si la búsqueda encuentra varios puntos, elige el correspondiente. Para una ubicación aproximada, revisa el punto antes de confirmarlo. AURA usa la zona operativa más cercana del reto para las estimaciones y el punto encontrado como destino del mapa.
2. Registra la prioridad recibida de triaje. El motivo y el discriminador pueden completar una prioridad de referencia. Los modificadores informados o la edad inferior a un año o superior a 75 muestran un aviso para consultar con triaje.
3. En **Estado del traslado**, selecciona **Posible**, **Confirmado** o **No se prevé**. **Según motivo** aplica la referencia operativa del reto. Una solicitud 06 con traslado confirmado queda para revisión de triaje. Un vehículo médico domiciliario (VMD) puede estabilizar un caso crítico y la ambulancia realiza el traslado.
4. Agrega la solicitud. En **Plan para confirmar**, el operador puede elegir entre planes elegibles cuando hay más de uno. **Comparar planes elegibles** muestra tiempos, costo y cobertura. Al confirmar se revalidan la cola, los móviles y sus roles. La bitácora registra la selección cuando difiere de la recomendación.
5. En **Flota y eventos**, registra la nueva prioridad y el estado del traslado cuando haya un cambio. Una asignación en ruta que resulte incompatible se retira. Si el móvil ya atiende o traslada, se conserva el servicio en curso y se indica qué revisar. Cuando procede, se agrega el traslado pendiente a la cola.

## Cambios de la auditoría

| Hallazgo | Aplicación |
|---|---|
| Carga de trabajo | Ventana móvil de ocho horas con asignaciones previas al inicio del turno y activaciones simuladas. Entre unidades del mismo tipo y cobertura con llegadas a menos de tres minutos de la más rápida comparable, influye la menor carga. El costo sigue visible para elegir. |
| Traslado y reclasificación | Estado de traslado diferenciado, capacidad de transporte limitada a ambulancias compatibles y revisión de las asignaciones cuando cambia la prioridad. |
| Decisión humana y cola | Selección de planes completos, incluido el relevo aplicable. La confirmación y el despacho directo del simulador respetan la prioridad y el orden de llegada entre solicitudes asignables. |
| Triaje | Avisos de los modificadores documentados en la sección 2.3 del archivo 03. La prioridad la informa triaje. |
| Indicadores | Doce indicadores del archivo 07 adaptados al simulador, con base de cálculo visible. La comparación de flota usa la duración publicada de cada escenario y agrupa móviles por tipo. |
| Ubicación y tráfico | El desvío parte de la posición estimada del turno y aplica la zona operativa de ese punto. El calendario aplica la franja dominical a los festivos nacionales de Colombia. |
| Reproducibilidad | Código de entrenamiento híbrido, protocolo, selección por prioridad y curva de aprendizaje comprobados frente a las salidas entregadas. |

El mapa de OpenFreeMap muestra la cartografía y consulta el trazado por calles en OSRM. La distancia del trazo se presenta junto a la distancia de la matriz para distinguir las fuentes. El ETA, los costos y la decisión usan los datos operativos por zona del reto. El punto de un desvío es una interpolación del turno. Si falla el proveedor de rutas, el mapa muestra el segmento provisional y permite reintentar.

El calendario usa el artículo 1 de la [Ley 51 de 1983](https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=4954). La reproducción del entrenamiento usa el perfil de tráfico original del modelo. Las cifras de prueba del ETA corresponden a ese protocolo.

## Resultados de la validación

Los escenarios contienen 58 solicitudes. La tabla usa las 56 que tienen primera llegada en las cuatro alternativas. El costo de servicio usa los 54 casos de ese conjunto con costo estimable en las cuatro. Son valores ficticios.

| Indicador | Base común | AURA anterior | AURA final | Cercanía | Despachador del reto |
|---|---:|---:|---:|---:|---:|
| Respuesta media desde la solicitud | 56 llegadas | 17,92 min | 17,93 min | 17,52 min | 20,80 min |
| Cumplimiento del objetivo de llegada | 56 llegadas | 92,86 % | 92,86 % | 92,86 % | 89,29 % |
| Costo medio estimado del servicio | 54 casos | $137.994 | $138.341 | $145.569 | $159.424 |
| Asignaciones críticas en dos minutos | 21 casos | 21 | 21 | 21 | 21 |
| Tramos que dejaron zonas sin cobertura | 14 escenarios | 7 | 7 | 12 | — |

El indicador de balance no mostró una reducción frente a la versión anterior en los escenarios cortos. El CV por tipo se compara en los grupos con actividad en las políticas evaluadas. El desglose por escenario y tipo se encuentra en `salidas/auditoria/carga_por_tipo.csv`. La ocupación de la flota del despachador de referencia queda sin valor porque el Excel contiene decisiones puntuales. El archivo `salidas/auditoria/comparacion_versiones.csv` detalla las muestras comunes y las demás comparaciones.

La pequeña variación de tiempos frente a AURA anterior proviene del replay de las reglas operativas. El mismo archivo de modelo se incluye en la versión final. Su evaluación original registró **2,49 min** de error absoluto medio y **87,07 %** de estimaciones dentro de ±5 min, sobre 3.650 viajes de prueba. Estas cifras describen la estimación del tiempo de viaje. Las comparaciones de despacho corresponden al ejercicio simulado.

## Reproducir los resultados

El replay usa los archivos 02, 05 y 06 del reto y las definiciones del archivo 07. Produce bitácora, tramos, utilización, indicadores y comparaciones. Para comprobar las pruebas de la aplicación, instala también las dependencias de validación.

```bat
.venv\Scripts\python.exe -m pip install -r requirements-validacion.txt
.venv\Scripts\python.exe 02_evaluar_escenarios.py --salida salidas/auditoria
.venv\Scripts\python.exe -m unittest discover -s pruebas
.venv\Scripts\python.exe test_reglas.py
node --test pruebas/test_rutas.js
```

La reproducción del estimador usa el histórico de asignaciones y trayectos del archivo 01 y las tablas del archivo 05. El entrenamiento y la prueba se separan por fecha. Guarda las nuevas salidas en una carpeta aparte para comparar los resultados con `salidas/entrenamiento`.

```bat
.venv\Scripts\python.exe 01_preparar_y_entrenar.py --salida salidas/reproduccion --modelo salidas/reproduccion/eta_modelo.joblib
```

La ejecución local de verificación reprodujo las métricas originales, la selección por prioridad, el protocolo y la curva de aprendizaje. Las pruebas en navegador ejercitan, con respuestas de geocodificación y rutas controladas, el flujo de registro, el traslado, la reclasificación, la elección manual y el mapa. La disponibilidad de proveedores depende de la conexión y del entorno de despliegue.
