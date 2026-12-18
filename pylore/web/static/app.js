"use strict";
/* PyLore — interfaz local. Sin dependencias externas: funciona sin internet y en la ventana propia. */

// ---------------------------------------------------------------- utilidades
const $ = (sel, raiz = document) => raiz.querySelector(sel);
const $$ = (sel, raiz = document) => [...raiz.querySelectorAll(sel)];

// ---------------------------------------------------------------- idioma de la interfaz
// El texto original está en español y sirve de clave del catálogo (resources/i18n/en.json), que
// llega en /api/i18n.js antes que este archivo. Los textos fijos (HTML y los que el código pone en
// pantalla) se traducen solos al entrar en el documento; los que llevan datos usan t("… {n} …").
const IDIOMA_UI = window.PYLORE_IDIOMA || "es";
const TEXTOS = window.PYLORE_TEXTOS || {};
const LOCALE = IDIOMA_UI === "en" ? "en-GB" : "es-ES";
const claveTexto = (s) => s.replace(/\s+/g, " ").trim();
function t(texto, valores) {
  let r = IDIOMA_UI === "es" ? texto : (TEXTOS[claveTexto(texto)] ?? texto);
  if (valores) r = r.replace(/\{(\w+)\}/g, (m, k) => (k in valores ? valores[k] : m));
  return r;
}
const tx = (...args) => t(...args); // alias para funciones donde «t» es un trabajo
const ATRIBUTOS_TRADUCIBLES = ["title", "placeholder", "aria-label", "alt"];
function traducirTexto(nodo) {
  const original = nodo.data;
  const clave = claveTexto(original);
  const traducido = clave && TEXTOS[clave];
  if (traducido && traducido !== clave) nodo.data = original.replace(clave, traducido);
}
function traducirElemento(e) {
  if (e.closest && e.closest("[translate=no]")) return;
  for (const a of ATRIBUTOS_TRADUCIBLES) {
    const v = e.getAttribute && e.getAttribute(a);
    if (v && TEXTOS[claveTexto(v)]) e.setAttribute(a, TEXTOS[claveTexto(v)]);
  }
}
function traducirArbol(raiz) {
  if (raiz.nodeType === Node.TEXT_NODE) {
    if (!raiz.parentElement || !raiz.parentElement.closest("[translate=no], script, style")) traducirTexto(raiz);
    return;
  }
  if (raiz.nodeType !== Node.ELEMENT_NODE || raiz.closest("[translate=no]")) return;
  traducirElemento(raiz);
  const filtro = { acceptNode: (n) => (n.nodeType === Node.ELEMENT_NODE && (n.getAttribute("translate") === "no" || ["SCRIPT", "STYLE"].includes(n.tagName))
    ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT) };
  const recorrido = document.createTreeWalker(raiz, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, filtro);
  for (let n = recorrido.nextNode(); n; n = recorrido.nextNode()) {
    if (n.nodeType === Node.TEXT_NODE) traducirTexto(n); else traducirElemento(n);
  }
}
if (IDIOMA_UI !== "es") {
  document.documentElement.lang = IDIOMA_UI;
  traducirArbol(document.body);
  new MutationObserver((cambios) => {
    for (const c of cambios) {
      if (c.type === "childList") c.addedNodes.forEach(traducirArbol);
      else if (c.type === "characterData") traducirArbol(c.target);
      else if (c.type === "attributes") traducirElemento(c.target);
    }
  }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATRIBUTOS_TRADUCIBLES });
}

const NOMBRES_ESTADO = {
  preparado: "Pendiente de confirmar", en_cola: "En cola", traduciendo: "Traduciendo", verificando: "Verificando", esperando_cuota: "Esperando cuota",
  terminado: "Terminado", error: "Error", cancelado: "Cancelado",
};
const NIVELES = { low: "Bajo: recomendado para traducir", medium: "Medio: más lento y más tokens", high: "Alto: más cuidadoso", xhigh: "Muy alto: el más lento" };
const IDIOMAS = { en: "inglés", fr: "francés", de: "alemán", it: "italiano", pt: "portugués", ja: "japonés",
  zh: "chino", ko: "coreano", ru: "ruso", uk: "ucraniano", el: "griego", pl: "polaco", nl: "neerlandés", ca: "catalán",
  es: "español" };
// Idiomas de destino: llegan del servidor (/api/estado) para no duplicar el catálogo.
let DESTINOS = [{ codigo: "es", nombre: "Español (España)" }];
const nombreDestino = (codigo) => (DESTINOS.find((d) => d.codigo === codigo) || { nombre: codigo }).nombre;
function opcionesDestino(seleccionado) {
  return DESTINOS.map((d) => el("option", { value: d.codigo, ...(d.codigo === seleccionado ? { selected: "" } : {}) }, d.nombre));
}
const ACTIVOS = ["traduciendo", "verificando"];
const FINALES = ["terminado", "error", "cancelado"];

const estadoApp = { instantanea: { trabajos: [] }, proveedores: [], ajustes: null, ventanaPropia: false, modelos: {} };
const verificacionesAbiertas = new Set();

function el(etiqueta, atributos = {}, ...hijos) {
  const n = document.createElement(etiqueta);
  for (const [k, v] of Object.entries(atributos)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? "" : v);
  }
  for (const h of hijos.flat()) if (h !== null && h !== undefined && h !== false) n.append(h instanceof Node ? h : String(h));
  return n;
}

async function api(metodo, url, cuerpo, esFormulario = false) {
  const opciones = { method: metodo, headers: { "X-PyLore": "1" } };
  if (cuerpo !== undefined) {
    if (esFormulario) opciones.body = cuerpo;
    else { opciones.body = JSON.stringify(cuerpo); opciones.headers["Content-Type"] = "application/json"; }
  }
  let r;
  try { r = await fetch(url, opciones); }
  catch { throw new Error("No hay conexión con PyLore. ¿Se ha cerrado?"); }
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(datos.detail || datos.mensaje || "Algo ha fallado. Inténtalo de nuevo.");
  return datos;
}

function avisar(texto, tipo = "info", segundos = 7) {
  const a = $("#aviso-global");
  a.textContent = texto;
  a.className = `aviso ${tipo}`;
  clearTimeout(avisar.t);
  if (segundos) avisar.t = setTimeout(() => a.classList.add("oculto"), segundos * 1000);
}

function tostada(texto, tipo = "ok") {
  const t = el("div", { class: `tostada ${tipo}`, role: "status" }, texto);
  $("#tostadas").append(t);
  setTimeout(() => t.classList.add("saliendo"), 5000);
  setTimeout(() => t.remove(), 5600);
}

function duracion(seg) {
  if (seg === null || seg === undefined || !isFinite(seg)) return "";
  seg = Math.max(0, Math.round(seg));
  if (seg < 60) return `${seg} s`;
  const m = Math.floor(seg / 60), s = seg % 60;
  if (m < 60) return `${m} min ${String(s).padStart(2, "0")} s`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}
const hora = (ts) => new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
const fecha = (ts) => ts ? new Date(ts * 1000).toLocaleString(LOCALE, { dateStyle: "short", timeStyle: "short" }) : "";
// Tiempo traduciendo de verdad: lo acumulado más la ejecución en curso (las esperas de cuota no cuentan).
// Los trabajos antiguos, sin ese dato, usan fin − inicio.
const tiempoActivo = (t) => (t.segundos_activos || (t.fin && !t.inicio_ejecucion ? t.fin - t.inicio : 0))
  + (t.inicio_ejecucion ? Date.now() / 1000 - t.inicio_ejecucion : 0);
const pct = (x) => `${Math.round((x || 0) * 100)} %`;
const miles = (n) => Number(n || 0).toLocaleString(LOCALE);
const tokensTotales = (m) => (m.tokens_entrada || 0) + (m.tokens_razonamiento || 0) + (m.tokens_salida || 0);
// Por qué fallaron las peticiones (consumo.tipos_error), en palabras.
const NOMBRES_ERROR = {
  saturado: "servicio saturado", limite: "límite por minuto", cuota: "cuota agotada", clave: "clave no válida",
  rechazo: "petición rechazada", incompleta: "respuesta cortada", bloqueo: "bloqueado por filtros", red: "sin conexión", otro: "otros",
};
function desgloseErrores(tipos) {
  const partes = Object.entries(tipos || {}).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${miles(n)} ${t(NOMBRES_ERROR[k] || k)}`);
  return partes.length ? el("div", { class: "tenue pequeno" }, partes.join(" · ")) : null;
}
function tablaConsumo(modelos, limites = {}) {
  const filas = Object.entries(modelos || {});
  if (!filas.length) return el("p", { class: "tenue pequeno" }, t("Hoy aún no se ha hecho ninguna petición."));
  const saturado = filas.some(([, v]) => (v.tipos_error || {}).saturado);
  return el("div", {}, el("table", { class: "tabla-consumo" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Modelo")), el("th", {}, t("Peticiones")), el("th", {}, t("Con error")),
      el("th", {}, t("Tokens de entrada")), el("th", {}, t("Razonamiento")), el("th", {}, t("Tokens de salida")))),
    el("tbody", {}, filas.map(([clave, v]) => el("tr", {},
      el("td", { translate: "no" }, clave.split(":").slice(1).join(":") || clave,
        limites[clave] ? el("div", { class: "tenue pequeno" }, t("límite: {n} al día", { n: miles(limites[clave]) })) : null),
      el("td", {}, miles(v.peticiones)), el("td", {}, miles(v.errores), desgloseErrores(v.tipos_error)), el("td", {}, miles(v.tokens_entrada)),
      el("td", {}, miles(v.tokens_razonamiento)), el("td", {}, miles(v.tokens_salida)))))),
    saturado ? el("p", { class: "tenue pequeno" }, t("«Servicio saturado»: el modelo tenía demasiada demanda en ese momento (no es tu cuota ni tu clave). PyLore espera y reintenta solo, con una única petición de prueba hasta que vuelve a responder.")) : null);
}
// Peticiones de los últimos días: una barra por día (la de hoy, resaltada).
function graficaConsumo(historico) {
  const dias = (historico || []).slice(-31);
  if (dias.length < 2) return null;
  const maximo = Math.max(1, ...dias.map((d) => d.peticiones));
  const hoy = dias[dias.length - 1].dia;
  const barras = dias.map((d) => el("div", {
    class: ["barra-dia", d.dia === hoy && "actual"].filter(Boolean).join(" "), tabindex: "0",
    title: `${d.dia}: ${t("{n} peticiones ({e} con error)", { n: miles(d.peticiones), e: miles(d.errores) })}`,
  }, el("span", { style: `height:${Math.max(2, Math.round((d.peticiones / maximo) * 100))}%` })));
  return el("figure", { class: "grafica-consumo" },
    el("figcaption", { class: "pequeno" }, t("Peticiones por día (últimos {n} días; máximo {m})", { n: dias.length, m: miles(maximo) })),
    el("div", { class: "barras", role: "img", "aria-label": t("Peticiones por día") }, barras));
}
// Previsión de cuota antes de traducir (límite diario aprendido del modelo).
function textoPrevision(p) {
  if (!p) return "";
  if (!p.limite) return p.usadas ? tx("hoy llevas {u} con este modelo", { u: miles(p.usadas) }) : "";
  if (p.dias === 0) return tx("cabe en la cuota de hoy (quedan unas {q} de {l})", { q: miles(p.quedan), l: miles(p.limite) });
  return tx("necesitará unos {d} días de cuota (quedan {q} hoy de {l}); PyLore seguirá sola cada día", { d: p.dias, q: miles(p.quedan), l: miles(p.limite) });
}
const tamano = (b) => b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`;
const nombreProveedor = (id) => (estadoApp.proveedores.find((p) => p.proveedor === id) || {}).nombre || id;

function abrirExterno(url) {
  api("POST", "/api/abrir-url", { url }).catch((e) => avisar(e.message, "error"));
}

// ---------------------------------------------------------------- tema
// Sin elección del usuario se sigue el tema del sistema («auto»). Cada clic alterna entre claro y
// oscuro partiendo del tema que se ve en ese momento, así ningún clic se queda sin efecto.
const oscuroDelSistema = () => window.matchMedia("(prefers-color-scheme: dark)").matches;
function temaVisible(tema) { return tema === "auto" ? (oscuroDelSistema() ? "oscuro" : "claro") : tema; }
function aplicarTema(tema) {
  document.documentElement.dataset.tema = tema;
  localStorage.setItem("pylore-tema", tema);
  const siguiente = temaVisible(tema) === "oscuro" ? "claro" : "oscuro";
  $("#boton-tema").title = siguiente === "oscuro" ? t("Cambiar a modo oscuro") : t("Cambiar a modo claro");
}
$("#idioma-interfaz").value = IDIOMA_UI;
$("#idioma-interfaz").addEventListener("change", async (e) => {
  try { await api("PUT", "/api/ajustes", { idioma_interfaz: e.target.value }); location.reload(); }
  catch (err) { avisar(err.message, "error"); e.target.value = IDIOMA_UI; }
});
$("#boton-tema").addEventListener("click", () => {
  const actual = temaVisible(localStorage.getItem("pylore-tema") || "auto");
  aplicarTema(actual === "oscuro" ? "claro" : "oscuro");
});
aplicarTema(localStorage.getItem("pylore-tema") || "auto");

// ---------------------------------------------------------------- pestañas
function irA(panel) {
  $$(".pestana").forEach((x) => {
    const a = x.dataset.panel === panel;
    x.classList.toggle("activa", a);
    x.setAttribute("aria-selected", a);
    x.tabIndex = a ? 0 : -1;  // pestañas ARIA: solo la activa recibe el foco con Tab; las flechas mueven entre ellas
  });
  $$(".panel").forEach((p) => p.classList.toggle("oculto", p.id !== panel));
  if (panel === "panel-historial") cargarHistorial();
  if (panel === "panel-glosario") cargarGlosario();
  if (panel === "panel-ajustes") pintarAjustes();
}
$$(".pestana").forEach((b) => b.addEventListener("click", () => irA(b.dataset.panel)));
$(".pestanas").addEventListener("keydown", (e) => {
  const pestanas = $$(".pestana");
  const i = pestanas.indexOf(document.activeElement);
  if (i < 0) return;
  const destino = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: pestanas.length - 1 }[e.key];
  if (destino === undefined) return;
  e.preventDefault();
  const p = pestanas[(destino + pestanas.length) % pestanas.length];
  irA(p.dataset.panel);
  p.focus();
});

// ---------------------------------------------------------------- opciones (se recuerdan)
const CLAVE_OPCIONES = "pylore-opciones";
function guardarOpciones() {
  localStorage.setItem(CLAVE_OPCIONES, JSON.stringify({
    idioma: $("#op-idioma").value, destino: $("#op-destino").value, probar: $("#op-probar").checked, paginas: $("#op-paginas").value,
    salida: $("input[name=op-salida]:checked").value, glosario: $("#op-glosario").checked, ocr: $("#op-ocr").value,
    diseno: $("input[name=op-diseno]:checked").value, traduccionPrimero: $("#op-traduccion-primero").checked,
    masOpciones: $("#mas-opciones").open,
  }));
  resumirOpciones();
}

// Lo que se ha cambiado dentro de «Más opciones», para verlo sin desplegarlo.
function resumirOpciones() {
  const cambios = [];
  if ($("#op-idioma").value !== "auto") cambios.push(tx("original en {idioma}", { idioma: tx(IDIOMAS[$("#op-idioma").value] || $("#op-idioma").value) }));
  const salida = $("input[name=op-salida]:checked").value;
  if (salida === "mono") cambios.push(tx("solo el traducido"));
  if (salida === "bilingue") cambios.push(tx("solo el bilingüe"));
  if (salida !== "mono" && $("input[name=op-diseno]:checked").value === "alterno") cambios.push(tx("bilingüe en páginas alternas"));
  if (salida !== "mono" && $("#op-traduccion-primero").checked) cambios.push(tx("traducción delante"));
  if (!$("#op-glosario").checked) cambios.push(tx("sin glosario"));
  if ($("#op-ocr").value !== "auto") cambios.push($("#op-ocr").value === "si" ? tx("siempre OCR") : tx("sin OCR"));
  $("#resumen-opciones").textContent = cambios.length ? `(${cambios.join(" · ")})` : "";
  $("#op-bilingue").disabled = salida === "mono";
}
function restaurarOpciones() {
  try {
    const o = JSON.parse(localStorage.getItem(CLAVE_OPCIONES) || "{}");
    if (o.idioma) $("#op-idioma").value = o.idioma;
    if (o.destino && DESTINOS.some((d) => d.codigo === o.destino)) $("#op-destino").value = o.destino;
    if (o.ocr) $("#op-ocr").value = o.ocr;
    if (o.salida) $(`input[name=op-salida][value=${o.salida}]`).checked = true;
    if (typeof o.glosario === "boolean") $("#op-glosario").checked = o.glosario;
    // Lo que se ve es lo que se envía: sin la casilla marcada, el campo queda vacío (antes seguía
    // mostrando el último rango, p. ej. «10-20» en gris, y se traducía el documento entero).
    $("#op-probar").checked = !!o.probar && !!(o.paginas || "").trim();
    $("#op-paginas").value = $("#op-probar").checked ? o.paginas : "";
    if (o.diseno) $(`input[name=op-diseno][value=${o.diseno === "alterno" ? "alterno" : "lado"}]`).checked = true;
    $("#op-traduccion-primero").checked = !!o.traduccionPrimero;
    $("#mas-opciones").open = !!o.masOpciones;
  } catch { /* opciones corruptas: se ignoran */ }
  resumirOpciones();
}
$("#mas-opciones").addEventListener("toggle", guardarOpciones);
$$("#panel-traducir input, #panel-traducir select").forEach((c) => c.addEventListener("change", guardarOpciones));
$("#op-probar").addEventListener("change", (e) => {
  if (e.target.checked) { if (!$("#op-paginas").value) $("#op-paginas").value = "1-2"; $("#op-paginas").focus(); }
  else $("#op-paginas").value = "";
  guardarOpciones();
});
// Escribir un rango ya marca la casilla (y borrarlo la desmarca): no hay forma de dejar un rango a la
// vista que luego no se use.
$("#op-paginas").addEventListener("input", (e) => {
  $("#op-probar").checked = e.target.value.trim() !== "";
});
restaurarOpciones();

