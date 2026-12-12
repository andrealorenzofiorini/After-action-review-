/* Revisione degli interventi: mappa, linea del tempo e chat che scorrono insieme.
   Niente librerie: la mappa e' disegnata qui (tessere di una carta di fondo, scie, posizioni, forme disegnate).
   Regola dello stack: un testo arrivato dal server non diventa mai codice della pagina (solo textContent). */
"use strict";

const FUSO = "Europe/Rome";
// I colori del marchio takit per quello che si disegna (il resto e' in pagina.css).
const K = { scuro: "#0F1216", ardesia: "#14181D", pannello: "#1E242B", griglia: "#20262D", neve: "#F2F4F6", grigio: "#A9B4C0",
  spento: "#5A646F", segnale: "#FF7A1A", segnaleSpento: "#7A4420", attenzione: "#FFC02E", cielo: "#5BA8E6" };
// Le scie: dodici colori che si distinguono sul fondo scuro. L'arancio e il giallo del marchio restano fuori: sono dei
// comandi, delle chat e degli oggetti messi sulla mappa.
const COLORI = ["#5BA8E6", "#7BD389", "#E879B9", "#B79CF2", "#4FD1C5", "#F2D35B", "#F28B66", "#9FB4F5", "#C9A27A", "#D6E685", "#8FA3B0", "#F26B8A"];
const BUCO = 180;            // secondi senza posizioni oltre i quali uno non e' piu' "sulla mappa": il minimo.
                             // Per chi manda di rado (una radio LoRa, un campo base) vale tre volte il suo ritmo: tr.buco
const CARTE = [
  { nome: "OpenTopoMap", fonte: "© OpenStreetMap, SRTM · stile © OpenTopoMap (CC-BY-SA)", massimo: 17,
    indirizzo: (z, x, y) => "https://{s}.tile.opentopomap.org/".replace("{s}", "abc"[(x + y) % 3]) + z + "/" + x + "/" + y + ".png" },
  { nome: "OpenStreetMap", fonte: "© OpenStreetMap", massimo: 19,
    indirizzo: (z, x, y) => "https://tile.openstreetmap.org/" + z + "/" + x + "/" + y + ".png" },
  { nome: "nessuna carta", fonte: "", massimo: 19, indirizzo: null }
];

const $ = (id) => document.getElementById(id);
function el(tipo, cose, figli) {
  const e = document.createElement(tipo);
  for (const [k, v] of Object.entries(cose || {})) {
    if (k === "testo") e.textContent = v;
    else if (k === "classe") e.className = v;
    else if (k === "su") for (const [evento, f] of Object.entries(v)) e.addEventListener(evento, f);
    else e.setAttribute(k, v);
  }
  for (const f of figli || []) e.append(f);
  return e;
}
function svuota(e) { while (e.firstChild) e.removeChild(e.firstChild); }

