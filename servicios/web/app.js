// Interfaz del gemelo. Solo muestra y pide: no calcula ningún modelo.
const $ = (s) => document.querySelector(s);
const coma = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x)) ? "—" : Number(x).toFixed(d).replace(".", ",");
const COLORES = { ok: "#2e7d32", incoherente: "#e07000", comunicacion: "#c00000", sin_datos: "#8a949e" };
const NIVELES = ["KENT_VB.level", "KENT_BOW.level", "SPRINT_SM.level", "MINT_MB.level"];
const COLOR_TAG = { "KENT_VB.level": "#1f4e79", "KENT_BOW.level": "#5b9bd5", "SPRINT_SM.level": "#70ad47", "MINT_MB.level": "#ed7d31" };
const NOMBRE_TAG = { "KENT_VB.level": "Kent en Victoria Bridge (Kendal)", "KENT_BOW.level": "Kent en Bowston", "SPRINT_SM.level": "Sprint en Sprint Mill",
  "MINT_MB.level": "Mint en Mint Bridge", "PLU_584772.rainfall": "Lluvia, pluviómetro este", "PLU_585512.rainfall": "Lluvia, pluviómetro norte",
  "PLU_585022.rainfall": "Lluvia, pluviómetro alto Kent", "KNT_CUE.rainfall_fcst_3h": "Lluvia prevista 3 h (Open-Meteo)",
  "GD.KENT_VB.level_pred_1h": "Previsión a 1 h (MOD-002)", "GD.KENT_VB.level_pred_2h": "Previsión a 2 h (MOD-002)",
  "GD.KENT_VB.p_aviso_2h": "Probabilidad de superar 2,0 m (MOD-003)", "GD.KENT.state": "Estado del gemelo (MOD-003)" };
const fecha = (t) => { const d = new Date(t); return `${String(d.getUTCDate()).padStart(2, "0")}/${String(d.getUTCMonth() + 1).padStart(2, "0")} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`; };
// Edad del dato junto a cada valor (sesión 12): «1,42 m (hace 26 min)» no es lo mismo que «hace 4 s».
function hace(ts) {
  const s = (Date.now() - Date.parse(ts)) / 1000;
  if (!Number.isFinite(s)) return "";
  if (s < 90) return `hace ${Math.max(0, Math.round(s))} s`;
  if (s < 5400) return `hace ${Math.round(s / 60)} min`;
  if (s < 172800) return `hace ${Math.round(s / 3600)} h`;
  // Más de dos días: es una reproducción (entorno de ensayo) o un dato viejo; mejor la fecha que «hace 6 días».
  const d = new Date(Date.parse(ts));
  return `del ${String(d.getUTCDate()).padStart(2, "0")}/${String(d.getUTCMonth() + 1).padStart(2, "0")} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")} UTC`;
}
let yo = { rol: "usuario" };
let estadoActual = {};

async function api(ruta, opciones = {}) {
  const r = await fetch(ruta, { headers: { "Content-Type": "application/json" }, ...opciones });
  if (r.status === 401) { location.href = "/entrar"; throw new Error("sesión caducada"); }
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return (await r.json()).datos;
}

// ------------------------------------------------------------ navegación
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("nav button, .vista").forEach((x) => x.classList.remove("activa"));
  b.classList.add("activa");
  $(`#v-${b.dataset.vista}`).classList.add("activa");
  if (b.dataset.vista === "maqueta") iniciarMaqueta();
  if (b.dataset.vista === "admin") cargarAdmin();
}));

// ------------------------------------------------------------ operación
function pintarEstado(d) {
  estadoActual = d;
  const s = d.senales || {};
  const st = d.estado;
  const eg = $("#estado-global");
  eg.className = "estado " + (st ? `e-${st.v}` : "e-sin");
  eg.textContent = st ? st.texto || ["NORMAL", "VIGILANCIA", "AVISO", "ALERTA"][st.v] : "SIN DATOS";
  const vb = s["KENT_VB.level"];
  $("#c-obs").textContent = vb ? `${coma(vb.v)} m` : "—";
  $("#c-p1").textContent = s["GD.KENT_VB.level_pred_1h"] ? `${coma(s["GD.KENT_VB.level_pred_1h"].v)} m` : "—";
  $("#c-p2").textContent = s["GD.KENT_VB.level_pred_2h"] ? `${coma(s["GD.KENT_VB.level_pred_2h"].v)} m` : "—";
  const p = s["GD.KENT_VB.p_aviso_2h"];
  $("#c-prob").textContent = p ? `${Math.round(p.v * 100)} %` : "—";
  // Si la señal está obsoleta, la hora que importa es la del último dato, no la de la comprobación.
  const tsVB = vb && vb.ultimo_dato ? vb.ultimo_dato : vb && vb.ts;
  $("#c-ts").textContent = vb ? `Última lectura: ${fecha(Date.parse(tsVB))} UTC, ${hace(tsVB)} (Q=${vb.q}, K=${vb.k})`
    + (vb.motivo === "obsoleto" ? " · la EA no ha publicado datos nuevos" : vb.motivo === "comunicacion" ? " · la API no responde" : "") : "";
  $("#c-obs").style.color = vb && vb.v >= 2.66 ? "var(--alerta)" : vb && vb.v >= 2.0 ? "var(--aviso)" : "";
  $("#tarjeta-rec").className = "tarjeta borde-" + (st ? st.v : "sin");
  reglaVB(vb, s["GD.KENT_VB.level_pred_1h"], s["GD.KENT_VB.level_pred_2h"]);
  pintarRecomendacion(d.recomendacion);
  pintarActuacion(d.actuacion);
  const tb = $("#tabla-senales tbody");
  tb.innerHTML = "";
  Object.keys(s).sort().forEach((t) => {
    const m = s[t];
    if (t === "GD.KENT.recommendation" || t === "GD.KENT.recommendation.feedback") return;
    const tr = document.createElement("tr");
    const v = typeof m.v === "number" ? coma(m.v, 3) : (m.v ?? "—");
    tr.innerHTML = `<td><code>${t}</code>${m.ensayo ? " <em>(ensayo)</em>" : ""}</td><td>${NOMBRE_TAG[t] || ""}</td><td>${v} ${m.unidad || ""}</td>
      <td><span class="pill ${m.q ? "mal" : "bien"}">${m.q}</span></td><td><span class="pill ${m.k && m.k !== 30 ? "mal" : "bien"}">${m.k}</span></td>
      <td>${m.ts} <span class="edad">(${hace(m.ts)})</span></td>`;
    tb.appendChild(tr);
  });
}

