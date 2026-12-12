"""Il verbale della revisione: un PDF fatto qui, con la sola libreria di Python, e la sua anteprima per la pagina.

Come e' fatto
  - Si impagina una volta sola (Impaginatore): ogni pagina e' un elenco di "cose" da disegnare, in punti tipografici
    (1/72 di pollice) dall'angolo in alto a sinistra di un foglio A4. Dallo stesso elenco escono il PDF (pdf()) e
    l'anteprima che la pagina disegna in SVG (pagina.js): quello che si guarda prima e' quello che si scarica.
  - Il carattere e' Atkinson Hyperlegible Next, quello dello stack, nei due file TrueType qui accanto, presi senza
    cambiarli da github.com/googlefonts/atkinson-hyperlegible-next (commit 7925f50, lo stesso dei file dello stack).
    Il PDF li contiene interi (64 e 68 KB): si legge e si stampa uguale dappertutto, anche senza internet. Licenza
    SIL Open Font License 1.1, nel file OFL-AtkinsonHyperlegibleNext.txt. Un carattere che i file non hanno (un'emoji,
    un alfabeto non latino) diventa "?", nel PDF e nell'anteprima.
  - Gli orari sono in ora italiana: con i dati dei fusi del sistema se ci sono, se no con la regola europea dell'ora
    legale (dall'ultima domenica di marzo all'ultima di ottobre).
  - I calcoli su chi c'era (colori, chilometri, tratti senza posizioni) sono quelli della pagina (mostra() in
    pagina.js), fatti allo stesso modo: il verbale dice quello che la pagina mostra.
  - Quello che arriva dal TAK Server (nomi, chat) resta solo testo: nel PDF diventa codici dei glifi, nella pagina
    textContent.

Le cose da disegnare (liste corte, per tenere piccolo il JSON dell'anteprima):
  ["T", x, y, corpo, grassetto, colore, testo, larghezza, alone]   un testo su una riga; (x, y) e' l'inizio della linea
                                                                   di base; grassetto 0 o 1; alone: bordo bianco
                                                                   attorno alle lettere, in punti (0: niente)
  ["R", x, y, larga, alta, riempimento, bordo, spessore]           un rettangolo; i colori sono "#rrggbb" o None
  ["P", [x0, y0, x1, y1, ...], bordo, spessore, chiusa, riempimento, opacita]   una spezzata, o un poligono se chiusa
  ["C", x, y, raggio, riempimento, bordo, spessore]                un cerchio
  ["G", x, y, larga, alta, [cose]]                                 cose che si vedono solo dentro il rettangolo
"""
import calendar
import hashlib
import math
import os
import struct
import time
import unicodedata
import zlib
from typing import Callable, Dict, List, Optional, Sequence, Tuple

QUI = os.path.dirname(os.path.abspath(__file__))
FILE_DEI_CARATTERI = ("AtkinsonHyperlegibleNext-Regular.ttf", "AtkinsonHyperlegibleNext-Bold.ttf")

LARGO, ALTO = 595.28, 841.89                      # un foglio A4, in punti
SINISTRA = DESTRA = 50.0                          # i margini
SOPRA, SOTTO = 46.0, 62.0
UTILE = LARGO - SINISTRA - DESTRA                 # la larghezza del testo
FONDO = ALTO - SOTTO                              # dove finisce lo spazio per il testo

# I colori sulla carta: quelli del marchio takit, scuriti dove servono per leggere su bianco
TESTO, TENUE, FILO, FASCIA, FONDO_SCHIZZO = "#14181D", "#55606B", "#D5DBE1", "#EEF1F4", "#F5F7F9"
SEGNALE, AVVISO, OGGETTO, BIANCO = "#FF7A1A", "#A14B00", "#E0A800", "#FFFFFF"
# Le persone: gli stessi colori della pagina (COLORI in pagina.js), nello stesso ordine, scuriti per la carta bianca
COLORI = ["#1D6FB8", "#2E8540", "#B4307E", "#6B46C1", "#138A80", "#9A7B00", "#C2410C", "#3B5BDB", "#8B5E34",
          "#6B7F12", "#4B6475", "#BE123C"]
BUCO = 180                    # come in pagina.js: secondi senza posizioni oltre i quali uno "non c'e'", il minimo
MASSIMO_CHAT = 3000           # i messaggi che entrano nel verbale: oltre, i primi (gli altri restano nella pagina e nel KMZ)
MASSIMO_OGGETTI = 1000
MASSIMO_NOMI_NELLO_SCHIZZO = 20

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
        "novembre", "dicembre"]


# --- l'ora italiana --------------------------------------------------------------------------------------------
try:
    from zoneinfo import ZoneInfo
    _ROMA = ZoneInfo("Europe/Rome")
except Exception:  # noqa: BLE001  (un sistema senza i dati dei fusi: si usa la regola europea qui sotto)
    _ROMA = None


def _ora_legale(anno: int) -> Tuple[int, int]:
    """Quando comincia e quando finisce l'ora legale nell'Unione Europea (regola in vigore dal 1996): l'ultima
    domenica di marzo e l'ultima di ottobre, all'una di notte in ora universale."""
    def ultima_domenica(mese: int) -> int:
        ultimo = calendar.monthrange(anno, mese)[1]
        giorno = ultimo - (calendar.weekday(anno, mese, ultimo) + 1) % 7
        return calendar.timegm((anno, mese, giorno, 1, 0, 0))
    return ultima_domenica(3), ultima_domenica(10)


def scarto_regola_europea(t: float) -> int:
    """I secondi da aggiungere all'ora universale per avere l'ora italiana, con la regola europea."""
    inizio, fine = _ora_legale(time.gmtime(t).tm_year)
    return 7200 if inizio <= t < fine else 3600


def scarto_italiano(t: float) -> int:
    if _ROMA is not None:
        import datetime
        return int(datetime.datetime.fromtimestamp(t, _ROMA).utcoffset().total_seconds())
    return scarto_regola_europea(t)


def in_italia(t: float) -> time.struct_time:
    return time.gmtime(t + scarto_italiano(t))


def ora(t: float) -> str:
    return time.strftime("%H:%M:%S", in_italia(t))


def ora_breve(t: float) -> str:
    return time.strftime("%H:%M", in_italia(t))


def data(t: float) -> str:
    return time.strftime("%d/%m/%Y", in_italia(t))


def giorno_e_mese(t: float) -> str:
    return time.strftime("%d/%m", in_italia(t))


def data_lunga(t: float, con_il_giorno: bool = True) -> str:
    q = in_italia(t)
    testo = f"{q.tm_mday} {MESI[q.tm_mon - 1]} {q.tm_year}"
    return f"{GIORNI[q.tm_wday]} {testo}" if con_il_giorno else testo