function leerOpciones() {
  const paginas = $("#op-probar").checked ? $("#op-paginas").value.trim() : "";
  if ($("#op-probar").checked && !/^[\d,\- ]+$/.test(paginas)) {
    throw new Error("Escribe las páginas con números, comas y guiones, por ejemplo 1-2 o 1,4-6.");
  }
  return {
    lang_in: $("#op-idioma").value, lang_out: $("#op-destino").value, paginas, salida: $("input[name=op-salida]:checked").value,
    usar_glosario: $("#op-glosario").checked, ocr: $("#op-ocr").value,
    bilingue_alterno: $("input[name=op-diseno]:checked").value === "alterno", traduccion_primero: $("#op-traduccion-primero").checked,
  };
}

function comprobarProveedor() {
  if (estadoApp.proveedores.some((p) => p.configurado)) return true;
  abrirAsistenteClave();
  return false;
}

// ---------------------------------------------------------------- subir PDF
const zona = $("#zona-soltar");
const entrada = $("#entrada-archivos");
zona.addEventListener("click", () => entrada.click());
zona.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); entrada.click(); } });
entrada.addEventListener("change", () => { subir([...entrada.files]); entrada.value = ""; });
["dragenter", "dragover"].forEach((ev) => zona.addEventListener(ev, (e) => { e.preventDefault(); zona.classList.add("encima"); }));
["dragleave", "drop"].forEach((ev) => zona.addEventListener(ev, (e) => { e.preventDefault(); zona.classList.remove("encima"); }));
zona.addEventListener("drop", (e) => subir([...e.dataTransfer.files]));
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => { e.preventDefault(); if (!zona.contains(e.target) && e.dataTransfer.files.length) subir([...e.dataTransfer.files]); });

// Lo recién añadido queda «pendiente de confirmar»: se baja hasta su tarjeta y se resalta un momento.
function resaltarAnadidos(ids) {
  avisar(t("{n} PDF añadido(s). Revisa el resumen y pulsa «▶ Traducir» para empezar.", { n: ids.length }), "ok", 12);
  setTimeout(() => {
    const nodos = ids.map((i) => nodosTrabajo.get(i)).filter(Boolean).map((r) => r.nodo);
    if (nodos[0]) nodos[0].scrollIntoView({ behavior: "smooth", block: "center" });
    nodos.forEach((n) => { n.classList.remove("recien-anadido"); void n.offsetWidth; n.classList.add("recien-anadido"); });
  }, 400);
}

async function subir(archivos) {
  const pdfs = archivos.filter((f) => f.name.toLowerCase().endsWith(".pdf"));
  if (!pdfs.length) { avisar("Solo se pueden traducir archivos PDF.", "error"); return; }
  if (!comprobarProveedor()) return;
  let opciones;
  try { opciones = leerOpciones(); } catch (e) { avisar(e.message, "error"); return; }
  const datos = new FormData();
  pdfs.forEach((f) => datos.append("archivos", f, f.name));
  datos.append("opciones", JSON.stringify(opciones));
  avisar(t("Subiendo {n} PDF…", { n: pdfs.length }), "info", 0);
  try {
    const r = await api("POST", "/api/subir", datos, true);
    resaltarAnadidos(r.anadidos);
  } catch (e) { avisar(e.message, "error"); }
}

// ---------------------------------------------------------------- explorador del equipo
const dialogoExplorar = $("#dialogo-explorar");
let rutaActual = localStorage.getItem("pylore-ultima-carpeta") || "";
let padreActual = null;

$("#boton-explorar").addEventListener("click", () => { if (!comprobarProveedor()) return; abrirCarpeta(rutaActual); dialogoExplorar.showModal(); });
$("#exp-subir").addEventListener("click", () => { if (padreActual !== null) abrirCarpeta(padreActual); });
$("#exp-inicio").addEventListener("click", () => abrirCarpeta(""));

async function abrirCarpeta(ruta) {
  let r;
  try { r = await api("GET", `/api/explorar?ruta=${encodeURIComponent(ruta)}`); }
  catch (e) { if (ruta) return abrirCarpeta(""); avisar(e.message, "error"); return; }
  rutaActual = r.ruta; padreActual = r.padre;
  if (r.ruta) localStorage.setItem("pylore-ultima-carpeta", r.ruta);
  $("#exp-ruta").textContent = r.ruta || "Unidades";
  $("#exp-subir").disabled = r.padre === null;
  const lista = $("#exp-lista");
  lista.replaceChildren();
  if (!r.entradas.length) lista.append(el("li", { class: "tenue" }, "No hay carpetas ni PDF aquí."));
  for (const e of r.entradas) {
    if (e.tipo === "carpeta") {
      lista.append(el("li", { class: "carpeta", tabindex: 0, onclick: () => abrirCarpeta(e.ruta),
        onkeydown: (ev) => { if (ev.key === "Enter") abrirCarpeta(e.ruta); } }, "📁 ", el("span", { translate: "no" }, e.nombre)));
    } else {
      const c = el("input", { type: "checkbox", value: e.ruta, onchange: actualizarSeleccion });
      lista.append(el("li", {}, el("label", { class: "casilla" }, c, el("span", {}, "📄 ", el("span", { translate: "no" }, e.nombre))), el("span", { class: "tam" }, tamano(e.tam))));
    }
  }
  actualizarSeleccion();
}

function actualizarSeleccion() {
  const n = $$("#exp-lista input:checked").length;
  $("#exp-traducir-seleccion").disabled = n === 0;
  $("#exp-traducir-seleccion").textContent = n ? t("Traducir {n} PDF marcado(s)", { n }) : t("Traducir los PDF marcados");
}

async function traducirRutas(rutas) {
  let opciones;
  try { opciones = leerOpciones(); } catch (e) { avisar(e.message, "error"); return; }
  try {
    const r = await api("POST", "/api/traducir-rutas", { rutas, recursivo: $("#exp-recursivo").checked, opciones });
    dialogoExplorar.close();
    resaltarAnadidos(r.anadidos);
  } catch (e) { avisar(e.message, "error"); }
}
$("#exp-traducir-seleccion").addEventListener("click", () => traducirRutas($$("#exp-lista input:checked").map((c) => c.value)));
$("#exp-traducir-carpeta").addEventListener("click", () => { if (rutaActual) traducirRutas([rutaActual]); });

// ---------------------------------------------------------------- cola
function estadoVisible(t) {
  if (t.estado === "terminado" && t.verificacion && t.verificacion.estado !== "ok") return ["avisos", "Terminado con avisos"];
  if (t.estado === "preparado" && t.interrumpido) return ["preparado", "En pausa"];
  return [t.estado, NOMBRES_ESTADO[t.estado] || t.estado];
}

function detalleTrabajo(t) {
  const partes = [];
  if (t.estado === "preparado") {
    const o = t.opciones || {};
    if (t.interrumpido) {
      // Se quedó a medias al cerrar PyLore: no sigue solo, espera a que se pulse «▶ Seguir».
      partes.push(tx("Se quedó a medias: pulsa «▶ Seguir» para continuar donde iba"));
      if (t.porcentaje) partes.push(tx("{p} % hecho", { p: Math.round(t.porcentaje) }));
      return partes.join(" · ");
    }
    partes.push(tx("Revisa y pulsa «▶ Traducir»"));
    if (o.lang_out) partes.push(tx("a {idioma}", { idioma: tx(nombreDestino(o.lang_out)) }));
    partes.push(o.paginas ? tx("solo las páginas {p}", { p: o.paginas }) : tx("todas las páginas ({n})", { n: t.paginas_total || "?" }));
    if (t.estimacion && t.estimacion.peticiones) partes.push(tx("≈ {p} peticiones a la IA", { p: t.estimacion.peticiones }));
    if (estadoApp.ajustes) partes.push(estadoApp.ajustes.modelo);
    if (t.estimacion && t.estimacion.prevision && textoPrevision(t.estimacion.prevision)) partes.push(textoPrevision(t.estimacion.prevision));
    return partes.join(" · ");
  }
  if (t.estado === "en_cola") {
    partes.push(estadoApp.instantanea.pausada ? tx("Cola en pausa") : tx("Esperando turno"));
    if (t.estimacion && t.estimacion.peticiones) partes.push(tx("≈ {p} peticiones a la IA para {n} página(s)", { p: t.estimacion.peticiones, n: t.estimacion.paginas }));
  }
  if (ACTIVOS.includes(t.estado)) {
    if (t.tramos > 1) partes.push(tx("tramo {a} de {b}", { a: t.tramo, b: t.tramos }));
    if (t.paginas_total) partes.push(tx("{a} de {b} páginas listas", { a: (t.paginas_hechas || []).length, b: t.paginas_total }));
    let etapa = tx(t.etapa || "");
    if (t.etapa_total > 1) etapa += ": " + tx("{a} de {b}", { a: t.etapa_actual, b: t.etapa_total });
    partes.push(etapa, `${Math.round(t.porcentaje)} %`);
    if (t.segundos_restantes) partes.push(tx("quedan unos {d}", { d: duracion(t.segundos_restantes) }));
    if (t.inicio) partes.push(tx("llevas {d}", { d: duracion(tiempoActivo(t)) }));
    if (t.modelo) partes.push(t.modelo);
    const m = t.metricas || {};
    if (m.llamadas_api) partes.push(tx("{n} petición(es) · {k} tokens", { n: m.llamadas_api, k: miles(tokensTotales(m)) }));
  }
  if (t.estado === "esperando_cuota" && t.reanudar_en) {
    const resto = { h: hora(t.reanudar_en), d: duracion(t.reanudar_en - Date.now() / 1000) };
    partes.push(t.auto_reanudar !== false ? tx("se reanudará a las {h} (en {d})", resto) : tx("la cuota se renueva a las {h} (en {d}); pulsa «Reanudar ahora» cuando quieras", resto));
    if (t.paginas_total) partes.push(tx("{a} de {b} páginas ya traducidas", { a: (t.paginas_hechas || []).length, b: t.paginas_total }));
  }
  if (t.estado === "terminado") {
    if (t.paginas) partes.push(tx("{n} página(s)", { n: t.paginas }));
    if (t.inicio && t.fin && !t.omitido) partes.push(tx("en {d}", { d: duracion(tiempoActivo(t)) }));
    if (t.idioma_origen) partes.push(tx("desde {idioma}", { idioma: tx(IDIOMAS[t.idioma_origen] || t.idioma_origen) }));
    if (t.opciones && t.opciones.lang_out) partes.push(tx("a {idioma}", { idioma: tx(nombreDestino(t.opciones.lang_out)) }));
    if (t.ocr_aplicado) partes.push(tx("con OCR"));
    if (t.metricas && t.metricas.llamadas_api !== undefined) partes.push(tx("{n} petición(es) a la IA", { n: t.metricas.llamadas_api }));
    if (t.metricas && t.metricas.modelo_final) partes.push(t.metricas.modelo_final);
  }
  if (t.opciones && t.opciones.paginas) partes.push(tx("páginas {p}", { p: t.opciones.paginas }));
  return partes.filter(Boolean).join(" · ");
}

// Páginas que la verificación marcó para revisar (posible texto sin traducir o cortado).
const paginasMarcadas = (t) => (t.verificacion && t.verificacion.sospechosas) || [];

// Menú «Más ▾»: lo que se usa de vez en cuando, para que la tarjeta no sea una fila de ocho botones.
function menuMas(...elementos) {
  const items = elementos.filter(Boolean);
  if (!items.length) return null;
  for (const b of items) { b.setAttribute("role", "menuitem"); b.className = "menu-item"; }
  return el("details", { class: "menu-mas" },
    el("summary", { class: "boton secundario", "aria-haspopup": "menu" }, "Más ▾"),
    el("div", { class: "menu-lista", role: "menu" }, ...items));
}
document.addEventListener("click", (e) => {
  for (const m of $$("details.menu-mas[open]")) if (!m.contains(e.target)) m.open = false;
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const abierto = $("details.menu-mas[open]");
  if (abierto) { abierto.open = false; $("summary", abierto).focus(); }
});

function botonesResultado(t) {
  const principal = [];
  const mas = [];
  const abrir = (tipo) => () => api("POST", `/api/trabajos/${t.id}/abrir/${tipo}`).catch((e) => avisar(e.message, "error"));
  if (t.mono) principal.push(el("button", { class: "boton", title: tx("Abre el PDF traducido con el visor de PDF de tu equipo."), onclick: abrir("mono") }, "📖 Abrir traducción"));
  else if (t.bilingue) principal.push(el("button", { class: "boton", onclick: abrir("bilingue") }, "📖 Abrir bilingüe"));
  const marcadas = paginasMarcadas(t);
  if (marcadas.length && t.mono) {
    principal.push(el("button", { class: "boton secundario aviso-revisar", title: tx("Abre la vista previa en las páginas que la verificación marcó para revisar."),
      onclick: () => abrirVista(t.id, marcadas[0]) }, tx("⚠ Revisar {n} página(s)", { n: marcadas.length })));
  }
  if (t.mono) mas.push(el("button", { onclick: () => guardarResultado(t.id, "mono") }, "⬇️ Guardar traducido…"));
  if (t.bilingue) mas.push(el("button", { onclick: () => guardarResultado(t.id, "bilingue") }, "⬇️ Guardar bilingüe…"));
  if (t.mono && t.bilingue) mas.push(el("button", { onclick: abrir("bilingue") }, "📖 Abrir bilingüe"));
  if (t.mono) mas.push(el("button", { title: tx("Libro electrónico con el texto traducido, para leerlo en el móvil o en un lector de libros (sin la maquetación del PDF)."), onclick: () => guardarResultado(t.id, "epub") }, "📚 Libro electrónico (EPUB)…"));
  if (t.mono) mas.push(el("button", { title: tx("Texto traducido con títulos, tablas e imágenes, para Obsidian, Foundry VTT o cualquier editor de notas."), onclick: () => guardarResultado(t.id, "markdown") }, "📝 Texto (Markdown)…"));
  mas.push(el("button", { onclick: () => abrirCarpetaSalida(t.id) }, "📂 Abrir carpeta"));
  return { principal, mas };
}

async function guardarResultado(id, tipo) {
  if (estadoApp.ventanaPropia) {
    try {
      const r = await api("POST", `/api/trabajos/${id}/guardar-como/${tipo}`);
      if (r.ok) tostada(t("Guardado en {ruta}", { ruta: r.ruta }));
    } catch (e) { avisar(e.message, "error"); }
  } else {
    const a = el("a", { href: `/api/trabajos/${id}/descargar/${tipo}`, download: "" });
    document.body.append(a); a.click(); a.remove();
  }
}

async function abrirCarpetaSalida(id) {
  try { const r = await api("POST", `/api/trabajos/${id}/abrir-carpeta`); tostada(t("Abriendo {ruta}", { ruta: r.carpeta }), "info"); }
  catch (e) { avisar(e.message, "error", 12); }
}

// «115 %» no se entendía: es cuánto ocupa la traducción frente al original (en caracteres).
function datoLongitud(proporcion) {
  const dif = Math.round(((proporcion || 0) - 1) * 100);
  const titulo = tx("Caracteres de la traducción frente a los del original. Al traducir desde el inglés lo habitual es que el texto crezca algo; si sale mucho más corto, puede faltar texto.");
  return el("div", { class: "dato", title: titulo },
    el("b", {}, dif === 0 ? "=" : `${dif > 0 ? "+" : "−"}${Math.abs(dif)} %`),
    el("span", {}, dif > 0 ? tx("más largo que el original") : dif < 0 ? tx("más corto que el original") : tx("igual de largo que el original")));
}

