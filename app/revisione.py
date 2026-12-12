#!/usr/bin/env python3
"""Revisione degli interventi: la pagina che fa rivedere, su una mappa e una linea del tempo, chi era dove e che
cosa si e' scritto in chat, leggendo il database del TAK Server.

Come lavora
  - Legge il database del TAK Server con un utente che puo' SOLO leggere tre tabelle (lo crea servizi/prepara.sh):
    `cot_router` (posizioni e oggetti sulla mappa), `cot_router_chat` (chat), `groups` (canali). Non scrive mai li'.
  - Il TAK Server cancella posizioni e chat dopo i giorni scelti nella conservazione dei dati. Quello che si vuole
    tenere si salva da questa pagina ("Salva questo intervento"): una copia della finestra di tempo finisce in
    <dati>/revisione/interventi/, che entra nei backup dello stack.
  - Nessuna domanda al database contiene testo arrivato dalla pagina: solo numeri interi (orari, posizioni dei bit
    dei canali presi dalla tabella `groups`).

Tabelle e colonne lette sul sorgente pubblico del TAK Server 5.7 (takserver-schemamanager, V7, V8, V13, V18, V43):
  cot_router(id, uid, cot_type, servertime timestamptz, detail text, event_pt geometry, point_hae, groups bit varying)
  cot_router_chat(..., servertime timestamptz, sender_callsign, dest_callsign, chat_room, chat_content, groups)
  groups(name, bitpos)
servertime ha il fuso in tutte e due le tabelle (cot_router dalla V8, del 2015) e lo scrive il database (now()): e' un
istante, che non dipende dall'orologio di nessun contenitore. Le domande lo confrontano con istanti (to_timestamp), e
la sessione lavora in ora universale (SET TIME ZONE): il database del TAK Server ha l'orologio di New York (i suoi
registri sono in EST), e un orario scritto senza fuso verrebbe letto come ora di New York. Fino alla 1.1.0 qui c'era
scritto "SENZA fuso", letto solo nella V7: la finestra delle posizioni cadeva cinque ore dopo quella chiesta.
Il canale con posizione `bitpos` e' il bit `length(groups) - 1 - bitpos` contato da sinistra (RemoteUtil.bitVectorToString).
La posizione (`event_pt`) si legge come testo esadecimale (EWKB) e si decodifica qui: cosi' non servono le funzioni
di PostGIS e le prove girano su un PostgreSQL qualunque.

Il verbale (POST /api/verbale) e' un PDF fatto da verbale.py, con l'anteprima delle sue pagine nella stessa risposta.

Dietro al login dello stack, solo per gli amministratori: chi arriva qui e' gia' passato dall'ingresso.
"""
import base64
import gzip
import html
import io
import json
import math
import os
import re
import secrets
import signal
import struct
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape as xml

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, QUI)
import pg  # noqa: E402
import verbale  # noqa: E402

VERSIONE = "1.2.0"
MASSIMO_ORE = 72                 # la finestra piu' lunga che si puo' chiedere
MASSIMO_PUNTI = 400000           # oltre, la risposta dice che e' stata troncata
MASSIMO_CHAT = 20000
MASSIMO_CORPO = 256 * 1024
MASSIMO_SALVATI = 500
RE_ID = re.compile(r"^[0-9]{8}-[0-9]{4}-[0-9a-f]{8}$")
RE_NOMINATIVO = re.compile(r"<contact\b[^>]*?\bcallsign=\"([^\"]*)\"")
RE_SQUADRA = re.compile(r"<__group\b[^>]*?\bname=\"([^\"]*)\"")
RE_RUOLO = re.compile(r"<__group\b[^>]*?\brole=\"([^\"]*)\"")
# le forme disegnate sulla mappa (vedi forma())
RE_VERTICE = re.compile(r"<link\b[^>]*?\bpoint=\"\s*(-?[0-9.]+)\s*,\s*(-?[0-9.]+)")
RE_ELLISSE = re.compile(r"<ellipse\b([^>]*)>")
RE_VOCE = re.compile(r"\b(major|minor|angle)=\"\s*(-?[0-9.eE+]+)\s*\"")
RE_TRATTO = re.compile(r"<strokeColor\b[^>]*?\bvalue=\"\s*(-?[0-9]{1,11})\s*\"")
RE_DISTANZA = re.compile(r"<range\b[^>]*?\bvalue=\"\s*([0-9.eE+]+)\s*\"")
RE_DIREZIONE = re.compile(r"<bearing\b[^>]*?\bvalue=\"\s*(-?[0-9.eE+]+)\s*\"")
MASSIMO_VERTICI = 2000           # i vertici di una forma: oltre, si tengono i primi
MASSIMO_DETTAGLIO_FORMA = 200000  # caratteri del dettaglio letti per una forma (un percorso lungo ne ha molti)
RAGGIO_DELLA_TERRA = 6371008.8
FILE_DELLA_PAGINA = {"/": ("pagina.html", "text/html; charset=utf-8"),
                     "/pagina.css": ("pagina.css", "text/css; charset=utf-8"),
                     "/pagina.js": ("pagina.js", "text/javascript; charset=utf-8"),
                     "/icona.svg": ("icona.svg", "image/svg+xml"),
                     # il carattere del verbale, per l'anteprima (lo stesso che sta dentro il PDF: vedi verbale.py)
                     "/caratteri/AtkinsonHyperlegibleNext-Regular.ttf": ("AtkinsonHyperlegibleNext-Regular.ttf", "font/ttf"),
                     "/caratteri/AtkinsonHyperlegibleNext-Bold.ttf": ("AtkinsonHyperlegibleNext-Bold.ttf", "font/ttf")}