// Regla horizontal de Victoria Bridge: dónde está el río respecto a los umbrales y al máximo de 2015.
function reglaVB(vb, p1, p2) {
  const W = Math.max(400, Math.round($("#regla-vb").clientWidth || 600)), H = 74, x0 = 10, x1 = W - 14, max = 4.0;
  const x = (v) => x0 + Math.min(max, Math.max(0, v)) / max * (x1 - x0);
  let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" font-size="11" class="regla">`;
  svg += `<rect x="${x0}" y="22" width="${x(2.0) - x0}" height="16" fill="#dfeee0"/>`;
  svg += `<rect x="${x(2.0)}" y="22" width="${x(2.66) - x(2.0)}" height="16" fill="#fde3c8"/>`;
  svg += `<rect x="${x(2.66)}" y="22" width="${x1 - x(2.66)}" height="16" fill="#f6cccc"/>`;
  if (vb && typeof vb.v === "number") svg += `<rect x="${x0}" y="26" width="${x(vb.v) - x0}" height="8" rx="4" fill="#2f7fd0"/>`;
  for (const [v, t, c] of [[2.0, "aviso 2,0", "#e07000"], [2.66, "alerta 2,66", "#c00000"], [3.86, "Desmond 3,86", "#3a3a3a"]]) {
    svg += `<line x1="${x(v)}" x2="${x(v)}" y1="16" y2="44" stroke="${c}" stroke-width="2"/><text x="${x(v)}" y="12" text-anchor="${v > 3.5 ? "end" : "middle"}" fill="${c}">${t}</text>`;
  }
  for (const [p, t, lado] of [[p1, "1 h", -1], [p2, "2 h", 1]]) {
    if (p && typeof p.v === "number") svg += `<path d="M${x(p.v)},40 l-6,10 h12 z" fill="#ff8a1f"/>`
      + `<text x="${x(p.v) + lado * 4}" y="62" text-anchor="${lado < 0 ? "end" : "start"}" fill="#b35c00">${t}</text>`;
  }
  for (let v = 0; v <= max; v += 1) svg += `<text x="${x(v)}" y="${H - 1}" text-anchor="middle" fill="#8a949e">${v} m</text>`;
  $("#regla-vb").innerHTML = svg + "</svg>";
}

function pintarRecomendacion(r) {
  if (!r) return;
  $("#rec-texto").textContent = `${r.estado_texto}: ${r.v}`;
  $("#rec-fundamentos").innerHTML = (r.fundamentos || []).map((f) => `<li>${f}</li>`).join("");
  $("#tarjeta-rec").dataset.id = r.id;
  $("#rec-respuesta").textContent = r.respuesta ? `Respuesta: ${r.respuesta.decision} por ${r.respuesta.usuario}` : "";
}

async function responder(decision) {
  const id = $("#tarjeta-rec").dataset.id;
  if (!id) return;
  try {
    const fb = await api(`/api/recomendacion/${id}/respuesta`, { method: "POST",
      body: JSON.stringify({ decision, comentario: $("#rec-comentario").value }) });
    $("#rec-respuesta").textContent = `Respuesta registrada: ${fb.decision} por ${fb.usuario}`
      + (fb.decision === "aceptada" && fb.actuacion && !fb.actuacion.cerrada ? ". Se abre el plan de actuación." : "");
    $("#rec-comentario").value = "";
    pintarActuacion(fb.actuacion);
  } catch (e) { $("#rec-respuesta").textContent = "No se pudo registrar: " + e.message; }
}

// Plan de actuación: lo que se abre al aceptar una recomendación. El técnico marca cada tarea al hacerla.
function hora(ts) { const d = new Date(Date.parse(ts)); return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")} UTC`; }
function pintarActuacion(a) {
  const caja = $("#actuacion");
  if (!a || !a.tareas) { caja.innerHTML = ""; return; }
  const puede = ROLES[yo.rol] >= 2 && !a.cerrada;
  const filas = a.tareas.map((t) => t.hecha
    ? `<li class="hecha"><span class="marca">✓</span>${t.texto} <small>${t.hecha.usuario}, ${hora(t.hecha.ts)}</small></li>`
    : `<li><span class="marca"></span>${t.texto} ${puede ? `<button data-tarea="${t.id}">Hecho</button>` : "<small>pendiente</small>"}</li>`).join("");
  const hechas = a.tareas.filter((t) => t.hecha).length;
  caja.innerHTML = `<h3>Plan de actuación · ${a.estado} <small>${a.cerrada ? `cerrado a las ${hora(a.cerrada)}` : `${hechas} de ${a.tareas.length} hechas · abierto a las ${hora(a.abierta)}`}</small></h3><ul>${filas}</ul>`;
  caja.classList.toggle("cerrada", !!a.cerrada);
  caja.querySelectorAll("button[data-tarea]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    try { pintarActuacion(await api(`/api/actuacion/tareas/${b.dataset.tarea}`, { method: "POST" })); }
    catch (e) { b.disabled = false; errorTarea(e); }
  }));
}
function errorTarea(e) { $("#rec-respuesta").textContent = "No se pudo registrar: " + e.message; }
$("#rec-aceptar").addEventListener("click", () => responder("aceptada"));
$("#rec-rechazar").addEventListener("click", () => responder("rechazada"));