// --- orari: sempre in ora italiana, qualunque sia l'orologio di chi guarda -------------------------------------
const fmtOra = new Intl.DateTimeFormat("it-IT", { timeZone: FUSO, hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const fmtBreve = new Intl.DateTimeFormat("it-IT", { timeZone: FUSO, hour: "2-digit", minute: "2-digit", hour12: false });
const fmtGiorno = new Intl.DateTimeFormat("it-IT", { timeZone: FUSO, day: "2-digit", month: "2-digit", year: "numeric" });
const fmtPezzi = new Intl.DateTimeFormat("en-CA", { timeZone: FUSO, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const ora = (t) => fmtOra.format(new Date(t * 1000));
const oraBreve = (t) => fmtBreve.format(new Date(t * 1000));
const giorno = (t) => fmtGiorno.format(new Date(t * 1000));
function pezzi(t) {
  const p = {};
  for (const x of fmtPezzi.formatToParts(new Date(t * 1000))) p[x.type] = x.value;
  if (p.hour === "24") p.hour = "00";
  return p;
}
function daItalia(data, orario) {            // "2026-11-24", "09:30" in Italia -> secondi dal 1970
  const [a, m, g] = data.split("-").map(Number), [h, mi] = orario.split(":").map(Number);
  const voluto = Date.UTC(a, m - 1, g, h, mi) / 1000;
  let t = voluto;
  for (let giro = 0; giro < 3; giro++) {
    const p = pezzi(t);
    const visto = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) / 1000;
    t += voluto - visto;
  }
  return Math.round(t);
}

// --- stato ---------------------------------------------------------------------------------------------------
const S = {
  dati: null, salvato: null, segni: [], t: 0, va: false, velocita: 30, scia: 1800,
  nascosti: new Set(), scelto: null, canaliScelti: new Set(), canali: [], carta: 0, statoServer: null, sporco: false,
  canaliCaricati: []          // i canali della finestra caricata (quelli scelti dopo valgono dal prossimo "Carica")
};

async function chiedi(percorso, metodo, corpo) {
  const r = await fetch(percorso, {
    method: metodo || "GET", credentials: "same-origin",
    headers: Object.assign({ "X-Takit-Revisione": "1" }, corpo ? { "Content-Type": "application/json" } : {}),
    body: corpo ? JSON.stringify(corpo) : undefined
  });
  let d = null;
  try { d = await r.json(); } catch (e) { /* risposta senza JSON */ }
  if (!r.ok) throw new Error((d && d.errore) || ("la pagina ha risposto " + r.status));
  return d;
}
function avvisa(testo, errore) {
  const a = $("avviso");
  a.hidden = !testo;
  a.textContent = testo || "";
  a.className = errore ? "errore" : "";
}

// --- la mappa ------------------------------------------------------------------------------------------------
// M.z non e' per forza un numero intero: lo zoom segue il gesto (rotella, trackpad, dita) un po' alla volta.
// Le tessere si prendono dal livello intero piu' vicino e si disegnano un po' piu' grandi o piu' piccole.
const M = { tela: $("mappa"), lat: 45.86, lon: 8.80, z: 12, larga: 0, alta: 0, tessere: new Map(), trascina: null, dita: new Map(), pizzico: null, gesto: null };
const Z_MINIMO = 3, Z_MASSIMO = 19;
const mondo = (z) => 256 * Math.pow(2, z);
const xDi = (lon, z) => (lon + 180) / 360 * mondo(z);
function yDi(lat, z) {
  const s = Math.sin(Math.max(-85.05, Math.min(85.05, lat)) * Math.PI / 180);
  return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * mondo(z);
}
const lonDi = (x, z) => x / mondo(z) * 360 - 180;
const latDi = (y, z) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / mondo(z)))) * 180 / Math.PI;
function sulloSchermo(lat, lon) {
  return [xDi(lon, M.z) - xDi(M.lon, M.z) + M.larga / 2, yDi(lat, M.z) - yDi(M.lat, M.z) + M.alta / 2];
}
function misura(tela) {
  const r = tela.getBoundingClientRect(), d = window.devicePixelRatio || 1;
  const larga = Math.max(50, Math.round(r.width)), alta = Math.max(50, Math.round(r.height));
  if (tela.width !== Math.round(larga * d) || tela.height !== Math.round(alta * d)) { tela.width = Math.round(larga * d); tela.height = Math.round(alta * d); }
  const c = tela.getContext("2d");
  c.setTransform(d, 0, 0, d, 0, 0);
  return [c, larga, alta];
}
function tessera(z, x, y, scarica) {          // scarica === false: solo se e' gia' arrivata, senza chiederla
  const carta = CARTE[S.carta];
  if (!carta.indirizzo || z < 0) return null;
  const n = Math.pow(2, z);
  if (y < 0 || y >= n) return null;
  x = ((x % n) + n) % n;
  const chiave = S.carta + "/" + z + "/" + x + "/" + y;
  let t = M.tessere.get(chiave);
  if (t) { M.tessere.delete(chiave); M.tessere.set(chiave, t); }   // l'ultima usata va in fondo: si buttano le piu' vecchie
  else {
    if (scarica === false) return null;
    t = new Image();
    t.referrerPolicy = "no-referrer";
    t.onload = () => { t.pronta = true; ridisegna(); };
    t.onerror = () => { t.rotta = true; };
    t.src = carta.indirizzo(z, x, y);
    M.tessere.set(chiave, t);
    if (M.tessere.size > 600) for (const k of M.tessere.keys()) { M.tessere.delete(k); if (M.tessere.size <= 500) break; }
  }
  return t.pronta ? t : null;
}
// Una tessera non ancora arrivata: intanto si disegna quella del livello sopra (ingrandita) o le quattro del livello
// sotto (rimpicciolite), se ci sono gia'. Cosi' durante lo zoom la carta non lampeggia.
function sostituta(c, z, x, y, px, py, lato) {
  for (let su = 1; su <= 3; su++) {
    const k = Math.pow(2, su), xs = Math.floor(x / k), ys = Math.floor(y / k), t = tessera(z - su, xs, ys, false);
    if (t) { const pezzo = 256 / k; c.drawImage(t, (x - xs * k) * pezzo, (y - ys * k) * pezzo, pezzo, pezzo, px, py, lato + 0.5, lato + 0.5); return true; }
  }
  let messe = 0;
  for (let i = 0; i < 4; i++) {
    const t = tessera(z + 1, 2 * x + (i & 1), 2 * y + (i >> 1), false);
    if (t) { c.drawImage(t, px + (i & 1) * lato / 2, py + (i >> 1) * lato / 2, lato / 2 + 0.5, lato / 2 + 0.5); messe++; }
  }
  return messe > 0;
}
function indiceFino(punti, t) {              // l'ultimo punto con orario <= t (-1 se nessuno)
  let a = 0, b = punti.length - 1, r = -1;
  while (a <= b) { const m = (a + b) >> 1; if (punti[m][0] <= t) { r = m; a = m + 1; } else b = m - 1; }
  return r;
}
function doveA(tr, t) {                      // posizione di uno all'istante t: {lat, lon, fermo da quanto, quota}
  const i = indiceFino(tr.punti, t);
  if (i < 0) return null;
  const p = tr.punti[i], q = tr.punti[i + 1];
  if (q && q[0] - p[0] <= tr.buco) {
    const k = (t - p[0]) / (q[0] - p[0]);
    return { lat: p[1] + (q[1] - p[1]) * k, lon: p[2] + (q[2] - p[2]) * k, vecchio: 0, quota: p[3] };
  }
  return { lat: p[1], lon: p[2], vecchio: t - p[0], quota: p[3] };
}
function disegnaMappa() {
  const [c, larga, alta] = misura(M.tela);
  M.larga = larga; M.alta = alta;
  c.fillStyle = K.scuro; c.fillRect(0, 0, larga, alta);
  const z = Math.max(0, Math.min(CARTE[S.carta].massimo, Math.round(M.z))), scala = Math.pow(2, M.z - z);
  const cx = xDi(M.lon, z), cy = yDi(M.lat, z), lato = 256 * scala;
  const x0 = Math.floor((cx - larga / 2 / scala) / 256), x1 = Math.floor((cx + larga / 2 / scala) / 256);
  const y0 = Math.floor((cy - alta / 2 / scala) / 256), y1 = Math.floor((cy + alta / 2 / scala) / 256);
  for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
    const px = (x * 256 - cx) * scala + larga / 2, py = (y * 256 - cy) * scala + alta / 2;
    const t = tessera(z, x, y);
    if (t) c.drawImage(t, px, py, lato + 0.5, lato + 0.5);
    else if (!CARTE[S.carta].indirizzo || !sostituta(c, z, x, y, px, py, lato)) { c.strokeStyle = K.griglia; c.strokeRect(px, py, lato, lato); }
  }
  if (CARTE[S.carta].indirizzo) { c.fillStyle = "rgba(15,18,22,.28)"; c.fillRect(0, 0, larga, alta); }
  if (!S.dati) return;
  // oggetti messi sulla mappa, da quando compaiono: le forme disegnate (zone, linee, cerchi, percorsi) e i segnaposti
  c.font = "600 12px system-ui, sans-serif"; c.textBaseline = "middle";
  for (const o of S.dati.oggetti) {
    if (o.t > S.t) continue;
    const [x, y] = sulloSchermo(o.lat, o.lon);
    if (o.forma) { disegnaForma(c, o, x, y); continue; }
    if (x < -50 || y < -50 || x > larga + 50 || y > alta + 50) continue;
    c.fillStyle = K.attenzione; c.strokeStyle = K.ardesia; c.lineWidth = 2;
    c.beginPath(); c.rect(x - 5, y - 5, 10, 10); c.fill(); c.stroke();
    etichetta(c, o.nome, x + 9, y, K.attenzione);
  }
  // scie e posizioni
  const chiParla = new Set();
  for (const m of S.dati.chat) if (m.t <= S.t && S.t - m.t < 20 * Math.max(1, S.velocita / 30)) chiParla.add(m.da);
  M.bersagli = [];
  for (const tr of S.dati.tracce) {
    if (S.nascosti.has(tr.uid)) continue;
    const ultimo = indiceFino(tr.punti, S.t);
    if (ultimo < 0) continue;
    const primo = S.scia ? Math.max(0, indiceFino(tr.punti, S.t - S.scia) + 1) : 0;
    const scelto = S.scelto === tr.uid;
    c.strokeStyle = tr.colore; c.lineWidth = scelto ? 4 : 2.5; c.globalAlpha = scelto ? 1 : 0.85; c.lineJoin = "round";
    c.beginPath();
    let penna = false;
    for (let i = primo; i <= ultimo; i++) {
      const p = tr.punti[i], [x, y] = sulloSchermo(p[1], p[2]);
      if (!penna || p[0] - tr.punti[i - 1][0] > tr.buco) c.moveTo(x, y); else c.lineTo(x, y);
      penna = true;
    }
    const qui = doveA(tr, S.t);
    const [x, y] = sulloSchermo(qui.lat, qui.lon);
    if (!qui.vecchio) c.lineTo(x, y);
    c.stroke(); c.globalAlpha = 1;
    const perso = qui.vecchio > tr.buco;
    if (chiParla.has(tr.nome)) { c.strokeStyle = K.neve; c.lineWidth = 2; c.beginPath(); c.arc(x, y, 13, 0, 7); c.stroke(); }
    c.beginPath(); c.arc(x, y, scelto ? 8 : 6, 0, 7);
    c.lineWidth = 2; c.strokeStyle = perso ? tr.colore : K.ardesia; c.fillStyle = perso ? K.scuro : tr.colore;
    c.fill(); c.stroke();
    etichetta(c, tr.nome + (perso ? " (ultima " + oraBreve(S.t - qui.vecchio) + ")" : ""), x + 11, y, perso ? K.grigio : K.neve);
    M.bersagli.push([x, y, tr.uid]);
  }
}
function etichetta(c, testo, x, y, colore) {
  c.lineWidth = 3; c.strokeStyle = "rgba(15,18,22,.9)"; c.strokeText(testo, x, y);
  c.fillStyle = colore; c.fillText(testo, x, y);
}
// Una forma disegnata da qualcuno sulla mappa: linea, zona (poligono) o cerchio, nel suo colore se ne ha uno.
function disegnaForma(c, o, x, y) {
  const f = o.forma, colore = /^#[0-9a-f]{6}$/i.test(f.colore || "") ? f.colore : K.attenzione;
  const chiaro = parseInt(colore.slice(1, 3), 16) * 0.3 + parseInt(colore.slice(3, 5), 16) * 0.6 + parseInt(colore.slice(5, 7), 16) * 0.1;
  let ex = x, ey = y;                                     // dove va il nome: al centro, sopra un cerchio, all'inizio di una linea
  c.strokeStyle = colore; c.fillStyle = colore; c.lineWidth = 2.5; c.lineJoin = "round";
  c.beginPath();
  if (f.tipo === "cerchio") {
    const perMetro = mondo(M.z) / (40075016.686 * Math.cos(o.lat * Math.PI / 180));
    const rx = Math.max(2, f.raggio * perMetro), ry = Math.max(2, (f.raggio2 || f.raggio) * perMetro);
    c.ellipse(x, y, rx, ry, ((f.angolo || 0) - 90) * Math.PI / 180, 0, 2 * Math.PI);
    ey = y - Math.max(rx, ry) - 9;                        // il nome sopra il cerchio: al centro c'e' spesso qualcuno
  } else {
    f.punti.forEach((p, i) => { const [px, py] = sulloSchermo(p[0], p[1]); if (i) c.lineTo(px, py); else { c.moveTo(px, py); if (f.tipo === "linea") { ex = px; ey = py; } } });
    if (f.tipo === "poligono") c.closePath();
  }
  if (f.tipo !== "linea") { c.globalAlpha = 0.13; c.fill(); c.globalAlpha = 1; }
  c.stroke();
  etichetta(c, o.nome, f.tipo === "linea" ? ex + 8 : ex - c.measureText(o.nome).width / 2, ey, chiaro < 70 ? K.neve : colore);
}
function nomeDellaForma(f) {
  if (f.tipo === "cerchio") return "cerchio, raggio " + Math.round(f.raggio) + " m";
  return (f.tipo === "poligono" ? "zona, " + f.punti.length + " vertici" : "linea, " + f.punti.length + " punti");
}
function inquadra() {
  if (!S.dati) return;
  let a = 90, b = -90, c = 180, d = -180, n = 0;
  const allarga = (lat, lon) => { a = Math.min(a, lat); b = Math.max(b, lat); c = Math.min(c, lon); d = Math.max(d, lon); n++; };
  for (const tr of S.dati.tracce) {
    if (S.nascosti.has(tr.uid)) continue;
    for (const p of tr.punti) allarga(p[1], p[2]);
  }
  for (const o of S.dati.oggetti) {
    allarga(o.lat, o.lon);
    const f = o.forma;
    if (f && f.punti) for (const p of f.punti) allarga(p[0], p[1]);
    if (f && f.raggio) {
      const g = f.raggio / 111320, gl = g / Math.max(0.1, Math.cos(o.lat * Math.PI / 180));
      allarga(o.lat + g, o.lon + gl); allarga(o.lat - g, o.lon - gl);
    }
  }
  if (!n) return;
  M.lat = (a + b) / 2; M.lon = (c + d) / 2;
  const r = M.tela.getBoundingClientRect();
  for (M.z = 17; M.z > 3; M.z--) {
    if (xDi(d, M.z) - xDi(c, M.z) < r.width * 0.8 && yDi(a, M.z) - yDi(b, M.z) < r.height * 0.8) break;
  }
  ridisegna();
}
// Porta lo zoom a z (anche non intero) tenendo fermo il punto della mappa che sta in (px, py) sullo schermo.
function zoomA(z, px, py) {
  z = Math.max(Z_MINIMO, Math.min(Z_MASSIMO, z));
  if (!Number.isFinite(z) || Math.abs(z - M.z) < 1e-6) return;
  if (px === undefined || !Number.isFinite(px)) { px = M.larga / 2; py = M.alta / 2; }
  const lon = lonDi(xDi(M.lon, M.z) + px - M.larga / 2, M.z), lat = latDi(yDi(M.lat, M.z) + py - M.alta / 2, M.z);
  M.z = z;
  M.lon = lonDi(xDi(lon, z) - (px - M.larga / 2), z); M.lat = latDi(yDi(lat, z) - (py - M.alta / 2), z);
  ridisegna();
}
// I pulsanti + e −: un livello alla volta, fino al prossimo livello intero (dove le tessere sono nitide).
function zoom(passo, px, py) { zoomA(passo > 0 ? Math.floor(M.z + 1e-6) + passo : Math.ceil(M.z - 1e-6) + passo, px, py); }
function posto(e, tela) { const r = tela.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
// Quanti pixel vale un giro di rotella: alcuni browser contano a righe o a pagine.
function pixelDellaRotella(e) { return e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1); }
function inizioPizzico() {                     // due dita: si ricorda dove erano e il punto della mappa in mezzo
  const [p, q] = [...M.dita.values()], mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2;
  M.pizzico = { d: Math.max(10, Math.hypot(p[0] - q[0], p[1] - q[1])), z: M.z,
    lon: lonDi(xDi(M.lon, M.z) + mx - M.larga / 2, M.z), lat: latDi(yDi(M.lat, M.z) + my - M.alta / 2, M.z) };
  M.trascina = null;
}
M.tela.addEventListener("pointerdown", (e) => {
  M.tela.setPointerCapture(e.pointerId);
  const [x, y] = posto(e, M.tela);
  M.dita.set(e.pointerId, [x, y]);
  if (M.dita.size === 1) M.trascina = { x, y, cx: xDi(M.lon, M.z), cy: yDi(M.lat, M.z), mosso: false };
  else if (M.dita.size === 2) inizioPizzico();
});
M.tela.addEventListener("pointermove", (e) => {
  if (!M.dita.has(e.pointerId)) return;
  const [x, y] = posto(e, M.tela);
  M.dita.set(e.pointerId, [x, y]);
  if (M.dita.size >= 2 && M.pizzico) {          // pizzico con le dita: la mappa segue le dita, si allarga quanto loro
    const [p, q] = [...M.dita.values()], mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2, P = M.pizzico;
    const z = Math.max(Z_MINIMO, Math.min(Z_MASSIMO, P.z + Math.log2(Math.max(10, Math.hypot(p[0] - q[0], p[1] - q[1])) / P.d)));
    M.z = z;
    M.lon = lonDi(xDi(P.lon, z) - (mx - M.larga / 2), z); M.lat = latDi(yDi(P.lat, z) - (my - M.alta / 2), z);
    ridisegna();
  } else if (M.trascina) {
    const dx = x - M.trascina.x, dy = y - M.trascina.y;
    if (Math.abs(dx) + Math.abs(dy) > 4) M.trascina.mosso = true;
    M.lon = lonDi(M.trascina.cx - dx, M.z); M.lat = latDi(M.trascina.cy - dy, M.z);
    ridisegna();
  }
});
function ditoSu(e) {
  const era = M.trascina;
  M.dita.delete(e.pointerId);
  if (M.dita.size >= 2) inizioPizzico();
  else if (M.pizzico) {                         // da due dita a una: si continua a spostare con quella che resta
    M.pizzico = null;
    const resta = [...M.dita.values()][0];
    M.trascina = resta ? { x: resta[0], y: resta[1], cx: xDi(M.lon, M.z), cy: yDi(M.lat, M.z), mosso: true } : null;
  }
  if (M.dita.size === 0) M.trascina = null;
  if (e.type === "pointerup" && era && !era.mosso && M.bersagli) {          // un tocco: scegli chi c'e' sotto
    const [x, y] = posto(e, M.tela);
    let meglio = null, quanto = 22;
    for (const [bx, by, uid] of M.bersagli) { const d = Math.hypot(bx - x, by - y); if (d < quanto) { quanto = d; meglio = uid; } }
    scegli(meglio);
  }
}
M.tela.addEventListener("pointerup", ditoSu);
M.tela.addEventListener("pointercancel", ditoSu);
// Rotella e trackpad. Un pizzico sul trackpad arriva come rotella con Ctrl (Chrome, Edge, Firefox), con deltaY uguale a
// -100 volte il logaritmo di quanto si allargano le dita: la mappa si ingrandisce esattamente quanto le dita. Una
// rotella vera, o due dita che scorrono sul trackpad: mezzo livello ogni 100 pixel. Mai piu' di un livello per volta.
M.tela.addEventListener("wheel", (e) => {
  e.preventDefault();
  const [x, y] = posto(e, M.tela), px = pixelDellaRotella(e);
  const passo = e.ctrlKey ? -px / (100 * Math.LN2) : -px / 200;
  zoomA(M.z + Math.max(-1, Math.min(1, passo)), x, y);
}, { passive: false });
// Safari sul Mac: il pizzico del trackpad arriva come "gesture", con la scala rispetto all'inizio del gesto.
// Su iPhone e iPad le dita arrivano gia' come pointer (sopra): li' il gesto si ignora.
M.tela.addEventListener("gesturestart", (e) => {
  e.preventDefault();
  if (M.dita.size) return;
  const [x, y] = Number.isFinite(e.clientX) ? posto(e, M.tela) : [M.larga / 2, M.alta / 2];
  M.gesto = { z: M.z, x, y };
});
M.tela.addEventListener("gesturechange", (e) => {
  e.preventDefault();
  if (M.gesto && e.scale > 0 && !M.dita.size) zoomA(M.gesto.z + Math.log2(e.scale), M.gesto.x, M.gesto.y);
});
M.tela.addEventListener("gestureend", (e) => { e.preventDefault(); M.gesto = null; });
$("piu").addEventListener("click", () => zoom(1));
$("meno").addEventListener("click", () => zoom(-1));
$("centra").addEventListener("click", inquadra);
$("carta").addEventListener("click", () => { S.carta = (S.carta + 1) % CARTE.length; scriviFonte(); ridisegna(); });
function scriviFonte() { $("mappa-fonte").textContent = CARTE[S.carta].fonte; $("carta").title = "Carta di fondo: " + CARTE[S.carta].nome + " (premi per cambiare)"; }

