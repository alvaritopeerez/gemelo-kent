# Gemelo digital del río Kent en Kendal

Proyecto final de Empresa Inteligente y Gemelos Digitales (UIE, curso 2026-2027). Autor: Álvaro Pérez Otero.

El gemelo vigila el tramo urbano del río Kent en Kendal (Cumbria, Reino Unido) con los datos en tiempo real que publica la Environment Agency: nivel en Victoria Bridge, nivel en tres estaciones aguas arriba (Bowston, Sprint Mill y Mint Bridge) y lluvia en tres pluviómetros. Prevé el nivel en Victoria Bridge a una y dos horas y recomienda al técnico de guardia qué hacer. El técnico acepta o rechaza la recomendación desde la interfaz, y su respuesta vuelve al gemelo.

Datos: Environment Agency, *real-time flood-monitoring API*, Open Government Licence v3.0. Previsión de lluvia: Open-Meteo (CC BY 4.0). Los umbrales y el protocolo de actuación son supuestos del proyecto y no los oficiales de la Environment Agency.

## Probarlo en otra máquina (Windows)

1. Instalar y abrir Docker Desktop, y esperar a que indique que el motor está en marcha.
2. Descargar el repositorio (en GitHub, **Code > Download ZIP**) y descomprimirlo en una carpeta local, **no** en OneDrive ni en otra carpeta sincronizada.
3. Doble clic en `PRIMER_ARRANQUE.bat`. Construye y levanta el gemelo (la primera vez tarda unos minutos) y abre http://localhost:8000. Usuario `guardia`, clave `guardia-kent`.
4. Para ver una crecida real sin esperar a que llueva: `powershell -ExecutionPolicy Bypass -File .\gemelo.ps1 ensayo-arrancar demo` y abrir http://localhost:8100; en poco más de un minuto pasa por VIGILANCIA y llega a AVISO.

Los ficheros descargados de Internet pueden estar bloqueados para PowerShell; `PRIMER_ARRANQUE.bat` y la forma `powershell -ExecutionPolicy Bypass -File …` lo evitan sin cambiar la configuración del equipo.

## Qué hace falta

- Docker Desktop (Windows o macOS) o Docker Engine con el plugin compose (Linux).
- Conexión a Internet: la primera vez para construir la imagen y, siempre, para leer la API.
- Puertos libres en la máquina: 8000, 8001, 3000, 1883 y 8086. El entorno de ensayo usa 8100, 8101, 3100, 1983 y 8186.

## Arranque, parada y operación

En Windows se usa `gemelo.ps1` desde PowerShell; en Linux o macOS, `gemelo.sh` con las mismas órdenes.