function pintarVerificacion(v, id) {
  const caja = el("div");
  const sosp = v.paginas.filter((p) => p.sospechosa);
  caja.append(el("div", { class: "resumen-verif" },
    el("div", { class: "dato" }, el("b", {}, `${v.paginas_original} / ${v.paginas_traducido}`), el("span", {}, "páginas original / traducido")),
    el("div", { class: "dato" }, el("b", {}, v.paginas_comprobadas), el("span", {}, "páginas comprobadas")),
    datoLongitud(v.proporcion_global),
    el("div", { class: "dato" }, el("b", {}, pct(v.sin_traducir_global)), el("span", {}, "texto que sigue igual que el original")),
    el("div", { class: "dato" }, el("b", {}, sosp.length), el("span", {}, "páginas para revisar")),
  ));
  for (const a of v.avisos || []) caja.append(el("p", { class: "nota error" }, a));
  caja.append(sosp.length
    ? el("p", { class: "nota info" }, "Las páginas marcadas pueden tener texto sin traducir (a veces son nombres propios o tablas de números, que es normal). Ábrelas en la vista previa y compruébalo.")
    : el("p", { class: "nota ok" }, "✅ No se han encontrado páginas con texto sin traducir ni truncado."));
  const filas = v.paginas.map((p) => el("tr", { class: p.sospechosa ? "sospechosa" : "" },
    el("td", {}, id ? el("button", { class: "boton enlace", title: tx("Ver la página {p} en la vista previa", { p: p.pagina }), onclick: () => abrirVista(id, p.pagina) }, String(p.pagina)) : p.pagina),
    el("td", {}, `${p.caracteres_original} → ${p.caracteres_traducido}`),
    el("td", {}, el("span", { class: "mini-barra", title: pct(p.proporcion) }, el("div", { style: `width:${Math.min(100, Math.round(p.proporcion * 80))}%` }))),
    el("td", {}, pct(p.sin_traducir)),
    el("td", {}, p.motivos.length ? p.motivos.join(" ") : "Bien",
      ...(p.sospechosa ? p.muestras_sin_traducir : []).slice(0, 2).map((m) => el("div", { class: "muestra", translate: "no" }, `«${m}»`))),
  ));
  caja.append(el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, "Pág."), el("th", {}, "Caracteres"), el("th", {}, "Longitud"), el("th", {}, "Sin traducir"), el("th", {}, "Estado"))),
    el("tbody", {}, filas)));
  return caja;
}

const accion = (metodo, url, cuerpo) => () => api(metodo, url, cuerpo).catch((e) => avisar(e.message, "error"));

// Si ya existe la traducción, se pregunta antes de rehacerla (borrándola). Cancelar: no se hace nada.
function confirmarTraduccion(trabajos) {
  const hechos = trabajos.filter((x) => x.ya_traducido);
  if (!hechos.length) return { sobrescribir: false };
  const pregunta = hechos.length === 1
    ? tx("«{nombre}» ya está traducido.\n\n¿Sobrescribir la traducción? Se borrará la anterior y se volverá a traducir desde cero.", { nombre: hechos[0].nombre })
    : tx("{n} documentos ya están traducidos.\n\n¿Sobrescribir sus traducciones? Se borrarán las anteriores y se volverán a traducir desde cero.", { n: hechos.length });
  return confirm(pregunta) ? { sobrescribir: true } : null;
}

function traducirTrabajo(t) {
  const cuerpo = confirmarTraduccion([t]);
  if (cuerpo) accion("POST", `/api/trabajos/${t.id}/confirmar`, cuerpo)();
}

// Las retraducciones de una página cuelgan, como sub-items, de la tarjeta del PDF que corrigen.
const esHija = (x, trabajos) => Boolean(x.sustituye) && trabajos.some((p) => p.id === x.sustituye.trabajo);
const hijasDe = (t, trabajos) => trabajos.filter((x) => x.sustituye && x.sustituye.trabajo === t.id);

function filaHija(h) {
  const o = h.opciones || {};
  const extras = [];
  if (o.modelo_preferido && o.modelo_preferido.modelo) extras.push(tx("con {modelo}", { modelo: o.modelo_preferido.modelo }));
  if (o.indicaciones) extras.push(`«${o.indicaciones.length > 40 ? `${o.indicaciones.slice(0, 40)}…` : o.indicaciones}»`);
  const enMarcha = ["preparado", "en_cola", "traduciendo", "verificando", "esperando_cuota"].includes(h.estado);
  return el("div", { class: "subitem", "data-id": h.id },
    "↳ ",
    el("span", { class: "subitem-nombre", translate: "no" }, [tx("Página {n}", { n: h.sustituye.pagina }), ...extras].join(" · ")),
    el("span", { class: "insignia" }),
    el("span", { class: "mini-barra" }, el("div")),
    enMarcha
      ? el("button", { class: "boton peligro", onclick: () => cancelar(h) }, "✖ Cancelar")
      : el("button", { class: "boton enlace", onclick: accion("DELETE", `/api/trabajos/${h.id}`) }, "Quitar"),
    el("p", { class: "subitem-mensaje" }));
}

function actualizarHija(f, h) {
  const [clase, texto] = estadoVisible(h);
  const ins = $(".insignia", f);
  ins.textContent = texto; ins.className = `insignia ${clase}`;
  const p = h.estado === "terminado" ? 100 : h.porcentaje;
  $(".mini-barra div", f).style.width = `${p}%`;
  $(".mini-barra", f).classList.toggle("oculto", !["traduciendo", "verificando"].includes(h.estado));
  const m = $(".subitem-mensaje", f);
  m.textContent = ["error", "cancelado"].includes(h.estado) ? tx(h.mensaje || "") : "";
  m.classList.toggle("oculto", !m.textContent);
}

// Las filas solo se rehacen cuando cambia lo que ofrecen (estado, botones); el progreso se actualiza en su sitio.
function pintarSubitems(n, hijas) {
  const caja = $(".trabajo-subitems", n);
  caja.classList.toggle("oculto", !hijas.length);
  const firma = JSON.stringify(hijas.map((h) => [h.id, h.estado]));
  if (caja.dataset.firma !== firma) {
    caja.dataset.firma = firma;
    caja.replaceChildren(el("div", { class: "tenue pequeno" }, tx("Retraducciones ({n})", { n: hijas.length })), ...hijas.map(filaHija));
  }
  for (const h of hijas) {
    const f = caja.querySelector(`[data-id="${h.id}"]`);
    if (f) actualizarHija(f, h);
  }
}

function pintarTrabajo(t, hijas = []) {
  const n = $("#plantilla-trabajo").content.firstElementChild.cloneNode(true);
  $(".trabajo-nombre", n).textContent = t.nombre;
  $(".trabajo-nombre", n).title = t.pdf;
  $(".barra", n).setAttribute("aria-label", tx("Progreso de «{nombre}»", { nombre: t.nombre }));
  actualizarTrabajo(n, t);
  const avisos = $(".trabajo-avisos", n);
  for (const a of t.avisos || []) avisos.append(el("li", {}, "🔁 ", a));
  if (t.estado === "esperando_cuota") {
    const caja = $(".trabajo-cuota", n);
    caja.classList.remove("oculto");
    caja.append(
      (t.cuota && t.cuota.saturado)
        ? el("p", {}, el("strong", {}, tx("Servicio saturado.")), " ", tx("No es tu cuota: el modelo no da abasto ahora mismo. Esto es lo que se ha gastado hoy, por modelo:"))
        : el("p", {}, el("strong", {}, tx("Cuota agotada.")), " ", tx("Esto es lo que se ha gastado hoy, por modelo:")),
      (t.cuota && t.cuota.modelos) ? tablaConsumo(t.cuota.modelos)
        : el("p", { class: "tenue pequeno" }, tx("No hay detalle de consumo de esta espera: se registra a partir de esta versión. Míralo en Ajustes → Consumo de hoy.")),
      el("label", { class: "casilla" }, el("input", { type: "checkbox", ...(t.auto_reanudar !== false ? { checked: "" } : {}),
        onchange: (ev) => api("POST", `/api/trabajos/${t.id}/auto-reanudar`, { activo: ev.target.checked }).catch((e) => avisar(e.message, "error")) }),
        el("span", {}, tx("Retomar la traducción automáticamente cuando la cuenta atrás llegue a cero"))));
  }
  if (["preparado", "en_cola"].includes(t.estado) && t.fuentes_incompletas && t.fuentes_incompletas.length) {
    const caja = $(".trabajo-fuentes", n);
    caja.classList.remove("oculto");
    caja.append(el("p", {}, el("strong", {}, tx("⚠ Fuentes incompletas: {lista}.", { lista: t.fuentes_incompletas.map((f) => f.nombre).join(", ") })), " ",
      tx("Les faltan letras del idioma de destino (tildes, ñ…): tal cual, algunos párrafos saldrían con letras invisibles. Se usará la sustituta más parecida de cada una; puedes elegir otra.")),
      el("button", { class: "boton secundario", onclick: () => abrirFuentes(t) }, "🔤 Elegir sustitutas"));
  }
  const acc = $(".trabajo-acciones", n);
  if (t.estado === "preparado") {
    acc.append(el("button", { class: "boton", onclick: () => traducirTrabajo(t) }, t.interrumpido ? "▶ Seguir" : "▶ Traducir"),
      el("button", { class: "boton enlace", onclick: accion("DELETE", `/api/trabajos/${t.id}`) }, "Quitar"));
  }
  if (t.estado === "en_cola") {
    acc.append(el("button", { class: "boton-icono", title: "Subir en la cola", onclick: accion("POST", `/api/trabajos/${t.id}/mover`, { delta: -1 }) }, "↑"),
      el("button", { class: "boton-icono", title: "Bajar en la cola", onclick: accion("POST", `/api/trabajos/${t.id}/mover`, { delta: 1 }) }, "↓"));
  }
  // Desde que empieza: muestra el original y cada tramo traducido en cuanto termina.
  if ((t.paginas_hechas && t.paginas_hechas.length) || t.mono || [...ACTIVOS, "esperando_cuota"].includes(t.estado)) {
    acc.append(el("button", { class: "boton secundario", onclick: () => abrirVista(t.id) }, "👁 Vista previa"));
  }
  if (t.estado === "esperando_cuota") acc.append(el("button", { class: "boton secundario", onclick: accion("POST", `/api/trabajos/${t.id}/reanudar`) }, "▶ Reanudar ahora"));
  if (puedeCambiarModelo(t)) {
    acc.append(el("button", { class: "boton secundario", "data-cambiar": "1", title: tx("El modelo no contesta: sigue con el modelo de respaldo de Ajustes."), onclick: () => cambiarModelo(t) }, "⇄ Cambiar al modelo de respaldo"));
  }
  if ([...ACTIVOS, "en_cola", "esperando_cuota"].includes(t.estado)) acc.append(el("button", { class: "boton peligro", onclick: () => cancelar(t) }, "✖ Cancelar"));
  const botonTerminos = () => el("button", { class: "boton secundario", title: tx("Busca nombres propios que se repiten (lugares, dioses…) para fijar su traducción en el glosario. No gasta cuota."), onclick: () => sugerirTerminos(t) }, "📖 Autocompletar glosario");
  const abierta = verificacionesAbiertas.has(t.id);
  const botonVerificacion = () => el("button", { class: "boton enlace", onclick: () => {
    if (abierta) verificacionesAbiertas.delete(t.id); else verificacionesAbiertas.add(t.id);
    pintarCola(estadoApp.instantanea, true);
  } }, abierta ? "Ocultar verificación" : "Verificación de completitud");
  const botonQuitar = () => el("button", { class: "boton enlace", onclick: accion("DELETE", `/api/trabajos/${t.id}`) }, "Quitar de la lista");
  if (t.estado === "terminado") {
    // Lo principal a la vista (abrir, revisar, vista previa); lo demás en «Más ▾».
    const { principal, mas } = botonesResultado(t);
    acc.prepend(...principal);
    mas.push(botonTerminos());
    if (t.verificacion) mas.push(botonVerificacion());
    mas.push(botonQuitar());
    acc.append(menuMas(...mas));
  } else {
    if (["preparado", "en_cola"].includes(t.estado)) acc.append(botonTerminos());

    if (["error", "cancelado"].includes(t.estado)) acc.append(el("button", { class: "boton", onclick: accion("POST", `/api/trabajos/${t.id}/reintentar`) }, "↻ Reintentar"));
    if (t.verificacion) acc.append(botonVerificacion());
    if (FINALES.includes(t.estado)) acc.append(botonQuitar());
  }
  pintarSubitems(n, hijas);
  if (t.verificacion && abierta) { const v = $(".verificacion", n); v.classList.remove("oculto"); v.append(pintarVerificacion(t.verificacion, t.id)); }
  return n;
}

function actualizarTrabajo(n, t) {
  const [clase, texto] = estadoVisible(t);
  n.className = `trabajo ${t.estado}${n.classList.contains("recien-anadido") ? " recien-anadido" : ""}`;
  const ins = $(".insignia", n);
  ins.textContent = texto; ins.className = `insignia ${clase}`;
  const p = t.estado === "terminado" ? 100 : t.porcentaje;
  $(".barra-relleno", n).style.width = `${p}%`;
  $(".barra", n).setAttribute("aria-valuenow", Math.round(p));
  $(".trabajo-detalle", n).textContent = detalleTrabajo(t);
  $(".trabajo-mensaje", n).textContent = tx(t.mensaje || "");
}

// Las tarjetas se actualizan en su sitio: los botones solo se rehacen cuando cambia lo que ofrecen,
// para que un clic nunca caiga sobre un botón que se está sustituyendo.
const nodosTrabajo = new Map();
const firmaTrabajo = (t) => JSON.stringify([t.estado, t.mono, t.bilingue, !!t.verificacion, verificacionesAbiertas.has(t.id), t.auto_reanudar, t.fuentes_incompletas,
  (t.paginas_hechas || []).length > 0, (t.avisos || []).length]);

// El modelo lleva más de 60 s sin contestar (saturado o con fallos): se ofrece pasar al de respaldo.
const puedeCambiarModelo = (t) => t.estado === "traduciendo" && Boolean(t.espera_desde) && Date.now() / 1000 - t.espera_desde > 60;

function pintarCola(inst, forzar = false) {
  estadoApp.instantanea = inst;
  $("#boton-pausa").textContent = inst.pausada ? "▶ Reanudar cola" : "⏸ Pausar cola";
  const pendientes = inst.trabajos.filter((x) => x.estado === "preparado").length;
  $("#boton-confirmar-todo").classList.toggle("oculto", pendientes < 2);
  $("#boton-confirmar-todo").textContent = t("▶ Traducir todo ({n})", { n: pendientes });
  $("#aviso-pausa").classList.toggle("oculto", !inst.pausada);
  const cola = $("#cola");
  if (!inst.trabajos.length) {
    nodosTrabajo.clear();
    cola.replaceChildren(el("p", { class: "vacio" }, "Todavía no hay traducciones. Elige un PDF arriba para empezar."));
    return;
  }
  const vistos = new Set();
  const orden = inst.trabajos.filter((t) => !esHija(t, inst.trabajos)).map((t) => {
    vistos.add(t.id);
    const hijas = hijasDe(t, inst.trabajos);
    const firma = firmaTrabajo(t);
    let reg = nodosTrabajo.get(t.id);
    if (!reg || reg.firma !== firma || forzar) {
      const nuevo = pintarTrabajo(t, hijas);
      if (reg) reg.nodo.replaceWith(nuevo);
      reg = { nodo: nuevo, firma };
      nodosTrabajo.set(t.id, reg);
    } else {
      actualizarTrabajo(reg.nodo, t);
      pintarSubitems(reg.nodo, hijas);
    }
    return reg.nodo;
  });
  for (const [id, reg] of nodosTrabajo) if (!vistos.has(id)) { reg.nodo.remove(); nodosTrabajo.delete(id); }
  const actuales = [...cola.children];
  if (actuales.length !== orden.length || orden.some((n, i) => actuales[i] !== n)) cola.replaceChildren(...orden);
  actualizarTitulo();
}

function actualizarTitulo() {
  const activos = estadoApp.instantanea.trabajos.filter((t) => ACTIVOS.includes(t.estado));
  document.title = activos.length ? `(${Math.round(activos[0].porcentaje)} %) PyLore` : "PyLore";
}

async function cambiarModelo(t) {
  try { const r = await api("POST", `/api/trabajos/${t.id}/cambiar-modelo`); avisar(r.aviso, "ok"); } catch (e) { avisar(e.message, "error"); }
}

async function cancelar(t) {
  if (!confirm(tx("¿Cancelar la traducción de «{nombre}»?\nLo ya traducido se conserva si lo reintentas.", { nombre: t.nombre }))) return;
  try { await api("POST", `/api/trabajos/${t.id}/cancelar`); } catch (e) { avisar(e.message, "error"); }
}