// --- la linea del tempo ----------------------------------------------------------------------------------------
// Si puo' ingrandire: T.v0 e T.v1 sono l'inizio e la fine del pezzo che si vede. La striscia in cima e' tutta la
// finestra caricata, con dentro il pezzo in vista: quando e' ingrandita, trascinandola ci si sposta.
const T = { tela: $("tempo"), margine: 150, riga: 22, su: 14, cima: 58, larga: 0, righe: [], trascina: null, v0: 0, v1: 1,
  dita: new Map(), pizzico: null, gesto: null };
const MINIMO_IN_VISTA = 120;                   // secondi: piu' di cosi' non si ingrandisce
const largoUtile = () => Math.max(1, T.larga - T.margine - 10);
function xDelTempo(t) { return T.margine + (t - T.v0) / (T.v1 - T.v0) * largoUtile(); }
function tempoDaX(x) { return T.v0 + Math.max(0, Math.min(1, (x - T.margine) / largoUtile())) * (T.v1 - T.v0); }
function xNellaStriscia(t) { return T.margine + (t - S.dati.da) / (S.dati.a - S.dati.da) * largoUtile(); }
function durataAmmessa(durata) {
  const tutto = S.dati.a - S.dati.da;
  return Math.max(Math.min(MINIMO_IN_VISTA, tutto), Math.min(tutto, durata));
}
function vista(v0, durata) {                   // mette in vista `durata` secondi da v0, senza uscire dalla finestra
  const tutto = S.dati.a - S.dati.da;
  durata = durataAmmessa(durata);
  T.v0 = Math.max(S.dati.da, Math.min(S.dati.a - durata, v0)); T.v1 = T.v0 + durata;
  $("t-meno").disabled = $("t-tutto").disabled = durata >= tutto - 0.5;
  $("t-piu").disabled = durata <= Math.min(MINIMO_IN_VISTA, tutto) + 0.5;
  ridisegna();
}
function ingrandisci(quanto, attorno) {        // quanto > 1 ingrandisce; `attorno`: l'istante che resta dov'e'
  if (!S.dati) return;
  const d = T.v1 - T.v0, nuova = durataAmmessa(d / quanto);
  if (attorno === undefined) attorno = S.t >= T.v0 && S.t <= T.v1 ? S.t : T.v0 + d / 2;
  vista(attorno - (attorno - T.v0) / d * nuova, nuova);
}
function tieniInVista() {                      // il cursore e' finito fuori dal pezzo in vista: lo si rimette al centro
  const d = T.v1 - T.v0;
  if (S.t < T.v0 || S.t > T.v1) vista(S.t - d / 2, d);
}
function durataInParole(d) { return d < 3600 ? Math.max(1, Math.round(d / 60)) + " min" : (d / 3600).toFixed(1).replace(".", ",") + " h"; }
function disegnaTempo() {
  T.margine = window.innerWidth < 900 ? 96 : 150;
  T.righe = S.dati ? S.dati.tracce : [];
  T.tela.style.height = (T.cima + Math.max(1, T.righe.length) * T.riga + 8) + "px";
  const [c, larga, alta] = misura(T.tela);
  T.larga = larga;
  c.fillStyle = K.scuro; c.fillRect(0, 0, larga, alta);
  if (!S.dati) return;
  const su = T.su, durata = T.v1 - T.v0, ingrandita = durata < S.dati.a - S.dati.da - 0.5;
  c.font = "11px system-ui, sans-serif"; c.textBaseline = "middle"; c.textAlign = "left";
  // la striscia d'insieme: tutta la finestra, il pezzo in vista, il cursore
  c.fillStyle = K.grigio; c.fillText(ingrandita ? "In vista " + durataInParole(durata) : "Tutta la finestra", 8, 7);
  c.fillStyle = K.griglia; c.fillRect(T.margine, 4, largoUtile(), 6);
  const sx = xNellaStriscia(T.v0);
  c.fillStyle = ingrandita ? K.segnale : K.spento; c.fillRect(sx, 3, Math.max(6, xNellaStriscia(T.v1) - sx), 8);
  c.fillStyle = K.neve; c.fillRect(xNellaStriscia(S.t) - 1, 1, 2, 12);
  // il righello: una tacca "tonda" ogni tanto, con i secondi quando si e' ingranditi molto
  const passi = [10, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 21600];
  const passo = passi.find((p) => durata / p * 62 < larga - T.margine) || 43200;
  c.textAlign = "center";
  for (let t = Math.ceil(T.v0 / passo) * passo; t <= T.v1; t += passo) {
    const x = xDelTempo(t);
    c.strokeStyle = K.griglia; c.beginPath(); c.moveTo(x + 0.5, su + 18); c.lineTo(x + 0.5, alta); c.stroke();
    c.fillStyle = K.grigio; c.fillText(passo < 60 ? ora(t) : oraBreve(t), x, su + 9);
  }
  c.textAlign = "left";
  c.fillStyle = K.grigio; c.fillText("Chat", 8, su + 31);
  // i nomi, a sinistra
  T.righe.forEach((tr, i) => {
    const y = T.cima + i * T.riga;
    if (S.scelto === tr.uid) { c.fillStyle = K.pannello; c.fillRect(0, y, larga, T.riga); }
    c.fillStyle = S.nascosti.has(tr.uid) ? K.spento : K.neve; c.font = (S.scelto === tr.uid ? "600 " : "") + "12px system-ui, sans-serif";
    let nome = tr.nome;
    while (nome.length > 3 && c.measureText(nome).width > T.margine - 14) nome = nome.slice(0, -2) + "…";
    c.fillText(nome, 8, y + T.riga / 2);
  });
  // quello che scorre con il tempo si disegna solo nella sua parte: ingrandendo, non finisce sopra i nomi
  c.save(); c.beginPath(); c.rect(T.margine - 7, su, larga - T.margine + 7, alta - su); c.clip();
  for (const m of S.dati.chat) {                 // la riga delle chat
    if (m.t < T.v0 - durata * 0.02 || m.t > T.v1 + durata * 0.02) continue;
    const x = xDelTempo(m.t);
    c.fillStyle = m.t <= S.t ? K.segnale : K.segnaleSpento;
    c.beginPath(); c.moveTo(x, su + 24); c.lineTo(x + 5, su + 31); c.lineTo(x, su + 38); c.lineTo(x - 5, su + 31); c.closePath(); c.fill();
  }
  T.righe.forEach((tr, i) => {                   // una riga per ognuno: una barra dove ci sono posizioni, vuoto dove mancano
    const y = T.cima + i * T.riga, nascosto = S.nascosti.has(tr.uid);
    c.fillStyle = nascosto ? "#3A424C" : tr.colore; c.globalAlpha = nascosto ? 1 : 0.9;
    for (const [da, a] of tr.tratti) {
      if (a < T.v0 || da > T.v1) continue;
      const x = xDelTempo(da);
      c.fillRect(x, y + 6, Math.max(2, xDelTempo(a) - x), T.riga - 12);
    }
    c.globalAlpha = 1;
  });
  for (const g of S.segni) {                     // i segnalibri
    const x = xDelTempo(g.t);
    c.strokeStyle = K.cielo; c.setLineDash([4, 3]); c.beginPath(); c.moveTo(x + 0.5, su + 16); c.lineTo(x + 0.5, alta); c.stroke(); c.setLineDash([]);
    c.fillStyle = K.cielo; c.beginPath(); c.moveTo(x, su + 14); c.lineTo(x + 9, su + 18); c.lineTo(x, su + 22); c.closePath(); c.fill();
  }
  const x = xDelTempo(S.t);                      // il cursore
  c.strokeStyle = K.neve; c.lineWidth = 1.5; c.beginPath(); c.moveTo(x, su + 14); c.lineTo(x, alta); c.stroke(); c.lineWidth = 1;
  c.fillStyle = K.neve; c.beginPath(); c.moveTo(x - 6, su + 14); c.lineTo(x + 6, su + 14); c.lineTo(x, su + 22); c.closePath(); c.fill();
  c.restore();
}
function conLaStriscia(x) {                      // sposta il pezzo in vista: il suo centro va dove si tocca la striscia
  const d = T.v1 - T.v0, k = Math.max(0, Math.min(1, (x - T.margine) / largoUtile()));
  vista(S.dati.da + k * (S.dati.a - S.dati.da) - d / 2, d);
}
T.tela.addEventListener("pointerdown", (e) => {
  if (!S.dati) return;
  const [x, y] = posto(e, T.tela);
  if (e.pointerType === "touch") {               // due dita sulla linea del tempo: la si allarga e la si stringe
    T.dita.set(e.pointerId, x);
    if (T.dita.size === 2) {
      const [p, q] = [...T.dita.values()];
      T.pizzico = { d: Math.max(20, Math.abs(p - q)), durata: T.v1 - T.v0, t: tempoDaX((p + q) / 2) };
      T.trascina = "pizzico";
      T.tela.setPointerCapture(e.pointerId);
      return;
    }
  }
  if (x < T.margine - 4) {                       // un tocco sul nome: sceglilo
    const i = Math.floor((y - T.cima) / T.riga);
    if (y >= T.cima && T.righe[i]) scegli(T.righe[i].uid === S.scelto ? null : T.righe[i].uid);
    return;
  }
  if (y < T.su && T.v1 - T.v0 < S.dati.a - S.dati.da - 0.5) { T.trascina = "vista"; conLaStriscia(x); }
  else { T.trascina = "cursore"; vaiA(tempoDaX(x)); }
  T.tela.setPointerCapture(e.pointerId);
});
T.tela.addEventListener("pointermove", (e) => {
  if (!T.trascina) return;
  const [x] = posto(e, T.tela);
  if (T.trascina === "pizzico") {                // l'istante che era in mezzo alle dita resta in mezzo alle dita
    if (!T.dita.has(e.pointerId)) return;
    T.dita.set(e.pointerId, x);
    if (T.dita.size < 2) return;
    const [p, q] = [...T.dita.values()], nuova = durataAmmessa(T.pizzico.durata * T.pizzico.d / Math.max(20, Math.abs(p - q)));
    vista(T.pizzico.t - Math.max(0, Math.min(1, ((p + q) / 2 - T.margine) / largoUtile())) * nuova, nuova);
  } else if (T.trascina === "vista") conLaStriscia(x); else vaiA(tempoDaX(x));
});
function ditoViaDalTempo(e) {
  T.dita.delete(e.pointerId);
  if (T.trascina !== "pizzico" || T.dita.size === 0) { T.trascina = null; T.pizzico = null; }
}
T.tela.addEventListener("pointerup", ditoViaDalTempo);
T.tela.addEventListener("pointercancel", ditoViaDalTempo);
// Ctrl (o Cmd) + rotella, o il pizzico sul trackpad: ingrandisce quanto il gesto (come la mappa), al massimo una volta e
// mezza per giro. Maiusc + rotella, o di lato: scorre.
T.tela.addEventListener("wheel", (e) => {
  if (!S.dati) return;
  const d = T.v1 - T.v0;
  if (e.ctrlKey || e.metaKey) {
    e.preventDefault();
    ingrandisci(Math.max(1 / 1.5, Math.min(1.5, Math.exp(-pixelDellaRotella(e) / 100))), tempoDaX(posto(e, T.tela)[0]));
  } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) { e.preventDefault(); vista(T.v0 + (e.deltaX || e.deltaY) / largoUtile() * d, d); }
}, { passive: false });
T.tela.addEventListener("gesturestart", (e) => {   // Safari sul Mac
  e.preventDefault();
  if (!S.dati || T.dita.size) return;
  T.gesto = { scala: 1, t: tempoDaX(Number.isFinite(e.clientX) ? posto(e, T.tela)[0] : T.margine + largoUtile() / 2) };
});
T.tela.addEventListener("gesturechange", (e) => {
  e.preventDefault();
  if (!T.gesto || !(e.scale > 0) || T.dita.size) return;
  ingrandisci(e.scale / T.gesto.scala, T.gesto.t);
  T.gesto.scala = e.scale;
});
T.tela.addEventListener("gestureend", (e) => { e.preventDefault(); T.gesto = null; });
$("t-piu").addEventListener("click", () => ingrandisci(2));
$("t-meno").addEventListener("click", () => ingrandisci(0.5));
$("t-tutto").addEventListener("click", () => { if (S.dati) vista(S.dati.da, S.dati.a - S.dati.da); });

