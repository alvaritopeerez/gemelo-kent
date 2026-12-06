// Interfaz del gemelo. Solo muestra y pide: no calcula ningún modelo.
const $ = (s) => document.querySelector(s);
const coma = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x)) ? "—" : Number(x).toFixed(d).replace(".", ",");
const COLORES = { ok: "#2e7d32", incoherente: "#e07000", comunicacion: "#c00000", sin_datos: "#8a949e" };
const NIVELES = ["KENT_VB.level", "KENT_BOW.level", "SPRINT_SM.level", "MINT_MB.level"];
const COLOR_TAG = { "KENT_VB.level": "#1f4e79", "KENT_BOW.level": "#5b9bd5", "SPRINT_SM.level": "#70ad47", "MINT_MB.level": "#ed7d31" };
// Edad del dato junto a cada valor (sesión 12): «1,42 m (hace 26 min)» no es lo mismo que «hace 4 s».
function hace(ts) {
  const s = (Date.now() - Date.parse(ts)) / 1000;
  if (!Number.isFinite(s)) return "";
  if (s < 90) return `hace ${Math.max(0, Math.round(s))} s`;
  if (s < 5400) return `hace ${Math.round(s / 60)} min`;
  if (s < 172800) return `hace ${Math.round(s / 3600)} h`;
  return `hace ${Math.round(s / 86400)} días`;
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
  $("#c-ts").textContent = vb ? `Última lectura: ${vb.ts}, ${hace(vb.ts)} (Q=${vb.q}, K=${vb.k})` : "";
  pintarRecomendacion(d.recomendacion);
  const tb = $("#tabla-senales tbody");
  tb.innerHTML = "";
  Object.keys(s).sort().forEach((t) => {
    const m = s[t];
    if (t === "GD.KENT.recommendation" || t === "GD.KENT.recommendation.feedback") return;
    const tr = document.createElement("tr");
    const v = typeof m.v === "number" ? coma(m.v, 3) : (m.v ?? "—");
    tr.innerHTML = `<td>${t}${m.ensayo ? " <em>(ensayo)</em>" : ""}</td><td>${v} ${m.unidad || ""}</td>
      <td class="${m.q ? "mal" : ""}">${m.q}</td><td class="${m.k ? "mal" : ""}">${m.k}</td><td>${m.ts} <span class="edad">(${hace(m.ts)})</span></td>`;
    tb.appendChild(tr);
  });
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
    $("#rec-respuesta").textContent = `Respuesta registrada: ${fb.decision} por ${fb.usuario}`;
    $("#rec-comentario").value = "";
  } catch (e) { $("#rec-respuesta").textContent = "No se pudo registrar: " + e.message; }
}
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
  const W = 1000, H = 280, m = 40;
  const x = (t) => m + (t - t0) / Math.max(1, t1 - t0) * (W - 2 * m);
  const y = (v) => H - m + -(v - v0) / (v1 - v0) * (H - 2 * m);
  let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" font-size="11">`;
  for (let k = 0; k <= 4; k++) {
    const v = v0 + (v1 - v0) * k / 4;
    svg += `<line x1="${m}" x2="${W - m}" y1="${y(v)}" y2="${y(v)}" stroke="#e3e8ee"/><text x="4" y="${y(v) + 4}" fill="#5f6b7a">${coma(v)}</text>`;
  }
  svg += `<line x1="${m}" x2="${W - m}" y1="${y(2.0)}" y2="${y(2.0)}" stroke="#c00000" stroke-dasharray="6 4"/>`;
  for (const [t, serie] of Object.entries(series)) {
    const buenos = serie.filter((p) => typeof p.v === "number");
    const d = buenos.filter((p) => !p.q && (!p.k || p.k === 30)).map((p, i) => `${i ? "L" : "M"}${x(p.ts).toFixed(1)},${y(p.v).toFixed(1)}`).join("");
    svg += `<path d="${d}" fill="none" stroke="${COLOR_TAG[t]}" stroke-width="${t === "KENT_VB.level" ? 2.2 : 1.2}"/>`;
    buenos.filter((p) => p.q || (p.k && p.k !== 30)).forEach((p) => { svg += `<circle cx="${x(p.ts)}" cy="${y(p.v)}" r="3" fill="#8a949e"/>`; });
  }
  preds.forEach((p) => { svg += `<circle cx="${x(p.t)}" cy="${y(p.v)}" r="5" fill="#e07000"/>`; });
  let lx = m;
  Object.keys(series).forEach((t) => { svg += `<rect x="${lx}" y="6" width="12" height="4" fill="${COLOR_TAG[t]}"/><text x="${lx + 16}" y="12">${t}</text>`; lx += 170; });
  svg += `<text x="${m}" y="${H - 8}" fill="#5f6b7a">${new Date(t0).toISOString().slice(0, 16)}Z</text>`;
  svg += `<text x="${W - m}" y="${H - 8}" text-anchor="end" fill="#5f6b7a">${new Date(t1).toISOString().slice(0, 16)}Z</text></svg>`;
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
  let pendiente = null;
  es.addEventListener("tag", () => { clearTimeout(pendiente); pendiente = setTimeout(refrescar, 800); });
}