$("#boton-confirmar-todo").addEventListener("click", () => {
  const pendientes = (estadoApp.instantanea ? estadoApp.instantanea.trabajos : []).filter((x) => x.estado === "preparado");
  const cuerpo = confirmarTraduccion(pendientes);
  if (cuerpo) api("POST", "/api/cola/confirmar-todo", cuerpo).catch((e) => avisar(e.message, "error"));
});
$("#boton-pausa").addEventListener("click", () => api("POST", "/api/cola/pausa", { pausada: !estadoApp.instantanea.pausada }).catch((e) => avisar(e.message, "error")));
$("#boton-limpiar").addEventListener("click", async () => {
  for (const t of estadoApp.instantanea.trabajos) if (FINALES.includes(t.estado)) await api("DELETE", `/api/trabajos/${t.id}`).catch(() => {});
});

// Avisos al terminar (tostada + notificación del sistema si se permite).
const estadosPrevios = new Map();
function avisarCambios(inst) {
  for (const t of inst.trabajos) {
    const antes = estadosPrevios.get(t.id);
    if (antes && antes !== t.estado) {
      if (t.estado === "terminado") notificar(tx("✅ «{nombre}» traducido", { nombre: t.nombre }), tx(t.mensaje || ""));
      else if (t.estado === "error") notificar(tx("⚠️ Error en «{nombre}»", { nombre: t.nombre }), tx(t.mensaje || ""), "error");
      else if (t.estado === "esperando_cuota") notificar(tx("⏳ «{nombre}» espera a que se renueve la cuota", { nombre: t.nombre }), "", "info");
    }
    estadosPrevios.set(t.id, t.estado);
  }
}
function notificar(titulo, cuerpo = "", tipo = "ok") {
  tostada(cuerpo ? `${titulo}: ${cuerpo}` : titulo, tipo);
  if ("Notification" in window && Notification.permission === "granted" && document.hidden) {
    try { new Notification(titulo, { body: cuerpo, icon: "/static/icon.svg" }); } catch { /* sin notificaciones */ }
  }
}

function conectarEventos() {
  const fuente = new EventSource("/api/eventos");
  fuente.onmessage = (e) => {
    $("#estado-conexion").classList.remove("mal");
    const inst = JSON.parse(e.data);
    avisarCambios(inst);
    pintarCola(inst);
    refrescarVistaSiAbierta(inst);
  };
  fuente.onerror = () => {
    $("#estado-conexion").textContent = "⚠️ Sin conexión con PyLore";
    $("#estado-conexion").className = "estado-conexion mal";
  };
  fuente.onopen = () => cargarEstado();
}

setInterval(() => {
  for (const t of estadoApp.instantanea.trabajos || []) {
    const reg = nodosTrabajo.get(t.id);
    if (reg && (ACTIVOS.includes(t.estado) || t.estado === "esperando_cuota")) $(".trabajo-detalle", reg.nodo).textContent = detalleTrabajo(t);
    if (reg && puedeCambiarModelo(t) !== Boolean($("[data-cambiar]", reg.nodo))) pintarCola(estadoApp.instantanea, true);
  }
}, 1000);

// ---------------------------------------------------------------- vista previa comparativa
// Todas las páginas en filas (original | traducción) dentro de una sola zona de desplazamiento: la
// rueda del ratón avanza de página y las dos columnas van siempre alineadas. Las imágenes se piden
// solo cuando la fila se acerca a la vista (loading="lazy"). Encima de cada imagen va una capa con
// su texto, invisible, para poder seleccionarlo y copiarlo, y otra con los resaltes de la búsqueda.
const vista = { id: null, datos: null, pagina: 1, ancho: 900, firma: "", filas: new Map(), retraducciones: new Map(), ediciones: new Map() };
const dialogoVista = $("#dialogo-vista");
const cuerpoVista = $("#vista-cuerpo");
const PASOS_ZOOM = [50, 67, 75, 80, 90, 100, 110, 125, 150, 175, 200, 250, 300];

async function abrirVista(id, pagina = null) {
  // Cada vez que se entra, todo vuelve a empezar: búsqueda, modo de vista y zoom.
  vista.id = id;
  vista.filas.clear();
  vista.retraducciones.clear();
  vista.ediciones.clear();
  cuerpoVista.replaceChildren();
  cerrarBusqueda(false);
  $("#vista-buscar").value = "";
  $("#vista-modo").value = "ambas";
  vista.ancho = 0;
  vista.irA = pagina;
  if (!dialogoVista.open) dialogoVista.showModal();
  await cargarVista(true);
}

const anchoNatural = () => ((vista.datos && vista.datos.ancho_pagina) || 612) * 96 / 72;
// Resolución de las imágenes por escalones: acercarse un poco no pide otra imagen al servidor.
const anchoImagen = () => Math.min(2400, Math.ceil(vista.ancho * window.devicePixelRatio / 300) * 300);
const urlPagina = (p, lado, ancho = anchoImagen()) => `/api/trabajos/${vista.id}/pagina/${p}?lado=${lado}&ancho=${ancho}`
  + (lado === "traducido" ? `&v=${vista.datos.version}.${vista.ediciones.get(p) || 0}` : "");

function paginasVista() {
  const d = vista.datos;
  if (!d) return [];
  if ($("#vista-solo-traducidas").checked && d.paginas_traducidas.length) return d.paginas_traducidas;
  return Array.from({ length: d.paginas_documento }, (_, i) => i + 1);
}

// Página con su imagen, la capa de texto (se pide al acercarse a la vista) y la de resaltes.
function hojaPagina(p, lado, alt) {
  const img = el("img", { loading: "lazy", alt, src: urlPagina(p, lado), draggable: "false", "data-res": anchoImagen() });
  return el("div", { class: "vista-hoja", "data-pagina": p, "data-lado-hoja": lado },
    img, el("div", { class: "capa-texto", "aria-hidden": "true" }), el("div", { class: "capa-resaltes" }));
}

function ladoTraducido(p) {
  const d = vista.datos;
  if (d.hay_traduccion && d.paginas_traducidas.includes(p)) {
    const hoja = hojaPagina(p, "traducido", t("Página traducida"));
    if (d.estado !== "terminado") return hoja;
    hoja.append(el("div", { class: "vista-acciones-hoja" },
      el("button", { class: "boton secundario vista-corregir", "aria-pressed": "false",
        title: t("Muestra los párrafos de la página: pulsa uno para cambiar su texto (no gasta cuota)."),
        onclick: (e) => alternarCorreccion(p, hoja, e.currentTarget) }, "✎ Corregir texto"),
      el("button", { class: "boton secundario vista-retraducir", title: t("Vuelve a traducir solo esta página y la sustituye en el PDF traducido."),
        onclick: () => retraducirPagina(p) }, "↻ Retraducir esta página")));
    return hoja;
  }
  return el("div", { class: "vista-pendiente" }, t("Esta página aún no está traducida."));
}

// Retraducir una página, con el modelo de siempre o con otro más potente solo para ella. Los modelos
// salen de los proveedores con clave; el valor de cada opción es «proveedor|modelo».
const dialogoRetraducir = $("#dialogo-retraducir");
let paginaRetraducir = null;

let fragmentoRetraducir = "";

async function retraducirPagina(p, fragmento = "") {
  paginaRetraducir = p;
  fragmentoRetraducir = fragmento;
  $("#retraducir-titulo").textContent = t("Retraducir la página {p}", { p });
  $("#retraducir-fragmento").classList.toggle("oculto", !fragmento);
  $("#retraducir-fragmento-texto").textContent = fragmento;
  $("#retraducir-indicaciones").value = "";
  const a = estadoApp.ajustes || {};
  const select = $("#retraducir-modelo");
  const grupos = [];
  for (const prov of estadoApp.proveedores.filter((x) => x.configurado)) {
    const modelos = await modelosDe(prov.proveedor);
    const lista = prov.proveedor === a.proveedor && a.modelo && !modelos.includes(a.modelo) ? [a.modelo, ...modelos] : modelos;
    grupos.push(el("optgroup", { label: prov.nombre }, ...lista.map((m) => el("option", { value: `${prov.proveedor}|${m}` },
      prov.proveedor === a.proveedor && m === a.modelo ? t("{m} (el de siempre)", { m }) : m))));
  }
  select.replaceChildren(...grupos);
  if (a.proveedor && a.modelo) select.value = `${a.proveedor}|${a.modelo}`;
  rellenarSelect($("#retraducir-nivel"), Object.keys(NIVELES), a.nivel_razonamiento || "low", (n) => t(NIVELES[n] || n));
  // El diálogo de retraducir está dentro de la vista previa: se cierra la barra de la selección.
  $("#barra-seleccion").classList.add("oculto");
  dialogoRetraducir.showModal();
  (fragmento ? $("#retraducir-indicaciones") : select).focus();
}

$("#retraducir-cancelar").addEventListener("click", () => dialogoRetraducir.close());
$("#retraducir-aceptar").addEventListener("click", async () => {
  const p = paginaRetraducir;
  const [proveedor, ...resto] = ($("#retraducir-modelo").value || "").split("|");
  const a = estadoApp.ajustes || {};
  const nivel = $("#retraducir-nivel").value;
  const modelo = resto.join("|");
  // Con el modelo y el razonamiento de siempre no hace falta indicar nada: se usa la cadena de Ajustes.
  const igual = proveedor === a.proveedor && modelo === a.modelo && nivel === a.nivel_razonamiento;
  dialogoRetraducir.close();
  try {
    const r = await api("POST", `/api/trabajos/${vista.id}/retraducir-pagina`,
      { pagina: p, modelo: igual || !proveedor ? null : { proveedor, modelo, nivel },
        fragmento: fragmentoRetraducir || null, indicaciones: $("#retraducir-indicaciones").value.trim() || null });
    vista.retraducciones.set(p, r.id);
    pintarRetraduccion(p, { estado: "en_cola", porcentaje: 0, etapa: "En cola" });
  } catch (e) { avisar(e.message, "error"); }
});

// Texto seleccionado en una página traducida (de un trabajo terminado): aparece una barra justo debajo
// con «Copiar» y «Retraducir lo seleccionado».
const barraSeleccion = $("#barra-seleccion");
let seleccionActual = null; // { pagina, texto }

function hojaDeNodo(nodo) {
  const e = nodo && (nodo.nodeType === 1 ? nodo : nodo.parentElement);
  return e ? e.closest(".vista-hoja") : null;
}

function actualizarBarraSeleccion() {
  const sel = getSelection();
  const texto = sel && !sel.isCollapsed ? sel.toString().replace(/\s+/g, " ").trim() : "";
  const hoja = texto ? hojaDeNodo(sel.anchorNode) : null;
  const valida = hoja && hoja.dataset.ladoHoja === "traducido" && cuerpoVista.contains(hoja)
    && vista.datos && vista.datos.estado === "terminado";
  if (!valida) { barraSeleccion.classList.add("oculto"); seleccionActual = null; return; }
  seleccionActual = { pagina: Number(hoja.dataset.pagina), texto };
  // Dentro del diálogo de la vista previa (si no, quedaría detrás de él) y bajo lo seleccionado.
  if (barraSeleccion.parentElement !== dialogoVista) dialogoVista.append(barraSeleccion);
  const caja = sel.getRangeAt(sel.rangeCount - 1).getBoundingClientRect();
  barraSeleccion.classList.remove("oculto");
  const ancho = barraSeleccion.offsetWidth;
  barraSeleccion.style.left = `${Math.max(8, Math.min(window.innerWidth - ancho - 8, caja.left + caja.width / 2 - ancho / 2))}px`;
  barraSeleccion.style.top = `${Math.min(window.innerHeight - barraSeleccion.offsetHeight - 8, caja.bottom + 8)}px`;
}

cuerpoVista.addEventListener("mouseup", () => setTimeout(actualizarBarraSeleccion, 0));
cuerpoVista.addEventListener("keyup", (e) => { if (e.shiftKey) actualizarBarraSeleccion(); });
cuerpoVista.addEventListener("scroll", () => barraSeleccion.classList.add("oculto"));
document.addEventListener("selectionchange", () => { if (getSelection().isCollapsed) barraSeleccion.classList.add("oculto"); });
$("#seleccion-copiar").addEventListener("click", async () => {
  if (!seleccionActual) return;
  try { await navigator.clipboard.writeText(seleccionActual.texto); tostada(t("Copiado."), "info"); }
  catch { document.execCommand("copy"); }
  barraSeleccion.classList.add("oculto");
});
$("#seleccion-retraducir").addEventListener("click", () => {
  if (seleccionActual) retraducirPagina(seleccionActual.pagina, seleccionActual.texto.replace(/([.·_…-])\1{3,}/g, " … ").replace(/\s+/g, " ").slice(0, 1500));
});

// Progreso de la retraducción encima de la propia página (con su barra) hasta que se sustituye.
function pintarRetraduccion(p, trabajo) {
  const fila = vista.filas.get(p);
  const hoja = fila && $('[data-lado-hoja="traducido"]', fila);
  if (!hoja) return;
  let capa = $(".vista-retraduciendo", hoja);
  if (!trabajo) { if (capa) capa.remove(); return; }
  if (!capa) {
    capa = el("div", { class: "vista-retraduciendo", role: "status" },
      el("div", { class: "barra" }, el("div", { class: "barra-relleno" })), el("span", { class: "pequeno" }));
    hoja.append(capa);
  }
  const pct = Math.round(trabajo.porcentaje || 0);
  $(".barra-relleno", capa).style.width = `${pct}%`;
  $("span", capa).textContent = trabajo.estado === "error"
    ? t("No se pudo retraducir: {m}", { m: trabajo.mensaje || "" })
    : t("Retraduciendo la página… {pct} % · {etapa}", { pct, etapa: t(trabajo.etapa || "") });
  capa.classList.toggle("error", trabajo.estado === "error");
}

// ---- Corregir el texto de un párrafo: la página muestra sus párrafos como recuadros; al pulsar uno se
// edita en un diálogo y PyLore lo recompone en el PDF traducido (y en el bilingüe), sin gastar cuota.
const correccion = { pagina: null, parrafo: null, hoja: null };
const dialogoCorregir = $("#dialogo-corregir");

async function alternarCorreccion(p, hoja, boton) {
  const capa = $(".capa-parrafos", hoja);
  if (capa) { capa.remove(); hoja.classList.remove("corrigiendo"); boton.setAttribute("aria-pressed", "false"); return; }
  hoja.classList.add("corrigiendo");
  boton.setAttribute("aria-pressed", "true");
  await pintarParrafos(p, hoja);
}

async function pintarParrafos(p, hoja) {
  let d;
  try { d = await api("GET", `/api/trabajos/${vista.id}/parrafos/${p}`); }
  catch (e) { avisar(e.message, "error"); hoja.classList.remove("corrigiendo"); return; }
  const capa = el("div", { class: "capa-parrafos", role: "group", "aria-label": t("Párrafos de la página {p}", { p }) });
  d.parrafos.forEach((par, i) => {
    const [x0, y0, x1, y1] = par.caja;
    const texto = par.html.replace(/<[^>]+>/g, "");
    const b = el("button", { type: "button", "aria-label": t("Corregir: {texto}", { texto: texto.slice(0, 80) }), title: texto.slice(0, 200),
      onclick: () => abrirCorreccion(p, hoja, par) });
    b.style.cssText = `left:${x0 / d.ancho * 100}%;top:${y0 / d.alto * 100}%;width:${(x1 - x0) / d.ancho * 100}%;height:${(y1 - y0) / d.alto * 100}%`;
    b.dataset.indice = i;
    capa.append(b);
  });
  const vieja = $(".capa-parrafos", hoja);
  if (vieja) vieja.replaceWith(capa); else hoja.append(capa);
}

// Formato elegido en la barra: solo lo que la persona ha cambiado (lo demás se conserva tal cual está en el PDF).
function formatoElegido() {
  const { parrafo } = correccion;
  const formato = {};
  const familia = $("#corregir-familia").value, color = $("#corregir-color").value, alineacion = $("#corregir-alineacion").value;
  const tamano = parseFloat($("#corregir-tamano").value);
  if (familia !== parrafo.familia) formato.familia = familia;
  if (color.toLowerCase() !== parrafo.color.toLowerCase()) formato.color = color;
  if (alineacion !== parrafo.alineacion) formato.alineacion = alineacion;
  if (isFinite(tamano) && Math.abs(tamano - parrafo.tamano) > 0.01) formato.tamano = tamano;
  return formato;
}

// Vista exacta: PyLore compone el párrafo con el mismo código con el que lo guardará y devuelve la imagen.
const vistaCorreccion = { numero: 0, temporizador: 0, url: "" };

function pedirVistaCorreccion() {
  clearTimeout(vistaCorreccion.temporizador);
  vistaCorreccion.temporizador = setTimeout(dibujarVistaCorreccion, 250);
}