| Orden | Qué hace |
|---|---|
| `.\gemelo.ps1 arrancar` | Crea `.env` si no existe, construye la imagen y levanta todo en orden: bus y bases de datos, conectores y backend, interfaz |
| `.\gemelo.ps1 estado` | Lista los contenedores y su salud |
| `.\gemelo.ps1 parar` | Parada ordenada en sentido inverso: interfaz, backend, plataforma |
| `.\gemelo.ps1 logs [servicio]` | Registro centralizado (todos o uno) |
| `.\gemelo.ps1 calibrar [versión]` (por defecto 1.2; no reutilices 1.0 ni 1.1, son el histórico) | Calibra y valida MOD-001 y MOD-002 con las cuatro semanas del historian. La versión desplegada es la 2.0, del histórico (fila siguiente); el servicio carga siempre la versión más alta |
| `.\gemelo.ps1 calibrar-historico [versión]` (por defecto 2.1) | Calibra y valida con el histórico de 15 min de la EA desde 2010 (`datos_historicos/`, lo baja el flujo «Descargar el histórico de la EA» de GitHub Actions): validación fuera de año, σ por tramos de nivel y reproducción de MOD-003 en 16 años. Resultados en `modelos/resultados/informe_historico.json` |
| `.\gemelo.ps1 pruebas` | Reconstruye la imagen con el código actual y ejecuta las pruebas automatizadas dentro del contenedor |
| `.\gemelo.ps1 validar [desde]` | Validación en operación: compara las previsiones publicadas en vivo con lo medido después |
| `.\gemelo.ps1 copia` | Copia de seguridad en `copias/<fecha>`: InfluxDB, lago, registros y repositorio de modelos |
| `.\gemelo.ps1 restaurar copias\<fecha>` | Restaura una copia |
| `.\gemelo.ps1 muestra` | Copia las lecturas reales del lago a `datos_muestra/` para el entorno de ensayo |
| `.\gemelo.ps1 ensayo-arrancar [demo]` / `ensayo-parar` | Entorno de ensayo: reproduce la crecida real del 30/11 guardada en `datos_muestra/`, acelerada 120 veces, con volúmenes y puertos propios (http://localhost:8100). Con `demo` pasa la calma en segundos y llega a AVISO en poco más de un minuto; siempre arranca limpio |

**Importante: carpetas sincronizadas (OneDrive, Dropbox…).** OneDrive puede dejar en el disco solo un marcador de los ficheros que no se han abierto hace tiempo y descargarlos cuando alguien los abre. Docker no pide esa descarga, así que la construcción falla con «invalid file request». Recién descomprimido suele funcionar, porque los ficheros acaban de escribirse en el disco, pero puede fallar días después. Hay dos soluciones:

- Clic derecho en la carpeta del proyecto > **Mantener siempre en este dispositivo**, y volver a lanzar `.\gemelo.ps1 arrancar`.
- O, mejor, descomprimirlo en una carpeta local, por ejemplo `C:\Users\<tú>\PycharmProjects\gemelo-kent`.

`gemelo.ps1` avisa si detecta que el proyecto está en una de esas carpetas.

Si PowerShell no deja ejecutar el script: `powershell -ExecutionPolicy Bypass -File .\gemelo.ps1 arrancar`.

La primera vez, el conector rellena los últimos 28 días de histórico (es lo que guarda la API). Tarda uno o dos minutos. Después consulta la API cada dos minutos y solo pide lo que le falta.

## Accesos

| Dirección | Qué es |
|---|---|
| http://localhost:8000 | Punto único de acceso: operación, maqueta 3D, alertas y administración |
| http://localhost:3000 | Cuadro de mando en Grafana (lectura anónima) |
| http://localhost:8001/docs | API del servicio de modelos (entradas, salidas y parámetros de cada modelo) |

Usuarios de demostración de la interfaz (cámbialos con `python scripts/crear_usuario.py <nombre> <rol> <clave>`):

| Usuario | Rol | Clave |
|---|---|---|
| admin | administrador | admin-kent |
| guardia | operador | guardia-kent |
| consulta | usuario | consulta-kent |

## Estructura del repositorio

```
config/catalogo_tags.json     catálogo de señales: fuente única para conector, maqueta y documentación
comun/                        V/Q/K, catálogo y utilidades (MQTT, InfluxDB, alertas, parada limpia)
conectores/                   un conector por sistema externo: Environment Agency y Open-Meteo
historian/                    del bus a InfluxDB, con V, Q, K y marca de ensayo
modelos/                      MOD-001 a MOD-004, calibración, servicio y repositorio versionado
datos_historicos/             series de 15 min de la EA desde 2010 (Hydrology API), comprimidas
maqueta/geografia/            relieve (Terrain Tiles, AWS) y ríos, edificios y viales (OpenStreetMap) de la maqueta 3D
servicios/web/vendor/         three.js r170 (MIT), servido por el gemelo para que el visor funcione sin Internet
servicios/                    alertas, recomendación, maqueta, salud, auditoría e interfaz web
maqueta/                      estructura jerárquica, generador y modelo glTF
grafana/                      fuente de datos y cuadro de mando aprovisionados
mosquitto/                    broker con usuarios y lista blanca de escritura por servicio
pruebas/                      pruebas automatizadas (pytest)
docs/                         figuras y verificación requisito a requisito
docker-compose.yml            producción
docker-compose.dev.yml        superposición para el entorno de ensayo
```

## Copia de seguridad y restauración

`.\gemelo.ps1 copia` deja en `copias/AAAAMMDD_HHMMSS/` la copia portable de InfluxDB, el lago comprimido, los registros de auditoría y alertas, y el repositorio de modelos. Para restaurar en esta máquina o en otra, con el gemelo arrancado: `.\gemelo.ps1 restaurar copias\AAAAMMDD_HHMMSS`. La restauración borra la base de datos `kent` y la sustituye por la de la copia.

## Si algo falla

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| La interfaz dice SIN DATOS | El conector aún está rellenando o el modelo no está calibrado | Esperar dos minutos; `.\gemelo.ps1 logs conector-ea`; calibrar |
| Alerta «Sin comunicación con la estación…» | La API no responde para esa estación | El gemelo sigue con la variante reducida del modelo; si es general, usar el entorno de ensayo |
| El visor 3D sale en blanco | Sin acceso a cdn.jsdelivr.net | Aparece un plano 2D de respaldo con la misma información |
| `port is already allocated` | Otro programa usa el puerto | Cambiar el puerto en `.env` |
