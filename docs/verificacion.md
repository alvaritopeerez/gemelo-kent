# Verificación requisito a requisito

Resultados de las pruebas del 05/12/2026 y siguientes.

| Requisito | Resultado | Evidencia |
|---|---|---|
| REQ-0010 | cumple | El conector sondea cada 120 s las siete señales (`compose logs conector-ea`). El pluviómetro 585022 responde sin lecturas y se marca con Q=1 (motivo «sin_datos»). |
| REQ-0011 | cumple | Inspección del historian: cada punto lleva v, q, k y la marca UTC de la EA (prueba test_linea_con_vqk_y_marca_temporal). |
| REQ-0012 | cumple | Pruebas de pytest de calidad del dato (8 casos). El umbral de congelado se subió de 6 a 24 h al ver con datos reales que el Mint repite su nivel durante horas con caudal bajo. |
| REQ-0013 | cumple | Pytest y ensayo de corte en vivo sobre KENT_BOW.level: a los 65 s la señal pasa a Q=1 con motivo «comunicacion» y llega una sola alerta (registro_tarea.txt (05/12/2026)). |
| REQ-0014 | cumple | Se paró el conector 2 min y se volvió a arrancar: recuperó su última marca («estado recuperado: 6 tags») y pidió con `since` solo lo pendiente; el historian no presenta huecos en ese intervalo. |
| REQ-0015 | cumple | El lago guarda cada respuesta cruda en raw/ea/readings/<fecha>/ (49 ficheros en la primera hora). La calibración v1.1 se hizo leyendo del lago. |
| REQ-0016 | cumple | Pruebas test_nomenclatura_de_tags, test_cada_tag_apunta_a_un_elemento_de_la_maqueta y test_cada_tag_de_la_maqueta_esta_en_el_catalogo. |
| REQ-0017 | cumple | Primer arranque: histórico desde el 07/11/2026 20:15 UTC hasta el 05/12/2026 (2 686 pasos de 15 min). |
| REQ-0018 | cumple | KNT_CUE.rainfall_fcst_1h y _3h publicadas con Q=0 (0,0 y 0,1 mm el 05/12 a las 20:26 UTC). |
| REQ-0020 | cumple | v2.0, validación por año hidrológico (2010-2026, 18 años): habilidad en subida a 1 h de 0,95 en conjunto y nunca menor de 0,90 en ningún año (umbral 0,2). |
| REQ-0021 | cumple | v2.0, fuera de año: RMSE a 1 h de 0,6 cm en todo el periodo y 2,1 cm en subida (umbral 5 cm); 4,0 cm en la subida de Desmond (5/12/2015). |
| REQ-0022 | cumple | v2.0, fuera de año: RMSE a 2 h de 1,5 cm en todo el periodo y 4,9 cm en subida (umbral 10 cm); 7,1 cm en la subida de Desmond. |
| REQ-0023 | cumple | Inspección de los mensajes GD.KENT_VB.level_pred_*: campo intervalo90. |
| REQ-0024 | cumple | Ensayo de corte de Bowston: la previsión continúa y la recomendación indica «variante reducido». |
| REQ-0025 | cumple | Inspección de modelos/servicio.py: aviso en la recomendación y alerta de categoría modelo fuera del rango validado [1,115; 3,86] m + 10 cm (v2.0). |
| REQ-0026 | cumple | v2.0, por año hidrológico: en los 188 meses con alguna crecida, la simulación libre del Mint tiene una NSE mediana de 0,56 (umbral 0,5); en el 58 % de los meses supera 0,5. |
| REQ-0027 | cumple | API documentada en http://localhost:8001/docs con /modelos, /modelos/{id}, /modelos/MOD-002/ejecutar y /modelos/MOD-001/simular. |
| REQ-0030 | cumple | Entorno de ensayo con la crecida del 30/11: el servicio de modelos calcula en cuanto llega la lectura (bucle de 2 s) y la alerta de AVISO se registró en el mismo segundo que el cambio de estado (20:40:46 UTC). |
| REQ-0031 | cumple | Inspección de la recomendación en vivo: seis fundamentos (nivel, previsión con intervalo, probabilidad, variante, previsión de lluvia, aviso de variante). |
| REQ-0032 | cumple | Prueba de aceptación: el usuario guardia acepta la recomendación 8e136e3b; queda en GD.KENT.recommendation.feedback y en la auditoría. Al aceptarla se abre el plan de actuación; GitHub Actions marca una tarea y comprueba que la maqueta ve las barreras. |
| REQ-0033 | cumple | Prueba test_decision_escalonada (cuatro estados). |
| REQ-0034 | cumple | Prueba test_diagnostico_modos_de_fallo (FM-01 a FM-06) y FM-01 en vivo con el ensayo de corte y con el pluviómetro 585022; alerta «Resuelto» al terminar. |
| REQ-0035 | cumple | Pytest y prueba en vivo: con las mismas alertas, consulta ve 0, guardia 4 y admin 38. |
| REQ-0036 | cumple | Las alertas de VIGILANCIA, AVISO y la respuesta del técnico aparecieron en la vista de alertas sin recargar la página (Server-Sent Events). |
| REQ-0037 | cumple | Prueba test_discrepancia_asbuilt_genera_alerta (estación suspendida). |
| REQ-0040 | cumple | Con el conector parado, alarma «Servicio sin latido: conector-ea» a los 6 s de superar los 90 s; «Servicio recuperado» al arrancarlo. |
| REQ-0041 | cumple | Pytest (401 sin credenciales, 403 por rol) y prueba en vivo: consulta y guardia reciben 403 en salud y ensayos; sin credenciales o con clave errónea, 401. |
| REQ-0042 | cumple | auditoria.jsonl registra inicios de sesión (formulario y basic), accesos denegados, ensayos, respuestas y arranques y paradas. |
| REQ-0043 | cumple | Publicación anónima: «Connection Refused: not authorised». El usuario conector publica en kendal/GD/KENT/… y el suscriptor no recibe nada (código 27, tiempo agotado); el administrador sí (código 0). |
| REQ-0044 | cumple | Inspección: puertos publicados en 127.0.0.1; consultas externas a https://. |
| REQ-0045 | no cumple | TLS en el bus y en la web preparado en mosquitto.conf pero no activado. |
| REQ-0050 | cumple | GitHub Actions en una máquina Ubuntu limpia (desde el 06/12/2026; última ejecución el 08/12/2026): construcción, producción con datos reales, ensayo hasta AVISO, pruebas, copia y parada ordenada. https://github.com/alvaritopeerez/gemelo-kent/actions/runs/48094182184 |
| REQ-0051 | cumple | Copia portable de InfluxDB y del lago; restauración en una base aparte con el mismo número de puntos (13 688 frente a 13 688). |
| REQ-0052 | cumple | Proyecto kent-dev en paralelo a producción (puertos 81xx, volúmenes propios) reproduciendo 5 371 lecturas reales desde el 30/11 04:00 a 120×. |
| REQ-0053 | cumple | `gemelo.ps1 pruebas`: 36 pruebas superadas dentro del contenedor (08/12/2026). |
| REQ-0054 | cumple | Parada en tres escalones del entorno de ensayo: todos los servicios registran «señal de parada recibida; cerrando de forma ordenada» y salen con código 0. La primera prueba reveló que la interfaz esperaba a cerrar las conexiones push abiertas y Docker la mataba (código 137); se corrigió con un tiempo de cierre de 3 s. |
| REQ-0060 | cumple | Inspección: estilo.css y tablero de Grafana usan los mismos umbrales y colores de estado. |
| REQ-0061 | cumple | Demostración en el navegador: la maqueta 3D (glTF generado de estructura.json) colorea cada estación según su Q y K y, al pulsar una, abre su ficha con tags, valor y calidad; sin conexión a la CDN carga el plano 2D. |
| REQ-0062 | cumple | Análisis: 13 688 muestras del primer mes; con ~40 B por punto, un año son unos 2 MB en InfluxDB y unos 600 MB de lago, muy por debajo de 1 GB. |