async function dibujarVistaCorreccion() {
  const { pagina: p, parrafo } = correccion;
  if (!dialogoCorregir.open) return;
  const numero = ++vistaCorreccion.numero;
  let r;
  try {
    r = await fetch(`/api/trabajos/${vista.id}/corregir/vista`, { method: "POST", headers: { "X-PyLore": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ pagina: p, caja: parrafo.caja, html: $("#corregir-texto").innerHTML, formato: formatoElegido() }) });
  } catch { if (numero === vistaCorreccion.numero) nota("#corregir-nota", t("No hay conexión con PyLore. ¿Se ha cerrado?"), "error"); return; }
  if (numero !== vistaCorreccion.numero) return;  // ya hay una petición más reciente
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    if (numero === vistaCorreccion.numero) {
      nota("#corregir-nota", tx(d.detail || "Algo ha fallado. Inténtalo de nuevo."), "error");
      $("#corregir-vista-imagen").hidden = true;  // no se enseña una imagen que ya no corresponde a lo escrito
    }
    return;
  }
  const imagen = $("#corregir-vista-imagen");
  const url = URL.createObjectURL(await r.blob());
  if (numero !== vistaCorreccion.numero) { URL.revokeObjectURL(url); return; }
  if (vistaCorreccion.url) URL.revokeObjectURL(vistaCorreccion.url);
  vistaCorreccion.url = url;
  imagen.src = url;
  imagen.hidden = false;
  nota("#corregir-nota", "", "");
  $("#corregir-vista-pie").textContent = t("Así quedará el párrafo (letra de {t} pt)", { t: Math.round(parseFloat(r.headers.get("X-Tamano")) * 10) / 10 });
}

function estadoNegritaCursiva() {
  for (const [id, orden] of [["#corregir-negrita", "bold"], ["#corregir-cursiva", "italic"]]) {
    $(id).setAttribute("aria-pressed", String(document.queryCommandState(orden)));
  }
}

function abrirCorreccion(p, hoja, parrafo) {
  Object.assign(correccion, { pagina: p, parrafo, hoja });
  const editor = $("#corregir-texto");
  editor.innerHTML = parrafo.html;  // HTML generado por PyLore a partir del PDF (solo <i>, <b>, <sup>)
  $("#corregir-familia").value = parrafo.familia;
  $("#corregir-tamano").value = parrafo.tamano;
  $("#corregir-color").value = parrafo.color;
  $("#corregir-alineacion").value = parrafo.alineacion;
  $("#corregir-vista-imagen").hidden = true;
  $("#corregir-vista-pie").textContent = t("Así quedará el párrafo");
  nota("#corregir-nota", "", "");
  $("#corregir-guardar").disabled = false;
  dialogoCorregir.showModal();
  pedirVistaCorreccion();
  editor.focus();
  const rango = document.createRange();
  rango.selectNodeContents(editor);
  rango.collapse(false);
  getSelection().removeAllRanges();
  getSelection().addRange(rango);
}

async function guardarCorreccion() {
  const { pagina: p, parrafo, hoja } = correccion;
  const html = $("#corregir-texto").innerHTML;
  const formato = formatoElegido();
  if (html === parrafo.html && !Object.keys(formato).length) { dialogoCorregir.close(); return; }
  $("#corregir-guardar").disabled = true;
  nota("#corregir-nota", t("Recomponiendo el párrafo…"), "");
  try {
    const r = await api("POST", `/api/trabajos/${vista.id}/corregir`, { pagina: p, caja: parrafo.caja, html, formato });
    dialogoCorregir.close();
    vista.ediciones.set(p, (vista.ediciones.get(p) || 0) + 1);
    const fila = vista.filas.get(p);
    const nueva = ladoTraducido(p);
    $('[data-lado="traducido"]', fila).replaceChildren(nueva);
    cargarCapaTexto(nueva);
    nueva.classList.add("corrigiendo");
    $(".vista-corregir", nueva).setAttribute("aria-pressed", "true");
    await pintarParrafos(p, nueva);
    tostada(r.bilingue ? tx("Párrafo corregido en el PDF traducido y en el bilingüe.") : tx("Párrafo corregido en el PDF traducido."));
    if (hoja && !hoja.isConnected) correccion.hoja = nueva;
  } catch (e) {
    nota("#corregir-nota", e.message, "error");
    $("#corregir-guardar").disabled = false;
  }
}

$("#corregir-guardar").addEventListener("click", guardarCorreccion);
$("#corregir-cancelar").addEventListener("click", () => dialogoCorregir.close());
dialogoCorregir.addEventListener("close", () => {
  clearTimeout(vistaCorreccion.temporizador);
  vistaCorreccion.numero++;  // una vista que llegue tarde ya no se pinta
  if (vistaCorreccion.url) { URL.revokeObjectURL(vistaCorreccion.url); vistaCorreccion.url = ""; }
});
$("#corregir-texto").addEventListener("input", pedirVistaCorreccion);
for (const id of ["#corregir-familia", "#corregir-tamano", "#corregir-color", "#corregir-alineacion"]) {
  $(id).addEventListener("input", pedirVistaCorreccion);
}
for (const [id, orden] of [["#corregir-negrita", "bold"], ["#corregir-cursiva", "italic"]]) {
  $(id).addEventListener("mousedown", (e) => e.preventDefault());  // que el texto no pierda la selección
  $(id).addEventListener("click", () => { document.execCommand(orden); estadoNegritaCursiva(); pedirVistaCorreccion(); });
}
// Lo seleccionado en el texto se recuerda: al escribir el tamaño en su casilla, el texto pierde la selección.
let seleccionEditor = null;
document.addEventListener("selectionchange", () => {
  if (!dialogoCorregir.open) return;
  estadoNegritaCursiva();
  const s = getSelection();
  if (s.rangeCount && $("#corregir-texto").contains(s.anchorNode)) seleccionEditor = s.getRangeAt(0).cloneRange();
});
$("#corregir-tam-sel-aplicar").addEventListener("mousedown", (e) => e.preventDefault());
$("#corregir-tam-sel-aplicar").addEventListener("click", () => {
  const tamano = Number($("#corregir-tam-sel").value);
  if (!(tamano >= 4 && tamano <= 96)) { nota("#corregir-nota", t("Escribe un tamaño de letra entre 4 y 96."), "error"); return; }
  if (!seleccionEditor || seleccionEditor.collapsed) { nota("#corregir-nota", t("Selecciona primero el texto al que quieres cambiar el tamaño."), "error"); return; }
  nota("#corregir-nota", "", "");
  const editor = $("#corregir-texto");
  editor.focus();
  getSelection().removeAllRanges();
  getSelection().addRange(seleccionEditor);
  document.execCommand("fontSize", false, "7");  // el navegador marca la selección con <font size="7">; se cambia por el tamaño pedido
  for (const f of editor.querySelectorAll('font[size="7"]')) {
    const tramo = el("span", { style: `font-size:${tamano}px` });
    tramo.append(...f.childNodes);
    f.replaceWith(tramo);
  }
  pedirVistaCorreccion();
});
$("#corregir-texto").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); guardarCorreccion(); return; }
  if (e.key === "Enter") { e.preventDefault(); document.execCommand("insertLineBreak"); return; }
  if (e.ctrlKey && ["i", "b"].includes(e.key.toLowerCase())) { e.preventDefault(); document.execCommand(e.key.toLowerCase() === "i" ? "italic" : "bold"); }
});
// Al pegar, solo el texto (lo que trae una web o un procesador de textos no sirve en el PDF).
$("#corregir-texto").addEventListener("paste", (e) => {
  e.preventDefault();
  document.execCommand("insertText", false, (e.clipboardData || window.clipboardData).getData("text/plain").replace(/\s+/g, " "));
});

function crearFila(p) {
  const fila = el("section", { class: "vista-fila", "data-pagina": p },
    el("div", { class: "vista-celda", "data-lado": "original" }, hojaPagina(p, "original", t("Página original"))),
    el("div", { class: "vista-celda", "data-lado": "traducido" }, ladoTraducido(p)));
  observadorPagina.observe(fila);
  observadorTexto.observe(fila);
  return fila;
}

async function cargarVista(primera = false) {
  try { vista.datos = await api("GET", `/api/trabajos/${vista.id}/vista`); }
  catch (e) { avisar(e.message, "error"); dialogoVista.close(); return; }
  const d = vista.datos;
  if (!vista.ancho) {
    const columnas = $("#vista-modo").value === "ambas" ? 2 : 1;
    vista.ancho = Math.max(300, Math.min(anchoNatural(), Math.floor((cuerpoVista.clientWidth || window.innerWidth) / columnas) - 50));
  }
  $("#vista-nombre").textContent = d.nombre;
  $("#vista-progreso").textContent = t("{a} página(s) traducida(s) de {b}", { a: d.paginas_traducidas.length, b: d.paginas_documento });
  const lista = paginasVista();
  const marcadas = new Set(d.paginas_marcadas || []);
  $("#vista-pagina").replaceChildren(...lista.map((p) => el("option", { value: p },
    !d.paginas_traducidas.includes(p) ? t("Página {p} (sin traducir)", { p })
      : marcadas.has(p) ? t("Página {p} ⚠ revisar", { p }) : t("Página {p}", { p }))));
  // Filas que faltan o que acaban de traducirse; el resto no se toca (no se pierde la posición).
  const actuales = new Set(lista);
  for (const [p, fila] of vista.filas) {
    if (!actuales.has(p)) { observadorPagina.unobserve(fila); observadorTexto.unobserve(fila); fila.replaceWith(); vista.filas.delete(p); }
  }
  let anterior = null;
  for (const p of lista) {
    let fila = vista.filas.get(p);
    if (!fila) {
      fila = crearFila(p);
      vista.filas.set(p, fila);
      if (anterior) anterior.after(fila); else cuerpoVista.prepend(fila);
    } else if (!$("img", $('[data-lado="traducido"]', fila)) && d.paginas_traducidas.includes(p)) {
      $('[data-lado="traducido"]', fila).replaceChildren(ladoTraducido(p));
    }
    anterior = fila;
  }
  aplicarModoYZoom();
  if (primera) { irAPagina(vista.irA && lista.includes(vista.irA) ? vista.irA : (lista[0] || 1), "auto"); vista.irA = null; }
  else $("#vista-pagina").value = String(vista.pagina);
  pintarResaltes();
}

function aplicarModoYZoom() {
  cuerpoVista.dataset.modo = $("#vista-modo").value;
  $("#vista-rotulos").dataset.modo = $("#vista-modo").value;
  dialogoVista.style.setProperty("--ancho-pagina", `${vista.ancho}px`);
  for (const capa of $$(".capa-texto[data-ancho]", cuerpoVista)) capa.style.setProperty("--escala", vista.ancho / Number(capa.dataset.ancho));
  $("#vista-zoom").textContent = `${Math.round(vista.ancho / anchoNatural() * 100)} %`;
}

function irAPagina(p, comportamiento = "smooth") {
  const fila = vista.filas.get(p);
  if (!fila) return;
  vista.pagina = p;
  $("#vista-pagina").value = String(p);
  fila.scrollIntoView({ behavior: comportamiento, block: "start" });
}

function moverPagina(delta) {
  const lista = paginasVista();
  const i = lista.indexOf(vista.pagina);
  const j = Math.max(0, Math.min(lista.length - 1, (i < 0 ? 0 : i) + delta));
  if (lista[j] !== undefined) irAPagina(lista[j]);
}

// Al desplazarse, el selector muestra la página que ocupa la parte alta de la vista.
const observadorPagina = new IntersectionObserver((entradas) => {
  const visibles = entradas.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
  if (visibles[0]) {
    vista.pagina = Number(visibles[0].target.dataset.pagina);
    $("#vista-pagina").value = String(vista.pagina);
  }
}, { root: cuerpoVista, rootMargin: "0px 0px -70% 0px" });

// Capa de texto: se pide cuando la fila se acerca a la vista. Cada palabra es un <span> transparente
// en su sitio; al seleccionarlo se ve el resaltado y al copiar sale el texto.
const observadorTexto = new IntersectionObserver((entradas) => {
  for (const e of entradas) if (e.isIntersecting) {
    for (const hoja of $$(".vista-hoja", e.target)) cargarCapaTexto(hoja);
    afinarFila(e.target);
  }
}, { root: cuerpoVista, rootMargin: "600px 0px" });

// Si la imagen de una fila tiene menos resolución de la que pide el zoom, se pide la nítida y se cambia
// cuando ya está lista: la página nunca se queda en blanco. Al alejarse se conserva la que hay.
function afinarFila(fila) {
  const ancho = anchoImagen();
  for (const img of $$("img", fila)) {
    if (Number(img.dataset.res) >= ancho) continue;
    img.dataset.res = ancho;
    const url = urlPagina(Number(fila.dataset.pagina), img.closest("[data-lado-hoja]").dataset.ladoHoja, ancho);
    const nueva = new Image();
    nueva.src = url;
    nueva.decode().then(() => { if (img.dataset.res === String(ancho)) img.src = url; }, () => {});
  }
}

async function cargarCapaTexto(hoja) {
  const capa = $(".capa-texto", hoja);
  if (!capa || capa.dataset.estado) return;
  capa.dataset.estado = "cargando";
  const lado = hoja.dataset.ladoHoja;
  try {
    const d = await api("GET", `/api/trabajos/${vista.id}/texto/${hoja.dataset.pagina}?lado=${lado}`
      + (lado === "traducido" ? `&v=${vista.datos.version}.${vista.ediciones.get(Number(hoja.dataset.pagina)) || 0}` : ""));
    const trozos = document.createDocumentFragment();
    for (const [x0, y0, x1, y1, palabra] of d.palabras) {
      const s = document.createElement("span");
      s.textContent = `${palabra} `;
      s.style.cssText = `left:${x0 / d.ancho * 100}%;top:${y0 / d.alto * 100}%;width:${(x1 - x0) / d.ancho * 100}%;`
        + `height:${(y1 - y0) / d.alto * 100}%;font-size:calc(var(--escala) * ${((y1 - y0) * 0.82).toFixed(2)}px)`;
      trozos.append(s);
    }
    capa.dataset.ancho = d.ancho;
    capa.dataset.alto = d.alto;
    capa.style.setProperty("--escala", vista.ancho / d.ancho);
    capa.replaceChildren(trozos);
    capa.dataset.estado = "lista";
  } catch { delete capa.dataset.estado; }
}

function refrescarVistaSiAbierta(inst) {
  if (!dialogoVista.open || !vista.id) return;
  // Retraducciones de páginas de este documento: progreso encima de la página mientras van.
  for (const x of inst.trabajos.filter((x) => x.sustituye && x.sustituye.trabajo === vista.id)) {
    const p = x.sustituye.pagina;
    if (["terminado", "cancelado"].includes(x.estado)) { if (vista.retraducciones.has(p)) { vista.retraducciones.delete(p); pintarRetraduccion(p, null); } }
    else { vista.retraducciones.set(p, x.id); pintarRetraduccion(p, x); }
  }
  // Páginas retraducidas y ya sustituidas en este documento: se vuelven a pedir sus imágenes.
  const sustituidas = inst.trabajos.filter((x) => x.sustituye && x.sustituye.trabajo === vista.id && x.estado === "terminado")
    .map((x) => x.sustituye.pagina);
  const t = inst.trabajos.find((x) => x.id === vista.id);
  const firma = `${t ? (t.paginas_hechas || []).length : ""}-${t ? t.estado : ""}-${sustituidas.join(",")}`;
  if (firma === vista.firma) return;
  const antes = new Set((vista.firma.split("-")[2] || "").split(",").filter(Boolean).map(Number));
  vista.firma = firma;
  cargarVista(false).then(() => {
    for (const p of sustituidas) {
      const fila = vista.filas.get(p);
      if (fila && !antes.has(p)) {
        $('[data-lado="traducido"]', fila).replaceChildren(ladoTraducido(p));
        for (const hoja of $$(".vista-hoja", fila)) cargarCapaTexto(hoja);
        tostada(tx("Página {p} retraducida y sustituida.", { p }));
      }
    }
  });
}

// ---- Buscador del visor: busca en el original o en la traducción (no mezcla idiomas). Mientras hay
// una búsqueda abierta, la vista muestra solo ese documento; a la derecha queda la lista de resultados
// (como un índice) y ▲▼ / Intro / Mayús+Intro pasan de uno a otro sin volver a buscar.
const busqueda = { consulta: "", lado: "original", resultados: [], actual: -1, modoPrevio: null };
const ladoBusqueda = () => $("input[name=vista-buscar-en]:checked").value;
const ladoHoja = (lado) => (lado === "traduccion" ? "traducido" : "original");

async function buscarEnVista() {
  const q = $("#vista-buscar").value.trim();
  if (q.length < 2) { cerrarBusqueda(); return; }
  const lado = ladoBusqueda();
  let r;
  try { r = await api("GET", `/api/trabajos/${vista.id}/buscar?q=${encodeURIComponent(q)}&lado=${lado}`); }
  catch (e) { avisar(e.message, "error"); return; }
  Object.assign(busqueda, { consulta: q, lado, resultados: r.resultados, actual: -1 });
  if (busqueda.modoPrevio === null) busqueda.modoPrevio = $("#vista-modo").value;
  $("#vista-modo").value = ladoHoja(lado);
  aplicarModoYZoom();
  pintarListaResultados();
  pintarResaltes();
  if (r.resultados.length) await irAResultado(0);
}

