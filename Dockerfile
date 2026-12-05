# Imagen común a los servicios en Python del gemelo (conectores, historian,
# modelos y servicios de usuario). Cada servicio corre en su propio
# contenedor con su propio comando; compartir imagen ahorra tiempo de
# construcción y garantiza las mismas versiones de bibliotecas en todos.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 GEMELO_RAIZ=/app TZ=UTC
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY comun/ comun/
COPY config/ config/
COPY conectores/ conectores/
COPY historian/ historian/
COPY modelos/ modelos/
COPY servicios/ servicios/
COPY maqueta/ maqueta/
COPY pruebas/ pruebas/

RUN useradd -m -u 1000 gemelo && mkdir -p /lago /registros && chown -R gemelo /app /lago /registros
USER gemelo