def data_per_il_pdf(t: float) -> str:
    s = scarto_italiano(t)
    return time.strftime("D:%Y%m%d%H%M%S", time.gmtime(t + s)) + "%s%02d'%02d'" % ("+" if s >= 0 else "-", abs(s) // 3600,
                                                                                   abs(s) % 3600 // 60)


def numero(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def quanti(n: int, uno: str, tanti: str) -> str:
    return f"{numero(n)} {uno if n == 1 else tanti}"


def durata(secondi: float) -> str:
    ore, minuti = divmod(int(round(secondi / 60)), 60)
    parti = ([quanti(ore, "ora", "ore")] if ore else []) + ([quanti(minuti, "minuto", "minuti")] if minuti else [])
    return " e ".join(parti) or "meno di un minuto"


# --- il carattere ----------------------------------------------------------------------------------------------
class Carattere:
    """Un carattere TrueType letto dal suo file: le misure per impaginare e quello che serve al PDF."""

    def __init__(self, percorso: str):
        with open(percorso, "rb") as f:
            self.dati = d = f.read()
        if d[:4] not in (b"\x00\x01\x00\x00", b"true"):
            raise ValueError(f"{percorso}: non e' un carattere TrueType")
        self.tabelle: Dict[str, Tuple[int, int]] = {}
        for i in range(struct.unpack(">H", d[4:6])[0]):
            tag, _somma, inizio, lungo = struct.unpack(">4sIII", d[12 + 16 * i:28 + 16 * i])
            self.tabelle[tag.decode("latin-1")] = (inizio, lungo)
        head, hhea, maxp = self._tabella("head"), self._tabella("hhea"), self._tabella("maxp")
        hmtx, os2, post = self._tabella("hmtx"), self._tabella("OS/2"), self._tabella("post")
        self.unita = struct.unpack(">H", head[18:20])[0]
        in_millesimi = lambda v: int(round(v * 1000 / self.unita))      # noqa: E731
        self.riquadro = [in_millesimi(v) for v in struct.unpack(">hhhh", head[36:44])]
        self.ascesa, self.discesa = (in_millesimi(v) for v in struct.unpack(">hh", hhea[4:8]))
        quante = struct.unpack(">H", hhea[34:36])[0]
        self.glifi = struct.unpack(">H", maxp[4:6])[0]
        avanzi = [struct.unpack(">H", hmtx[4 * i:4 * i + 2])[0] for i in range(quante)]
        avanzi += [avanzi[-1]] * max(0, self.glifi - quante)
        self.larghezze = [in_millesimi(a) for a in avanzi]               # in millesimi del corpo, come nel PDF
        self.peso = struct.unpack(">H", os2[4:6])[0]
        self.maiuscole = (in_millesimi(struct.unpack(">h", os2[88:90])[0])
                          if struct.unpack(">H", os2[0:2])[0] >= 2 and len(os2) >= 90 else self.ascesa)
        self.inclinazione = struct.unpack(">i", post[4:8])[0] / 65536
        self.nome = self._nome() or os.path.splitext(os.path.basename(percorso))[0]
        self.mappa = self._mappa()
        self.domanda = self.mappa.get(ord("?"), 0)

    def _tabella(self, nome: str) -> bytes:
        if nome not in self.tabelle:
            raise ValueError(f"nel carattere manca la tabella {nome}")
        inizio, lungo = self.tabelle[nome]
        return self.dati[inizio:inizio + lungo]

    def _nome(self) -> str:
        """Il nome PostScript (voce 6 della tabella name)."""
        t = self._tabella("name")
        _formato, quanti_nomi, dove = struct.unpack(">HHH", t[:6])
        for i in range(quanti_nomi):
            piattaforma, _cod, _lingua, voce, lungo, inizio = struct.unpack(">HHHHHH", t[6 + 12 * i:18 + 12 * i])
            if voce == 6:
                grezzo = t[dove + inizio:dove + inizio + lungo]
                nome = grezzo.decode("utf-16-be" if piattaforma in (0, 3) else "latin-1", "replace")
                nome = "".join(c for c in nome if c.isascii() and (c.isalnum() or c == "-"))
                if nome:
                    return nome[:63]
        return ""

    def _mappa(self) -> Dict[int, int]:
        """Da carattere Unicode a glifo (tabella cmap: formato 12 se c'e', se no il 4)."""
        t = self._tabella("cmap")
        sottotabelle = {}
        for i in range(struct.unpack(">H", t[2:4])[0]):
            piattaforma, codifica, dove = struct.unpack(">HHI", t[4 + 8 * i:12 + 8 * i])
            sottotabelle[(piattaforma, codifica)] = dove
        for chiave in ((3, 10), (0, 6), (0, 4), (3, 1), (0, 3)):
            if chiave not in sottotabelle:
                continue
            o = sottotabelle[chiave]
            formato = struct.unpack(">H", t[o:o + 2])[0]
            if formato == 12:
                return self._formato_12(t, o)
            if formato == 4:
                return self._formato_4(t, o)
        raise ValueError("il carattere non ha una tabella cmap che si sappia leggere")

    @staticmethod
    def _formato_4(t: bytes, o: int) -> Dict[int, int]:
        segmenti = struct.unpack(">H", t[o + 6:o + 8])[0] // 2
        fine = struct.unpack(f">{segmenti}H", t[o + 14:o + 14 + 2 * segmenti])
        inizio = struct.unpack(f">{segmenti}H", t[o + 16 + 2 * segmenti:o + 16 + 4 * segmenti])
        delta = struct.unpack(f">{segmenti}h", t[o + 16 + 4 * segmenti:o + 16 + 6 * segmenti])
        dove_spostamenti = o + 16 + 6 * segmenti
        spostamenti = struct.unpack(f">{segmenti}H", t[dove_spostamenti:dove_spostamenti + 2 * segmenti])
        mappa = {}
        for i in range(segmenti):
            for c in range(inizio[i], fine[i] + 1):
                if c == 0xFFFF:
                    continue
                if spostamenti[i] == 0:
                    g = (c + delta[i]) & 0xFFFF
                else:
                    p = dove_spostamenti + 2 * i + spostamenti[i] + 2 * (c - inizio[i])
                    g = struct.unpack(">H", t[p:p + 2])[0]
                    if g:
                        g = (g + delta[i]) & 0xFFFF
                if g:
                    mappa[c] = g
        return mappa

    @staticmethod
    def _formato_12(t: bytes, o: int) -> Dict[int, int]:
        gruppi = struct.unpack(">I", t[o + 12:o + 16])[0]
        mappa = {}
        for i in range(gruppi):
            primo, ultimo, glifo = struct.unpack(">III", t[o + 16 + 12 * i:o + 28 + 12 * i])
            for c in range(primo, min(ultimo, 0x10FFFF) + 1):
                mappa[c] = glifo + c - primo
        return mappa

    def glifo(self, c: str) -> int:
        return self.mappa.get(ord(c), self.domanda)

    def larghezza(self, testo: str, corpo: float) -> float:
        return sum(self.larghezze[self.glifo(c)] for c in testo) * corpo / 1000

    def pulito(self, testo: str) -> str:
        """Il testo come lo si puo' scrivere con questo carattere: lettere accentate in forma composta, niente caratteri
        di controllo, spazi di ogni tipo come spazi normali, "?" al posto di quello che il carattere non ha."""
        fuori, sostituito = [], False
        for c in unicodedata.normalize("NFC", testo or ""):
            n, prima = ord(c), sostituito
            sostituito = False
            if c in "\n\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}":
                fuori.append("\n")
            elif c in "\t\r\v\f" or unicodedata.category(c) == "Zs":
                fuori.append(" ")
            elif n < 32 or 0x7F <= n < 0xA0:
                continue
            elif n in self.mappa:
                fuori.append(c)
            elif unicodedata.category(c) in ("Mn", "Me", "Cf"):   # segni che si appoggiano, caratteri invisibili
                sostituito = prima
            else:                                                 # un'emoji fatta di piu' pezzi diventa un "?" solo
                if not prima:
                    fuori.append("?")
                sostituito = True
        return "".join(fuori)


_CARATTERI: Optional[Tuple[Carattere, Carattere]] = None


def caratteri() -> Tuple[Carattere, Carattere]:
    """Il carattere normale e il grassetto, letti una volta sola."""
    global _CARATTERI
    if _CARATTERI is None:
        _CARATTERI = tuple(Carattere(os.path.join(QUI, nome)) for nome in FILE_DEI_CARATTERI)
    return _CARATTERI


# --- impaginare ------------------------------------------------------------------------------------------------
def _r(v: float) -> float:
    return round(v, 2)


class Cella:
    """Il contenuto di una casella di una tabella: uno o piu' pezzi di testo, uno sotto l'altro, ognuno con il suo
    stile ("" normale, "forte" grassetto, "tenue" piu' piccolo e grigio), e un quadratino colorato davanti."""
    STILI = {"": (9.5, 0, TESTO), "forte": (9.5, 1, TESTO), "tenue": (8.3, 0, TENUE), "testata": (8.5, 1, TENUE)}

    def __init__(self, *pezzi, macchia: Optional[str] = None):
        self.pezzi = [p if isinstance(p, tuple) else (p, "") for p in pezzi if p not in (None, "") and
                      (not isinstance(p, tuple) or p[0])]
        self.macchia = macchia


class Impaginatore:
    """Mette testi, tabelle e disegni sulle pagine, una dopo l'altra, andando a pagina nuova quando serve."""
    MARGINE_CELLA_X, MARGINE_CELLA_Y, INTERLINEA_CELLA = 5.0, 4.0, 1.32

    def __init__(self, car: Tuple[Carattere, Carattere]):
        self.car = car
        self.pagine: List[list] = []
        self.cose: list = []
        self.y = SOPRA
        self.nuova_pagina()

    def nuova_pagina(self) -> None:
        self.cose = []
        self.pagine.append(self.cose)
        self.y = SOPRA

    def resta(self) -> float:
        return FONDO - self.y

    def serve(self, alto: float) -> None:
        """Se qui non ci stanno `alto` punti, si va a pagina nuova (a meno di essere gia' in cima)."""
        if alto > self.resta() and self.y > SOPRA + 0.5:
            self.nuova_pagina()

    def testo(self, x: float, y: float, testo: str, corpo: float, grassetto: int = 0, colore: str = TESTO,
              alone: float = 0, dove: Optional[list] = None) -> float:
        """Un testo su una riga, con la linea di base in y. Restituisce quanto e' largo."""
        car = self.car[grassetto]
        testo = " ".join(car.pulito(testo).split())
        if not testo:
            return 0.0
        largo = car.larghezza(testo, corpo)
        (self.cose if dove is None else dove).append(["T", _r(x), _r(y), corpo, grassetto, colore, testo, _r(largo), alone])
        return largo

    def accorciato(self, testo: str, larga: float, corpo: float, grassetto: int = 0) -> str:
        car = self.car[grassetto]
        testo = " ".join(car.pulito(testo).split())
        if car.larghezza(testo, corpo) <= larga:
            return testo
        while testo and car.larghezza(testo + "…", corpo) > larga:
            testo = testo[:-1]
        return testo.rstrip() + "…"

    def a_capo(self, testo: str, larga: float, corpo: float, grassetto: int = 0) -> List[str]:
        """Il testo diviso in righe larghe al massimo `larga`. Gli a capo del testo restano; una parola piu' lunga di
        una riga (un indirizzo, un codice) si spezza."""
        car = self.car[grassetto]
        spazio = car.larghezza(" ", corpo)
        righe: List[str] = []
        for paragrafo in car.pulito(testo).split("\n"):
            parole = paragrafo.split()
            if not parole:
                righe.append("")
                continue
            riga, largo = "", 0.0
            for parola in parole:
                w = car.larghezza(parola, corpo)
                if riga and largo + spazio + w <= larga:
                    riga, largo = riga + " " + parola, largo + spazio + w
                    continue
                if riga:
                    righe.append(riga)
                while w > larga and len(parola) > 1:
                    somma, k = 0.0, 0
                    for k, c in enumerate(parola):
                        somma += car.larghezze[car.glifo(c)] * corpo / 1000
                        if somma > larga:
                            break
                    k = max(1, k)
                    righe.append(parola[:k])
                    parola = parola[k:]
                    w = car.larghezza(parola, corpo)
                riga, largo = parola, w
            righe.append(riga)
        pulite: List[str] = []                       # niente righe vuote in cima, in fondo o due in fila
        for riga in righe:
            if riga or (pulite and pulite[-1]):
                pulite.append(riga)
        while pulite and not pulite[-1]:
            pulite.pop()
        return pulite

    # --- pezzi del verbale
    def sezione(self, titolo: str, poi: float = 60) -> None:
        """Il titolo di una parte, che non resta da solo in fondo a una pagina: sotto ci devono stare `poi` punti."""
        self.serve(34 + poi)
        if self.y > SOPRA + 0.5:
            self.y += 16
        self.testo(SINISTRA, self.y + 13, titolo, 13, 1)
        self.y += 19
        self.cose.append(["R", SINISTRA, _r(self.y), UTILE, 0.8, FILO, None, 0])
        self.y += 9

    def paragrafo(self, testo: str, corpo: float = 10.5, grassetto: int = 0, colore: str = TESTO,
                  interlinea: float = 1.4, dopo: float = 6) -> None:
        alto = corpo * interlinea
        for riga in self.a_capo(testo, UTILE, corpo, grassetto):
            self.serve(alto)
            if riga:
                self.testo(SINISTRA, self.y + alto * 0.5 + corpo * 0.33, riga, corpo, grassetto, colore)
            self.y += alto
        self.y += dopo

    def _linee(self, cella: Cella, larga: float) -> List[tuple]:
        """Le righe di una casella: (testo, corpo, grassetto, colore, alto)."""
        if cella.macchia:
            larga -= 12
        linee = []
        for testo, stile in cella.pezzi:
            corpo, grassetto, colore = Cella.STILI[stile]
            for riga in self.a_capo(testo, larga, corpo, grassetto):
                linee.append((riga, corpo, grassetto, colore, corpo * self.INTERLINEA_CELLA))
        return linee

    def tabella(self, colonne: Sequence[Tuple[str, float]], righe: Sequence[Sequence[Cella]]) -> None:
        """Una tabella con le righe a capo dentro le caselle. La testata si ripete in cima a ogni pagina; una riga che
        non sta in una pagina intera (un messaggio lunghissimo) continua nella pagina dopo."""
        larghe = [w for _, w in colonne]
        larghe[-1] = UTILE - sum(larghe[:-1])
        xs = [SINISTRA + sum(larghe[:i]) for i in range(len(larghe))]
        mx, my = self.MARGINE_CELLA_X, self.MARGINE_CELLA_Y
        testata = [self._linee(Cella((t, "testata")), w - 2 * mx) for (t, _), w in zip(colonne, larghe)]
        alto_testata = max(sum(l[4] for l in linee) for linee in testata) + 2 * my

        def metti_la_testata():
            self.cose.append(["R", SINISTRA, _r(self.y), UTILE, _r(alto_testata), FASCIA, None, 0])
            for linee, x in zip(testata, xs):
                y = self.y + my
                for riga, corpo, grassetto, colore, alto in linee:
                    self.testo(x + mx, y + alto * 0.5 + corpo * 0.33, riga, corpo, grassetto, colore)
                    y += alto
            self.y += alto_testata

        def metti(celle, quali, da, spazio):
            """Disegna le righe delle caselle dalla `da` in poi, fin dove ci stanno in `spazio` (None: tutte)."""
            fino, piu_alta = [], 0.0
            for linee, i in zip(celle, da):
                somma, j = 0.0, i
                while j < len(linee) and (spazio is None or somma + linee[j][4] <= spazio + 0.01):
                    somma += linee[j][4]
                    j += 1
                fino.append(j)
                piu_alta = max(piu_alta, somma)
            alto = piu_alta + 2 * my
            if any(da) and da[0] >= len(celle[0]):              # il seguito di una riga cominciata nella pagina prima
                corpo, grassetto, colore = Cella.STILI["tenue"]
                self.testo(xs[0] + mx, self.y + my + corpo * self.INTERLINEA_CELLA * 0.5 + corpo * 0.33, "(segue)",
                           corpo, grassetto, colore)
            for cella, linee, i, j, x in zip(quali, celle, da, fino, xs):
                y = self.y + my
                spinta = 12 if cella.macchia else 0
                if cella.macchia and i == 0 and linee:
                    self.cose.append(["R", _r(x + mx), _r(y + (linee[0][4] - 7) / 2), 7, 7, cella.macchia, None, 0])
                for riga, corpo, grassetto, colore, alto_riga in linee[i:j]:
                    self.testo(x + mx + spinta, y + alto_riga * 0.5 + corpo * 0.33, riga, corpo, grassetto, colore)
                    y += alto_riga
            self.cose.append(["R", SINISTRA, _r(self.y + alto - 0.5), UTILE, 0.5, FILO, None, 0])
            self.y += alto
            return fino

        capienza = FONDO - SOPRA - alto_testata
        self.serve(alto_testata + 30)
        metti_la_testata()
        for riga in righe:
            celle = [self._linee(c, w - 2 * mx) for c, w in zip(riga, larghe)]
            da = [0] * len(celle)
            while True:
                alto = max(sum(l[4] for l in linee[i:]) for linee, i in zip(celle, da)) + 2 * my
                if alto <= self.resta():
                    metti(celle, riga, da, None)
                    break
                if alto <= capienza or self.resta() < 4 * 12.5 + 2 * my:
                    self.nuova_pagina()
                    metti_la_testata()
                    if alto <= self.resta():
                        continue
                da = metti(celle, riga, da, self.resta() - 2 * my)
                self.nuova_pagina()
                metti_la_testata()
        self.y += 4

    def fatti(self, voci: Sequence[Tuple[str, str, str]]) -> None:
        """Le voci in cima al verbale: nome a sinistra, valore a destra."""
        for chiave, valore, colore in voci:
            righe = self.a_capo(valore, UTILE - 92, 10)
            alto = max(1, len(righe)) * 14
            self.serve(alto)
            self.testo(SINISTRA, self.y + 10.3, chiave, 8.5, 1, TENUE)
            for i, riga in enumerate(righe):
                self.testo(SINISTRA + 92, self.y + 10.3 + i * 14, riga, 10, 0, colore)
            self.y += alto + 2.5

    def pie_di_pagina(self, testo: str) -> None:
        quante = len(self.pagine)
        for n, cose in enumerate(self.pagine, 1):
            y = ALTO - SOTTO + 30
            cose.append(["R", SINISTRA, _r(y - 13), UTILE, 0.6, FILO, None, 0])
            destra = f"Pagina {n} di {quante}"
            w = self.car[0].larghezza(destra, 8)
            self.testo(LARGO - DESTRA - w, y, destra, 8, 0, TENUE, dove=cose)
            self.testo(SINISTRA, y, self.accorciato(testo, UTILE - w - 24, 8), 8, 0, TENUE, dove=cose)


# --- chi c'era: gli stessi calcoli della pagina ----------------------------------------------------------------
def _distanza(a: Sequence[float], b: Sequence[float]) -> float:
    """In chilometri, tra due posizioni [t, lat, lon, ...] vicine (come distanza() in pagina.js)."""
    r = math.pi / 180
    x = (b[2] - a[2]) * r * math.cos((a[1] + b[1]) * r / 2)
    y = (b[1] - a[1]) * r
    return math.hypot(x, y) * 6371


def tracce_per_la_carta(tracce: Sequence[dict]) -> List[dict]:
    """Le tracce con posizioni, nell'ordine del server, con colore, ritmo, tratti con posizioni e chilometri
    (come mostra() in pagina.js)."""
    fuori = []
    for i, tr in enumerate([t for t in tracce if t.get("punti")]):
        punti = tr["punti"]
        ritmi = sorted(punti[n][0] - punti[n - 1][0] for n in range(1, len(punti)))
        buco = max(BUCO, min(3600, 3 * (ritmi[len(ritmi) >> 1] if ritmi else 0)))
        tratti, km, inizio = [], 0.0, punti[0][0]
        for n in range(1, len(punti)):
            if punti[n][0] - punti[n - 1][0] > buco:
                tratti.append((inizio, punti[n - 1][0]))
                inizio = punti[n][0]
            else:
                d = _distanza(punti[n - 1], punti[n])
                if d < 2:
                    km += d
        tratti.append((inizio, punti[-1][0]))
        fuori.append(dict(tr, colore=COLORI[i % len(COLORI)], buco=buco, tratti=tratti, km=km))
    return fuori


def descrizione_della_forma(f: Optional[dict]) -> str:
    """Come nomeDellaForma() in pagina.js."""
    if not f:
        return "segnaposto"
    if f.get("tipo") == "cerchio":
        return f"cerchio, raggio {numero(int(round(f.get('raggio', 0))))} m"
    quanti_punti = len(f.get("punti") or [])
    return f"zona, {quanti_punti} vertici" if f.get("tipo") == "poligono" else f"linea, {quanti_punti} punti"


# --- lo schizzo dei percorsi -----------------------------------------------------------------------------------
def _mercatore(lat: float, lon: float) -> Tuple[float, float]:
    s = math.sin(math.radians(max(-85.05, min(85.05, lat))))
    return (lon + 180) / 360, 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)


def _lat_di(y: float) -> float:
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))