function pintarListaResultados() {
  const { resultados, consulta, lado } = busqueda;
  $("#vista-resultados-titulo").textContent = resultados.length
    ? t("{n} resultado(s) de «{q}» en {donde}", { n: resultados.length, q: consulta, donde: lado === "traduccion" ? t("la traducción") : t("el original") })
    : t("No aparece «{q}» en {donde}.", { q: consulta, donde: lado === "traduccion" ? t("la traducción") : t("el original") });
  $("#vista-lista-resultados").replaceChildren(...resultados.map((x, i) => el("li", {},
    el("button", { class: "vista-resultado", "data-indice": i, onclick: () => irAResultado(i) },
      el("span", { class: "vista-resultado-donde" }, el("strong", {}, t("Pág. {p}", { p: x.pagina })),
        x.seccion ? el("span", { class: "tenue", translate: "no" }, ` · ${x.seccion}`) : ""),
      el("span", { class: "pequeno", translate: "no" }, `…${x.antes} `, el("mark", {}, x.texto), ` ${x.despues}…`)))));
  $("#vista-resultados").classList.remove("oculto");
  actualizarCuenta();
}

function actualizarCuenta() {
  const n = busqueda.resultados.length;
  $("#vista-res-cuenta").textContent = n ? `${busqueda.actual + 1} / ${n}` : (busqueda.consulta ? "0" : "");
  $("#vista-res-anterior").disabled = $("#vista-res-siguiente").disabled = n < 2;
  for (const b of $$(".vista-resultado", $("#vista-lista-resultados"))) b.classList.toggle("actual", Number(b.dataset.indice) === busqueda.actual);
}

// Resaltes de la búsqueda sobre las páginas (el resultado actual, como una selección de texto).
function pintarResaltes() {
  for (const capa of $$(".capa-resaltes", cuerpoVista)) capa.replaceChildren();
  busqueda.resultados.forEach((x, i) => {
    const fila = vista.filas.get(x.pagina);
    const capa = fila && $(`[data-lado-hoja="${ladoHoja(busqueda.lado)}"] .capa-resaltes`, fila);
    if (!capa) return;
    for (const [x0, y0, x1, y1] of x.cajas) {
      capa.append(el("div", { class: `resalte${i === busqueda.actual ? " actual" : ""}`, "data-indice": i,
        style: `left:${x0 / x.ancho * 100}%;top:${y0 / x.alto * 100}%;width:${(x1 - x0) / x.ancho * 100}%;height:${(y1 - y0) / x.alto * 100}%` }));
    }
  });
}

async function irAResultado(i) {
  const n = busqueda.resultados.length;
  if (!n) return;
  busqueda.actual = ((i % n) + n) % n;
  const x = busqueda.resultados[busqueda.actual];
  if (!paginasVista().includes(x.pagina)) { $("#vista-solo-traducidas").checked = false; await cargarVista(false); }
  pintarResaltes();
  actualizarCuenta();
  const resalte = $(`.resalte.actual`, cuerpoVista);
  if (resalte) resalte.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
  else irAPagina(x.pagina);
  vista.pagina = x.pagina;
  $("#vista-pagina").value = String(x.pagina);
  const boton = $(`.vista-resultado[data-indice="${busqueda.actual}"]`);
  if (boton) boton.scrollIntoView({ block: "nearest" });
}

// Cierra la búsqueda sin mover la vista: quita la lista y los resaltes y recupera el modo de vista.
function cerrarBusqueda(restaurarModo = true) {
  Object.assign(busqueda, { consulta: "", resultados: [], actual: -1 });
  $("#vista-resultados").classList.add("oculto");
  $("#vista-lista-resultados").replaceChildren();
  actualizarCuenta();
  pintarResaltes();
  if (restaurarModo && busqueda.modoPrevio !== null) { $("#vista-modo").value = busqueda.modoPrevio; aplicarModoYZoom(); }
  busqueda.modoPrevio = null;
}

$("#vista-buscar").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    const q = $("#vista-buscar").value.trim();
    if (q && q === busqueda.consulta && ladoBusqueda() === busqueda.lado && busqueda.resultados.length) irAResultado(busqueda.actual + (e.shiftKey ? -1 : 1));
    else buscarEnVista();
  }
  if (e.key === "Escape" && busqueda.consulta) { e.preventDefault(); e.stopPropagation(); $("#vista-buscar").value = ""; cerrarBusqueda(); }
});
$("#vista-buscar").addEventListener("input", () => { if (!$("#vista-buscar").value.trim() && busqueda.consulta) cerrarBusqueda(); });
for (const radio of $$("input[name=vista-buscar-en]")) radio.addEventListener("change", () => { if ($("#vista-buscar").value.trim().length >= 2) buscarEnVista(); });
$("#vista-res-anterior").addEventListener("click", () => irAResultado(busqueda.actual - 1));
$("#vista-res-siguiente").addEventListener("click", () => irAResultado(busqueda.actual + 1));

$("#vista-anterior").addEventListener("click", () => moverPagina(-1));
$("#vista-siguiente").addEventListener("click", () => moverPagina(1));
$("#vista-pagina").addEventListener("change", (e) => irAPagina(Number(e.target.value)));
$("#vista-solo-traducidas").addEventListener("change", () => cargarVista(false));
$("#vista-modo").addEventListener("change", () => aplicarModoYZoom());

// Zoom como en los navegadores: pasos fijos, el porcentaje a la vista (pulsarlo vuelve al 100 %),
// Ctrl+rueda y Ctrl +/−/0. Se conserva el punto que se estaba leyendo.
function fijarZoom(ancho) {
  const nuevo = Math.round(Math.max(anchoNatural() * 0.5, Math.min(anchoNatural() * 3, ancho)));
  if (nuevo === Math.round(vista.ancho)) return;
  const proporcion = cuerpoVista.scrollHeight ? (cuerpoVista.scrollTop + cuerpoVista.clientHeight / 2) / cuerpoVista.scrollHeight : 0;
  vista.ancho = nuevo;
  aplicarModoYZoom();  // la imagen que ya hay se amplía al momento
  clearTimeout(vista.temporizadorNitidez);
  vista.temporizadorNitidez = setTimeout(() => {
    const zona = cuerpoVista.getBoundingClientRect();
    for (const fila of vista.filas.values()) {
      const caja = fila.getBoundingClientRect();
      if (caja.bottom > zona.top - 600 && caja.top < zona.bottom + 600) afinarFila(fila);
    }
  }, 250);
  cuerpoVista.scrollTop = proporcion * cuerpoVista.scrollHeight - cuerpoVista.clientHeight / 2;
}
function pasoZoom(sentido) {
  const actual = vista.ancho / anchoNatural() * 100;
  const siguiente = sentido > 0 ? PASOS_ZOOM.find((p) => p > actual + 0.5) : [...PASOS_ZOOM].reverse().find((p) => p < actual - 0.5);
  if (siguiente) fijarZoom(anchoNatural() * siguiente / 100);
}
$("#vista-mas").addEventListener("click", () => pasoZoom(1));
$("#vista-menos").addEventListener("click", () => pasoZoom(-1));
$("#vista-zoom").addEventListener("click", () => fijarZoom(anchoNatural()));
cuerpoVista.addEventListener("wheel", (e) => {
  if (!e.ctrlKey) return;
  e.preventDefault();
  pasoZoom(e.deltaY < 0 ? 1 : -1);
}, { passive: false });
$("#vista-cerrar").addEventListener("click", () => dialogoVista.close());
dialogoVista.addEventListener("keydown", (e) => {
  if (e.ctrlKey && ["+", "=", "Add"].includes(e.key)) { e.preventDefault(); pasoZoom(1); return; }
  if (e.ctrlKey && ["-", "Subtract"].includes(e.key)) { e.preventDefault(); pasoZoom(-1); return; }
  if (e.ctrlKey && e.key === "0") { e.preventDefault(); fijarZoom(anchoNatural()); return; }
  if (e.target.closest && e.target.closest("input, select, textarea, [contenteditable]")) return;
  if (e.key === "ArrowLeft") { e.preventDefault(); moverPagina(-1); }
  if (e.key === "ArrowRight") { e.preventDefault(); moverPagina(1); }
});

// ---------------------------------------------------------------- historial
// Historial como biblioteca: una ficha con la portada de cada manual traducido.
async function cargarHistorial() {
  const caja = $("#historial");
  try {
    const { historial } = await api("GET", "/api/historial");
    const filtro = $("#filtro-historial").value.trim().toLowerCase();
    const lista = historial.filter((t) => !filtro || `${t.nombre} ${(t.opciones && nombreDestino(t.opciones.lang_out)) || ""}`.toLowerCase().includes(filtro));
    if (!lista.length) { caja.replaceChildren(el("p", { class: "vacio" }, filtro ? "Nada coincide con la búsqueda." : "Aún no hay nada en el historial.")); return; }
    const fichas = lista.map((t) => {
      const [clase, texto] = estadoVisible(t);
      const datos = [fecha(t.fin || t.creado)];
      if (t.opciones && t.opciones.lang_out) datos.push(tx("a {idioma}", { idioma: tx(nombreDestino(t.opciones.lang_out)) }));
      if (t.opciones && t.opciones.paginas) datos.push(tx("páginas {p}", { p: t.opciones.paginas }));
      else if (t.paginas) datos.push(tx("{n} página(s)", { n: t.paginas }));
      if (t.inicio && t.fin && !t.omitido) datos.push(duracion(tiempoActivo(t)));
      const acciones = el("div", { class: "ficha-acciones" });
      if (t.estado === "terminado") {
        const { principal, mas } = botonesResultado(t);
        acciones.append(...principal, el("button", { class: "boton secundario", onclick: () => abrirVista(t.id) }, "👁 Vista previa"));
        mas.push(el("button", { title: tx("Busca nombres propios que se repiten (lugares, dioses…) para fijar su traducción en el glosario. No gasta cuota."), onclick: () => sugerirTerminos(t) }, "📖 Autocompletar glosario"));
        acciones.append(menuMas(...mas));
      } else {
        if (t.mensaje) acciones.append(el("span", { class: "tenue pequeno" }, tx(t.mensaje)));
        acciones.append(el("button", { class: "boton secundario", onclick: async () => { await accion("POST", `/api/trabajos/${t.id}/reintentar`)(); irA("panel-traducir"); } }, "↻ Reintentar"));
      }
      const portada = el("img", { class: "ficha-portada", loading: "lazy", alt: "", src: `/api/trabajos/${t.id}/portada?ancho=${Math.round(140 * (window.devicePixelRatio || 1))}` });
      portada.addEventListener("error", () => portada.replaceWith(el("div", { class: "ficha-portada sin-portada", "aria-hidden": "true" }, "📄")), { once: true });
      return el("article", { class: "ficha" },
        portada,
        el("div", { class: "ficha-cuerpo" },
          el("h3", { class: "ficha-nombre", title: t.pdf, translate: "no" }, t.nombre),
          el("div", { class: "tenue pequeno" }, datos.join(" · ")),
          el("span", { class: `insignia ${clase}` }, texto),
          acciones));
    });
    caja.replaceChildren(el("div", { class: "biblioteca" }, ...fichas));
  } catch (e) { caja.replaceChildren(el("p", { class: "nota error" }, e.message)); }
}
$("#filtro-historial").addEventListener("input", cargarHistorial);
$("#boton-borrar-historial").addEventListener("click", async () => {
  if (!confirm(t("¿Vaciar el historial? Los PDF traducidos no se borran."))) return;
  await api("DELETE", "/api/historial").catch((e) => avisar(e.message, "error"));
  cargarHistorial();
});

// ---------------------------------------------------------------- glosario
let glosario = [];
async function cargarGlosario() {
  try {
    const r = await api("GET", "/api/glosario");
    glosario = r.entradas;
    $("#ruta-glosario").textContent = r.ruta;
    pintarGlosario();
  } catch (e) { avisar(e.message, "error"); }
}
// Última fila editada: al vaciar el filtro, la lista se coloca en ella en vez de volver al principio.
let glosarioTocado = null;
function pintarGlosario() {
  const filtro = $("#filtro-glosario").value.trim().toLowerCase();
  const filas = glosario.map((e, i) => ({ e, i })).filter(({ e }) => !filtro || `${e.original} ${e.traduccion}`.toLowerCase().includes(filtro))
    .map(({ e, i }) => el("tr", e.sugerido ? { class: "sugerido", title: e.veces ? t("Aparece {n} veces: «{c}»", { n: e.veces, c: e.contexto })
      : t("Lo encontró y tradujo el motor durante la traducción.") } : {},
      el("td", {}, el("input", { value: e.original, "aria-label": "Término original", oninput: (ev) => { glosario[i].original = ev.target.value; glosarioTocado = glosario[i]; } })),
      el("td", {}, el("input", { value: e.traduccion, "aria-label": "Traducción", oninput: (ev) => { glosario[i].traduccion = ev.target.value; glosarioTocado = glosario[i]; } })),
      el("td", {}, el("select", { "aria-label": "Idioma de destino", onchange: (ev) => { glosario[i].idioma = ev.target.value; } },
        ...opcionesDestino(e.idioma || "es"))),
      el("td", {}, el("button", { class: "boton-icono", title: "Quitar", onclick: () => { glosario.splice(i, 1); pintarGlosario(); } }, "✕"))));
  $("#cuerpo-glosario").replaceChildren(...filas);
  $("#resumen-glosario").textContent = t("{n} término(s).", { n: glosario.length });
}
$("#filtro-glosario").addEventListener("input", () => {
  pintarGlosario();
  const i = glosarioTocado ? glosario.indexOf(glosarioTocado) : -1;
  if (!$("#filtro-glosario").value.trim() && i >= 0) {
    const fila = $("#cuerpo-glosario").children[i];
    if (fila) fila.scrollIntoView({ block: "center" });
  }
});
// Términos del manual: nombres y términos que se repiten, propuestos arriba del glosario con su
// traducción (los nombres que la traducción dejó igual, igual; el resto, propuestos por el modelo en
// una sola petición); el usuario revisa y guarda.
async function sugerirTerminos(trabajo) {
  tostada(t("Buscando nombres propios en «{pdf}»…", { pdf: trabajo.nombre }), "info");
  let r;
  try { r = await api("GET", `/api/trabajos/${trabajo.id}/terminos`); }
  catch (e) { avisar(e.message, "error"); return; }
  irA("panel-glosario");
  await cargarGlosario();
  if (!r.terminos.length) { tostada(t("No hay nombres propios nuevos en «{pdf}»: ya están todos en el glosario.", { pdf: r.nombre })); return; }
  glosario.unshift(...r.terminos.map((x) => ({ original: x.original, traduccion: x.propuesta || "", idioma: r.lang_out, sugerido: true, veces: x.veces, contexto: x.contexto })));
  $("#filtro-glosario").value = "";
  pintarGlosario();
  const vacios = r.terminos.filter((x) => !x.propuesta).length;
  avisar(t("{n} términos de «{pdf}» añadidos arriba (resaltados), con la traducción propuesta. Revísalos, quita los que sobren con ✕ y pulsa «Guardar».", { n: r.terminos.length, pdf: r.nombre })
    + (vacios ? " " + t("{n} no tienen propuesta: escribe su traducción o no se guardarán.", { n: vacios }) : ""), "info", 14);
}
$("#boton-anadir-termino").addEventListener("click", () => {
  glosario.unshift({ original: "", traduccion: "", idioma: $("#op-destino").value || "es" });
  $("#filtro-glosario").value = "";
  pintarGlosario();
  $("#cuerpo-glosario input").focus();
});
$("#boton-guardar-glosario").addEventListener("click", async () => {
  try { const r = await api("PUT", "/api/glosario", { entradas: glosario }); tostada(t("Glosario guardado ({n} términos).", { n: r.total })); cargarGlosario(); }
  catch (e) { avisar(e.message, "error"); }
});

// ---------------------------------------------------------------- fuentes de letra
const dialogoFuentes = $("#dialogo-fuentes");
let familiaArchivo = null; // familia a la que se asignará el archivo de letra que se elija

async function abrirFuentes(trabajo) {
  tostada(t("Analizando las fuentes de «{pdf}»…", { pdf: trabajo.nombre }), "info");
  let r;
  try { r = await api("GET", `/api/trabajos/${trabajo.id}/fuentes`); }
  catch (e) { avisar(e.message, "error"); return; }
  dialogoFuentes.dataset.trabajo = trabajo.id;
  dialogoFuentes.dataset.letras = r.letras || "";
  pintarFuentes(trabajo.id, r.familias);
  if (!dialogoFuentes.open) dialogoFuentes.showModal();
}

