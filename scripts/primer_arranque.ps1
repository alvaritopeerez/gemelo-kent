# Primer arranque en una máquina nueva (Windows), con doble clic en PRIMER_ARRANQUE.bat.
# Comprueba Docker, levanta el gemelo con gemelo.ps1, espera a que la interfaz
# responda y la abre en el navegador. No calibra ni toca los datos de ejemplo.
# Lo que ocurre queda en registro_arranque.txt.
Set-Location (Split-Path $PSScriptRoot -Parent)
$log = Join-Path (Get-Location) "registro_arranque.txt"
Start-Transcript -Path $log -Force | Out-Null
try {
  Write-Host "== Gemelo digital del rio Kent: primer arranque =="
  docker version --format "Docker {{.Server.Version}}" 2>$null
  if ($LASTEXITCODE -ne 0) {
    Write-Warning "Docker no responde. Abre Docker Desktop, espera a que diga 'Engine running' y vuelve a lanzar PRIMER_ARRANQUE.bat."
    exit 1
  }
  & "$PWD\gemelo.ps1" arrancar
  if ($LASTEXITCODE -ne 0) { Write-Warning "El arranque fallo; el detalle esta arriba y en registro_arranque.txt."; exit 1 }
  Write-Host "`nEsperando a que la interfaz responda..."
  $ok = $false
  for ($i = 0; $i -lt 60 -and -not $ok; $i++) {
    try { $r = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:8000/entrar" -TimeoutSec 5; $ok = $r.StatusCode -eq 200 } catch { Start-Sleep -Seconds 3 }
  }
  if (-not $ok) { Write-Warning "La interfaz no responde en http://localhost:8000. Prueba: .\gemelo.ps1 estado"; exit 1 }
  & "$PWD\gemelo.ps1" estado
  Write-Host "`nListo. Interfaz: http://localhost:8000 (usuario guardia, clave guardia-kent; admin / admin-kent)."
  Write-Host "Ensayo con la crecida del 30/11: powershell -ExecutionPolicy Bypass -File .\gemelo.ps1 ensayo-arrancar demo -> http://localhost:8100"
  Start-Process "http://localhost:8000"
} finally {
  Stop-Transcript | Out-Null
}