async function grafica() {
  const series = {};
  for (const t of NIVELES) {
    try { series[t] = await api(`/api/historico_reciente?tag=${t}&pasos=800`); } catch { series[t] = []; }
  }
  // Ventana de 48 h que termina en la última lectura (funciona igual en vivo y en reproducción)
  const ultimo = Math.max(...Object.values(series).flat().map((m) => m.ts));
  for (const t of Object.keys(series)) series[t] = series[t].filter((m) => m.ts >= ultimo - 48 * 3600e3);
  const todos = Object.values(series).flat().filter((m) => typeof m.v === "number");
  if (!todos.length) { $("#grafica").innerHTML = '<p class="nota">Sin histórico todavía.</p>'; return; }
  const s = estadoActual.senales || {};
  const preds = ["GD.KENT_VB.level_pred_1h", "GD.KENT_VB.level_pred_2h"].map((t) => s[t]).filter(Boolean)
    .map((m) => ({ t: Date.parse(m.objetivo?.replace(" ", "T") || m.ts), v: m.v }));
  const ts = todos.map((m) => m.ts).concat(preds.map((p) => p.t));
  const t0 = Math.min(...ts), t1 = Math.max(...ts);
  const vs = todos.map((m) => m.v).concat(preds.map((p) => p.v), [2.0]);
  const v0 = Math.max(0, Math.min(...vs) - 0.1), v1 = Math.max(...vs) + 0.1;
  const W = Math.max(700, Math.round($("#grafica").clientWidth || 1000)), H = 300, m = 44;  // ocupa todo el ancho de la tarjeta
  const x = (t) => m + (t - t0) / Math.max(1, t1 - t0) * (W - 2 * m);
  const y = (v) => H - m + -(v - v0) / (v1 - v0) * (H - 2 * m);
  let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" font-size="11">`;
  for (let k = 0; k <= 4; k++) {
    const v = v0 + (v1 - v0) * k / 4;
    svg += `<line x1="${m}" x2="${W - m}" y1="${y(v)}" y2="${y(v)}" stroke="#e3e8ee"/><text x="4" y="${y(v) + 4}" fill="#5f6b7a">${coma(v)}</text>`;
  }
  svg += `<line x1="${m}" x2="${W - m}" y1="${y(2.0)}" y2="${y(2.0)}" stroke="#e07000" stroke-dasharray="6 4"/><text x="${W - m + 4}" y="${y(2.0) + 4}" fill="#e07000">2,0</text>`;
  if (v1 >= 2.66) svg += `<line x1="${m}" x2="${W - m}" y1="${y(2.66)}" y2="${y(2.66)}" stroke="#c00000" stroke-dasharray="6 4"/><text x="${W - m + 4}" y="${y(2.66) + 4}" fill="#c00000">2,66</text>`;
  for (const [t, serie] of Object.entries(series)) {
    const buenos = serie.filter((p) => typeof p.v === "number");
    const d = buenos.filter((p) => !p.q && (!p.k || p.k === 30)).map((p, i) => `${i ? "L" : "M"}${x(p.ts).toFixed(1)},${y(p.v).toFixed(1)}`).join("");
    svg += `<path d="${d}" fill="none" stroke="${COLOR_TAG[t]}" stroke-width="${t === "KENT_VB.level" ? 2.2 : 1.2}"/>`;
    buenos.filter((p) => p.q || (p.k && p.k !== 30)).forEach((p) => { svg += `<circle cx="${x(p.ts)}" cy="${y(p.v)}" r="3" fill="#8a949e"/>`; });
  }
  preds.forEach((p) => { svg += `<circle cx="${x(p.t)}" cy="${y(p.v)}" r="5" fill="#e07000"/>`; });
  let lx = m;
  Object.keys(series).forEach((t) => { svg += `<rect x="${lx}" y="6" width="14" height="4" rx="2" fill="${COLOR_TAG[t]}"/><text x="${lx + 18}" y="12">${NOMBRE_TAG[t]}</text>`; lx += 215; });
  for (let k = 0; k <= 4; k++) {
    const t = t0 + (t1 - t0) * k / 4;
    svg += `<text x="${x(t)}" y="${H - 8}" text-anchor="${k === 0 ? "start" : k === 4 ? "end" : "middle"}" fill="#5f6b7a">${fecha(t)}</text>`;
  }
  svg += `<text x="4" y="${m - 8}" fill="#5f6b7a">m</text></svg>`;
  $("#grafica").innerHTML = svg;
}

