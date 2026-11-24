# AURA en Streamlit Community Cloud

AURA es el simulador académico de despacho del reto EAFIT. Este paquete incluye la aplicación, los escenarios, el modelo ETA entrenado y el mapa con rutas por calles. Para la demostración usa los escenarios incluidos o ingresa datos ficticios en la mesa.

## 1. Extrae el ZIP y crea el repositorio

1. Extrae **AURA_Streamlit_Despliegue.zip** en una carpeta nueva. Abre en el Explorador de Windows la carpeta que contiene `app.py` y `requirements.txt`.
2. Inicia sesión en GitHub y crea un repositorio llamado `aura-eafit`. Elige **Public** si quieres que la demo sea accesible mediante el enlace, o **Private** si quieres gestionar el acceso. Deja vacías las opciones de README, licencia y archivo .gitignore. Pulsa **Create repository** y copia su URL HTTPS.

En el repositorio deben quedar `app.py`, `requirements.txt` y `.streamlit/config.toml` en la raíz, junto con las carpetas `aura`, `data`, `modelos` y `salidas`. Sube el contenido extraído. Streamlit toma el código desde esa estructura. [Crear un repositorio e importar código](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github) · [Organización de archivos en Streamlit](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/file-organization).

## 2. Sube los archivos desde Windows

1. En la barra de direcciones del Explorador escribe `cmd` y pulsa **Enter**. Ejecuta `dir /a` para confirmar que estás en la carpeta donde está `app.py`.
2. Ejecuta `git --version`. Si CMD no reconoce el comando, instala [Git para Windows](https://git-scm.com/install/windows), cierra CMD y ábrelo otra vez.
3. Copia estos comandos uno por uno. En la URL del repositorio cambia `TU_USUARIO` por tu usuario de GitHub o pega la URL del paso anterior.

```bat
git init -b main
git add .
git status --short
git commit -m "Publicar AURA en Streamlit"
git remote add origin https://github.com/TU_USUARIO/aura-eafit.git
git push -u origin main
```

Si Git muestra **Author identity unknown**, configura tu identidad en esa carpeta y repite `git commit`.

```bat
git config user.name "Tu nombre"
git config user.email "tu-correo-de-github@ejemplo.com"
```

En el primer `push`, autoriza GitHub si se abre el navegador. Después actualiza la página del repositorio y comprueba que la rama `main` muestra `app.py` en el primer nivel. Revisa también que aparezcan `modelos/eta_modelo.joblib` y `.streamlit/config.toml`. [Autenticación de Git en Windows](https://docs.github.com/en/get-started/git-basics/caching-your-github-credentials-in-git).

## 3. Publica la aplicación

1. Entra a [Streamlit Community Cloud](https://share.streamlit.io/) con tu cuenta. Si aún no vinculaste GitHub, selecciona **Connect GitHub account** y autoriza Streamlit en GitHub.
2. Selecciona **Create app** y la opción **Yup, I have an app** para desplegar desde GitHub.
3. Completa los campos con estos valores. Sustituye `TU_USUARIO` por tu cuenta.

| Campo | Valor |
|---|---|
| Repository | `TU_USUARIO/aura-eafit` |
| Branch | `main` |
| Main file path | `app.py` |
| App URL | El subdominio que quieras usar o el sugerido |
| Advanced settings → Python version | `3.12` |
| Advanced settings → Secrets | Déjalo vacío |

4. Pulsa **Save** en **Advanced settings** y luego **Deploy**. Espera la instalación y abre la URL que termina en `.streamlit.app`. [Despliegue en Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy).

Si el repositorio es privado, en la configuración de tu espacio de Streamlit abre **Settings → Linked accounts → Source control → Connect here** y concede el acceso que solicita GitHub. Necesitas permisos de administración sobre el repositorio que vas a desplegar. [Vincular GitHub y autorizar repositorios privados](https://docs.streamlit.io/deploy/streamlit-community-cloud/get-started/connect-your-github-account).

## 4. Comprueba que la demo funciona

1. Abre **Mesa de despacho** y confirma que la barra lateral muestra **ETA híbrido validado**.
2. En **Escenarios**, revisa la comparación y abre **Validación ETA** para comprobar que se muestran las métricas y las curvas.
3. Para probar las calles, vuelve a la mesa. Ingresa `Calle 44 # 52-165, Medellín`, busca la dirección o usa latitud `6.245142` y longitud `-75.573178`. Agrega la solicitud y confirma el despacho. Abre **Mapa operativo → Trayecto** y comprueba la línea por calles y la distancia vial. El fondo usa OpenFreeMap y la ruta se consulta en OSRM. El reloj y el ETA corresponden a la simulación de AURA.

La consulta de ruta envía al proveedor el origen y el destino en coordenadas. Si la consulta falla, el mapa muestra un segmento aproximado y ofrece **Reintentar rutas**.

## 5. Actualiza o diagnostica el despliegue

Para publicar un cambio en la misma rama desde la carpeta del proyecto:

```bat
git add .
git commit -m "Actualizar AURA"
git push
```

Streamlit recoge los cambios de la rama conectada. Si el arranque falla, abre **Manage app** y revisa el primer error en el registro. [Actualizaciones de código y dependencias](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy).

| Problema | Qué revisar |
|---|---|
| El repositorio no aparece | Escribe `TU_USUARIO/aura-eafit` y verifica la cuenta de GitHub conectada y sus permisos. |
| Streamlit no encuentra `app.py` | Selecciona `main` y confirma que `app.py` esté en la raíz de esa rama. |
| Error al instalar o cargar el modelo | Selecciona Python 3.12, conserva las versiones de `requirements.txt` e incluye `modelos/eta_modelo.joblib`. |
| Se ve la mesa, pero faltan las calles o la ruta | Abre **Mapa operativo** en Chrome o Edge con conexión a Internet. Usa **Reintentar** para el fondo o **Reintentar rutas** para el trayecto. |

### Abrir el mismo paquete en Windows

Desde la carpeta extraída, usa Python 3.12 y ejecuta estos comandos en CMD. Abre la **Local URL** que aparezca en la terminal.

```bat
python --version
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m streamlit run app.py
```