// --- il replay -----------------------------------------------------------------------------------------------
let inAttesa = false, ultimoGiro = 0;
function ridisegna() {
  if (inAttesa) return;
  inAttesa = true;
  requestAnimationFrame((adesso) => {
    inAttesa = false;
    if (S.va && S.dati) {
      const passato = Math.min(0.25, (adesso - ultimoGiro) / 1000), prima = S.t;
      S.t += passato * S.velocita;
      if (S.t >= S.dati.a) { S.t = S.dati.a; avvia(false); }
      // linea del tempo ingrandita: quando il cursore arriva in fondo al pezzo in vista, si volta pagina
      const d = T.v1 - T.v0, soglia = T.v0 + d * 0.94;
      if (prima <= soglia && S.t > soglia && T.v1 < S.dati.a - 0.5) { T.v0 = Math.min(S.dati.a - d, S.t - d * 0.06); T.v1 = T.v0 + d; }
    }
    ultimoGiro = adesso;
    disegnaMappa(); disegnaTempo(); aggiornaOrario();
    if (S.va) ridisegna();
  });
}
function aggiornaOrario() {
  $("adesso").textContent = S.dati ? ora(S.t) : "--:--:--";
  segnaChat();
}
function avvia(si) {
  if (!S.dati) return;
  if (si && S.t >= S.dati.a - 0.5) S.t = S.dati.da;
  if (si) tieniInVista();
  S.va = si;
  $("vai").textContent = si ? "❚❚" : "▶";
  $("vai").setAttribute("aria-label", si ? "Pausa" : "Avvia");
  ultimoGiro = performance.now();
  ridisegna();
}
function vaiA(t) { if (!S.dati) return; S.t = Math.max(S.dati.da, Math.min(S.dati.a, t)); tieniInVista(); ridisegna(); }
function scegli(uid) {
  S.scelto = uid;
  for (const riga of $("p-persone").querySelectorAll(".persona")) riga.classList.toggle("scelta", riga.dataset.uid === uid);
  ridisegna();
}
$("vai").addEventListener("click", () => avvia(!S.va));
$("velocita").addEventListener("change", (e) => { S.velocita = +e.target.value; });
$("scia").addEventListener("change", (e) => { S.scia = +e.target.value; ridisegna(); });
document.addEventListener("keydown", (e) => {
  if (!S.dati || /^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(e.target.tagName) || document.querySelector("dialog[open]")) return;
  if (e.key === " ") { e.preventDefault(); avvia(!S.va); }
  else if (e.key === "ArrowRight") vaiA(S.t + 30);
  else if (e.key === "ArrowLeft") vaiA(S.t - 30);
  else if (e.key === "+" || e.key === "=") ingrandisci(2);
  else if (e.key === "-") ingrandisci(0.5);
  else if (e.key === "0") vista(S.dati.da, S.dati.a - S.dati.da);
});
window.addEventListener("resize", ridisegna);