// ------------------------------------------------------------ alertas
function itemAlerta(a) {
  const li = document.createElement("li");
  li.className = a.gravedad;
  li.id = "al-" + a.id;
  const boton = (ROLES[yo.rol] >= 2 && !a.reconocida_por) ? `<button data-id="${a.id}">Reconocer</button>` : "";
  li.innerHTML = `<div class="meta">${a.ts} · ${a.categoria} · ${a.gravedad} · ${a.origen}${a.elemento ? " · " + a.elemento : ""}
    ${a.reconocida_por ? " · reconocida por " + a.reconocida_por : ""}</div><strong>${a.titulo}</strong><pre>${a.detalle || ""}</pre>${boton}`;
  li.querySelector("button")?.addEventListener("click", async () => { await api(`/api/alertas/${a.id}/reconocer`, { method: "POST" }); });
  return li;
}
const ROLES = { usuario: 1, operador: 2, administrador: 3 };
async function cargarAlertas() {
  const l = await api("/api/alertas?limite=100");
  const ul = $("#lista-alertas");
  ul.innerHTML = "";
  l.forEach((a) => ul.appendChild(itemAlerta(a)));
}

function escuchar() {
  const es = new EventSource("/api/eventos");
  es.onopen = () => $("#conexion").classList.add("on");
  es.onerror = () => $("#conexion").classList.remove("on");
  es.addEventListener("alerta", (e) => {
    const a = JSON.parse(e.data);
    const viejo = document.getElementById("al-" + a.id);
    if (viejo) viejo.replaceWith(itemAlerta(a)); else $("#lista-alertas").prepend(itemAlerta(a));
  });
  es.addEventListener("recomendacion", (e) => pintarRecomendacion(JSON.parse(e.data)));
  es.addEventListener("actuacion", (e) => {
    pintarActuacion(JSON.parse(e.data));
    if (document.querySelector("#v-maqueta.activa")) api("/api/maqueta").then((d) => colorear(d));
  });
  let pendiente = null;
  es.addEventListener("tag", () => { clearTimeout(pendiente); pendiente = setTimeout(refrescar, 800); });
}

// ------------------------------------------------------------ maqueta
// Visor 3D: relieve, ríos, edificios y viales reales (maqueta/kent.gltf) y,
// encima, lo que mide el gemelo en vivo: una regla de nivel en cada estación,
// la lluvia de cada pluviómetro y el tramo urbano del Kent con el color del
// estado. Solo muestra lo que llega por /api/maqueta: no calcula nada.
const ESTADOS = ["NORMAL", "VIGILANCIA", "AVISO", "ALERTA"];
const COLOR_ESTADO = ["#2e7d32", "#b08900", "#e07000", "#c00000"];
const ESCALA_NIVEL = 140;   // metros de maqueta por metro de nivel del río
const ESCALA_LLUVIA = 120;  // metros de maqueta por mm en 15 min
const CORTO = { "EST-730506": "Victoria Bridge", "EST-730120": "Bowston", "EST-730203": "Sprint Mill", "EST-730404": "Mint Bridge",
  "PLU-584772": "Pluviómetro 584772", "PLU-585512": "Pluviómetro 585512", "PLU-585022": "Pluviómetro 585022 (alto Kent)",
  "KNT-URB-PRT": "Punto de protección" };
const TAG_NIVEL = { "EST-730506": "KENT_VB.level", "EST-730120": "KENT_BOW.level", "EST-730203": "SPRINT_SM.level", "EST-730404": "MINT_MB.level" };

let maquetaIniciada = false;
async function iniciarMaqueta() {
  const datos = await api("/api/maqueta");
  if (!maquetaIniciada) {
    maquetaIniciada = true;
    try { await visor3D(datos); } catch (e) { console.warn("visor 3D no disponible, se usa el plano", e); await plano(datos); }
  }
  colorear(datos);
}

