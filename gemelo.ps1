# Punto único de mando del gemelo en Windows (PowerShell).
#   .\gemelo.ps1 arrancar        levanta producción (datos en vivo de la EA)
#   .\gemelo.ps1 estado          servicios y su salud
#   .\gemelo.ps1 parar           parada ordenada: interfaz, backend, plataforma
#   .\gemelo.ps1 calibrar        calibra y valida MOD-001 y MOD-002 con el historian (4 semanas)
#   .\gemelo.ps1 calibrar-historico [v]  calibra y valida con el histórico de la EA desde 2010
#   .\gemelo.ps1 pruebas         pruebas automatizadas
#   .\gemelo.ps1 validar [desde] validación en operación de MOD-002 (previsiones en vivo frente a lo medido)
#   .\gemelo.ps1 copia           copia de seguridad (InfluxDB, lago, registros)
#   .\gemelo.ps1 restaurar <carpeta>   restaura una copia
#   .\gemelo.ps1 muestra         guarda los datos reales del lago en datos_muestra
#   .\gemelo.ps1 ensayo-arrancar [demo]  entorno de ensayo (reproduce la crecida del 30/11; "demo": AVISO en ~2 min)
#   .\gemelo.ps1 ensayo-parar
#   .\gemelo.ps1 logs [servicio]
# Si PowerShell no deja ejecutar scripts:  powershell -ExecutionPolicy Bypass -File .\gemelo.ps1 arrancar
param([Parameter(Position = 0)][string]$orden = "ayuda", [Parameter(Position = 1)][string]$arg = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Aviso-Nube {
  if ($PSScriptRoot -match 'OneDrive|Dropbox|Google Drive|iCloud') {
    Write-Warning ("El proyecto está en una carpeta sincronizada ($PSScriptRoot). Si la construcción falla con " +
      "'invalid file request', haz clic derecho en la carpeta > 'Mantener siempre en este dispositivo' o cópiala a una carpeta local.")
  }
}
function Preparar-Env {
  Aviso-Nube
  if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Creado .env a partir de .env.example" }
  if (-not (Test-Path .env.dev)) { Copy-Item .env.dev.example .env.dev }
  New-Item -ItemType Directory -Force -Path copias, datos_muestra | Out-Null
}
function Leer-Env($clave) { (Get-Content .env | Where-Object { $_ -match "^$clave=" }) -replace "^$clave=", "" }
$DEV = @("-p", "kent-dev", "-f", "docker-compose.yml", "-f", "docker-compose.dev.yml", "--env-file", ".env.dev")
# Los puertos del ensayo (81xx, 1983...) se pasan también como variables del proceso: tienen prioridad sobre
# cualquier otro origen, así el ensayo nunca intenta ocupar los puertos de producción.
function Con-Puertos-Ensayo([scriptblock]$bloque) {
  $antes = @{}
  Get-Content .env.dev | Where-Object { $_ -match '^PUERTO_[A-Z]+=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2
    $antes[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
    [Environment]::SetEnvironmentVariable($k, $v.Trim(), "Process")
  }
  try { & $bloque } finally { foreach ($k in $antes.Keys) { [Environment]::SetEnvironmentVariable($k, $antes[$k], "Process") } }
}

switch ($orden) {
  "arrancar" {
    Preparar-Env
    # --progress plain: cada paso se escribe una vez (en la terminal de VS Code el progreso animado se repite cientos de veces).
    docker compose --progress plain up -d --build
    if ($LASTEXITCODE -ne 0) { Aviso-Nube; exit $LASTEXITCODE }
    Write-Host "`nInterfaz:  http://localhost:8000  (admin / guardia / consulta; claves en el README)"
    Write-Host "Grafana:   http://localhost:3000"
    Write-Host "Modelos:   http://localhost:8001/docs"
    Write-Host "La primera vez el conector rellena 28 días de histórico: tarda un par de minutos."
  }
  "parar" {
    # Orden inverso al de arranque: primero lo que usa el usuario, al final el bus y las bases de datos.
    docker compose stop grafana servicios
    docker compose stop modelos conector-ea conector-openmeteo historian
    docker compose stop influxdb mosquitto
  }
  "estado" { docker compose ps }
  "logs" { if ($arg) { docker compose logs --tail 100 -f $arg } else { docker compose logs --tail 50 } }
  "calibrar" {
    $v = if ($arg) { $arg } else { "1.2" }
    docker compose run --rm --no-deps modelos python modelos/calibrar.py --version $v
    docker compose restart modelos
  }
  "calibrar-historico" {
    $v = if ($arg) { $arg } else { "2.1" }
    docker compose run --rm --no-deps -v "${PWD}/datos_historicos:/app/datos_historicos:ro" modelos python modelos/calibrar_historico.py --version $v
    docker compose restart modelos
  }
  "pruebas" { docker compose run --rm --no-deps --build modelos python -m pytest -q pruebas }
  "validar" {
    $desde = if ($arg) { $arg } else { "2026-12-05T21:00:00Z" }
    docker compose run --rm --no-deps modelos python modelos/validar_operacion.py --desde $desde
  }
  "copia" {
    Preparar-Env
    $f = Get-Date -Format "yyyyMMdd_HHmmss"
    $dir = "copias/$f"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    docker compose exec -T influxdb influxd backup -portable "/copias/$f/influx" | Out-Host
    docker compose run --rm --no-deps --user root -v "${PWD}/copias:/copias" --entrypoint tar conector-ea czf "/copias/$f/lago.tgz" -C /lago .
    docker compose run --rm --no-deps --user root -v "${PWD}/copias:/copias" -v "kent_registros:/registros" --entrypoint tar conector-ea czf "/copias/$f/registros.tgz" -C /registros .
    Copy-Item -Recurse modelos/repositorio "$dir/repositorio"
    Write-Host "Copia completa en $dir"
  }
  "restaurar" {
    if (-not $arg) { throw "Indica la carpeta: .\gemelo.ps1 restaurar copias\20261208_120000" }
    $f = Split-Path $arg -Leaf
    docker compose stop historian modelos conector-ea
    $u = Leer-Env "INFLUX_ADMIN_USER"; $p = Leer-Env "INFLUX_ADMIN_PASS"
    docker compose exec -T influxdb influx -username $u -password $p -execute "DROP DATABASE kent"
    docker compose exec -T influxdb influxd restore -portable -db kent "/copias/$f/influx"
    docker compose run --rm --no-deps --user root -v "${PWD}/copias:/copias" --entrypoint tar conector-ea xzf "/copias/$f/lago.tgz" -C /lago
    docker compose start conector-ea historian modelos
    Write-Host "Restaurado desde $arg"
  }
  "muestra" {
    docker compose run --rm --no-deps -v "${PWD}/datos_muestra:/salida" --entrypoint sh conector-ea -c "cp -r /lago/raw/ea/readings /salida/ && ls /salida/readings | head"
    Write-Host "Datos reales copiados a datos_muestra/ (se usan en el entorno de ensayo)."
  }
  "ensayo-arrancar" {
    Preparar-Env
    # "demo": las 9 h de calma de la grabación pasan en unos 15 s; desde ahí, a 120x, se ve subir el río: VIGILANCIA a los ~25 s y AVISO a los ~60 s.
    $env:RAPIDO_HASTA = if ($arg -eq "demo") { "2026-11-30T13:00:00Z" } else { "" }
    $env:FACTOR_RAPIDO = "2000"
    # Cada ensayo empieza limpio: los datos del ensayo anterior se borran (los de producción no se tocan).
    # Sin redirigir la salida: en Windows PowerShell, con "Stop", redirigir el stderr de docker lo convierte en error.
    Con-Puertos-Ensayo {
      docker compose --progress plain @DEV down -v
      docker compose --progress plain @DEV up -d --build
    }
    if ($LASTEXITCODE -ne 0) { Write-Warning "El ensayo no arrancó; revisa el mensaje de arriba."; exit $LASTEXITCODE }
    Write-Host "Entorno de ensayo: http://localhost:8100  (Grafana en http://localhost:3100)"
  }
  "ensayo-parar" { Con-Puertos-Ensayo { docker compose @DEV down -v } }
  default { Get-Content $PSCommandPath | Select-Object -First 16 | Write-Host }
}