# Le carte di fondo si scaricano dal browser di chi guarda: sono i soli indirizzi esterni permessi alla pagina.
REGOLE_DELLA_PAGINA = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; font-src 'self'; "
                       "img-src 'self' data: https://tile.openstreetmap.org https://*.tile.opentopomap.org; "
                       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
UNA_ALLA_VOLTA = threading.BoundedSemaphore(2)     # al massimo due domande pesanti insieme


class Rifiuto(Exception):
    """Una richiesta che non si puo' accontentare: il testo va a chi l'ha fatta."""

    def __init__(self, testo: str, codice: int = 400):
        super().__init__(testo)
        self.codice = codice


class Impostazioni:
    def __init__(self, ambiente=None):
        a = os.environ if ambiente is None else ambiente
        self.db_indirizzo = a.get("REVISIONE_DB_INDIRIZZO", "tak-database")
        self.db_porta = int(a.get("REVISIONE_DB_PORTA", "5432"))
        self.db_nome = a.get("REVISIONE_DB_NOME", "cot")
        self.db_utente = a.get("REVISIONE_DB_UTENTE", "takit_revisione")
        self.db_password = a.get("REVISIONE_DB_PASSWORD", "")
        self.dati = a.get("REVISIONE_DATI", "/dati")
        self.porta = int(a.get("REVISIONE_PORTA", "8000"))

    @property
    def interventi(self) -> str:
        return os.path.join(self.dati, "interventi")

    def collegati(self) -> pg.Collegamento:
        c = pg.Collegamento(self.db_indirizzo, self.db_porta, self.db_nome, self.db_utente, self.db_password)
        c.tutte("SET default_transaction_read_only = on")
        c.tutte("SET statement_timeout = 90000")
        c.tutte("SET TIME ZONE 'UTC'")              # anche utente.sql la mette al ruolo; qui vale in ogni caso
        return c


# --- leggere il database ---------------------------------------------------------------------------------------
def punto(esadecimale: Optional[str]) -> Optional[Tuple[float, float]]:
    """(latitudine, longitudine) da un punto scritto come lo da' PostGIS (EWKB esadecimale). None se non e' un punto
    usabile: vuoto, fuori dal mondo, o 0/0 (quello che manda un dispositivo senza posizione)."""
    if not esadecimale:
        return None
    try:
        b = bytes.fromhex(esadecimale)
        ordine = "<" if b[0] == 1 else ">"
        tipo = struct.unpack(ordine + "I", b[1:5])[0]
        inizio = 9 if tipo & 0x20000000 else 5
        if tipo & 0xFF != 1:
            return None
        x, y = struct.unpack(ordine + "dd", b[inizio:inizio + 16])
    except (ValueError, struct.error, IndexError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)) or abs(y) > 90 or abs(x) > 180 or (x == 0 and y == 0):
        return None
    return round(y, 6), round(x, 6)


def canali(db: pg.Collegamento) -> List[dict]:
    fuori = []
    for nome, bit in db.righe("SELECT name, bitpos FROM groups ORDER BY lower(name)"):
        try:
            fuori.append({"nome": nome or "", "bit": int(bit)})
        except (TypeError, ValueError):
            continue
    return fuori


def filtro_canali(bit: List[int]) -> str:
    """Il pezzo di domanda che tiene solo le righe viste da almeno uno dei canali. Solo numeri interi."""
    if not bit:
        return ""
    pezzi = [f"(length(groups) > {int(p)} AND get_bit(groups, length(groups) - 1 - {int(p)}) = 1)" for p in bit]
    return " AND groups IS NOT NULL AND (" + " OR ".join(pezzi) + ")"


def _numero(testo: Optional[str]) -> Optional[float]:
    try:
        v = float(testo)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def chi_e(dettaglio: Optional[str]) -> Tuple[str, str, str]:
    """Nominativo, squadra (il colore di ATAK) e ruolo, presi dal pezzo `detail` dell'ultimo messaggio."""
    d = dettaglio or ""
    def primo(regola):
        m = regola.search(d)
        return html.unescape(m.group(1)).strip()[:80] if m else ""
    return primo(RE_NOMINATIVO), primo(RE_SQUADRA), primo(RE_RUOLO)