let objetos = {};
async function visor3D(datos) {
  const THREE = await import("three");
  const { GLTFLoader } = await import("three/addons/loaders/GLTFLoader.js");
  const { OrbitControls } = await import("three/addons/controls/OrbitControls.js");
  const { CSS2DRenderer, CSS2DObject } = await import("three/addons/renderers/CSS2DRenderer.js");
  const caja = $("#visor");
  $("#plano").style.display = "none";  // la capa del plano 2D taparía los clics del 3D
  const r = new THREE.WebGLRenderer({ antialias: true });
  r.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  r.setSize(caja.clientWidth, caja.clientHeight);
  r.toneMapping = THREE.ACESFilmicToneMapping;
  r.toneMappingExposure = 1.05;
  caja.prepend(r.domElement);
  const etiquetas = new CSS2DRenderer();
  etiquetas.setSize(caja.clientWidth, caja.clientHeight);
  etiquetas.domElement.className = "capa-etiquetas";
  caja.appendChild(etiquetas.domElement);

  const escena = new THREE.Scene();
  const cielo = new THREE.Color(0xcfdde8);
  escena.background = cielo;
  escena.fog = new THREE.Fog(cielo, 22000, 60000);
  const cam = new THREE.PerspectiveCamera(38, caja.clientWidth / caja.clientHeight, 5, 80000);
  const ctl = new OrbitControls(cam, etiquetas.domElement);
  ctl.enableDamping = true;
  ctl.maxPolarAngle = Math.PI * 0.47;  // no se mete bajo el terreno
  escena.add(new THREE.HemisphereLight(0xeaf2ff, 0x4f5b3f, 1.15));
  const sol = new THREE.DirectionalLight(0xfff1dc, 2.1);
  sol.position.set(-7000, 9000, 5000);
  escena.add(sol);

  // La maqueta cambia al regenerarla: se pide siempre fresca (glTF y su .bin) para que el
  // navegador no mezcle una versión guardada en caché con la interfaz nueva.
  const gestor = new THREE.LoadingManager();
  const version = Date.now();
  gestor.setURLModifier((url) => url.includes("/maqueta/") ? `${url}${url.includes("?") ? "&" : "?"}v=${version}` : url);
  const gltf = await new GLTFLoader(gestor).loadAsync("/maqueta/kent.gltf");
  escena.add(gltf.scene);
  let urbano = null, barrera = null, riberenos = null;
  gltf.scene.traverse((o) => {
    if (!o.isMesh) return;
    const tipo = o.userData.tipo;
    if (tipo === "tramo" || ["viales", "ferrocarril", "arroyos"].includes(o.name)) {
      o.material = o.material.clone();
      o.material.polygonOffset = true;  // las cintas se apoyan en el relieve sin parpadear
      o.material.polygonOffsetFactor = tipo === "tramo" ? -4 : -2;
      o.material.polygonOffsetUnits = tipo === "tramo" ? -4 : -2;
    }
    if (o.userData.id === "KNT-URB") urbano = o;
    if (tipo === "barrera") { barrera = o; o.material = o.material.clone(); o.visible = false; }
    if (tipo === "riberenos") { riberenos = o; o.material = o.material.clone(); }
    if (tipo === "equipo") { o.material = o.material.clone(); objetos[o.userData.id] = o; }
  });

  // Reglas de nivel, pluviómetros y etiquetas, colgadas de la posición de cada equipo del glTF.
  const reglas = {};
  const disco = (radio, alto, color, opacidad = 1) => new THREE.Mesh(new THREE.CylinderGeometry(radio, radio, alto, 32),
    new THREE.MeshStandardMaterial({ color, transparent: opacidad < 1, opacity: opacidad, roughness: 0.4, depthWrite: opacidad >= 1 }));
  const etiqueta = (id, html) => {
    const div = document.createElement("div");
    div.className = "etq";
    div.innerHTML = html;
    div.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ficha(id); });
    const obj = new CSS2DObject(div);
    obj.center.set(0.5, 1.15);  // la etiqueta queda encima del punto, sin tapar la regla
    return obj;
  };
  for (const el of datos.elementos) {
    const o = objetos[el.id];
    if (!o) continue;
    const g = new THREE.Group();
    o.getWorldPosition(g.position);
    escena.add(g);
    const regla = { grupo: g, el };
    if (el.id.startsWith("EST-")) {
      const at = el.atributos || {};
      const tope = Math.max(at.maximo_registro_m || 2.5, el.id === "EST-730506" ? 4.0 : 0) * 1.08;
      const vidrio = disco(44, tope * ESCALA_NIVEL, 0xdfe9f2, 0.22);
      vidrio.position.y = tope * ESCALA_NIVEL / 2 + 26;
      g.add(vidrio);
      regla.agua = disco(36, 1, 0x2f7fd0);
      regla.agua.material.emissive = new THREE.Color(0x0a2a4a);
      g.add(regla.agua);
      const marcas = el.id === "EST-730506"
        ? [[2.0, 0xe07000], [2.66, 0xc00000], [3.86, 0x3a3a3a]]
        : [[(at.rango_tipico_m || [0, 1.2])[1], 0x9aa7b4], [at.maximo_registro_m || 2.5, 0x3a3a3a]];
      for (const [v, c] of marcas) {
        const m = disco(54, 7, c);
        m.position.y = v * ESCALA_NIVEL + 26;
        g.add(m);
      }
      if (el.id === "EST-730506") {
        regla.prev = disco(50, 9, 0xff8a1f, 0.9);
        g.add(regla.prev);
      }
      regla.punta = new THREE.Mesh(new THREE.SphereGeometry(46, 24, 16), new THREE.MeshStandardMaterial({ color: 0x8a949e }));
      g.add(regla.punta);
      regla.etq = etiqueta(el.id, "");
      g.add(regla.etq);
      regla.tope = tope;
    } else if (el.id.startsWith("PLU-")) {
      regla.lluvia = disco(34, 1, 0x2a9d8f, 0.9);
      g.add(regla.lluvia);
      regla.etq = etiqueta(el.id, "");
      g.add(regla.etq);
    } else {
      regla.etq = etiqueta(el.id, "");
      regla.etq.position.y = 60;
      g.add(regla.etq);
    }
    reglas[el.id] = regla;
  }

  // Barreras temporales: el plan de actuación dice si están preparadas (translúcidas) o montadas.
  let etqBarrera = null;
  if (barrera) {
    const caja3 = new THREE.Box3().setFromObject(barrera);
    const div = document.createElement("div");
    div.className = "etq barrera";
    etqBarrera = new CSS2DObject(div);
    etqBarrera.center.set(0.5, 0);
    etqBarrera.position.set((caja3.min.x + caja3.max.x) / 2, caja3.min.y - 10, caja3.max.z);
    etqBarrera.visible = false;
    escena.add(etqBarrera);
  }

  // Más señales del plan de actuación: las casas de la ribera que hay que avisar, el equipo
  // de guardia junto al punto de protección y, en ALERTA, el paso cortado en Victoria Bridge.
  const etqSuelta = (clase, x, y, z) => {
    const div = document.createElement("div");
    div.className = "etq " + clase;
    const o = new CSS2DObject(div);
    o.center.set(0.5, 1);
    o.position.set(x, y, z);
    o.visible = false;
    escena.add(o);
    return o;
  };
  let etqVecinos = null;
  if (riberenos) {
    const cj = new THREE.Box3().setFromObject(riberenos);
    etqVecinos = etqSuelta("vecinos", cj.min.x + (cj.max.x - cj.min.x) * 0.22, cj.max.y + 20, (cj.min.z + cj.max.z) / 2);
  }
  const prt = reglas["KNT-URB-PRT"], vb = reglas["EST-730506"];
  const equipo = new THREE.Group();
  if (prt) {
    const azul = new THREE.MeshStandardMaterial({ color: 0x1d6fd6, emissive: 0x1d6fd6, emissiveIntensity: 0.35 });
    const mastil = new THREE.Mesh(new THREE.CylinderGeometry(5, 5, 70, 12), azul);
    mastil.position.y = 35;
    const cabeza = new THREE.Mesh(new THREE.SphereGeometry(20, 20, 14), azul);
    cabeza.position.y = 80;
    const furgo = new THREE.Mesh(new THREE.BoxGeometry(34, 18, 16), new THREE.MeshStandardMaterial({ color: 0xffffff }));
    furgo.position.set(28, 9, 0);
    equipo.add(mastil, cabeza, furgo);
    equipo.position.copy(prt.grupo.position).add(new THREE.Vector3(170, 0, 90));
    equipo.visible = false;
    escena.add(equipo);
    equipo.etq = etqSuelta("equipo", equipo.position.x, equipo.position.y + 120, equipo.position.z);
    equipo.etq.element.textContent = "Equipo de guardia en el puente";
  }
  const paso = new THREE.Group();
  if (vb) {
    for (let i = 0; i < 4; i++) {
      const cono = new THREE.Mesh(new THREE.ConeGeometry(9, 26, 16), new THREE.MeshStandardMaterial({ color: i % 2 ? 0xffffff : 0xd62828 }));
      cono.position.set(-45 + i * 30, 13, 70);
      paso.add(cono);
    }
    paso.position.copy(vb.grupo.position);
    paso.visible = false;
    escena.add(paso);
    paso.etq = etqSuelta("paso", paso.position.x, paso.position.y + 70, paso.position.z + 70);
    paso.etq.element.textContent = "Paso peatonal cortado";
  }
  let vecinos = null;  // null: sin plan · "pendiente" · "avisados"

  // Vistas: la cuenca entera y Kendal
  const pos = Object.values(reglas).map((rg) => rg.grupo.position);
  const centro = pos.reduce((a, p) => a.add(p.clone()), new THREE.Vector3()).multiplyScalar(1 / pos.length);
  const extension = Math.max(...pos.map((p) => Math.hypot(p.x - centro.x, p.z - centro.z)));
  const VISTAS = {
    cuenca: { obj: new THREE.Vector3(centro.x, 0, centro.z), cam: new THREE.Vector3(centro.x + extension * 0.3, extension * 0.72, centro.z + extension * 1.05) },
    kendal: { obj: new THREE.Vector3(-150, 0, -250), cam: new THREE.Vector3(1500, 1250, 2100) },
  };
  let viaje = null;
  const ir = (v, inmediato = false) => {
    const d = VISTAS[v];
    if (inmediato) { cam.position.copy(d.cam); ctl.target.copy(d.obj); ctl.update(); return; }
    viaje = { t0: performance.now(), c0: cam.position.clone(), o0: ctl.target.clone(), c1: d.cam, o1: d.obj };
  };
  document.querySelectorAll("[data-vista3d]").forEach((b) => b.addEventListener("click", () => ir(b.dataset.vista3d)));
  ir("kendal", true);

  // Selección: la estación cuya proyección en pantalla quede más cerca del clic.
  etiquetas.domElement.addEventListener("pointerup", (ev) => {
    const b = r.domElement.getBoundingClientRect();
    const px = ev.clientX - b.left, py = ev.clientY - b.top;
    let mejor = null, dmin = 40;
    for (const [id, rg] of Object.entries(reglas)) {
      const v = rg.grupo.position.clone().project(cam);
      const d = Math.hypot((v.x + 1) / 2 * b.width - px, (1 - v.y) / 2 * b.height - py);
      if (d < dmin) { dmin = d; mejor = id; }
    }
    if (mejor) ficha(mejor);
  });
  new ResizeObserver(() => {
    if (!caja.clientWidth) return;
    r.setSize(caja.clientWidth, caja.clientHeight);
    etiquetas.setSize(caja.clientWidth, caja.clientHeight);
    cam.aspect = caja.clientWidth / caja.clientHeight;
    cam.updateProjectionMatrix();
  }).observe(caja);

  let estado = -1;
  const agua = new THREE.Color(0x4585c7);
  (function bucle(t) {
    requestAnimationFrame(bucle);
    if (viaje) {
      const k = Math.min(1, (performance.now() - viaje.t0) / 1400), s = k * k * (3 - 2 * k);
      cam.position.lerpVectors(viaje.c0, viaje.c1, s);
      ctl.target.lerpVectors(viaje.o0, viaje.o1, s);
      if (k >= 1) viaje = null;
    }
    if (urbano && estado >= 0) {
      // Tramo urbano: agua teñida con el color del estado; en AVISO y ALERTA, además, late.
      const c = agua.clone().lerp(new THREE.Color(COLOR_ESTADO[estado]), [0.0, 0.55, 0.75, 0.85][estado]);
      urbano.material.color.copy(c);
      const pulso = estado >= 2 ? 0.35 + 0.35 * Math.sin((t || 0) / 300) : 0;
      urbano.material.emissive = new THREE.Color(COLOR_ESTADO[estado]).multiplyScalar(pulso);
    }
    if (riberenos) {
      // Casas por avisar: laten en naranja; avisadas: verde azulado fijo.
      const e = vecinos === "pendiente" ? 0.3 + 0.3 * Math.sin((t || 0) / 250) : vecinos === "avisados" ? 0.3 : 0;
      riberenos.material.color.set(vecinos === "pendiente" ? 0xffb35c : vecinos === "avisados" ? 0x7fd6c8 : 0xffffff);
      riberenos.material.emissive = new THREE.Color(vecinos === "avisados" ? 0x2a9d8f : 0xff9f1c).multiplyScalar(e);
    }
    // Las reglas engordan al alejarse para que se vean desde la vista de la cuenca (solo en planta: la altura es el dato).
    etiquetas.domElement.classList.toggle("lejos", cam.position.distanceTo(ctl.target) > 7000);
    for (const rg of Object.values(reglas)) {
      const f = Math.min(2.6, Math.max(1, cam.position.distanceTo(rg.grupo.position) / 5000));
      rg.grupo.scale.set(f, 1, f);
    }
    ctl.update();
    r.render(escena, cam);
    etiquetas.render(escena, cam);
  })();

  colorear = (d) => {
    ultimaMaqueta = d;
    estado = d.estado ? Number(d.estado.v) : -1;
    const est = estado >= 0 ? ESTADOS[estado] : "SIN DATOS";
    if (barrera) {
      barrera.visible = etqBarrera.visible = !!d.barreras;
      const montadas = d.barreras === "montadas";
      barrera.material.transparent = !montadas;
      barrera.material.opacity = montadas ? 1 : 0.85;
      barrera.material.emissive = new THREE.Color(0xffc800).multiplyScalar(montadas ? 0.55 : 0.4);
      etqBarrera.element.textContent = montadas ? "Barreras montadas" : "Barreras preparadas";
    }
    const plan = d.plan, hecha = (id) => !!plan && plan.hechas.includes(id);
    const tiene = (id) => !!plan && plan.tareas.some((t) => t.id === id);
    vecinos = tiene("vecinos") ? (hecha("vecinos") ? "avisados" : "pendiente") : null;
    if (etqVecinos) {
      etqVecinos.visible = !!vecinos;
      etqVecinos.element.textContent = vecinos === "avisados" ? "Vecinos avisados" : "Calles ribereñas: avisar a los vecinos";
      etqVecinos.element.classList.toggle("avisados", vecinos === "avisados");
    }
    if (equipo.etq) equipo.visible = equipo.etq.visible = hecha("equipo");
    if (paso.etq) paso.visible = paso.etq.visible = hecha("paso");
    $("#plan-visor").innerHTML = plan
      ? `<b>Plan de actuación · ${plan.estado}</b> <small>${plan.hechas.length} de ${plan.tareas.length}</small><ul>`
        + plan.tareas.map((t) => `<li class="${t.hecha ? "hecha" : ""}">${t.texto}</li>`).join("") + "</ul>"
      : "";
    const chipEstado = `<span class="chip" style="background:${estado >= 0 ? COLOR_ESTADO[estado] : COLORES.sin_datos}">Kendal · ${est}</span>`;
    for (const el of d.elementos) {
      const rg = reglas[el.id];
      if (!rg) continue;
      const color = COLORES[el.salud];
      if (objetos[el.id]) objetos[el.id].material.color.set(color);
      const nombre = CORTO[el.id] || el.nombre;
      const pto = `<span class="pto" style="background:${color}"></span>`;
      if (rg.agua) {
        const m = (el.vivo || {})[TAG_NIVEL[el.id]];
        const nivel = m && typeof m.v === "number" ? m.v : 0;
        const alto = Math.max(1, nivel * ESCALA_NIVEL);
        rg.agua.scale.y = alto;
        rg.agua.position.y = alto / 2 + 26;
        rg.agua.material.opacity = m && !m.q ? 1 : 0.35;
        rg.agua.material.transparent = !(m && !m.q);
        rg.punta.position.y = alto + 26;
        rg.punta.material.color.set(color);
        rg.etq.position.y = rg.tope * ESCALA_NIVEL + 40;
        let html = `${pto}<b>${nombre}</b> ${m ? coma(m.v) + " m" : "—"}${m ? ` <small>${hace(m.ts)}</small>` : ""}`;
        if (rg.prev) {
          const p2 = (el.vivo || {})["GD.KENT_VB.level_pred_2h"];
          rg.prev.visible = !!p2;
          if (p2) { rg.prev.position.y = p2.v * ESCALA_NIVEL + 26; html += `<br><small>previsto a 2 h: ${coma(p2.v)} m</small>`; }
          html = chipEstado + html;
          rg.etq.element.classList.add("grande");
        }
        rg.etq.element.innerHTML = html;
      } else if (rg.lluvia) {
        const m = Object.values(el.vivo || {})[0];
        const mm = m && typeof m.v === "number" ? m.v : 0;
        const alto = Math.max(3, mm * ESCALA_LLUVIA);
        rg.lluvia.scale.y = alto;
        rg.lluvia.position.y = alto / 2 + 40;
        rg.etq.position.y = alto + 60;
        const hay = m && typeof m.v === "number" && !m.q;
        rg.etq.element.innerHTML = `${pto}<b>${nombre}</b> ${hay ? coma(mm, 1) + " mm/15 min" : "sin datos"}`;
      } else {
        rg.etq.element.style.display = "none";  // el punto de protección se ve en el visor y en su ficha, sin etiqueta
      }
    }
  };
}