// --- il fianco: chat, persone, segnalibri -----------------------------------------------------------------------
for (const l of $("linguette").children) l.addEventListener("click", () => {
  for (const altra of $("linguette").children) {
    altra.setAttribute("aria-selected", altra === l ? "true" : "false");
    $(altra.getAttribute("aria-controls")).hidden = altra !== l;
  }
});
let vociChat = [], ultimaChat = -2;
function riempiChat() {
  const p = $("p-chat"); svuota(p); vociChat = []; ultimaChat = -2;
  if (!S.dati || !S.dati.chat.length) { p.append(el("p", { classe: "vuoto", testo: S.dati ? "Nessun messaggio in chat in questa finestra." : "Qui compaiono i messaggi della chat." })); return; }
  for (const m of S.dati.chat) {
    const verso = m.stanza && m.stanza !== "All Chat Rooms" ? " → " + m.stanza : "";
    const voce = el("button", { type: "button", classe: "voce", su: { click: () => vaiA(m.t) } }, [
      el("span", { classe: "testa" }, [el("span", { testo: ora(m.t) }), el("span", { classe: "chi", testo: m.da + verso })]),
      el("span", { classe: "corpo", testo: m.testo })
    ]);
    p.append(voce); vociChat.push(voce);
  }
}
function segnaChat() {
  if (!S.dati || !vociChat.length) return;
  let i = -1;
  const chat = S.dati.chat;
  let a = 0, b = chat.length - 1;
  while (a <= b) { const m = (a + b) >> 1; if (chat[m].t <= S.t) { i = m; a = m + 1; } else b = m - 1; }
  if (i === ultimaChat) return;
  ultimaChat = i;
  vociChat.forEach((v, n) => { v.classList.toggle("dopo", n > i); v.classList.toggle("ora", n === i); });
  if (i >= 0 && !$("p-chat").hidden) {
    const v = vociChat[i], p = $("p-chat");
    p.scrollTop = Math.max(0, v.offsetTop - p.offsetTop - p.clientHeight / 2 + v.offsetHeight / 2);
  }
}
function riempiPersone() {
  const p = $("p-persone"); svuota(p);
  if (!S.dati || !S.dati.tracce.length) { p.append(el("p", { classe: "vuoto", testo: "Nessuna posizione in questa finestra." })); return; }
  for (const tr of S.dati.tracce) {
    const spunta = el("input", { type: "checkbox", "aria-label": "Mostra " + tr.nome });
    spunta.checked = !S.nascosti.has(tr.uid);
    spunta.addEventListener("change", () => { if (spunta.checked) S.nascosti.delete(tr.uid); else S.nascosti.add(tr.uid); ridisegna(); });
    const colore = el("span", { classe: "colore" }); colore.style.background = tr.colore;
    const riga = el("div", { classe: "persona", "data-uid": tr.uid }, [spunta, colore,
      el("button", { type: "button", su: { click: () => { scegli(tr.uid); const q = doveA(tr, S.t) || { lat: tr.punti[0][1], lon: tr.punti[0][2] }; M.lat = q.lat; M.lon = q.lon; ridisegna(); } } }, [
        el("span", { testo: tr.nome }),
        el("small", { testo: oraBreve(tr.punti[0][0]) + "–" + oraBreve(tr.punti[tr.punti.length - 1][0]) + " · " + tr.km.toFixed(1) + " km · " + tr.punti.length + " posizioni" + (tr.squadra ? " · " + tr.squadra : "") })
      ])]);
    p.append(riga);
  }
}
function riempiSegni() {
  const p = $("p-segni"); svuota(p);
  if (!S.segni.length) p.append(el("p", { classe: "vuoto", testo: "Nessun segnalibro. Ferma il replay sul momento che ti interessa e premi “⚑ Segna”." }));
  S.segni.sort((a, b) => a.t - b.t);
  for (const g of S.segni) {
    p.append(el("div", { classe: "segno" }, [
      el("button", { type: "button", classe: "voce", su: { click: () => vaiA(g.t) } }, [
        el("span", { classe: "testa" }, [el("span", { testo: ora(g.t) })]), el("span", { classe: "corpo", testo: g.testo || "(senza testo)" })]),
      el("button", { type: "button", classe: "via", "aria-label": "Togli il segnalibro", testo: "✕", su: { click: () => { S.segni = S.segni.filter((x) => x !== g); segniCambiati(); } } })
    ]));
  }
}
function segniCambiati() {
  riempiSegni(); ridisegna();
  if (S.salvato) {                                // un intervento gia' salvato: i segnalibri si salvano subito
    chiedi("/api/interventi/" + S.salvato.id, "PUT", { segnalibri: S.segni }).then((s) => { S.salvato = s; }, (e) => avvisa("Segnalibro non salvato: " + e.message, true));
  }
}

