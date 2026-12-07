"""Abre la interfaz del gemelo en un navegador real (Chromium, sin pantalla),
entra como técnico de guardia y guarda capturas de la vista de operación y
de la maqueta 3D. Falla si la página da errores de JavaScript o si la
maqueta no llega a dibujarse en 3D (si cae al plano 2D de respaldo).

Lo usa GitHub Actions para comprobar lo que ve el usuario, no solo la API.

Uso: python scripts/capturas.py http://localhost:8100 capturas/ensayo
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from playwright.async_api import async_playwright


async def main(base: str, prefijo: str) -> int:
    Path(prefijo).parent.mkdir(parents=True, exist_ok=True)
    fallos = []
    async with async_playwright() as p:
        nav = await p.chromium.launch(executable_path=os.environ.get("CHROME") or None, args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        pagina = await nav.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5)
        errores = []
        pagina.on("pageerror", lambda e: errores.append(str(e)))
        pagina.on("console", lambda m: errores.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
        await pagina.goto(base + "/entrar")
        await pagina.fill("#u", "guardia")
        await pagina.fill("#c", "guardia-kent")
        await pagina.click("button[type=submit]")
        await pagina.wait_for_url(base + "/")
        await pagina.wait_for_timeout(4000)
        # Si hay plan de actuación abierto, se marca una tarea desde la interfaz, como lo haría el técnico.
        boton = pagina.locator("#actuacion button[data-tarea]").first
        if await boton.count():
            antes = await pagina.locator("#actuacion li.hecha").count()
            await boton.click()
            await pagina.wait_for_timeout(1500)
            if await pagina.locator("#actuacion li.hecha").count() <= antes:
                fallos.append("el botón «Hecho» del plan de actuación no marca la tarea")
        await pagina.screenshot(path=f"{prefijo}_operacion.png")
        await pagina.click('nav button[data-vista="maqueta"]')
        await pagina.wait_for_timeout(12000)
        lienzo = await pagina.locator("#visor canvas").count()
        if not lienzo:
            fallos.append("la maqueta no se dibujó en 3D (plano de respaldo)")
        await pagina.screenshot(path=f"{prefijo}_maqueta_kendal.png")
        await pagina.click('[data-vista3d="cuenca"]')
        await pagina.wait_for_timeout(3000)
        await pagina.screenshot(path=f"{prefijo}_maqueta_cuenca.png")
        await pagina.click('[data-vista3d="kendal"]')
        await pagina.wait_for_timeout(2500)
        await pagina.locator(".etq.grande").first.click()
        await pagina.wait_for_timeout(800)
        ficha = await pagina.locator("#ficha h2").first.inner_text()
        if "Victoria Bridge" not in ficha:
            fallos.append(f"al pulsar la etiqueta de Victoria Bridge la ficha muestra «{ficha}»")
        await pagina.screenshot(path=f"{prefijo}_maqueta_ficha.png")
        await nav.close()
    fallos += [f"error en la página: {e}" for e in errores]
    for f in fallos:
        print(f"[FALLO] {f}")
    print(f"[{'OK' if not fallos else 'FALLO'}] capturas de {base} en {prefijo}_*.png")
    return len(fallos)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1].rstrip("/"), sys.argv[2])))