def per_la_carta(colore: Optional[str]) -> Optional[str]:
    """Il colore di una forma disegnata, scurito se su carta bianca non si vedrebbe (un giallo, un bianco)."""
    if not isinstance(colore, str) or len(colore) != 7 or colore[0] != "#":
        return None
    try:
        r, g, b = (int(colore[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        return None
    chiaro = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
    if chiaro > 0.45:
        k = 0.45 / chiaro
        r, g, b = (int(v * k) for v in (r, g, b))
    return "#%02x%02x%02x" % (r, g, b)


def _sfoltita(punti: List[Tuple[float, float]], passo: float = 0.6) -> List[float]:
    """La spezzata senza i punti che sulla carta cadono a meno di `passo` dal precedente (l'ultimo resta)."""
    if not punti:
        return []
    tenuti = [punti[0]]
    for p in punti[1:-1]:
        if abs(p[0] - tenuti[-1][0]) + abs(p[1] - tenuti[-1][1]) >= passo:
            tenuti.append(p)
    if len(punti) > 1:
        tenuti.append(punti[-1])
    return [_r(v) for p in tenuti for v in p]


def schizzo(imp: Impaginatore, tracce: Sequence[dict], oggetti: Sequence[dict],
            contorno: Optional[Callable[[dict], List[List[float]]]] = None, titolo: Optional[str] = None) -> bool:
    """Le scie, le forme disegnate e gli oggetti, su un riquadro largo come la pagina, nella stessa proiezione della
    mappa della pagina (Mercatore), con il nord in alto, una scala e una legenda. Senza carta di fondo.
    Il titolo va sopra solo se c'e' qualcosa da disegnare, e nella stessa pagina del disegno."""
    # Cosa inquadrare: le squadre a terra e gli oggetti. Un elicottero che arriva da lontano (tipo "a-?-A-...") e le
    # posizioni sbagliate di un GPS (fuori dal 2-98% di quelle di ognuno) restano fuori dal conto: le loro linee escono
    # dal riquadro, e la legenda lo dice.
    def estremi(punti: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
        if len(punti) < 20:
            return punti
        xs, ys = sorted(p[0] for p in punti), sorted(p[1] for p in punti)
        basso, alto = int(round(0.02 * (len(punti) - 1))), int(round(0.98 * (len(punti) - 1)))
        return [(xs[basso], ys[basso]), (xs[alto], ys[alto])]

    a_terra, in_volo = [], []
    for tr in tracce:
        parti = str(tr.get("tipo") or "").split("-")
        (in_volo if len(parti) >= 3 and parti[0] == "a" and parti[2] == "A" else a_terra).extend(
            estremi([_mercatore(p[1], p[2]) for p in tr["punti"]]))
    forme = []
    for o in oggetti:
        a_terra.append(_mercatore(o["lat"], o["lon"]))
        giro: List[List[float]] = []
        if o.get("forma") and contorno is not None:
            try:
                giro = [p for p in contorno(o) if len(p) >= 2]
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                giro = []
            a_terra.extend(_mercatore(p[0], p[1]) for p in giro)
        forme.append((o, giro))
    xy = a_terra or in_volo
    if not xy:
        return False
    x0, x1 = min(p[0] for p in xy), max(p[0] for p in xy)
    y0, y1 = min(p[1] for p in xy), max(p[1] for p in xy)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    metri = 40075016.686 * math.cos(math.radians(_lat_di(cy)))     # metri per unita' di Mercatore, a questa latitudine
    ex, ey = max((x1 - x0) * 1.16, 500 / metri), max((y1 - y0) * 1.16, 300 / metri)
    larga = UTILE
    alta = max(210.0, min(370.0, larga * ey / ex))
    if ex / ey < larga / alta:
        ex = ey * larga / alta
    else:
        ey = ex * alta / larga
    k = larga / ex                                                   # punti della carta per unita' di Mercatore
    esce = any(abs(mx - cx) > ex / 2 or abs(my - cy) > ey / 2
               for tr in tracce for mx, my in (_mercatore(p[1], p[2]) for p in tr["punti"]))
    sotto = 34 + (12 if esce else 0)                                # la legenda, e la riga in piu' se qualcosa esce
    if titolo:
        imp.sezione(titolo, alta + sotto)
    imp.serve(alta + sotto)
    bx, by = SINISTRA, imp.y

    def qui(lat: float, lon: float) -> Tuple[float, float]:
        mx, my = _mercatore(lat, lon)
        return bx + (mx - (cx - ex / 2)) * k, by + (my - (cy - ey / 2)) * k

    dentro: list = []
    nomi: list = []
    # le forme disegnate, sotto a tutto
    for o, giro in forme:
        f = o.get("forma")
        if not f or len(giro) < 2:
            continue
        colore = per_la_carta(f.get("colore")) or AVVISO
        punti = [qui(p[0], p[1]) for p in giro]
        chiusa = f.get("tipo") in ("poligono", "cerchio")
        dentro.append(["P", _sfoltita(punti, 0.4), colore, 1.3, 1 if chiusa else 0, colore if chiusa else None, 0.12])
        if f.get("tipo") == "linea":
            dove = punti[0]
        elif f.get("tipo") == "cerchio":
            dove = (sum(p[0] for p in punti) / len(punti), min(p[1] for p in punti) - 5)
        else:
            dove = (sum(p[0] for p in punti) / len(punti), sum(p[1] for p in punti) / len(punti))
        nomi.append((dove[0], dove[1], o.get("nome") or "", colore, f.get("tipo") != "linea"))
    # le scie: un tratto per ogni pezzo con posizioni vicine nel tempo, come nella pagina
    for tr in tracce:
        pezzi, pezzo, prima = [], [], None
        for p in tr["punti"]:
            if prima is not None and p[0] - prima > tr["buco"]:
                pezzi.append(pezzo)
                pezzo = []
            pezzo.append(qui(p[1], p[2]))
            prima = p[0]
        pezzi.append(pezzo)
        for pezzo in pezzi:
            linea = _sfoltita(pezzo)
            if len(linea) >= 4:
                dentro.append(["P", linea, tr["colore"], 1.5, 0, None, 1])
            elif linea:
                dentro.append(["C", linea[0], linea[1], 1.1, tr["colore"], None, 0])
        (ax, ay), (zx, zy) = qui(tr["punti"][0][1], tr["punti"][0][2]), qui(tr["punti"][-1][1], tr["punti"][-1][2])
        dentro.append(["C", _r(ax), _r(ay), 2.6, BIANCO, tr["colore"], 1.2])
        dentro.append(["C", _r(zx), _r(zy), 3.1, tr["colore"], BIANCO, 1])
        if len(tracce) <= MASSIMO_NOMI_NELLO_SCHIZZO:
            nomi.append((zx + 5, zy + 2.5, tr.get("nome") or "", TESTO, False))
    # gli oggetti che sono un punto solo
    for o, giro in forme:
        if o.get("forma") and len(giro) >= 2:
            continue
        x, y = qui(o["lat"], o["lon"])
        dentro.append(["R", _r(x - 2.8), _r(y - 2.8), 5.6, 5.6, OGGETTO, TESTO, 0.6])
        nomi.append((x + 5, y + 2.5, o.get("nome") or "", TESTO, False))
    # i nomi sopra a tutto, con un alone bianco per leggerli sopra le linee
    for x, y, nome, colore, al_centro in nomi:
        nome = imp.accorciato(nome, 140, 6.8, 1)
        if al_centro:
            x -= imp.car[1].larghezza(nome, 6.8) / 2
        imp.testo(x, y, nome, 6.8, 1, colore, 1.6, dove=dentro)
    imp.cose.append(["R", _r(bx), _r(by), _r(larga), _r(alta), FONDO_SCHIZZO, None, 0])
    imp.cose.append(["G", _r(bx), _r(by), _r(larga), _r(alta), dentro])
    imp.cose.append(["R", _r(bx), _r(by), _r(larga), _r(alta), None, FILO, 0.8])
    # la scala: un valore tondo, circa un quinto della larghezza
    per_punto = metri / k
    scelta = 1
    for e in range(0, 8):
        for m in (1, 2, 5):
            if m * 10 ** e <= larga * 0.2 * per_punto:
                scelta = m * 10 ** e
    lungo = scelta / per_punto
    scritta = (f"{scelta // 1000} km" if scelta >= 1000 else f"{scelta} m")
    sx, sy = bx + 10, by + alta - 14
    largo_scritta = imp.car[1].larghezza(scritta, 7.5)
    imp.cose.append(["R", _r(sx - 5), _r(sy - 5), _r(lungo + largo_scritta + 17), 14, BIANCO, FILO, 0.5])
    imp.cose.append(["R", _r(sx), _r(sy), _r(lungo / 2), 4, TESTO, TESTO, 0.5])
    imp.cose.append(["R", _r(sx + lungo / 2), _r(sy), _r(lungo / 2), 4, BIANCO, TESTO, 0.5])
    imp.testo(sx + lungo + 5, sy + 5.2, scritta, 7.5, 1)
    # il nord
    nx, ny = bx + larga - 17, by + 9
    imp.cose.append(["R", _r(nx - 8), _r(ny - 4), 16, 28, BIANCO, FILO, 0.5])
    imp.cose.append(["P", [_r(nx), _r(ny), _r(nx + 4.5), _r(ny + 11), _r(nx), _r(ny + 8.5), _r(nx - 4.5), _r(ny + 11)],
                     TESTO, 0.5, 1, TESTO, 1])
    imp.testo(nx - imp.car[1].larghezza("N", 8) / 2, ny + 21, "N", 8, 1)
    # la legenda
    imp.y = by + alta + 13
    x = SINISTRA + 3
    imp.cose.append(["C", _r(x), _r(imp.y - 2.8), 2.6, BIANCO, TESTO, 1.2])
    x += 6 + imp.testo(x + 6, imp.y, "prima posizione", 8, 0, TENUE) + 14
    imp.cose.append(["C", _r(x), _r(imp.y - 2.8), 3.1, TESTO, BIANCO, 1])
    x += 6 + imp.testo(x + 6, imp.y, "ultima posizione", 8, 0, TENUE) + 14
    imp.cose.append(["R", _r(x - 2.8), _r(imp.y - 5.6), 5.6, 5.6, OGGETTO, TESTO, 0.6])
    x += 6 + imp.testo(x + 6, imp.y, "oggetto messo sulla mappa", 8, 0, TENUE) + 14
    imp.testo(x, imp.y, "Nord in alto, senza carta di fondo. Colori come in “Chi c'era”.", 8, 0, TENUE)
    imp.y += 12
    if esce:
        imp.testo(SINISTRA, imp.y + 1, "Il riquadro mostra le squadre a terra e gli oggetti: i tratti in volo e le posizioni "
                                       "lontane escono dal disegno.", 8, 0, TENUE)
        imp.y += 12
    return True


# --- il verbale ------------------------------------------------------------------------------------------------
class Verbale:
    def __init__(self, nome: str, titolo: str, pagine: List[list], pdf: bytes):
        self.nome, self.titolo, self.pagine, self.pdf = nome, titolo, pagine, pdf

    def anteprima(self) -> dict:
        """Quello che la pagina disegna: il foglio e le cose di ogni pagina."""
        return {"nome": self.nome, "titolo": self.titolo, "foglio": [LARGO, ALTO], "pagine": self.pagine}


def verbale(dati: dict, *, scheda: Optional[dict] = None, segnalibri: Sequence[dict] = (),
            canali: Sequence[str] = (), chi: str = "", adesso: Optional[float] = None, versione: str = "",
            contorno: Optional[Callable[[dict], List[List[float]]]] = None) -> Verbale:
    """Il verbale di una finestra di tempo (dati come li da' leggi_finestra(), o un intervento salvato con la sua
    scheda). I segnalibri sono quelli che la pagina ha in quel momento."""
    adesso = time.time() if adesso is None else adesso
    imp = Impaginatore(caratteri())
    da, a = int(dati["da"]), int(dati["a"])
    tracce = tracce_per_la_carta(dati.get("tracce") or [])
    oggetti = list(dati.get("oggetti") or [])[:MASSIMO_OGGETTI]
    chat = list(dati.get("chat") or [])
    segni = sorted((g for g in segnalibri if isinstance(g, dict) and isinstance(g.get("t"), (int, float))),
                   key=lambda g: g["t"])
    piu_giorni = data(da) != data(a - 1)

    def orario(t: float) -> str:
        return (giorno_e_mese(t) + " " if piu_giorni else "") + ora(t)

    def orario_breve(t: float) -> str:
        return (giorno_e_mese(t) + " " if piu_giorni else "") + ora_breve(t)

    scheda = scheda or {}
    titolo = " ".join(str(scheda.get("nome") or "").split()) or f"Intervento del {data_lunga(da, False)}"

    # --- in cima
    imp.cose.append(["R", SINISTRA, SOPRA, 30, 4, SEGNALE, None, 0])
    imp.testo(SINISTRA + 38, SOPRA + 5, "VERBALE DELLA REVISIONE DELL'INTERVENTO", 8, 1, TENUE)
    imp.y = SOPRA + 14
    for riga in imp.a_capo(titolo, UTILE, 21, 1)[:3]:
        imp.testo(SINISTRA, imp.y + 21, riga, 21, 1)
        imp.y += 27
    imp.y += 8
    if piu_giorni:
        giorno = f"dal {data_lunga(da)} al {data_lunga(a)}"
        orari = f"dalle {ora_breve(da)} del {giorno_e_mese(da)} alle {ora_breve(a)} del {giorno_e_mese(a)}"
    else:
        giorno = data_lunga(da)
        orari = f"dalle {ora_breve(da)} alle {ora_breve(a)}"
    posizioni = sum(len(tr["punti"]) for tr in tracce)
    voci = [("Giorno", giorno, TESTO),
            ("Orario", f"{orari}, ora italiana ({durata(a - da)})", TESTO),
            ("Canali", ", ".join(canali) or "tutti", TESTO),
            ("Nel verbale", ", ".join([quanti(len(tracce), "nominativo", "nominativi"),
                                       quanti(posizioni, "posizione", "posizioni"),
                                       quanti(len(chat), "messaggio in chat", "messaggi in chat"),
                                       quanti(len(oggetti), "oggetto messo sulla mappa", "oggetti messi sulla mappa")]),
             TESTO)]
    if scheda.get("salvato_il"):
        voci.append(("Salvato", f"da {scheda.get('salvato_da') or 'sconosciuto'} il {data(scheda['salvato_il'])} "
                                f"alle {ora_breve(scheda['salvato_il'])}", TESTO))
    else:
        voci.append(("Salvato", "no: dati letti adesso dal TAK Server, che li cancella dopo i giorni della "
                                "conservazione dei dati", TESTO))
    voci.append(("Fatto", f"il {data(adesso)} alle {ora_breve(adesso)} da {chi or 'sconosciuto'}"
                          + (f", con Revisione {versione}" if versione else ""), TESTO))
    if dati.get("troncato"):
        voci.append(("Attenzione", "in questa finestra c'erano troppi dati e una parte è rimasta fuori: per averli "
                                   "tutti, fai il verbale di una finestra più corta", AVVISO))
    imp.fatti(voci)

    # --- le parti
    note = str(scheda.get("note") or "").strip()
    if note:
        imp.sezione("Note")
        imp.paragrafo(note)
    if tracce or oggetti:
        schizzo(imp, tracce, oggetti, contorno, "Schizzo dei percorsi")

    imp.sezione("Chi c'era")
    if tracce:
        righe = []
        for tr in tracce:
            sotto = " · ".join(x for x in (tr.get("squadra"), tr.get("ruolo"),
                                           quanti(len(tr["punti"]), "posizione", "posizioni")) if x)
            buchi = ", ".join(f"{orario_breve(prima[1])}–{orario_breve(dopo[0])}"
                              for prima, dopo in zip(tr["tratti"], tr["tratti"][1:]))
            righe.append([Cella((tr.get("nome") or tr.get("uid") or "", "forte"), (sotto, "tenue"), macchia=tr["colore"]),
                          Cella(orario(tr["punti"][0][0])), Cella(orario(tr["punti"][-1][0])),
                          Cella(f"{tr['km']:.1f} km".replace(".", ",")), Cella(buchi or "nessuno")])
        tempo = 74 if piu_giorni else 58
        imp.tabella([("Nominativo", 160 if piu_giorni else 172), ("Prima posizione", tempo), ("Ultima posizione", tempo),
                     ("Percorso", 52), ("Senza posizioni", 0)], righe)
    else:
        imp.paragrafo("Nessuna posizione in questa finestra.", 10, colore=TENUE)

    if segni:
        imp.sezione("Momenti segnati")
        imp.tabella([("Ora", 80 if piu_giorni else 62), ("Che cosa succede", 0)],
                    [[Cella(orario(g["t"])), Cella(str(g.get("testo") or "") or ("(senza testo)", "tenue"))]
                     for g in segni])

    if oggetti:
        imp.sezione("Oggetti messi sulla mappa")
        imp.tabella([("Ora", 80 if piu_giorni else 62), ("Nome", 150), ("Che cos'è", 128), ("Dove (lat, lon)", 0)],
                    [[Cella(orario(o["t"])), Cella((o.get("nome") or o.get("uid") or "", "forte")),
                      Cella(descrizione_della_forma(o.get("forma"))), Cella(f"{o['lat']:.5f}, {o['lon']:.5f}")]
                     for o in oggetti])

    imp.sezione("Chat")
    if chat:
        righe = []
        for m in chat[:MASSIMO_CHAT]:
            stanza = m.get("stanza") or ""
            righe.append([Cella(orario(m["t"])),
                          Cella((m.get("da") or "?", "forte"),
                                (f"stanza: {stanza}", "tenue") if stanza and stanza != "All Chat Rooms" else None),
                          Cella(m.get("testo") or "")])
        imp.tabella([("Ora", 80 if piu_giorni else 62), ("Chi", 118), ("Messaggio", 0)], righe)
        if len(chat) > MASSIMO_CHAT:
            imp.paragrafo(f"Qui ci sono i primi {numero(MASSIMO_CHAT)} messaggi su {numero(len(chat))}: tutti gli altri si "
                          "vedono nella pagina della revisione e nel file KMZ.", 9, colore=AVVISO)
    else:
        imp.paragrafo("Nessun messaggio in chat in questa finestra.", 10, colore=TENUE)

    imp.sezione("Come leggere questo verbale", 40)
    imp.paragrafo("Gli orari sono quelli del TAK Server, in ora italiana. Il percorso somma i tratti tra due posizioni "
                  "di fila distanti meno di 2 km: un salto più lungo è un errore del GPS o un'assenza. \"Senza "
                  "posizioni\" elenca i periodi in cui uno non ha mandato la sua posizione per più di tre volte il suo "
                  "ritmo abituale (almeno 3 minuti, al massimo un'ora). Lo schizzo non ha la carta di fondo: i percorsi "
                  "sulla carta si vedono nella pagina della revisione, o aprendo il file KMZ in Google Earth o in ATAK.",
                  8.5, colore=TENUE, interlinea=1.45)

    imp.pie_di_pagina(f"takit · Revisione degli interventi · {titolo} · {data(da)}")
    q = in_italia(da)
    nome = time.strftime("verbale-%Y%m%d-%H%M.pdf", q)
    documento = pdf(imp.pagine, imp.car, titolo=f"Verbale: {titolo}", autore=chi or "takit",
                    soggetto=f"Revisione dell'intervento del {data(da)}, {orari_per_info(da, a)}",
                    creatore=f"takit Revisione {versione}".strip(), quando=adesso)
    return Verbale(nome, titolo, imp.pagine, documento)


def orari_per_info(da: float, a: float) -> str:
    return f"dalle {ora_breve(da)} alle {ora_breve(a)} (ora italiana)"


# --- il PDF ----------------------------------------------------------------------------------------------------
def _n(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _colore(esadecimale: str, tratto: bool = False) -> str:
    r, g, b = (int(esadecimale[i:i + 2], 16) / 255 for i in (1, 3, 5))
    parti = " ".join((f"{v:.3f}".rstrip("0").rstrip(".") or "0") for v in (r, g, b))
    return f"{parti} {'RG' if tratto else 'rg'}"


def _testo_pdf(s: str) -> str:
    """Un testo per le informazioni del documento: UTF-16 con il segno dell'ordine dei byte, in esadecimale."""
    return "<FEFF" + s.encode("utf-16-be").hex().upper() + ">"


def _riempi_e_traccia(percorso: str, riempimento: Optional[str], bordo: Optional[str], spessore: float) -> Optional[str]:
    if riempimento and bordo:
        return f"{_colore(riempimento)} {_colore(bordo, True)} {_n(spessore)} w {percorso} B"
    if riempimento:
        return f"{_colore(riempimento)} {percorso} f"
    if bordo:
        return f"{_colore(bordo, True)} {_n(spessore)} w {percorso} S"
    return None


def _scrivi(cose: list, car: Sequence[Carattere], usati: List[Dict[int, str]], trasparenze: Dict[float, str],
            fuori: List[str]) -> None:
    for c in cose:
        tipo = c[0]
        if tipo == "T":
            _, x, y, corpo, grassetto, colore, testo, _largo, alone = c
            f = car[grassetto]
            codici = []
            for lettera in testo:
                g = f.glifo(lettera)
                usati[grassetto].setdefault(g, lettera)
                codici.append("%04X" % g)
            dove = f"1 0 0 1 {_n(x)} {_n(ALTO - y)} Tm"
            if alone:
                fuori.append(f"q 1 1 1 RG {_n(2 * alone)} w 1 j 1 J BT /F{grassetto + 1} {_n(corpo)} Tf 1 Tr {dove} "
                             f"<{''.join(codici)}> Tj ET Q")
            fuori.append(f"BT /F{grassetto + 1} {_n(corpo)} Tf 0 Tr {_colore(colore)} {dove} <{''.join(codici)}> Tj ET")
        elif tipo == "R":
            _, x, y, w, h, riempimento, bordo, spessore = c
            if w > 0 and h > 0:
                comando = _riempi_e_traccia(f"{_n(x)} {_n(ALTO - y - h)} {_n(w)} {_n(h)} re", riempimento, bordo, spessore)
                if comando:
                    fuori.append(comando)
        elif tipo == "P":
            _, punti, bordo, spessore, chiusa, riempimento, opacita = c
            if len(punti) < 4:
                continue
            via = [f"{_n(punti[0])} {_n(ALTO - punti[1])} m"]
            via += [f"{_n(punti[i])} {_n(ALTO - punti[i + 1])} l" for i in range(2, len(punti) - 1, 2)]
            if chiusa:
                via.append("h")
            percorso = "\n".join(via)
            if riempimento:
                if opacita is not None and opacita < 1:
                    nome = trasparenze.setdefault(round(float(opacita), 2), f"/A{len(trasparenze)}")
                    fuori.append(f"q {nome} gs {_colore(riempimento)}\n{percorso}\nf Q")
                else:
                    fuori.append(f"{_colore(riempimento)}\n{percorso}\nf")
            if bordo:
                fuori.append(f"{_colore(bordo, True)} {_n(spessore)} w 1 J 1 j\n{percorso}\nS")
        elif tipo == "C":
            _, x, y, r, riempimento, bordo, spessore = c
            yy, k = ALTO - y, 0.5523 * r
            percorso = (f"{_n(x + r)} {_n(yy)} m {_n(x + r)} {_n(yy + k)} {_n(x + k)} {_n(yy + r)} {_n(x)} {_n(yy + r)} c "
                        f"{_n(x - k)} {_n(yy + r)} {_n(x - r)} {_n(yy + k)} {_n(x - r)} {_n(yy)} c "
                        f"{_n(x - r)} {_n(yy - k)} {_n(x - k)} {_n(yy - r)} {_n(x)} {_n(yy - r)} c "
                        f"{_n(x + k)} {_n(yy - r)} {_n(x + r)} {_n(yy - k)} {_n(x + r)} {_n(yy)} c h")
            comando = _riempi_e_traccia(percorso, riempimento, bordo, spessore)
            if comando:
                fuori.append(comando)
        elif tipo == "G":
            _, x, y, w, h, dentro = c
            fuori.append(f"q {_n(x)} {_n(ALTO - y - h)} {_n(w)} {_n(h)} re W n")
            _scrivi(dentro, car, usati, trasparenze, fuori)
            fuori.append("Q")


class _Scrittore:
    """Gli oggetti del PDF, numerati da 1, e la tabella che dice dove comincia ognuno."""

    def __init__(self):
        self.corpi: List[Optional[bytes]] = []

    def riserva(self) -> int:
        self.corpi.append(None)
        return len(self.corpi)

    def metti(self, n: int, corpo) -> int:
        self.corpi[n - 1] = corpo if isinstance(corpo, bytes) else corpo.encode("latin-1")
        return n

    def oggetto(self, corpo) -> int:
        return self.metti(self.riserva(), corpo)

    def flusso(self, dati: bytes, voci: str = "") -> int:
        compressi = zlib.compress(dati, 9)
        return self.oggetto(b"<< /Length %d /Filter /FlateDecode%s >>\nstream\n" % (len(compressi), voci.encode("latin-1"))
                            + compressi + b"\nendstream")

    def finisci(self, radice: int, informazioni: int) -> bytes:
        fuori = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        posti = []
        for n, corpo in enumerate(self.corpi, 1):
            if corpo is None:
                raise ValueError(f"l'oggetto {n} del PDF e' rimasto vuoto")
            posti.append(len(fuori))
            fuori += b"%d 0 obj\n" % n + corpo + b"\nendobj\n"
        tabella = len(fuori)
        fuori += b"xref\n0 %d\n0000000000 65535 f \n" % (len(self.corpi) + 1)
        for p in posti:
            fuori += b"%010d 00000 n \n" % p
        impronta = hashlib.md5(bytes(fuori)).hexdigest().upper()
        fuori += (f"trailer\n<< /Size {len(self.corpi) + 1} /Root {radice} 0 R /Info {informazioni} 0 R "
                  f"/ID [<{impronta}> <{impronta}>] >>\nstartxref\n{tabella}\n%%EOF\n").encode("latin-1")
        return bytes(fuori)


def _verso_unicode(usati: Dict[int, str]) -> bytes:
    """La tabella che dice a che lettera corrisponde ogni glifo: serve per cercare e copiare il testo dal PDF."""
    voci = sorted(usati.items())
    righe = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
             "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
             "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
             "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange"]
    for i in range(0, len(voci), 100):
        pezzo = voci[i:i + 100]
        righe.append(f"{len(pezzo)} beginbfchar")
        righe.extend(f"<{g:04X}> <{lettera.encode('utf-16-be').hex().upper()}>" for g, lettera in pezzo)
        righe.append("endbfchar")
    righe += ["endcmap", "CMapName currentdict /CMapResource defineresource pop", "end", "end"]
    return "\n".join(righe).encode("ascii")


def _larghezze(car: Carattere, usati: Dict[int, str]) -> str:
    glifi, parti, i = sorted(usati), [], 0
    while i < len(glifi):
        j = i
        while j + 1 < len(glifi) and glifi[j + 1] == glifi[j] + 1:
            j += 1
        parti.append(f"{glifi[i]} [{' '.join(str(car.larghezze[g]) for g in glifi[i:j + 1])}]")
        i = j + 1
    return " ".join(parti)


def _carattere_nel_pdf(s: _Scrittore, car: Carattere, usati: Dict[int, str]) -> int:
    """Il carattere intero dentro il PDF, come carattere a glifi (Type0 / CIDFontType2, codici = numeri dei glifi)."""
    file = s.flusso(car.dati, f" /Length1 {len(car.dati)}")
    descrittore = s.oggetto(
        f"<< /Type /FontDescriptor /FontName /{car.nome} /Flags 32 /FontBBox [{' '.join(map(str, car.riquadro))}] "
        f"/ItalicAngle {_n(car.inclinazione)} /Ascent {car.ascesa} /Descent {car.discesa} /CapHeight {car.maiuscole} "
        f"/StemV {140 if car.peso >= 600 else 80} /FontFile2 {file} 0 R >>")
    glifi = s.oggetto(
        f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{car.nome} "
        f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /FontDescriptor {descrittore} 0 R "
        f"/DW 1000 /W [{_larghezze(car, usati)}] /CIDToGIDMap /Identity >>")
    lettere = s.flusso(_verso_unicode(usati))
    return s.oggetto(f"<< /Type /Font /Subtype /Type0 /BaseFont /{car.nome} /Encoding /Identity-H "
                     f"/DescendantFonts [{glifi} 0 R] /ToUnicode {lettere} 0 R >>")


def pdf(pagine: Sequence[list], car: Sequence[Carattere], *, titolo: str, autore: str, soggetto: str, creatore: str,
        quando: float) -> bytes:
    s = _Scrittore()
    catalogo, albero = s.riserva(), s.riserva()
    usati: List[Dict[int, str]] = [{}, {}]
    trasparenze: Dict[float, str] = {}
    contenuti = []
    for cose in pagine:
        fuori: List[str] = []
        _scrivi(cose, car, usati, trasparenze, fuori)
        contenuti.append(s.flusso("\n".join(fuori).encode("latin-1")))
    caratteri_nel_pdf = {g: _carattere_nel_pdf(s, car[g], usati[g]) for g in (0, 1) if usati[g]}
    risorse = "<< /Font << " + " ".join(f"/F{g + 1} {n} 0 R" for g, n in caratteri_nel_pdf.items()) + " >>"
    if trasparenze:
        risorse += " /ExtGState << " + " ".join(f"{nome} << /ca {_n(v)} >>" for v, nome in trasparenze.items()) + " >>"
    risorse += " >>"
    figli = [s.oggetto(f"<< /Type /Page /Parent {albero} 0 R /MediaBox [0 0 {_n(LARGO)} {_n(ALTO)}] "
                       f"/Resources {risorse} /Contents {c} 0 R >>") for c in contenuti]
    s.metti(albero, f"<< /Type /Pages /Kids [{' '.join(f'{n} 0 R' for n in figli)}] /Count {len(figli)} >>")
    s.metti(catalogo, f"<< /Type /Catalog /Pages {albero} 0 R /Lang (it-IT) "
                      f"/ViewerPreferences << /DisplayDocTitle true >> >>")
    momento = data_per_il_pdf(quando)
    informazioni = s.oggetto(f"<< /Title {_testo_pdf(titolo)} /Author {_testo_pdf(autore)} /Subject {_testo_pdf(soggetto)} "
                             f"/Creator {_testo_pdf(creatore)} /Producer {_testo_pdf(creatore)} "
                             f"/CreationDate ({momento}) /ModDate ({momento}) >>")
    return s.finisci(catalogo, informazioni)
