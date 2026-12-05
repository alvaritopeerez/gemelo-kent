# Primer arranque completo: levanta el gemelo, espera al relleno de 28 dias,
# calibra, ejecuta las pruebas y guarda una muestra de datos reales.
# Todo lo que ocurre queda en registro_arranque.txt.
# Importante: el proyecto debe estar en una carpeta local, no en OneDrive
# (Docker no puede leer los ficheros que OneDrive convierte en marcadores).
Set-Location (Split-Path $PSScriptRoot -Parent)
$log = Join-Path (Get-Location) "registro_arranque.txt"
"" | Out-File -Encoding utf8 $log
function Paso($t) { $l = "`n===== $(Get-Date -Format 'HH:mm:ss') $t ====="; Write-Host $l; $l | Out-File -Encoding utf8 -Append $log }
function D([string]$a) { cmd /c "docker $a 2>&1" | ForEach-Object { Write-Host $_; $_ | Out-File -Encoding utf8 -Append $log } }
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path .env.dev)) { Copy-Item .env.dev.example .env.dev }
New-Item -ItemType Directory -Force -Path copias, datos_muestra | Out-Null
Paso "docker version"; D "version --format {{.Server.Version}}"
Paso "construir"; D "compose build --progress plain"
Paso "arrancar"; D "compose up -d"
Paso "estado"; D "compose ps"
Paso "esperando al relleno del historico (4 min)"; Start-Sleep -Seconds 240
D "compose logs --tail 40 conector-ea"
D "compose logs --tail 20 historian"
$ok = $false
for ($i = 1; $i -le 4 -and -not $ok; $i++) {
  Paso "calibrar (intento $i)"
  D "compose run --rm --no-deps modelos python modelos/calibrar.py --version 1.0"
  if (Test-Path modelos/resultados/informe_calibracion.json) { $ok = $true } else { Start-Sleep -Seconds 120 }
}
D "compose restart modelos"
Paso "pruebas"; D "compose run --rm --no-deps modelos python -m pytest -q pruebas"
Paso "muestra"; D "compose run --rm --no-deps -v ""$((Get-Location).Path)\datos_muestra:/salida"" --entrypoint sh conector-ea -c ""cp -r /lago/raw/ea/readings /salida/ && ls /salida/readings | head"""
Paso "estado final"; D "compose ps"
D "stats --no-stream --format ""{{.Name}} {{.MemUsage}} {{.CPUPerc}}"""
Paso "logs"; D "compose logs --tail 40"
Paso "FIN"