function pintarFuentes(id, todas) {
  const lista = $("#fuentes-lista");
  const familias = todas.filter((f) => !f.completa);
  const completas = todas.filter((f) => f.completa).map((f) => f.nombre);
  const pie = completas.length ? el("p", { class: "tenue pequeno" }, t("Completas, se usan tal cual: {lista}.", { lista: completas.join(", ") })) : null;
  if (!familias.length) { lista.replaceChildren(el("p", { class: "estado-ok" }, t("✅ Todas las fuentes del original tienen las letras necesarias.")), pie); return; }
  lista.replaceChildren(...familias.map((f) => {
    const original = f.ejemplo ? el("img", { class: "fuente-original", alt: f.ejemplo, src: `/api/trabajos/${id}/fuentes/${encodeURIComponent(f.clave)}/original` }) : null;
    const cabecera = el("h3", {}, f.nombre, " ", el("span", { class: "tenue pequeno" }, t("(así se ve en el original)")));
    if (!f.opciones.length && !f.propias.length) {
      return el("section", { class: "fuente-familia" }, cabecera, original,
        el("p", { class: "tenue" }, t("Ninguna fuente instalada tiene todas las letras necesarias: se usará la de serie.")), botonArchivo(f));
    }
    const actual = f.elegida || (f.opciones[0] && f.opciones[0].valor) || "";
    const letras = dialogoFuentes.dataset.letras || "";
    const texto = [f.ejemplo, letras].filter(Boolean).join(" · ");
    const nombreRadio = `fuente-${f.clave}`;
    const opcion = (o, etiqueta) => el("label", { class: "fuente-opcion" },
      el("input", { type: "radio", name: nombreRadio, value: o.valor, ...(o.valor === actual ? { checked: "" } : {}),
        onchange: () => elegirFuente(f.clave, o.valor === (f.opciones[0] || {}).valor && !f.elegida ? "" : o.valor) }),
      el("span", { class: "fuente-nombre" }, etiqueta),
      el("img", { class: "fuente-muestra", loading: "lazy", alt: o.nombre,
        src: `/api/fuentes/muestra?valor=${encodeURIComponent(o.valor)}&texto=${encodeURIComponent(texto)}` }));
    const filas = [...f.opciones.map((o, i) => opcion(o, i === 0 ? t("{f} (la más parecida)", { f: o.nombre }) : o.nombre)),
      ...f.propias.map((o) => opcion(o, t("{f} (archivo tuyo)", { f: o.nombre })))];
    // Las 5 más parecidas a la vista (y la elegida, si está más abajo); el resto, con «Ver más».
    const visibles = filas.filter((fila, i) => i < 5 || $("input", fila).checked);
    const grupo = el("div", { class: "fuente-opciones", role: "radiogroup", "aria-label": t("Sustituta de {f}", { f: f.nombre }) }, ...visibles);
    const mas = filas.length > visibles.length ? el("button", { class: "boton enlace", type: "button", onclick: (ev) => { grupo.replaceChildren(...filas); ev.target.remove(); } },
      t("Ver {n} más", { n: filas.length - visibles.length })) : null;
    return el("section", { class: "fuente-familia" }, cabecera, original, el("p", { class: "tenue pequeno" }, t("Sustituta:")), grupo,
      el("div", { class: "botonera" }, mas, botonArchivo(f)));
  }), pie);
}

function botonArchivo(f) {
  return el("button", { class: "boton enlace", type: "button", onclick: () => { familiaArchivo = f.clave; $("#fuentes-archivo").click(); } }, "Usar un archivo de letra…");
}

async function elegirFuente(familia, valor) {
  try { await api("PUT", "/api/fuentes/elegida", { familia, valor }); tostada(t("Fuente elegida. Se recordará para otros PDF."), "info"); }
  catch (e) { avisar(e.message, "error"); }
}

$("#fuentes-archivo").addEventListener("change", async (ev) => {
  const archivo = ev.target.files[0];
  ev.target.value = "";
  if (!archivo || !familiaArchivo) return;
  const datos = new FormData();
  datos.append("archivo", archivo);
  try {
    const r = await api("POST", "/api/fuentes/archivo", datos, true);
    await api("PUT", "/api/fuentes/elegida", { familia: familiaArchivo, valor: r.valor });
    const id = dialogoFuentes.dataset.trabajo;
    pintarFuentes(id, (await api("GET", `/api/trabajos/${id}/fuentes`)).familias);
    tostada(t("Fuente elegida. Se recordará para otros PDF."), "info");
  } catch (e) { avisar(e.message, "error"); }
});
$("#fuentes-cerrar").addEventListener("click", () => dialogoFuentes.close());

// ---------------------------------------------------------------- proveedores y ajustes
async function modelosDe(proveedor, forzar = false) {
  if (!forzar && estadoApp.modelos[proveedor]) return estadoApp.modelos[proveedor];
  const p = estadoApp.proveedores.find((x) => x.proveedor === proveedor) || {};
  if (!p.configurado) return p.modelos_sugeridos || [];
  try {
    const r = await api("GET", `/api/proveedores/${proveedor}/modelos`);
    if (r.mensaje) avisar(r.mensaje, "error");
    estadoApp.modelos[proveedor] = r.modelos;
    return r.modelos;
  } catch (e) { avisar(e.message, "error"); return p.modelos_sugeridos || []; }
}

function rellenarSelect(select, valores, actual, etiqueta = (v) => v) {
  const opciones = [...new Set([...(actual && !valores.includes(actual) ? [actual] : []), ...valores])];
  select.replaceChildren(...opciones.map((v) => el("option", { value: v }, etiqueta(v))));
  if (actual) select.value = actual;
}

function pintarProveedores() {
  $("#aviso-llavero").classList.toggle("oculto", estadoApp.hayLlavero !== false);
  $("#tarjetas-proveedores").replaceChildren(...estadoApp.proveedores.map((p) => el("div", { class: `tarjeta-proveedor ${p.configurado ? "lista" : ""}` },
    el("h3", {}, p.nombre),
    el("p", { class: p.configurado ? "estado-ok" : "tenue" }, p.configurado ? t("✅ Clave guardada ({origen})", { origen: t(p.origen) }) : t("Sin clave")),
    el("p", { class: "tenue pequeno" }, p.ayuda),
    el("div", { class: "botonera" },
      el("button", { class: "boton", onclick: () => abrirAsistenteClave(p.proveedor) }, p.configurado ? "Cambiar clave" : "Añadir clave"),
      el("button", { class: "boton enlace", onclick: () => abrirExterno(p.url_claves) }, "Obtener una clave"),
      p.configurado && p.origen !== "archivo .env" ? el("button", { class: "boton enlace", onclick: () => quitarClave(p) }, "Quitar") : null))));
}

async function quitarClave(p) {
  if (!confirm(t("¿Quitar la clave de {nombre} de este equipo?", { nombre: p.nombre }))) return;
  try { await api("DELETE", `/api/proveedores/${p.proveedor}/clave`); delete estadoApp.modelos[p.proveedor]; await cargarEstado(); pintarAjustes(); tostada("Clave quitada.", "info"); }
  catch (e) { avisar(e.message, "error"); }
}

async function pintarAjustes() {
  const a = estadoApp.ajustes;
  if (!a) return;
  pintarProveedores();
  const configurados = estadoApp.proveedores.filter((p) => p.configurado).map((p) => p.proveedor);
  const todos = estadoApp.proveedores.map((p) => p.proveedor);
  rellenarSelect($("#aj-proveedor"), configurados.length ? configurados : todos, a.proveedor, nombreProveedor);
  await pintarModelosPrincipal(a.modelo, a.nivel_razonamiento);
  rellenarSelect($("#respaldo-proveedor"), configurados.length ? configurados : todos, configurados[0], nombreProveedor);
  rellenarSelect($("#respaldo-modelo"), await modelosDe($("#respaldo-proveedor").value), "");
  pintarRespaldo();
  $(`input[name=aj-agotar][value=${a.al_agotar_cuota}]`).checked = true;
  $("#aj-respaldo-ligero").checked = a.respaldo_ligero !== false;
  $("#aj-concurrencia").value = a.concurrencia;
  $("#aj-rpm").value = a.peticiones_por_minuto;
  $("#aj-espera").value = a.espera_maxima_peticion;
  $("#aj-tramo").value = a.paginas_por_tramo;
  $("#aj-lotes").value = a.lotes_por_peticion;
  $("#aj-terminologia").checked = a.extraer_terminologia;
  $("#aj-actualizaciones").checked = a.buscar_actualizaciones !== false;
  api("GET", "/api/consumo").then((c) => $("#consumo-hoy").replaceChildren(...[tablaConsumo(c.modelos, c.limites),
    el("p", { class: "tenue pequeno" }, t("Las cuotas diarias se renuevan en {d}.", { d: duracion(c.renovacion_en) })),
    graficaConsumo(c.historico)].filter(Boolean)))
    .catch(() => {});
}

async function pintarModelosPrincipal(modelo, nivel, forzar = false) {
  const prov = $("#aj-proveedor").value;
  const p = estadoApp.proveedores.find((x) => x.proveedor === prov) || {};
  const modelos = await modelosDe(prov, forzar);
  rellenarSelect($("#aj-modelo"), modelos, modelo || p.modelo_recomendado || modelos[0]);
  const niveles = p.niveles && p.niveles.length ? p.niveles : Object.keys(NIVELES);
  rellenarSelect($("#aj-nivel"), niveles, niveles.includes(nivel) ? nivel : (niveles.includes("low") ? "low" : niveles[0]), (n) => NIVELES[n] || n);
}
$("#aj-proveedor").addEventListener("change", () => pintarModelosPrincipal("", estadoApp.ajustes.nivel_razonamiento));
$("#boton-recargar-modelos").addEventListener("click", () => pintarModelosPrincipal($("#aj-modelo").value, $("#aj-nivel").value, true));
$("#respaldo-proveedor").addEventListener("change", async () => rellenarSelect($("#respaldo-modelo"), await modelosDe($("#respaldo-proveedor").value), ""));

function pintarRespaldo() {
  const lista = estadoApp.ajustes.respaldo || [];
  if (!lista.length) { $("#lista-respaldo").replaceChildren(el("li", { class: "tenue pequeno" }, "Sin modelos de respaldo.")); return; }
  $("#lista-respaldo").replaceChildren(...lista.map((r, i) => el("li", {},
    el("span", {}, `${nombreProveedor(r.proveedor)} · ${r.modelo}`),
    el("span", { class: "botonera compacta" },
      el("button", { class: "boton-icono", title: "Subir", disabled: i === 0, onclick: () => { lista.splice(i - 1, 0, lista.splice(i, 1)[0]); pintarRespaldo(); } }, "↑"),
      el("button", { class: "boton-icono", title: "Bajar", disabled: i === lista.length - 1, onclick: () => { lista.splice(i + 1, 0, lista.splice(i, 1)[0]); pintarRespaldo(); } }, "↓"),
      el("button", { class: "boton-icono", title: "Quitar", onclick: () => { lista.splice(i, 1); pintarRespaldo(); } }, "✕")))));
}
$("#boton-anadir-respaldo").addEventListener("click", () => {
  const proveedor = $("#respaldo-proveedor").value, modelo = $("#respaldo-modelo").value;
  if (!proveedor || !modelo) return;
  const lista = estadoApp.ajustes.respaldo || (estadoApp.ajustes.respaldo = []);
  if (lista.some((r) => r.proveedor === proveedor && r.modelo === modelo)) { avisar("Ese modelo ya está en la lista.", "info"); return; }
  lista.push({ proveedor, modelo, nivel: "low" });
  pintarRespaldo();
});

function nota(selector, texto, tipo) { const n = $(selector); n.textContent = texto; n.className = `nota ${tipo}`; }

$("#boton-guardar-ajustes").addEventListener("click", async () => {
  try {
    const a = await api("PUT", "/api/ajustes", {
      proveedor: $("#aj-proveedor").value, modelo: $("#aj-modelo").value, nivel_razonamiento: $("#aj-nivel").value,
      respaldo: estadoApp.ajustes.respaldo || [], al_agotar_cuota: $("input[name=aj-agotar]:checked").value,
      respaldo_ligero: $("#aj-respaldo-ligero").checked,
      concurrencia: Number($("#aj-concurrencia").value), peticiones_por_minuto: Number($("#aj-rpm").value),
      espera_maxima_peticion: Number($("#aj-espera").value), paginas_por_tramo: Number($("#aj-tramo").value),
      lotes_por_peticion: Number($("#aj-lotes").value),
      extraer_terminologia: $("#aj-terminologia").checked,
      buscar_actualizaciones: $("#aj-actualizaciones").checked,
    });
    estadoApp.ajustes = a;
    nota("#resultado-ajustes", "Ajustes guardados. Se aplican a las próximas traducciones.", "ok");
    cargarEstado();
  } catch (e) { nota("#resultado-ajustes", e.message, "error"); }
});
$("#boton-restablecer").addEventListener("click", async () => {
  try { estadoApp.ajustes = await api("POST", "/api/ajustes/restablecer"); await pintarAjustes(); nota("#resultado-ajustes", "Se han restaurado los valores recomendados.", "ok"); cargarEstado(); }
  catch (e) { nota("#resultado-ajustes", e.message, "error"); }
});
$("#boton-probar").addEventListener("click", async () => {
  nota("#resultado-probar", "Probando la conexión (una petición muy pequeña)…", "info");
  try {
    const r = await api("POST", "/api/ajustes/probar", { proveedor: $("#aj-proveedor").value, modelo: $("#aj-modelo").value, nivel: $("#aj-nivel").value });
    nota("#resultado-probar", r.mensaje, r.ok ? "ok" : "error");
  } catch (e) { nota("#resultado-probar", e.message, "error"); }
});

// ---------------------------------------------------------------- asistente de clave
const dialogoClave = $("#dialogo-clave");
let proveedorAsistente = null;

function abrirAsistenteClave(proveedor = null) {
  $("#clave-opciones").replaceChildren(...estadoApp.proveedores.map((p) => el("button", { class: "tarjeta-proveedor opcion", type: "button", onclick: () => pasoClave(p.proveedor) },
    el("h3", {}, p.nombre, p.plan_gratuito ? el("span", { class: "insignia gratis" }, t("Gratis")) : null),
    el("p", { class: "tenue pequeno" }, p.plan_gratuito ? t("Plan gratuito con tu cuenta de Google: un manual al día sin pagar.") : t("De pago por uso (sin plan gratuito de API).")),
    p.configurado ? el("p", { class: "estado-ok" }, "✅ Ya configurado") : null)));
  if (proveedor) pasoClave(proveedor); else mostrarPasoClave("proveedor");
  if (!dialogoClave.open) dialogoClave.showModal();
}

// Gemini gratis, explicado paso a paso y con lo que implica (lo ve quien no ha usado nunca una API).
function explicacionGratuito(p) {
  return [
    el("strong", {}, t("Gratis con tu cuenta de Google")),
    el("ol", { class: "pasos-compactos" },
      el("li", {}, t("Pulsa «🔑 Abrir la página de claves» e inicia sesión con tu cuenta de Google (la de Gmail sirve).")),
      el("li", {}, t("La primera vez, acepta las condiciones de Google AI Studio.")),
      el("li", {}, t("Pulsa «Crear clave de API» (Create API key). No pide tarjeta.")),
      el("li", {}, t("Copia la clave y pulsa «📋 Pegar» aquí. Después PyLore ya no necesita tu sesión de Google."))),
    el("strong", {}, t("Qué implica el plan gratuito")),
    el("ul", { class: "pasos-compactos" },
      el("li", {}, t("Tiene un límite de peticiones al día. Con el modelo ligero ({m}), unas 500: un manual entero al día. Si se agota, PyLore espera a que se renueve (a medianoche en California, las 9:00 en España) y sigue solo.", { m: p.modelo_ligero })),
      el("li", {}, t("Según sus condiciones, Google puede usar el texto que envías para mejorar sus productos, y puede leerlo una persona. No traduzcas documentos confidenciales con el plan gratuito.")),
      el("li", {}, t("No te cobrarán nada mientras no actives la facturación en ese proyecto de Google.")),
      el("li", {}, t("Requisitos de Google: ser mayor de edad y estar en un país donde AI Studio esté disponible (España lo está).")))];
}

function mostrarPasoClave(paso) {
  ["proveedor", "clave", "modelo"].forEach((p) => $(`#clave-paso-${p}`).classList.toggle("oculto", p !== paso));
}

function pasoClave(proveedor) {
  proveedorAsistente = estadoApp.proveedores.find((p) => p.proveedor === proveedor);
  $("#clave-titulo").textContent = t("Clave de {nombre}", { nombre: proveedorAsistente.nombre });
  $("#clave-pista").textContent = proveedorAsistente.pista_clave || "";
  $("#clave-ayuda").textContent = proveedorAsistente.ayuda || "";
  $("#clave-plan").replaceChildren(...(proveedorAsistente.plan_gratuito ? explicacionGratuito(proveedorAsistente) : [
    el("strong", {}, t("Sin plan gratuito.")), " ",
    t("La API de este proveedor se paga por uso desde la primera petición (con su modelo ligero, muy poco), aunque uses su chat gratis: son productos distintos. Si quieres traducir sin pagar, usa Google Gemini.")]));
  $("#clave-valor").value = "";
  $("#clave-valor").type = "password";
  $("#clave-resultado").classList.add("oculto");
  mostrarPasoClave("clave");
  $("#clave-valor").focus();
}