// --- caricare ------------------------------------------------------------------------------------------------
function distanza(a, b) {
  const r = Math.PI / 180, x = (b[2] - a[2]) * r * Math.cos((a[1] + b[1]) * r / 2), y = (b[1] - a[1]) * r;
  return Math.hypot(x, y) * 6371;
}
function mostra(dati, salvato) {
  dati.tracce = dati.tracce.filter((tr) => tr.punti.length);
  dati.tracce.forEach((tr, i) => {
    tr.colore = COLORI[i % COLORI.length];
    tr.tratti = []; tr.km = 0;
    const ritmi = [];
    for (let n = 1; n < tr.punti.length; n++) ritmi.push(tr.punti[n][0] - tr.punti[n - 1][0]);
    ritmi.sort((a, b) => a - b);
    tr.buco = Math.max(BUCO, Math.min(3600, 3 * (ritmi[ritmi.length >> 1] || 0)));
    let inizio = tr.punti[0][0];
    for (let n = 1; n < tr.punti.length; n++) {
      const scarto = tr.punti[n][0] - tr.punti[n - 1][0];
      if (scarto > tr.buco) { tr.tratti.push([inizio, tr.punti[n - 1][0]]); inizio = tr.punti[n][0]; }
      else { const d = distanza(tr.punti[n - 1], tr.punti[n]); if (d < 2) tr.km += d; }
    }
    tr.tratti.push([inizio, tr.punti[tr.punti.length - 1][0]]);
  });
  S.dati = dati; S.salvato = salvato || null; S.segni = salvato ? (salvato.segnalibri || []).slice() : [];
  S.nascosti.clear(); S.scelto = null; S.t = dati.da; S.va = false;
  vista(dati.da, dati.a - dati.da);
  $("mappa-vuota").hidden = true;
  for (const id of ["vai", "segna", "salva", "verbale"]) $(id).disabled = false;
  $("salva").textContent = salvato ? "Nome e note…" : "Salva…";
  const k = $("kmz");
  k.hidden = false;
  k.href = salvato ? "/api/interventi/" + salvato.id + ".kmz" : "/api/finestra.kmz?da=" + dati.da + "&a=" + dati.a + "&canali=" + S.canaliCaricati.join(",");
  const c = dati.conti || {};
  $("riepilogo").textContent = (salvato ? "Intervento salvato: " + salvato.nome + " · " : "") + giorno(dati.da) + " " + oraBreve(dati.da) + "–" + oraBreve(dati.a) +
    " · " + dati.tracce.length + (dati.tracce.length === 1 ? " nominativo" : " nominativi") + " · " + (c.punti || 0) + " posizioni · " + dati.chat.length + " messaggi" +
    (dati.oggetti.length ? " · " + dati.oggetti.length + (dati.oggetti.length === 1 ? " oggetto" : " oggetti") + " messi sulla mappa" : "") + " · canali: " +
    ((dati.canali || []).join(", ") || "tutti") + (dati.troncato ? " · ATTENZIONE: troppi dati, la finestra è stata troncata: scegline una più corta" : "");
  riempiChat(); riempiPersone(); riempiSegni(); avvia(false); inquadra();
  if (!dati.tracce.length && !dati.chat.length) avvisa("In questa finestra il TAK Server non ha né posizioni né chat. Se l'intervento è più vecchio della conservazione dei dati, non c'è più.");
}
$("scelta").addEventListener("submit", async (e) => {
  e.preventDefault();
  const g = $("giorno").value, dalle = $("dalle").value, alle = $("alle").value;
  if (!g || !dalle || !alle) return;
  let da = daItalia(g, dalle), a = daItalia(g, alle);
  if (a <= da) a += 86400;                        // "dalle 22 alle 02": finisce il giorno dopo
  $("carica").disabled = true; avvisa("Leggo il database del TAK Server…");
  const canali = [...S.canaliScelti];
  try {
    const dati = await chiedi("/api/finestra?da=" + da + "&a=" + a + "&canali=" + canali.join(","));
    avvisa(""); S.canaliCaricati = canali; mostra(dati, null);
  } catch (errore) { avvisa(errore.message, true); }
  $("carica").disabled = false;
});