let ultimaMaqueta = null;
let colorear = (d) => { ultimaMaqueta = d; };

async function plano(d) {
  // Plano 2D de respaldo si no se puede usar WebGL: ríos reales (si están descargados) y estaciones.
  const o = d.origen, k = 111320;
  const xy = (lat, lon) => [(lon - o.lon) * k * Math.cos(o.lat * Math.PI / 180), -(lat - o.lat) * k];
  const eq = d.elementos.filter((e) => e.lat);
  const pts = eq.map((el) => xy(el.lat, el.lon));
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs) - 800, Math.max(...xs) + 800, Math.min(...ys) - 800, Math.max(...ys) + 800];
  let svg = `<svg viewBox="${x0} ${y0} ${x1 - x0} ${y1 - y0}" style="width:100%;height:100%">`;
  try {
    const osm = await (await fetch("/maqueta/geografia/osm.json")).json();
    for (const r of osm.rios) svg += `<polyline fill="none" stroke="#6fa3d6" stroke-width="60" points="${r.p.map(([la, lo]) => xy(la, lo).join(",")).join(" ")}"/>`;
  } catch { /* sin geografía: solo estaciones */ }
  eq.forEach((el, i) => {
    const [x, y] = pts[i];
    svg += `<g data-id="${el.id}" style="cursor:pointer"><circle cx="${x}" cy="${y}" r="220" fill="${COLORES[el.salud]}"/>
      <text x="${x + 260}" y="${y + 80}" font-size="260">${CORTO[el.id] || el.nombre}</text></g>`;
  });
  $("#plano").innerHTML = svg + "</svg>";
  $("#plano").querySelectorAll("g").forEach((g) => g.addEventListener("click", () => ficha(g.dataset.id)));
  colorear = (dd) => { ultimaMaqueta = dd; plano2(dd); };
  ultimaMaqueta = d;
}
function plano2(d) { $("#plano").querySelectorAll("g").forEach((g) => { const el = d.elementos.find((e) => e.id === g.dataset.id); if (el) g.querySelector("circle").setAttribute("fill", COLORES[el.salud]); }); }