$("#clave-abrir-pagina").addEventListener("click", () => abrirExterno(proveedorAsistente.url_claves));
// Pegar: del portapapeles si el navegador lo permite; si no, el campo queda listo para Ctrl+V.
$("#clave-pegar").addEventListener("click", async () => {
  const campo = $("#clave-valor");
  try {
    campo.value = (await navigator.clipboard.readText()).trim();
    if (campo.value) $("#clave-guardar").click();
  } catch {
    campo.focus();
    nota("#clave-resultado", t("Pulsa Ctrl+V (o Cmd+V) para pegar la clave en el campo."), "info");
  }
});
// Al pegar en el campo, se comprueba sola.
$("#clave-valor").addEventListener("paste", () => setTimeout(() => { if ($("#clave-valor").value.trim()) $("#clave-guardar").click(); }, 50));
$("#clave-mostrar").addEventListener("click", () => { const c = $("#clave-valor"); c.type = c.type === "password" ? "text" : "password"; });
$("#clave-volver").addEventListener("click", () => { $("#clave-titulo").textContent = "Configura tu proveedor de IA"; mostrarPasoClave("proveedor"); });
$("#clave-cerrar").addEventListener("click", () => dialogoClave.close());
$("#clave-valor").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#clave-guardar").click(); });
$("#clave-guardar").addEventListener("click", async () => {
  const clave = $("#clave-valor").value.trim();
  if (!clave) return;
  nota("#clave-resultado", "Comprobando la clave…", "info");
  $("#clave-guardar").disabled = true;
  try {
    const r = await api("PUT", `/api/proveedores/${proveedorAsistente.proveedor}/clave`, { clave });
    $("#clave-valor").value = "";
    estadoApp.modelos[proveedorAsistente.proveedor] = r.modelos;
    $("#clave-donde").textContent = r.donde;
    rellenarSelect($("#clave-modelo"), r.modelos, r.recomendado && r.modelos.includes(r.recomendado) ? r.recomendado : r.modelos[0]);
    $("#clave-principal").checked = !estadoApp.proveedores.some((p) => p.configurado && p.proveedor !== proveedorAsistente.proveedor);
    mostrarPasoClave("modelo");
    await cargarEstado();
  } catch (e) { nota("#clave-resultado", e.message, "error"); }
  finally { $("#clave-guardar").disabled = false; }
});
$("#clave-terminar").addEventListener("click", async () => {
  const modelo = $("#clave-modelo").value;
  const a = estadoApp.ajustes;
  try {
    if ($("#clave-principal").checked) {
      if (a.proveedor !== proveedorAsistente.proveedor || a.modelo !== modelo) {
        const anterior = { proveedor: a.proveedor, modelo: a.modelo, nivel: a.nivel_razonamiento };
        const respaldo = (a.respaldo || []).filter((r) => !(r.proveedor === proveedorAsistente.proveedor && r.modelo === modelo));
        // El modelo anterior pasa al final del respaldo (no delante de los que ya había) y el ligero no
        // hace falta: va siempre el último de la cadena.
        if (estadoApp.proveedores.some((p) => p.proveedor === anterior.proveedor && p.configurado) && !/-lite\b/.test(anterior.modelo)
            && !respaldo.some((r) => r.proveedor === anterior.proveedor && r.modelo === anterior.modelo)) respaldo.push(anterior);
        estadoApp.ajustes = await api("PUT", "/api/ajustes", { proveedor: proveedorAsistente.proveedor, modelo, respaldo });
      }
    } else if (!(a.respaldo || []).some((r) => r.modelo === modelo)) {
      estadoApp.ajustes = await api("PUT", "/api/ajustes", { respaldo: [...(a.respaldo || []), { proveedor: proveedorAsistente.proveedor, modelo, nivel: "low" }] });
    }
    dialogoClave.close();
    tostada(t("{nombre} listo para traducir.", { nombre: proveedorAsistente.nombre }));
    await cargarEstado();
    if (!$("#panel-ajustes").classList.contains("oculto")) pintarAjustes();
  } catch (e) { avisar(e.message, "error"); }
});

// ---------------------------------------------------------------- estado general
async function cargarEstado() {
  try {
    const e = await api("GET", "/api/estado");
    estadoApp.proveedores = e.proveedores;
    estadoApp.hayLlavero = e.hay_llavero;
    estadoApp.ventanaPropia = e.ventana_propia;
    if (e.idiomas && $("#op-destino").options.length !== e.idiomas.length) {
      DESTINOS = e.idiomas;
      $("#op-destino").replaceChildren(...opcionesDestino("es"));
      restaurarOpciones();
    }
    if (!$("#panel-ajustes").contains(document.activeElement)) estadoApp.ajustes = e.ajustes;
    const c = $("#estado-conexion");
    if (e.proveedor.configurado) {
      c.textContent = `✅ ${e.ajustes.modelo} · ${NIVELES[e.ajustes.nivel_razonamiento] ? t(NIVELES[e.ajustes.nivel_razonamiento]).split(":")[0] : e.ajustes.nivel_razonamiento}`;
      c.className = "estado-conexion ok";
      c.title = nombreProveedor(e.ajustes.proveedor) + (e.ajustes.respaldo.length ? t(" + {n} de respaldo", { n: e.ajustes.respaldo.length }) : "");
    } else {
      c.textContent = "⚠️ Falta una clave de IA";
      c.className = "estado-conexion mal";
    }
    $("#ruta-biblioteca").textContent = e.biblioteca;
    $("#version").textContent = `PyLore ${e.version_app}`;
    if (e.aviso_disco) avisar(e.aviso_disco, "error", 0);
    pintarCola(e);
    pintarMigracion(e);
    if (dialogoMigrar.open) return;  // el asistente de la clave, después: al migrar puede que ya no haga falta
    if (!e.proveedores.some((p) => p.configurado) && !dialogoClave.open && !cargarEstado.asistenteMostrado) {
      cargarEstado.asistenteMostrado = true;
      abrirAsistenteClave();
    }
  } catch (err) { avisar(err.message, "error", 0); }
}

$("#boton-diagnostico").addEventListener("click", async () => {
  if (estadoApp.ventanaPropia) {
    try {
      const r = await api("POST", "/api/diagnostico/guardar-como");
      if (r.ok) tostada(t("Guardado en {ruta}", { ruta: r.ruta }));
    } catch (e) { avisar(e.message, "error"); }
  } else {
    const a = el("a", { href: "/api/diagnostico", download: "" });
    document.body.append(a); a.click(); a.remove();
  }
});
$("#boton-registro").addEventListener("click", () => api("POST", "/api/abrir-registro").catch((e) => avisar(e.message, "error")));
$("#boton-github").addEventListener("click", () => abrirExterno("https://github.com/jorgegutisego95/PyLore"));

// ---------------------------------------------------------------- actualizaciones
// Flujo: banda «Hay una versión nueva» (Descargar ahora / Más adelante, que la oculta hasta el próximo
// arranque) → descarga con su progreso en la misma banda → ventana «¿Deseas actualizar ahora?» (Sí /
// Más tarde). Con «Más tarde» queda descargada y se instala sola al abrir PyLore la próxima vez.
let sondeoActualizacion = null;
let actualizacionOculta = false;  // «Más adelante»: solo durante esta sesión
let preguntadaActualizacion = false;
// ─── Versión portable: traer los datos de la instalable o de versiones anteriores ────────────
const dialogoMigrar = $("#dialogo-migrar");
let migrando = false;

function abrirMigracion(comprobar) {
  $("#migrar-comprobar").checked = comprobar;
  dialogoMigrar.showModal();
}

function pintarMigracion(e) {
  $("#bloque-migracion").classList.toggle("oculto", !(e.migracion.disponible || e.migracion.importar));
  $("#boton-migrar").classList.toggle("oculto", !e.migracion.disponible);
  $("#boton-importar").classList.toggle("oculto", !e.migracion.importar);
  $("#boton-migrar").disabled = !e.migracion.hay_datos;
  if (e.migracion.preguntar && !dialogoMigrar.open && !pintarMigracion.preguntada) {
    pintarMigracion.preguntada = true;
    abrirMigracion(e.ajustes.avisar_migracion);
  }
}

async function responderMigracion(migrar) {
  const botones = [$("#migrar-si"), $("#migrar-no"), $("#migrar-comprobar")];
  botones.forEach((b) => { b.disabled = true; });
  migrando = migrar;
  if (migrar) $("#migrar-si").textContent = t("Migrando…");
  try {
    const r = await api("POST", "/api/migracion", { migrar, comprobar: $("#migrar-comprobar").checked });
    if (migrar) {  // ajustes, cola, historial e idioma han cambiado: se vuelve a cargar la página
      sessionStorage.setItem("pylore-migrado", String(r.pendientes));
      location.reload();
      return;
    }
    dialogoMigrar.close();
    cargarEstado();
  } catch (e) {
    dialogoMigrar.close();
    avisar(e.message, "error", 0);
  }
  migrando = false;
  botones.forEach((b) => { b.disabled = false; });
  $("#migrar-si").textContent = t("Sí");
}

$("#migrar-si").addEventListener("click", () => responderMigracion(true));
$("#migrar-no").addEventListener("click", () => responderMigracion(false));
dialogoMigrar.addEventListener("cancel", (e) => { if (migrando) e.preventDefault(); });
$("#boton-migrar").addEventListener("click", () => abrirMigracion(estadoApp.ajustes?.avisar_migracion ?? true));

$("#boton-importar").addEventListener("click", async () => {
  const boton = $("#boton-importar");
  const texto = boton.textContent;
  boton.disabled = true;
  try {
    let r = await api("POST", "/api/migracion/importar", {});
    if (r.pedir) {  // en el navegador no hay selector de carpetas del sistema
      const carpeta = prompt(t("Escribe la ruta de la carpeta de PyLore portable:"));
      if (!carpeta) return;
      boton.textContent = t("Importando…");
      r = await api("POST", "/api/migracion/importar", { carpeta });
    }
    if (r.cancelado) return;
    sessionStorage.setItem("pylore-importado", "1");
    location.reload();
  } catch (e) {
    avisar(e.message, "error", 0);
  } finally {
    boton.disabled = false;
    boton.textContent = texto;
  }
});

if (sessionStorage.getItem("pylore-importado")) {
  sessionStorage.removeItem("pylore-importado");
  tostada(t("Traducciones importadas."));
}

const migrado = sessionStorage.getItem("pylore-migrado");
if (migrado !== null) {
  sessionStorage.removeItem("pylore-migrado");
  if (Number(migrado)) avisar(t("Se ha migrado todo, pero {n} archivos estaban abiertos en otro programa y siguen también en la carpeta antigua.", { n: migrado }), "error", 0);
  else tostada(t("Traducciones migradas."));
}

const dialogoActualizar = $("#dialogo-actualizar");

function pintarActualizacion(a, manual = false) {
  const banda = $("#banda-actualizacion");
  const nov = a.novedad;
  const v = nov ? nov.version : "";
  const pctDescarga = Math.round((a.progreso || 0) * 100);
  const visible = (a.fase === "disponible" && nov && (!actualizacionOculta || manual)) || a.fase === "descargando"
    || (a.fase === "error" && nov && manual);
  if (manual) actualizacionOculta = false;
  banda.classList.toggle("oculto", !visible);
  $("#actualizacion-barra").classList.toggle("oculto", a.fase !== "descargando");
  $("#actualizacion-descargar").classList.toggle("oculto", !(["disponible", "error"].includes(a.fase) && nov && nov.instalable && a.tipo !== "fuente"));
  $("#actualizacion-luego").classList.toggle("oculto", a.fase === "descargando");
  $("#actualizacion-notas").classList.toggle("oculto", !nov);
  $("#actualizacion-barra .barra-relleno").style.width = `${pctDescarga}%`;
  $("#actualizacion-barra").setAttribute("aria-valuenow", pctDescarga);
  $("#actualizacion-texto").textContent =
    a.fase === "descargando" ? tx("Descargando PyLore {v}… {p} %", { v, p: pctDescarga })
      : a.fase === "error" ? tx(a.mensaje || "")
        : a.tipo === "fuente" ? tx("Hay una versión nueva de PyLore: {v} (tienes la {actual}). Desde el código fuente, actualiza con git.", { v, actual: a.version_actual })
          : nov && !nov.instalable ? tx("Hay una versión nueva de PyLore: {v} (tienes la {actual}). Descárgala desde su página.", { v, actual: a.version_actual })
            : tx("Hay una versión nueva de PyLore: {v} (tienes la {actual}).", { v, actual: a.version_actual });
  if (a.fase === "descargada" && nov && (!preguntadaActualizacion || manual) && !dialogoActualizar.open) {
    preguntadaActualizacion = true;
    $("#actualizar-texto").textContent = tx("La actualización a PyLore {v} se ha descargado. ¿Deseas actualizar ahora?", { v });
    dialogoActualizar.showModal();
  }
  clearTimeout(sondeoActualizacion);
  if (["comprobando", "descargando"].includes(a.fase)) {
    sondeoActualizacion = setTimeout(async () => pintarActualizacion(await api("GET", "/api/actualizacion"), manual), 500);
  } else if (manual && a.fase === "nada") {
    tostada(tx("Tienes la última versión de PyLore ({v}).", { v: a.version_actual }));
  } else if (manual && a.fase === "error" && !nov) {
    avisar(tx(a.mensaje || ""), "error");
  }
}

async function buscarActualizacion(manual = false) {
  try { pintarActualizacion(await api("GET", manual ? "/api/actualizacion?forzar=1" : "/api/actualizacion?comprobar=1"), manual); }
  catch (e) { if (manual) avisar(e.message, "error"); }
}

$("#boton-buscar-actualizacion").addEventListener("click", () => buscarActualizacion(true));
$("#actualizacion-notas").addEventListener("click", async () => {
  const a = await api("GET", "/api/actualizacion");
  if (a.novedad) abrirExterno(a.novedad.pagina);
});
$("#actualizacion-descargar").addEventListener("click", async () => {
  try { pintarActualizacion(await api("POST", "/api/actualizacion/descargar")); }
  catch (e) { avisar(e.message, "error"); }
});
$("#actualizacion-luego").addEventListener("click", () => {
  actualizacionOculta = true;
  $("#banda-actualizacion").classList.add("oculto");
});
$("#actualizar-luego").addEventListener("click", () => {
  dialogoActualizar.close();
  tostada(t("La actualización se instalará la próxima vez que abras PyLore."), "info");
});
$("#actualizar-si").addEventListener("click", async () => {
  const activos = (estadoApp.instantanea.trabajos || []).filter((x) => [...ACTIVOS, "en_cola"].includes(x.estado)).length;
  if (activos && !confirm(t("Hay traducciones en marcha. Lo traducido se guarda: en la versión nueva, pulsa «▶ Seguir» para continuar donde se quedaron. ¿Actualizar ahora?"))) return;
  $("#actualizar-si").disabled = true;
  try {
    await api("POST", "/api/actualizacion/aplicar");
    $("#actualizar-texto").textContent = t("PyLore se está actualizando, se abrirá en cuanto acabe la actualización.");
    $(".acciones", dialogoActualizar).classList.add("oculto");
  } catch (e) {
    $("#actualizar-si").disabled = false;
    avisar(e.message, "error");
  }
});
setTimeout(() => buscarActualizacion(false), 3000);  // sin estorbar el arranque
$("#boton-apagar").addEventListener("click", async () => {
  const ocupado = estadoApp.instantanea.trabajos.some((t) => [...ACTIVOS, "en_cola"].includes(t.estado));
  const pregunta = ocupado
    ? t("Hay traducciones en marcha. Lo traducido se guarda: al volver a abrir PyLore, pulsa «▶ Seguir» para continuar donde se quedaron. ¿Cerrar?")
    : t("¿Cerrar PyLore?");
  if (!confirm(pregunta)) return;
  await api("POST", "/api/apagar").catch(() => {});
  document.body.replaceChildren(el("main", {}, el("div", { class: "tarjeta estrecha" },
    el("h2", {}, "PyLore se ha cerrado"), el("p", {}, "Ya puedes cerrar esta ventana."))));
});

// Atajo: Ctrl/Cmd+O para elegir PDF.
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "o") { e.preventDefault(); entrada.click(); }
});
// En la ventana propia (Qt WebEngine) no se piden permisos: los avisos los da el sistema (notify-send).
if ("Notification" in window && Notification.permission === "default" && !/QtWebEngine/.test(navigator.userAgent)) {
  document.addEventListener("click", () => Notification.requestPermission().catch(() => {}), { once: true });
}

cargarEstado();
conectarEventos();