// --- i canali --------------------------------------------------------------------------------------------------
function riempiCanali() {
  const scatola = $("canali-elenco"); svuota(scatola);
  for (const c of S.canali) {
    if (c.nome === "__ANON__") continue;
    const spunta = el("input", { type: "checkbox" });
    spunta.addEventListener("change", () => { if (spunta.checked) S.canaliScelti.add(c.bit); else S.canaliScelti.delete(c.bit); scriviCanali(); });
    scatola.append(el("label", {}, [spunta, el("span", { testo: c.nome })]));
  }
  if (!scatola.firstChild) scatola.append(el("p", { classe: "vuoto", testo: "Il TAK Server non ha ancora canali." }));
  scriviCanali();
}
function scriviCanali() {
  const nomi = S.canali.filter((c) => S.canaliScelti.has(c.bit)).map((c) => c.nome);
  $("canali-apri").textContent = "Canali: " + (nomi.length ? (nomi.length > 2 ? nomi.length + " scelti" : nomi.join(", ")) : "tutti");
}
$("canali-apri").addEventListener("click", () => {
  const e = $("canali-elenco"); e.hidden = !e.hidden; $("canali-apri").setAttribute("aria-expanded", String(!e.hidden));
});
document.addEventListener("click", (e) => { if (!$("canali-scatola").contains(e.target)) { $("canali-elenco").hidden = true; $("canali-apri").setAttribute("aria-expanded", "false"); } });

// --- finestre: salvati, salva, segna ---------------------------------------------------------------------------
for (const b of document.querySelectorAll("[data-chiudi]")) b.addEventListener("click", () => b.closest("dialog").close());
async function apriSalvati() {
  const scatola = $("salvati-elenco"); svuota(scatola);
  $("d-salvati").showModal();
  let elenco;
  try { elenco = (await chiedi("/api/interventi")).interventi; }
  catch (e) { scatola.append(el("p", { classe: "errore", testo: e.message })); return; }
  $("salvati-apri").textContent = "Interventi salvati (" + elenco.length + ")";
  if (!elenco.length) scatola.append(el("p", { classe: "vuoto", testo: "Ancora nessuno. Carica una finestra e premi “Salva…”." }));
  for (const s of elenco) {
    const riga = el("div", { classe: "riga" });
    const apri = el("button", { type: "button", classe: "primo", testo: "Apri", su: { click: async () => {
      apri.disabled = true;
      try { const d = await chiedi("/api/interventi/" + s.id); $("d-salvati").close(); avvisa(""); mostra(d, d.salvato); }
      catch (e) { avvisa(e.message, true); $("d-salvati").close(); }
    } } });
    const cancella = el("button", { type: "button", classe: "pericolo", testo: "Cancella", su: { click: () => {
      if (cancella.dataset.sicuro !== "1") { cancella.dataset.sicuro = "1"; cancella.textContent = "Premi ancora per cancellare per sempre"; return; }
      chiedi("/api/interventi/" + s.id, "DELETE").then(() => { if (S.salvato && S.salvato.id === s.id) { S.salvato = null; $("salva").textContent = "Salva…"; } apriSalvati(); }, (e) => { cancella.textContent = e.message; });
    } } });
    riga.append(apri, cancella);
    scatola.append(el("div", { classe: "salvato" }, [
      el("strong", { testo: s.nome }),
      el("small", { testo: giorno(s.da) + " " + oraBreve(s.da) + "–" + oraBreve(s.a) + " · canali: " + ((s.canali || []).join(", ") || "tutti") }),
      el("small", { testo: "Salvato da " + s.salvato_da + " il " + giorno(s.salvato_il) + " · " + ((s.conti || {}).tracce || 0) + " nominativi, " + ((s.conti || {}).chat || 0) + " messaggi" }),
      riga]));
  }
}
$("salvati-apri").addEventListener("click", apriSalvati);
$("salva").addEventListener("click", () => {
  $("s-errore").hidden = true;
  $("d-salva-titolo").textContent = S.salvato ? "Nome e note dell'intervento" : "Salva questo intervento";
  $("s-nome").value = S.salvato ? S.salvato.nome : "";
  $("s-note").value = S.salvato ? (S.salvato.note || "") : "";
  $("s-cosa").textContent = S.salvato ? "Posizioni e chat sono già salvate: qui cambi solo nome e note."
    : "Salva una copia di posizioni e chat dal " + giorno(S.dati.da) + " " + oraBreve(S.dati.da) + " alle " + oraBreve(S.dati.a) + ", con i segnalibri. Resta anche dopo che il TAK Server ha cancellato i dati.";
  $("d-salva").showModal();
});
$("s-conferma").addEventListener("click", async () => {
  const nome = $("s-nome").value.trim(), note = $("s-note").value;
  $("s-conferma").disabled = true;
  try {
    if (S.salvato) S.salvato = await chiedi("/api/interventi/" + S.salvato.id, "PUT", { nome, note, segnalibri: S.segni });
    else {
      const scheda = await chiedi("/api/interventi", "POST", { nome, note, da: S.dati.da, a: S.dati.a, canali: S.canaliCaricati, segnalibri: S.segni });
      const d = await chiedi("/api/interventi/" + scheda.id);
      const t = S.t; mostra(d, d.salvato); vaiA(t);
    }
    $("d-salva").close(); avvisa("");
    $("salva").textContent = "Nome e note…";
  } catch (e) { $("s-errore").textContent = e.message; $("s-errore").hidden = false; }
  $("s-conferma").disabled = false;
});
$("segna").addEventListener("click", () => {
  avvia(false);
  $("g-quando").textContent = "Alle " + ora(S.t) + " del " + giorno(S.t) + ".";
  $("g-testo").value = "";
  $("d-segna").showModal();
});
function confermaSegno() {
  S.segni.push({ t: Math.round(S.t * 10) / 10, testo: $("g-testo").value.trim().slice(0, 200) });
  $("d-segna").close(); segniCambiati();
  if (!S.salvato) avvisa("Segnalibro messo. Resta solo se salvi l'intervento (“Salva…”).");
}
$("g-conferma").addEventListener("click", confermaSegno);
$("g-testo").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); confermaSegno(); } });