function ficha(id) {
  const el = ultimaMaqueta?.elementos.find((e) => e.id === id);
  if (!el) return;
  const at = Object.entries(el.atributos || {}).map(([k, v]) => `<tr><td>${k}</td><td>${Array.isArray(v) ? v.join(" – ") : v}</td></tr>`).join("");
  const MOTIVO = { sin_datos: "la estación responde, pero no publica lecturas", comunicacion: "la API no responde para esta estación",
    obsoleto: "el último dato tiene más de cuatro periodos" };
  const vivos = Object.entries(el.vivo || {}).map(([t, m]) => `<tr><td>${t}</td><td>${typeof m.v === "number" ? coma(m.v, 3) : "sin dato"} (Q=${m.q}, K=${m.k}) <span class="edad">${hace(m.ts)}</span>`
    + `${m.motivo && MOTIVO[m.motivo] ? `<br><small class="nota">${MOTIVO[m.motivo]}</small>` : ""}</td></tr>`).join("");
  $("#ficha").innerHTML = `<h2>${el.nombre}</h2><p class="nota">${el.id} · ${el.tipo} · calidad del dato: <b style="color:${COLORES[el.salud]}">${el.salud}</b></p>
    <table>${vivos}</table><h2 style="margin-top:1rem">Configuración as-built</h2><table>${at}</table>`;
}

