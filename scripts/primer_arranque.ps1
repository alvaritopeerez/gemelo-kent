# Primer arranque completo: levanta el gemelo, espera al relleno de 28 días,
# calibra, ejecuta las pruebas y guarda una muestra de datos reales.
# Todo lo que ocurre queda en registro_arranque.txt.
Set-Location (Split-Path $PSScriptRoot -Parent)
$log = "registro_arranque.txt"
Start-Transcript -Path $log -Force | Out-Null
function Paso($t) { Write-Host "`n===== $(Get-Date -Format 'HH:mm:ss') $t =====" }
Paso "docker version"; docker version --format '{{.Server.Version}}'
Paso "arrancar"; & .\gemelo.ps1 arrancar
Paso "estado"; docker compose ps
Paso "esperando al relleno del historico (4 min)"; Start-Sleep -Seconds 240
docker compose logs --tail 40 conector-ea
$ok = $false
for ($i = 1; $i -le 4 -and -not $ok; $i++) {
  Paso "calibrar (intento $i)"
  docker compose run --rm --no-deps modelos python modelos/calibrar.py --version 1.0
  if (Test-Path modelos/resultados/informe_calibracion.json) { $ok = $true } else { Start-Sleep -Seconds 120 }
}
docker compose restart modelos
Paso "pruebas"; docker compose run --rm --no-deps modelos python -m pytest -q pruebas
Paso "muestra"; & .\gemelo.ps1 muestra
Paso "estado final"; docker compose ps
docker stats --no-stream --format "{{.Name}} {{.MemUsage}} {{.CPUPerc}}"
Paso "logs"; docker compose logs --tail 30
Paso "FIN"
Stop-Transcript | Out-Null