// --- il verbale: prima l'anteprima, poi il PDF ------------------------------------------------------------------
// Il programma fa il PDF e, nella stessa risposta, le sue pagine come elenco di cose da disegnare (vedi verbale.py):
// qui si disegnano in SVG, e "Scarica il PDF" salva proprio il file che si e' guardato.
const SVG = "http://www.w3.org/2000/svg";
const V = { indirizzo: null, nome: "", giro: 0, tagli: 0 };
function svg(tipo, cose) {
  const e = document.createElementNS(SVG, tipo);
  for (const [k, v] of Object.entries(cose || {})) if (v !== null && v !== undefined) e.setAttribute(k, String(v));
  return e;
}
function disegnaCose(dove, cose) {
  for (const c of cose) {
    if (c[0] === "T") {                          // ["T", x, y, corpo, grassetto, colore, testo, larghezza, alone]
      const t = svg("text", { x: c[1], y: c[2], "font-size": c[3], "font-weight": c[4] ? 700 : 400, fill: c[5],
        textLength: c[7] > 0 ? c[7] : null, lengthAdjust: c[7] > 0 ? "spacingAndGlyphs" : null });
      if (c[8]) for (const [k, v] of [["stroke", "#FFFFFF"], ["stroke-width", 2 * c[8]], ["stroke-linejoin", "round"], ["paint-order", "stroke"]]) t.setAttribute(k, String(v));
      t.textContent = c[6];
      dove.append(t);
    } else if (c[0] === "R") {                   // ["R", x, y, larga, alta, riempimento, bordo, spessore]
      dove.append(svg("rect", { x: c[1], y: c[2], width: c[3], height: c[4], fill: c[5] || "none", stroke: c[6], "stroke-width": c[6] ? c[7] : null }));
    } else if (c[0] === "P") {                   // ["P", [x0, y0, ...], bordo, spessore, chiusa, riempimento, opacita]
      const punti = [];
      for (let i = 0; i + 1 < c[1].length; i += 2) punti.push(c[1][i] + "," + c[1][i + 1]);
      dove.append(svg(c[4] ? "polygon" : "polyline", { points: punti.join(" "), fill: c[5] || "none", "fill-opacity": c[5] && c[6] < 1 ? c[6] : null,
        stroke: c[2], "stroke-width": c[2] ? c[3] : null, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    } else if (c[0] === "C") {                   // ["C", x, y, raggio, riempimento, bordo, spessore]
      dove.append(svg("circle", { cx: c[1], cy: c[2], r: c[3], fill: c[4] || "none", stroke: c[5], "stroke-width": c[5] ? c[6] : null }));
    } else if (c[0] === "G") {                   // ["G", x, y, larga, alta, [cose]]: si vede solo dentro il rettangolo
      const id = "verbale-taglio-" + (++V.tagli), taglio = svg("clipPath", { id }), gruppo = svg("g", { "clip-path": "url(#" + id + ")" });
      taglio.append(svg("rect", { x: c[1], y: c[2], width: c[3], height: c[4] }));
      dove.append(taglio, gruppo);
      disegnaCose(gruppo, c[5]);
    }
  }
}
function lasciaIlPdf() {                         // il file del verbale di prima non serve piu' (dopo un po': lo si sta forse salvando)
  if (V.indirizzo) { const vecchio = V.indirizzo; setTimeout(() => URL.revokeObjectURL(vecchio), 15000); }
  V.indirizzo = null;
}
async function apriVerbale() {
  if (!S.dati) return;
  avvia(false);
  const giro = ++V.giro, pagine = $("v-pagine");
  lasciaIlPdf(); svuota(pagine);
  $("v-scarica").disabled = true; $("v-errore").hidden = true;
  $("v-stato").textContent = "Preparo il verbale…";
  $("d-verbale").showModal();
  if (document.fonts) for (const peso of ["400", "700"]) document.fonts.load(peso + " 12px 'Atkinson Verbale'").catch(() => {});
  const richiesta = S.salvato ? { intervento: S.salvato.id, segnalibri: S.segni }
    : { da: S.dati.da, a: S.dati.a, canali: S.canaliCaricati, segnalibri: S.segni };
  try {
    const r = await chiedi("/api/verbale", "POST", richiesta);
    if (giro !== V.giro || !$("d-verbale").open) return;      // nel frattempo la finestra e' stata chiusa o riaperta
    const byte = Uint8Array.from(atob(r.pdf), (c) => c.charCodeAt(0));
    V.indirizzo = URL.createObjectURL(new Blob([byte], { type: "application/pdf" }));
    V.nome = r.nome;
    const [larga, alta] = r.foglio;
    r.pagine.forEach((cose, i) => {
      const foglio = svg("svg", { viewBox: "0 0 " + larga + " " + alta, class: "v-pagina", role: "img", "aria-label": "Pagina " + (i + 1) + " di " + r.pagine.length });
      foglio.append(svg("rect", { x: 0, y: 0, width: larga, height: alta, fill: "#FFFFFF" }));
      disegnaCose(foglio, cose);
      pagine.append(foglio);
    });
    pagine.scrollTop = 0;
    $("v-stato").textContent = (r.pagine.length === 1 ? "1 pagina" : r.pagine.length + " pagine") + " · " + Math.max(1, Math.round(byte.length / 1024)) +
      " KB. Controlla il verbale qui sotto, poi premi “Scarica il PDF”.";
    $("v-scarica").disabled = false;
    $("v-scarica").focus();
  } catch (e) {
    if (giro !== V.giro) return;
    $("v-stato").textContent = "";
    $("v-errore").textContent = "Il verbale non è pronto: " + e.message; $("v-errore").hidden = false;
  }
}
$("verbale").addEventListener("click", apriVerbale);
$("v-scarica").addEventListener("click", () => {
  if (!V.indirizzo) return;
  const a = el("a", { download: V.nome, href: V.indirizzo });
  document.body.append(a); a.click(); a.remove();
});
$("d-verbale").addEventListener("close", () => { V.giro++; lasciaIlPdf(); svuota($("v-pagine")); });

// --- all'apertura ----------------------------------------------------------------------------------------------
(async function apri() {
  scriviFonte(); ridisegna();
  let stato;
  try { stato = await chiedi("/api/stato"); } catch (e) { avvisa("La pagina non riesce a parlare con il suo programma: " + e.message, true); return; }
  S.statoServer = stato; S.canali = stato.canali || [];
  riempiCanali();
  $("salvati-apri").textContent = "Interventi salvati (" + (stato.salvati || 0) + ")";
  const fine = stato.ultimo || Math.floor(Date.now() / 1000);
  const p = pezzi(fine), inizio = pezzi(Math.max(fine - 3 * 3600, daItalia(p.year + "-" + p.month + "-" + p.day, "00:00")));
  $("giorno").value = p.year + "-" + p.month + "-" + p.day;
  $("dalle").value = inizio.hour + ":00";
  $("alle").value = p.hour === "23" ? "23:59" : String(+p.hour + 1).padStart(2, "0") + ":00";
  if (!stato.database) avvisa("Il database del TAK Server non risponde (" + (stato.motivo || "motivo non detto") + "). Si possono aprire solo gli interventi salvati.", true);
  else if (!stato.primo) avvisa("Il TAK Server non ha ancora nessuna posizione da rivedere.");
  else avvisa("Il TAK Server ha posizioni dal " + giorno(stato.primo) + " " + oraBreve(stato.primo) + " al " + giorno(stato.ultimo) + " " + oraBreve(stato.ultimo) + ". Quello che è più vecchio si rivede solo se è stato salvato.");
})();