// ------------------------------------------------------------ administración
async function cargarAdmin() {
  if (ROLES[yo.rol] < 3) return;
  const s = await api("/api/salud");
  $("#tabla-salud tbody").innerHTML = Object.entries(s).sort().map(([n, h]) =>
    `<tr><td>${n}</td><td class="${h.estado !== "vivo" || h.hace_s > 90 ? "mal" : ""}">${h.estado}</td><td>hace ${h.hace_s} s</td></tr>`).join("");
  const au = await api("/api/auditoria?limite=50");
  $("#lista-auditoria").innerHTML = au.map((a) => `<li><div class="meta">${a.ts} · ${a.usuario}</div>${a.evento} ${JSON.stringify(a).slice(0, 200)}</li>`).join("");
}
$("#ens-lanzar").addEventListener("click", async () => {
  await api("/api/ensayo", { method: "POST", body: JSON.stringify({ tag: $("#ens-tag").value, modo: $("#ens-modo").value,
    valor: parseFloat($("#ens-valor").value), duracion_s: parseFloat($("#ens-dur").value) }) });
  cargarAdmin();
});

$("#salir").addEventListener("click", async (e) => { e.preventDefault(); await api("/api/sesion/cerrar", { method: "POST" }); location.href = "/entrar"; });

// ------------------------------------------------------------ arranque
async function refrescar() {
  try { pintarEstado(await api("/api/estado")); } catch (e) { console.error(e); }
  if (document.querySelector("#v-maqueta.activa")) colorear(await api("/api/maqueta"));
}

(async function () {
  yo = await api("/api/yo");
  $("#usuario").textContent = `${yo.nombre} (${yo.rol})`;
  if (ROLES[yo.rol] < 3) document.querySelectorAll(".solo-admin").forEach((e) => e.style.display = "none");
  if (ROLES[yo.rol] < 2) document.querySelectorAll(".solo-operador").forEach((e) => e.style.display = "none");
  ["KENT_VB.level", "KENT_BOW.level", "SPRINT_SM.level", "MINT_MB.level", "PLU_584772.rainfall"].forEach((t) =>
    $("#ens-tag").insertAdjacentHTML("beforeend", `<option>${t}</option>`));
  await refrescar();
  await grafica();
  await cargarAlertas();
  escuchar();
  setInterval(refrescar, 15000);
  setInterval(grafica, 60000);
})();