// ------------------------------------------------------------ maqueta
let maquetaIniciada = false;
async function iniciarMaqueta() {
  const datos = await api("/api/maqueta");
  if (!maquetaIniciada) {
    maquetaIniciada = true;
    try { await visor3D(datos); } catch (e) { console.warn("visor 3D no disponible, se usa el plano", e); plano(datos); }
  }
  colorear(datos);
}

let objetos = {};
async function visor3D(datos) {
  const THREE = await import("three");
  const { GLTFLoader } = await import("three/addons/loaders/GLTFLoader.js");
  const { OrbitControls } = await import("three/addons/controls/OrbitControls.js");
  const caja = $("#visor");
  $("#plano").style.display = "none";  // la capa del plano 2D taparía los clics del 3D
  const r = new THREE.WebGLRenderer({ antialias: true });
  r.setSize(caja.clientWidth, caja.clientHeight);
  caja.appendChild(r.domElement);
  const escena = new THREE.Scene();
  escena.background = new THREE.Color(0xe9eef3);
  const cam = new THREE.PerspectiveCamera(45, caja.clientWidth / caja.clientHeight, 10, 100000);
  cam.position.set(2500, 9000, 9000);
  const ctl = new OrbitControls(cam, r.domElement);
  ctl.target.set(-1500, 0, -2500);
  escena.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 2.2));
  const gltf = await new GLTFLoader().loadAsync("/maqueta/kent.gltf");
  escena.add(gltf.scene);
  gltf.scene.traverse((o) => { if (o.isMesh && o.userData.id) { o.material = o.material.clone(); objetos[o.userData.id] = o; } });
  // Selección: la estación cuya proyección en pantalla quede más cerca del clic
  // (más fiable que el raycast con cajas pequeñas vistas desde lejos).
  r.domElement.addEventListener("pointerup", (ev) => {
    const b = r.domElement.getBoundingClientRect();
    const px = ev.clientX - b.left, py = ev.clientY - b.top;
    let mejor = null, dmin = 40;
    for (const [id, o] of Object.entries(objetos)) {
      if (o.userData.tipo !== "equipo") continue;
      const v = new THREE.Vector3(); o.getWorldPosition(v); v.project(cam);
      const sx = (v.x + 1) / 2 * b.width, sy = (1 - v.y) / 2 * b.height;
      const d = Math.hypot(sx - px, sy - py);
      if (d < dmin) { dmin = d; mejor = id; }
    }
    if (mejor) ficha(mejor);
  });
  (function bucle() { requestAnimationFrame(bucle); ctl.update(); r.render(escena, cam); })();
  colorear = (d) => {
    ultimaMaqueta = d;
    d.elementos.forEach((el) => { const o = objetos[el.id]; if (o && el.tipo === "equipo") o.material.color.set(COLORES[el.salud]); });
  };
}

let ultimaMaqueta = null;
let colorear = (d) => { ultimaMaqueta = d; };

function plano(d) {
  // Plano 2D de respaldo si no se puede cargar three.js (por ejemplo, sin Internet).
  const o = d.origen, k = 111320;
  const xy = (el) => [(el.lon - o.lon) * k * Math.cos(o.lat * Math.PI / 180), -(el.lat - o.lat) * k];
  const eq = d.elementos.filter((e) => e.lat);
  const pts = eq.map(xy);
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs) - 800, Math.max(...xs) + 800, Math.min(...ys) - 800, Math.max(...ys) + 800];
  let svg = `<svg viewBox="${x0} ${y0} ${x1 - x0} ${y1 - y0}" style="width:100%;height:100%">`;
  eq.forEach((el, i) => {
    const [x, y] = pts[i];
    svg += `<g data-id="${el.id}" style="cursor:pointer"><circle cx="${x}" cy="${y}" r="220" fill="${COLORES[el.salud]}"/>
      <text x="${x + 260}" y="${y + 80}" font-size="260">${el.nombre.replace("Estación de aforo ", "")}</text></g>`;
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
  const vivos = Object.entries(el.vivo || {}).map(([t, m]) => `<tr><td>${t}</td><td>${typeof m.v === "number" ? coma(m.v, 3) : m.v} (Q=${m.q}, K=${m.k})</td></tr>`).join("");
  $("#ficha").innerHTML = `<h2>${el.nombre}</h2><p class="nota">${el.id} · ${el.tipo} · salud: ${el.salud}</p>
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