def spostato(lat: float, lon: float, metri: float, gradi: float) -> Tuple[float, float]:
    """Il punto a `metri` da (lat, lon) nella direzione `gradi` (0 = nord, 90 = est)."""
    d, b = metri / RAGGIO_DELLA_TERRA, math.radians(gradi)
    f1, l1 = math.radians(lat), math.radians(lon)
    f2 = math.asin(math.sin(f1) * math.cos(d) + math.cos(f1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(f1), math.cos(d) - math.sin(f1) * math.sin(f2))
    return round(math.degrees(f2), 6), round((math.degrees(l2) + 540) % 360 - 180, 6)


def forma(tipo: Optional[str], dettaglio: Optional[str], lat: float, lon: float) -> Optional[dict]:
    """La forma di un oggetto disegnato sulla mappa, letta dal `detail` del messaggio come lo scrivono ATAK e gli altri
    programmi TAK. None se l'oggetto e' un punto solo, o se non si capisce (allora resta un segnaposto).

      linea / poligono  vertici in <link point="lat,lon[,quota]"/>: forme libere (u-d-f, chiuse se l'ultimo vertice
                        torna sul primo), rettangoli (u-d-r, sempre chiusi), percorsi (b-m-r)
      cerchio           <shape><ellipse major= minor= angle=/></shape> attorno al punto dell'oggetto (u-d-c-c, u-d-c-e);
                        major e minor presi come semiassi in metri: per i cerchi di ATAK e' il raggio. Non ancora
                        confrontato con un'ellisse vera disegnata da un telefono
      linea             distanza e direzione dal punto dell'oggetto (u-rb-a): <range value=metri/> <bearing value=gradi/>
    Il colore e' quello del tratto (<strokeColor value=intero ARGB/>), se c'e'.
    """
    d, tipo = dettaglio or "", tipo or ""
    fuori: Optional[dict] = None
    vertici: List[List[float]] = []
    for m in RE_VERTICE.finditer(d):
        la, lo = _numero(m.group(1)), _numero(m.group(2))
        if la is None or lo is None or abs(la) > 90 or abs(lo) > 180 or (la == 0 and lo == 0):
            continue
        vertici.append([round(la, 6), round(lo, 6)])
        if len(vertici) >= MASSIMO_VERTICI:
            break
    ellisse = RE_ELLISSE.search(d)
    if tipo.startswith("u-d-c") and ellisse:
        voci = {k: _numero(v) for k, v in RE_VOCE.findall(ellisse.group(1))}
        maggiore, minore = voci.get("major"), voci.get("minor")
        if maggiore is not None and 0 < maggiore <= 500000:
            if minore is None or not 0 < minore <= 500000:
                minore = maggiore
            fuori = {"tipo": "cerchio", "raggio": round(maggiore, 1), "raggio2": round(minore, 1),
                     "angolo": round((voci.get("angle") or 0) % 360, 1)}
    elif tipo.startswith("u-rb"):
        metri, gradi = RE_DISTANZA.search(d), RE_DIREZIONE.search(d)
        metri, gradi = (_numero(metri.group(1)) if metri else None), (_numero(gradi.group(1)) if gradi else None)
        if metri is not None and gradi is not None and 0 < metri <= 2000000:
            fuori = {"tipo": "linea", "punti": [[lat, lon], list(spostato(lat, lon, metri, gradi))]}
    elif len(vertici) >= 2:
        chiusa = tipo.startswith("u-d-r") or (len(vertici) >= 4 and vertici[0] == vertici[-1])
        if chiusa and vertici[0] == vertici[-1]:
            vertici = vertici[:-1]
        if chiusa and len(vertici) >= 3:
            fuori = {"tipo": "poligono", "punti": vertici}
        else:
            fuori = {"tipo": "linea", "punti": vertici}
    if fuori is None:
        return None
    tratto = RE_TRATTO.search(d)
    if tratto:
        fuori["colore"] = "#%06x" % (int(tratto.group(1)) & 0xFFFFFF)
    return fuori


def contorno(o: dict, lati: int = 48) -> List[List[float]]:
    """I vertici [lat, lon] della forma di un oggetto, per chi sa disegnare solo linee (il file KMZ): un cerchio
    diventa un poligono di `lati` lati."""
    f = o["forma"]
    if f["tipo"] != "cerchio":
        return f["punti"]
    asse, fuori = math.radians(f.get("angolo", 0)), []
    for n in range(lati):
        t = 2 * math.pi * n / lati
        x, y = f["raggio"] * math.cos(t), f.get("raggio2", f["raggio"]) * math.sin(t)     # lungo l'asse e di traverso
        nord, est = x * math.cos(asse) - y * math.sin(asse), x * math.sin(asse) + y * math.cos(asse)
        fuori.append(list(spostato(o["lat"], o["lon"], math.hypot(nord, est), math.degrees(math.atan2(est, nord)))))
    return fuori


def leggi_finestra(db: pg.Collegamento, da: int, a: int, bit: List[int]) -> dict:
    """Tutto quello che il TAK Server ha tra due istanti (secondi dal 1970, ora universale)."""
    da, a = int(da), int(a)
    quando = f"servertime >= to_timestamp({da}) AND servertime < to_timestamp({a})"     # istanti: vedi in cima
    filtro = filtro_canali(bit)
    tracce: Dict[str, dict] = {}
    oggetti: Dict[str, dict] = {}
    conti = {"righe": 0, "senza_posizione": 0, "punti": 0}        # "forme" si aggiunge in fondo
    troncato = False
    domanda = (f"SELECT uid, cot_type, extract(epoch from servertime), event_pt::text, point_hae FROM cot_router "
               f"WHERE {quando}{filtro} ORDER BY servertime, id LIMIT {MASSIMO_PUNTI + 1}")
    for uid, tipo, t, pt, hae in db.righe(domanda):
        conti["righe"] += 1
        if conti["righe"] > MASSIMO_PUNTI:
            troncato = True
            continue
        tipo = tipo or ""
        if not uid or tipo.startswith("t-") or tipo.startswith("b-t-f"):
            continue
        dove = punto(pt)
        istante = _numero(t)
        if dove is None or istante is None:
            conti["senza_posizione"] += 1
            continue
        istante = round(istante, 1)
        if tipo.startswith("a-"):
            tr = tracce.get(uid)
            if tr is None:
                tr = tracce[uid] = {"uid": uid, "nome": "", "tipo": tipo, "squadra": "", "ruolo": "", "punti": []}
            quota = _numero(hae)
            if quota is not None and abs(quota) > 20000:      # 9999999 = "non lo so" nei messaggi TAK
                quota = None
            tr["punti"].append([istante, dove[0], dove[1], None if quota is None else round(quota)])
            conti["punti"] += 1
        else:
            o = oggetti.get(uid)
            if o is None:
                oggetti[uid] = {"uid": uid, "nome": "", "tipo": tipo, "t": istante, "lat": dove[0], "lon": dove[1]}
            else:
                o["lat"], o["lon"] = dove
    # i nomi: dall'ultimo messaggio di ognuno nella finestra
    domanda = (f"SELECT DISTINCT ON (uid) uid, left(detail, 6000) FROM cot_router "
               f"WHERE {quando}{filtro} AND detail IS NOT NULL ORDER BY uid, id DESC")
    for uid, dettaglio in db.righe(domanda):
        nome, squadra, ruolo = chi_e(dettaglio)
        if uid in tracce:
            tracce[uid].update(nome=nome, squadra=squadra, ruolo=ruolo)
        elif uid in oggetti:
            oggetti[uid]["nome"] = nome
    for cosa in list(tracce.values()) + list(oggetti.values()):
        if not cosa["nome"]:
            cosa["nome"] = cosa["uid"][:40]
    # le forme disegnate (zone, linee, cerchi, percorsi): dall'ultimo messaggio di ogni oggetto nella finestra
    if oggetti:
        domanda = (f"SELECT DISTINCT ON (uid) uid, cot_type, left(detail, {MASSIMO_DETTAGLIO_FORMA}) FROM cot_router "
                   f"WHERE {quando}{filtro} AND detail IS NOT NULL AND cot_type NOT LIKE 'a-%' AND cot_type NOT LIKE 't-%' "
                   f"ORDER BY uid, id DESC")
        for uid, tipo, dettaglio in db.righe(domanda):
            o = oggetti.get(uid)
            if o is None:
                continue
            disegno = forma(tipo, dettaglio, o["lat"], o["lon"])
            if disegno:
                o["forma"] = disegno
    # le chat: stessa finestra, stessi istanti
    quando_chat = quando
    chat = []
    domanda = (f"SELECT extract(epoch from servertime), sender_callsign, dest_callsign, chat_room, chat_content, "
               f"event_pt::text FROM cot_router_chat WHERE {quando_chat}{filtro} ORDER BY servertime, id "
               f"LIMIT {MASSIMO_CHAT + 1}")
    for t, mittente, destinatario, stanza, testo, pt in db.righe(domanda):
        if len(chat) >= MASSIMO_CHAT:
            troncato = True
            break
        istante = _numero(t)
        if istante is None:
            continue
        voce = {"t": round(istante, 1), "da": (mittente or "")[:80], "a": (destinatario or "")[:80],
                "stanza": (stanza or "")[:80], "testo": (testo or "")[:4000]}
        dove = punto(pt)
        if dove:
            voce["lat"], voce["lon"] = dove
        chat.append(voce)
    elenco = sorted(tracce.values(), key=lambda x: (x["nome"].lower(), x["uid"]))
    return {"da": da, "a": a, "troncato": troncato,
            "conti": dict(conti, chat=len(chat), tracce=len(elenco), oggetti=len(oggetti),
                          forme=sum(1 for o in oggetti.values() if "forma" in o)),
            "tracce": elenco, "oggetti": sorted(oggetti.values(), key=lambda x: x["t"]), "chat": chat}


def estremi(db: pg.Collegamento) -> dict:
    """Da quando a quando il TAK Server ha ancora posizioni (None se non ne ha)."""
    r = db.tutte("SELECT extract(epoch from min(servertime)), extract(epoch from max(servertime)) FROM cot_router")
    primo, ultimo = (_numero(r[0][0]), _numero(r[0][1])) if r else (None, None)
    return {"primo": None if primo is None else int(primo), "ultimo": None if ultimo is None else int(ultimo)}


# --- gli interventi salvati ------------------------------------------------------------------------------------
def _testo(valore, massimo: int, nome: str, obbligatorio: bool = False) -> str:
    if valore is None:
        valore = ""
    if not isinstance(valore, str):
        raise Rifiuto(f"'{nome}' deve essere un testo")
    valore = "".join(c for c in valore if c == "\n" or c >= " ").strip()
    if obbligatorio and not valore:
        raise Rifiuto(f"manca '{nome}'")
    if len(valore) > massimo:
        raise Rifiuto(f"'{nome}' è troppo lungo (al massimo {massimo} caratteri)")
    return valore


def segnalibri_puliti(valore) -> List[dict]:
    if valore is None:
        return []
    if not isinstance(valore, list) or len(valore) > 100:
        raise Rifiuto("i segnalibri devono essere un elenco di al massimo 100 voci")
    fuori = []
    for v in valore:
        if not isinstance(v, dict) or isinstance(v.get("t"), bool) or not isinstance(v.get("t"), (int, float)):
            raise Rifiuto("un segnalibro ha bisogno dell'istante")
        if not math.isfinite(v["t"]):
            raise Rifiuto("un segnalibro ha un istante che non è un numero")
        fuori.append({"t": round(float(v["t"]), 1), "testo": _testo(v.get("testo"), 200, "testo del segnalibro")})
    return sorted(fuori, key=lambda x: x["t"])


def finestra_pulita(da, a) -> Tuple[int, int]:
    try:
        da, a = int(da), int(a)
    except (TypeError, ValueError):
        raise Rifiuto("servono l'inizio e la fine della finestra, in secondi")
    if not 0 < da < a < 4102444800:
        raise Rifiuto("la fine deve venire dopo l'inizio")
    if a - da > MASSIMO_ORE * 3600:
        raise Rifiuto(f"la finestra è troppo lunga: al massimo {MASSIMO_ORE} ore")
    return da, a


def bit_puliti(valore, noti: List[dict]) -> Tuple[List[int], List[str]]:
    """I canali chiesti, tenendo solo quelli che il TAK Server ha davvero. Restituisce (bit, nomi)."""
    if valore in (None, "", []):
        return [], []
    if isinstance(valore, str):
        valore = [v for v in valore.split(",") if v != ""]
    if not isinstance(valore, list) or len(valore) > 64:
        raise Rifiuto("troppi canali: al massimo 64")
    nome_di = {c["bit"]: c["nome"] for c in noti}
    bit = []
    for v in valore:
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise Rifiuto("un canale non è scritto come numero")
        if n not in nome_di:
            raise Rifiuto("un canale chiesto non esiste più nel TAK Server: ricarica la pagina")
        if n not in bit:
            bit.append(n)
    return bit, [nome_di[n] for n in bit]


class Archivio:
    """Gli interventi salvati: per ognuno un file piccolo con i dati di chi l'ha salvato (<id>.json) e uno con le
    posizioni e le chat (<id>.dati.json.gz)."""

    def __init__(self, cartella: str):
        self.cartella = cartella

    def _file(self, ident: str, dati: bool = False) -> str:
        if not RE_ID.match(ident or ""):
            raise Rifiuto("intervento non trovato", 404)
        return os.path.join(self.cartella, ident + (".dati.json.gz" if dati else ".json"))

    def elenco(self) -> List[dict]:
        fuori = []
        try:
            nomi = os.listdir(self.cartella)
        except OSError:
            return []
        for nome in nomi:
            if not (nome.endswith(".json") and RE_ID.match(nome[:-5])):
                continue
            try:
                with open(os.path.join(self.cartella, nome), encoding="utf-8") as f:
                    fuori.append(json.load(f))
            except (OSError, ValueError):
                continue
        return sorted(fuori, key=lambda x: x.get("da", 0), reverse=True)

    def leggi(self, ident: str) -> dict:
        try:
            with open(self._file(ident), encoding="utf-8") as f:
                scheda = json.load(f)
            with gzip.open(self._file(ident, True), "rt", encoding="utf-8") as f:
                dati = json.load(f)
        except (OSError, ValueError, EOFError):
            raise Rifiuto("intervento non trovato", 404)
        dati["salvato"] = scheda
        return dati

    def _scrivi(self, percorso: str, contenuto: bytes) -> None:
        provvisorio = f"{percorso}.{secrets.token_hex(4)}.tmp"
        with open(provvisorio, "wb") as f:
            f.write(contenuto)
            f.flush()
            os.fsync(f.fileno())
        os.replace(provvisorio, percorso)

    def salva(self, dati: dict, nome: str, note: str, segnalibri: List[dict], nomi_canali: List[str], chi: str,
              adesso: Optional[float] = None) -> dict:
        os.makedirs(self.cartella, exist_ok=True)
        if len(self.elenco()) >= MASSIMO_SALVATI:
            raise Rifiuto(f"ci sono già {MASSIMO_SALVATI} interventi salvati: cancellane qualcuno")
        adesso = time.time() if adesso is None else adesso
        ident = time.strftime("%Y%m%d-%H%M", time.gmtime(dati["da"])) + "-" + secrets.token_hex(4)
        scheda = {"id": ident, "nome": nome, "note": note, "da": dati["da"], "a": dati["a"], "canali": nomi_canali,
                  "segnalibri": segnalibri, "salvato_da": chi, "salvato_il": int(adesso), "conti": dati["conti"],
                  "troncato": bool(dati.get("troncato"))}
        self._scrivi(self._file(ident, True), gzip.compress(json.dumps(dati, separators=(",", ":")).encode("utf-8")))
        self._scrivi(self._file(ident), json.dumps(scheda, ensure_ascii=False, indent=1).encode("utf-8"))
        return scheda

    def cambia(self, ident: str, nome, note, segnalibri) -> dict:
        try:
            with open(self._file(ident), encoding="utf-8") as f:
                scheda = json.load(f)
        except (OSError, ValueError):
            raise Rifiuto("intervento non trovato", 404)
        if nome is not None:
            scheda["nome"] = _testo(nome, 120, "nome", True)
        if note is not None:
            scheda["note"] = _testo(note, 5000, "note")
        if segnalibri is not None:
            scheda["segnalibri"] = segnalibri_puliti(segnalibri)
        self._scrivi(self._file(ident), json.dumps(scheda, ensure_ascii=False, indent=1).encode("utf-8"))
        return scheda

    def cancella(self, ident: str) -> None:
        scheda, dati = self._file(ident), self._file(ident, True)
        if not os.path.exists(scheda):
            raise Rifiuto("intervento non trovato", 404)
        for percorso in (scheda, dati):
            try:
                os.remove(percorso)
            except FileNotFoundError:
                pass


# --- esportare -------------------------------------------------------------------------------------------------
def _quando(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def kmz(dati: dict, titolo: str) -> bytes:
    """Un file che Google Earth e ATAK aprono: una traccia con gli orari per ognuno, gli oggetti (con la loro forma, se
    sono zone, linee o cerchi), le chat con posizione."""
    r = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">', "<Document>",
         f"<name>{xml(titolo)}</name>",
         f"<description>Dal {_quando(dati['da'])} al {_quando(dati['a'])} (ora universale). Fatto da takit, Revisione.</description>",
         "<Folder><name>Tracce</name>"]
    for tr in dati.get("tracce", []):
        r.append(f"<Placemark><name>{xml(tr['nome'])}</name><description>{xml(tr['uid'])}</description><gx:Track>")
        r.append("<altitudeMode>clampToGround</altitudeMode>")
        r.extend(f"<when>{_quando(p[0])}</when>" for p in tr["punti"])
        r.extend(f"<gx:coord>{p[2]} {p[1]} {p[3] if p[3] is not None else 0}</gx:coord>" for p in tr["punti"])
        r.append("</gx:Track></Placemark>")
    r.append("</Folder><Folder><name>Oggetti sulla mappa</name>")
    for o in dati.get("oggetti", []):
        testa = f"<Placemark><name>{xml(o['nome'])}</name><TimeStamp><when>{_quando(o['t'])}</when></TimeStamp>"
        f = o.get("forma")
        if not f:
            r.append(f"{testa}<Point><coordinates>{o['lon']},{o['lat']},0</coordinates></Point></Placemark>")
            continue
        vertici = contorno(o)
        colore = f.get("colore", "#ffc02e")                       # nel KML i colori si scrivono aabbggrr
        stile = (f"<Style><LineStyle><color>ff{colore[5:7]}{colore[3:5]}{colore[1:3]}</color><width>3</width></LineStyle>"
                 f"<PolyStyle><color>33{colore[5:7]}{colore[3:5]}{colore[1:3]}</color></PolyStyle></Style>")
        if f["tipo"] == "linea":
            giro = " ".join(f"{lo},{la},0" for la, lo in vertici)
            r.append(f"{testa}{stile}<LineString><tessellate>1</tessellate><coordinates>{giro}</coordinates></LineString></Placemark>")
        else:
            giro = " ".join(f"{lo},{la},0" for la, lo in vertici + vertici[:1])
            r.append(f"{testa}{stile}<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>{giro}"
                     f"</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>")
    r.append("</Folder><Folder><name>Chat</name>")
    for c in dati.get("chat", []):
        if "lat" not in c:
            continue
        r.append(f"<Placemark><name>{xml(c['da'])}</name><description>{xml(c['testo'])}</description>"
                 f"<TimeStamp><when>{_quando(c['t'])}</when></TimeStamp>"
                 f"<Point><coordinates>{c['lon']},{c['lat']},0</coordinates></Point></Placemark>")
    r.append("</Folder></Document></kml>")
    fuori = io.BytesIO()
    with zipfile.ZipFile(fuori, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", "\n".join(r))
    return fuori.getvalue()


# --- la pagina e le sue domande --------------------------------------------------------------------------------
class Pagina(BaseHTTPRequestHandler):
    server_version = "takit-revisione"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    impostazioni: Impostazioni = None            # li mette avvia()
    archivio: Archivio = None

    def log_message(self, formato, *argomenti):   # una riga per richiesta, senza indirizzi delle persone
        sys.stderr.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), formato % argomenti))

    def _rispondi(self, codice: int, corpo: bytes, tipo: str, in_piu: Optional[dict] = None) -> None:
        self.send_response(codice)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Content-Security-Policy", REGOLE_DELLA_PAGINA)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (in_piu or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corpo)

    def _json(self, cosa, codice: int = 200) -> None:
        corpo = json.dumps(cosa, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        in_piu = {}
        if len(corpo) > 4096 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            corpo, in_piu = gzip.compress(corpo, 5), {"Content-Encoding": "gzip"}
        self._rispondi(codice, corpo, "application/json; charset=utf-8", in_piu)

    def _chi(self) -> str:
        nome = (self.headers.get("X-Authentik-Username") or "").strip()
        return nome[:80] if re.match(r"^[A-Za-z0-9._@+-]{1,80}$", nome) else "sconosciuto"

    def _corpo(self) -> dict:
        try:
            lungo = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise Rifiuto("richiesta non valida")
        if lungo <= 0 or lungo > MASSIMO_CORPO:
            raise Rifiuto("richiesta vuota o troppo grande")
        try:
            d = json.loads(self.rfile.read(lungo).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise Rifiuto("richiesta non valida")
        if not isinstance(d, dict):
            raise Rifiuto("richiesta non valida")
        return d

    def _dalla_pagina(self) -> None:
        """Chi cambia qualcosa deve essere la nostra pagina: un'altra pagina aperta nello stesso browser non puo'
        aggiungere questa intestazione a una richiesta verso di noi, ne' avere la nostra origine."""
        if self.headers.get("X-Takit-Revisione") != "1":
            raise Rifiuto("richiesta non arrivata dalla pagina della revisione", 403)
        origine = self.headers.get("Origin")
        if origine and urlsplit(origine).netloc.lower() != (self.headers.get("Host") or "").lower():
            raise Rifiuto("richiesta arrivata da un'altra pagina", 403)

    def _finestra(self, da, a, bit_chiesti) -> Tuple[dict, List[str]]:
        da, a = finestra_pulita(da, a)
        if not UNA_ALLA_VOLTA.acquire(timeout=20):
            raise Rifiuto("il database è già impegnato con altre due richieste: riprova tra poco", 503)
        try:
            with self.impostazioni.collegati() as db:
                bit, nomi = bit_puliti(bit_chiesti, canali(db))
                return leggi_finestra(db, da, a, bit), nomi
        finally:
            UNA_ALLA_VOLTA.release()

    def _servi(self) -> None:
        indirizzo = urlsplit(self.path)
        percorso, domande = indirizzo.path, {k: v[-1] for k, v in parse_qs(indirizzo.query).items()}
        metodo = "GET" if self.command == "HEAD" else self.command
        if metodo == "GET" and percorso in FILE_DELLA_PAGINA:
            nome, tipo = FILE_DELLA_PAGINA[percorso]
            with open(os.path.join(QUI, nome), "rb") as f:
                return self._rispondi(200, f.read(), tipo)
        if metodo == "GET" and percorso == "/api/salute":
            return self._json({"versione": VERSIONE})
        if metodo == "GET" and percorso == "/api/stato":
            # fuso_del_tak: dalla 1.1.1 sempre 0 (gli orari sono istanti); resta perche' fa parte del patto con lo stack
            stato = {"versione": VERSIONE, "database": False, "salvati": len(self.archivio.elenco()),
                     "fuso_del_tak": 0, "massimo_ore": MASSIMO_ORE}
            try:
                with self.impostazioni.collegati() as db:
                    stato.update(database=True, canali=canali(db), **estremi(db))
            except pg.ErroreDatabase as e:
                stato["motivo"] = str(e)[:300]
            return self._json(stato)
        if metodo == "GET" and percorso == "/api/finestra":
            dati, nomi = self._finestra(domande.get("da"), domande.get("a"), domande.get("canali"))
            dati["canali"] = nomi
            return self._json(dati)
        if metodo == "GET" and percorso == "/api/finestra.kmz":
            dati, _ = self._finestra(domande.get("da"), domande.get("a"), domande.get("canali"))
            nome = "revisione-" + time.strftime("%Y%m%d-%H%M", time.gmtime(dati["da"])) + ".kmz"
            return self._rispondi(200, kmz(dati, "Revisione"), "application/vnd.google-earth.kmz",
                                  {"Content-Disposition": f'attachment; filename="{nome}"'})
        if metodo == "POST" and percorso == "/api/verbale":
            # Il verbale in PDF e, nella stessa risposta, le sue pagine per l'anteprima: la pagina mostra queste e,
            # se si preme "Scarica", salva proprio quel PDF. Di un intervento salvato si usa la copia salvata.
            self._dalla_pagina()
            c = self._corpo()
            ident = c.get("intervento")
            if ident not in (None, ""):
                if not isinstance(ident, str):
                    raise Rifiuto("intervento non trovato", 404)
                dati = self.archivio.leggi(ident)
                scheda = dati.pop("salvato", None) or {}
                nomi = scheda.get("canali") or dati.get("canali") or []
                segni = segnalibri_puliti(c["segnalibri"]) if "segnalibri" in c else scheda.get("segnalibri") or []
            else:
                dati, nomi = self._finestra(c.get("da"), c.get("a"), c.get("canali"))
                scheda, segni = None, segnalibri_puliti(c.get("segnalibri"))
            fatto = verbale.verbale(dati, scheda=scheda, segnalibri=segni, canali=nomi, chi=self._chi(),
                                    versione=VERSIONE, contorno=contorno)
            risposta = fatto.anteprima()
            risposta["pdf"] = base64.b64encode(fatto.pdf).decode("ascii")
            return self._json(risposta)
        if percorso == "/api/interventi":
            if metodo == "GET":
                return self._json({"interventi": self.archivio.elenco()})
            if metodo == "POST":
                self._dalla_pagina()
                c = self._corpo()
                nome = _testo(c.get("nome"), 120, "nome", True)
                note = _testo(c.get("note"), 5000, "note")
                segni = segnalibri_puliti(c.get("segnalibri"))
                dati, nomi = self._finestra(c.get("da"), c.get("a"), c.get("canali"))
                if not dati["tracce"] and not dati["chat"] and not dati["oggetti"]:
                    raise Rifiuto("in questa finestra il TAK Server non ha né posizioni né chat: non c'è niente da salvare")
                dati["canali"] = nomi
                return self._json(self.archivio.salva(dati, nome, note, segni, nomi, self._chi()), 201)
        if percorso.startswith("/api/interventi/"):
            resto = percorso[len("/api/interventi/"):]
            if metodo == "GET" and resto.endswith(".kmz"):
                dati = self.archivio.leggi(resto[:-4])
                return self._rispondi(200, kmz(dati, dati["salvato"].get("nome") or "Revisione"),
                                      "application/vnd.google-earth.kmz",
                                      {"Content-Disposition": f'attachment; filename="revisione-{resto[:-4]}.kmz"'})
            if metodo == "GET":
                return self._json(self.archivio.leggi(resto))
            if metodo == "PUT":
                self._dalla_pagina()
                c = self._corpo()
                return self._json(self.archivio.cambia(resto, c.get("nome"), c.get("note"), c.get("segnalibri")))
            if metodo == "DELETE":
                self._dalla_pagina()
                self.archivio.cancella(resto)
                return self._json({"cancellato": resto})
        raise Rifiuto("non trovato", 404)

    def _gestisci(self) -> None:
        try:
            self._servi()
        except Rifiuto as e:
            self.close_connection = True          # il corpo della richiesta puo' non essere stato letto
            self._json({"errore": str(e)}, e.codice)
        except pg.ErroreDatabase as e:
            self.close_connection = True
            self._json({"errore": "il database del TAK Server non ha risposto: " + str(e)[:300]}, 502)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001  (una richiesta che va male non deve fermare la pagina)
            sys.stderr.write(f"errore non previsto: {type(e).__name__}: {e}\n")
            try:
                self._json({"errore": "errore non previsto nella pagina della revisione: guarda il registro del modulo"}, 500)
            except OSError:
                pass

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = _gestisci


def avvia(impostazioni: Impostazioni, indirizzo: str = "0.0.0.0") -> ThreadingHTTPServer:
    gestore = type("PaginaDiQuestoServer", (Pagina,), {"impostazioni": impostazioni,
                                                       "archivio": Archivio(impostazioni.interventi)})
    ThreadingHTTPServer.daemon_threads = True
    return ThreadingHTTPServer((indirizzo, impostazioni.porta), gestore)


def main() -> int:
    imp = Impostazioni()
    if not imp.db_password:
        print("manca REVISIONE_DB_PASSWORD: questo programma lo accende lo stack", file=sys.stderr)
        return 2
    server = avvia(imp)

    def basta(*_):                                 # "docker stop": si esce subito, non dopo dieci secondi
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, basta)
    print(f"takit-revisione {VERSIONE}: in ascolto sulla porta {imp.porta}", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
