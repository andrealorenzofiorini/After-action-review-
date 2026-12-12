"""Revisione degli interventi: il programma della pagina, il suo collegamento al database e il pacchetto da rilasciare.

Le prove del database girano contro un PostgreSQL vero (se c'e', e se non si e' amministratore), con le tabelle del
TAK Server fatte come nel sorgente pubblico 5.7 (takserver-schemamanager V7, V18, V43) e l'utente creato con lo
stesso file che usa l'installazione (utente.sql). La colonna della posizione e' un testo con dentro quello
che PostGIS mostra per un punto: il programma la legge cosi' apposta, per non dipendere da PostGIS.
"""
import glob
import gzip
import io
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile

QUI = os.path.dirname(os.path.abspath(__file__))
RADICE = os.path.dirname(QUI)
sys.path.insert(0, os.path.join(RADICE, "app"))

import pg  # noqa: E402
import revisione  # noqa: E402

INIZIO = 1795507200          # 24/11/2026 09:00 in Italia (08:00 ora universale)
PASSWORD = "Prova_di-Revisione_0123456789"


def leggi(*pezzi):
    with open(os.path.join(RADICE, *pezzi), encoding="utf-8") as f:
        return f.read()


def ewkb(lat, lon):
    """Un punto come lo mostra PostGIS: ordine dei byte, tipo con il segno del sistema di coordinate, 4326, x, y."""
    return struct.pack("<BIIdd", 1, 0x20000001, 4326, lon, lat).hex().upper()


def bit(posizioni, lungo=64):
    """Il vettore dei canali come lo scrive il TAK Server: il canale `p` e' il bit `lungo - 1 - p` da sinistra."""
    v = ["0"] * lungo
    for p in posizioni:
        v[lungo - 1 - p] = "1"
    return "".join(v)


TABELLE = """
CREATE TABLE cot_router (id SERIAL PRIMARY KEY, uid varchar NOT NULL, cot_type varchar, access varchar, qos varchar,
  opex varchar, "start" timestamptz(3), "time" timestamptz(3), stale timestamptz(3), how varchar, point_hae numeric,
  point_ce numeric, point_le numeric, detail text, servertime timestamptz(3) DEFAULT now(), servertime_hour timestamptz(3),
  event_pt text, groups bit varying, caveat text, releaseableto text);
CREATE TABLE cot_router_chat (id SERIAL PRIMARY KEY, uid varchar NOT NULL, cot_type varchar, access varchar,
  qos varchar, opex varchar, "start" timestamptz(3), "time" timestamptz(3), stale timestamptz(3), how varchar,
  point_hae numeric, point_ce numeric, point_le numeric, groups bit varying, detail text, servertime timestamptz(3),
  sender_callsign varchar, dest_callsign varchar, dest_uid varchar, chat_content varchar, chat_room varchar,
  event_pt text);
CREATE TABLE groups (id bigserial PRIMARY KEY, name text UNIQUE NOT NULL, bitpos integer UNIQUE NOT NULL,
  create_ts timestamptz(3) NOT NULL DEFAULT now(), type integer NOT NULL DEFAULT 0);
CREATE TABLE segreta (id int, cosa text);
INSERT INTO segreta VALUES (1, 'non si deve leggere');
INSERT INTO groups (name, bitpos) VALUES ('__ANON__', 0), ('Squadra', 2), ('Elicotteri', 5);
"""

SQUADRA, ELICOTTERI = 2, 5


def _sql(testo):
    return "NULL" if testo is None else "'" + str(testo).replace("'", "''") + "'"


def dati_finti(inizio=INIZIO, seme=7):
    """Un intervento di due ore e mezza sopra Varese: cinque telefoni, una radio, il campo base, un elicottero, due
    oggetti messi sulla mappa e una ventina di messaggi. Restituisce le righe SQL da caricare.
    Gli orari si scrivono come istanti (to_timestamp): servertime ha il fuso, come nel TAK Server dalla V8."""
    caso = random.Random(seme)
    righe = []

    def posizione(uid, tipo, t, lat, lon, nome, squadra, canali, lungo=64, quota=900):
        dettaglio = None
        if nome is not None:
            dettaglio = (f'<detail><contact endpoint="*:-1:stcp" callsign="{nome}"/>'
                         f'<__group name="{squadra}" role="Team Member"/><track speed="1.2" course="80.0"/></detail>')
        righe.append("INSERT INTO cot_router (uid, cot_type, how, point_hae, detail, servertime, event_pt, groups) VALUES ("
                     f"{_sql(uid)}, {_sql(tipo)}, 'm-g', {quota}, {_sql(dettaglio)}, "
                     f"to_timestamp({t}), {_sql(ewkb(lat, lon))}, B'{bit(canali, lungo)}');")

    base = (45.8597, 8.7930)                       # il piazzale da cui si parte
    for n in range(1, 6):
        lat, lon = base
        rotta = caso.uniform(0, 2 * math.pi)
        nome = f"VARESE {n}" if n != 3 else "Squadra &quot;C&quot; &amp; cane"
        for passo in range(0, 9000, 20):
            if n == 2 and 3000 <= passo < 4500:     # venticinque minuti senza copertura
                lat += 0.00002 * math.cos(rotta)
                lon += 0.00003 * math.sin(rotta)
                continue
            rotta += caso.uniform(-0.25, 0.25)
            lat += 0.000035 * math.cos(rotta)
            lon += 0.00005 * math.sin(rotta)
            posizione(f"ANDROID-{n:04d}", "a-f-G-U-C", inizio + passo + n, lat, lon, nome,
                      "Cyan" if n < 4 else "Yellow", [SQUADRA], 32768 if passo == 0 else 64, 900 + passo // 30)
    for passo in range(0, 9000, 120):               # una radio LoRa: lenta e rada
        posizione("MESHTASTIC-12", "a-f-G-U-C", inizio + passo, base[0] + passo * 4e-7, base[1] - passo * 6e-7,
                  "Radio 12", "Green", [SQUADRA])
    for passo in range(0, 9000, 300):               # il campo base non si muove
        posizione("UCL-VARESE", "a-f-G-U-C-I", inizio + passo, base[0], base[1], "UCL Varese", "White",
                  [SQUADRA, ELICOTTERI])
    for passo in range(5400, 6600, 5):              # l'elicottero passa per venti minuti
        k = (passo - 5400) / 1200
        posizione("ICAO-300A1B", "a-f-A-C-H", inizio + passo, 45.80 + 0.10 * k, 8.70 + 0.12 * k, "I-EITC", "Red",
                  [ELICOTTERI], quota=1600)
    posizione("ANDROID-0001", "a-f-G-U-C", inizio + 200, 0.0, 0.0, "VARESE 1", "Cyan", [SQUADRA])    # senza posizione
    posizione("ANDROID-0009", "t-x-c-t", inizio + 300, base[0], base[1], None, "", [SQUADRA])           # un "ping"
    righe.append("INSERT INTO cot_router (uid, cot_type, detail, servertime, event_pt, groups) VALUES ('punto-1', 'b-m-p-s-m', "
                 "'<detail><contact callsign=\"Ritrovamento\"/></detail>', "
                 f"to_timestamp({inizio + 5700}), {_sql(ewkb(45.8712, 8.8101))}, B'{bit([SQUADRA])}');")

    def oggetto(uid, tipo, dopo, lat, lon, dettaglio):
        righe.append("INSERT INTO cot_router (uid, cot_type, detail, servertime, event_pt, groups) VALUES ("
                     f"{_sql(uid)}, {_sql(tipo)}, {_sql(dettaglio)}, to_timestamp({inizio + dopo}), "
                     f"{_sql(ewkb(lat, lon))}, B'{bit([SQUADRA])}');")

    # le forme disegnate, scritte come le scrive ATAK. La zona viene disegnata e poi allargata: vale l'ultima.
    def zona(vertici):
        return ('<detail>' + "".join(f'<link relation="c" point="{la},{lo},0.0"/>' for la, lo in vertici + vertici[:1])
                + '<strokeColor value="-65536"/><fillColor value="1694433280"/><contact callsign="Zona di ricerca"/></detail>')
    oggetto("zona-1", "u-d-f", 900, 45.8660, 8.8010, zona([(45.862, 8.796), (45.870, 8.796), (45.870, 8.806)]))
    oggetto("zona-1", "u-d-f", 3000, 45.8660, 8.8010, zona([(45.862, 8.796), (45.870, 8.796), (45.870, 8.806), (45.862, 8.806)]))
    oggetto("cerchio-1", "u-d-c-c", 1200, 45.8597, 8.7930,
            '<detail><shape><ellipse major="300.0" minor="300.0" angle="360"/></shape><strokeColor value="-256"/>'
            '<contact callsign="Area del campo base"/></detail>')
    oggetto("linea-1", "u-rb-a", 5200, 45.8480, 8.7800,
            '<detail><range value="2600.0"/><bearing value="42.0"/><contact callsign="Rotta elicottero"/></detail>')
    oggetto("percorso-1", "b-m-r", 1500, 45.8597, 8.7930,
            '<detail><link uid="a" type="b-m-p-w" point="45.8597,8.7930" relation="c"/><link uid="b" type="b-m-p-c" '
            'point="45.8640,8.7990" relation="c"/><link uid="c" type="b-m-p-w" point="45.8712,8.8101" relation="c"/>'
            '<link uid="d" relation="p-p" type="a-f-G-U-C"/><contact callsign="Sentiero 1"/></detail>')
    oggetto("segno-1", "u-d-p", 1600, 45.8700, 8.7900, None)             # senza dettaglio: resta un segnaposto
    messaggi = [(60, "UCL Varese", "Squadre in partenza dal piazzale. Confermate quando siete sul sentiero."),
                (240, "VARESE 1", "VARESE 1 sul sentiero 1, saliamo verso il Forte."),
                (300, "VARESE 4", "VARESE 4 in direzione Pizzo, due operatori."),
                (1500, "VARESE 2", "Qui poco segnale, proseguiamo lungo il costone."),
                (2400, "UCL Varese", "VARESE 2 non vi vediamo più sulla mappa, confermate posizione via radio."),
                (4600, "VARESE 2", "Di nuovo in copertura. Tutto regolare."),
                (5200, "UCL Varese", "Elicottero in arrivo da sud, liberate la radura."),
                (5650, "VARESE 5", "Trovato! Persona cosciente, caviglia. Metto il punto sulla mappa."),
                (5720, "UCL Varese", "Ricevuto VARESE 5. Elicottero su di voi in cinque minuti."),
                (6500, "VARESE 5", "Recupero fatto, elicottero in decollo."),
                (8700, "UCL Varese", "Rientro di tutte le squadre al piazzale. Grazie a tutti.")]
    for dopo, chi, testo in messaggi:
        righe.append("INSERT INTO cot_router_chat (uid, cot_type, servertime, sender_callsign, dest_callsign, chat_room, "
                     f"chat_content, event_pt, groups) VALUES ('GeoChat.x.{dopo}', 'b-t-f', to_timestamp({inizio + dopo}), "
                     f"{_sql(chi)}, 'All Chat Rooms', 'All Chat Rooms', {_sql(testo)}, "
                     f"{_sql(ewkb(base[0], base[1]) if chi.startswith('UCL') else None)}, B'{bit([SQUADRA])}');")
    righe.append("INSERT INTO cot_router_chat (uid, cot_type, servertime, sender_callsign, dest_callsign, chat_room, chat_content, groups) "
                 f"VALUES ('GeoChat.y', 'b-t-f', to_timestamp({inizio + 5300}), 'I-EITC', 'Elicotteri', 'Elicotteri', "
                 f"'In finale sulla radura.', B'{bit([ELICOTTERI])}');")
    return righe


class Programma(unittest.TestCase):
    def test_l_utente_del_database_puo_solo_leggere_tre_tabelle(self):
        sql = leggi("utente.sql")
        concessi = [r for r in sql.splitlines() if r.startswith("GRANT")]
        self.assertEqual(concessi, ["GRANT USAGE ON SCHEMA public TO takit_revisione;",
                                    "GRANT SELECT ON cot_router, cot_router_chat, groups TO takit_revisione;"])
        self.assertIn("NOSUPERUSER NOCREATEDB NOCREATEROLE", sql)
        self.assertIn("default_transaction_read_only = on", sql)

    def test_i_file_della_pagina_ci_sono_e_non_chiamano_niente_da_fuori(self):
        for _, (nome, _tipo) in revisione.FILE_DELLA_PAGINA.items():
            self.assertTrue(os.path.exists(os.path.join(RADICE, "app", nome)), nome)
        pagina = leggi("app", "pagina.html")
        self.assertNotIn("<script>", pagina)                  # niente codice dentro la pagina: lo vietano le regole
        self.assertNotIn("style=", pagina)
        self.assertNotIn("http://", pagina)
        codice = leggi("app", "pagina.js")
        self.assertNotIn("innerHTML", codice)                 # mai un testo del server trasformato in pagina
        self.assertNotIn("eval(", codice)
        fuori = sorted(set(p.split('"')[0].split("'")[0].split("/")[0] for p in codice.split("https://")[1:]))
        self.assertEqual(fuori, ["tile.openstreetmap.org", "{s}.tile.opentopomap.org"])


class SenzaDatabase(unittest.TestCase):
    def test_punto(self):
        self.assertEqual(revisione.punto(ewkb(45.8597, 8.793)), (45.8597, 8.793))
        self.assertEqual(revisione.punto(struct.pack(">BIdd", 0, 1, 8.5, 45.5).hex()), (45.5, 8.5))   # senza 4326, altro ordine
        for no in (None, "", "zz", "0101", ewkb(0, 0), ewkb(95, 8), ewkb(45, 200), ewkb(float("nan"), 8),
                   struct.pack("<BIIdd", 1, 0x20000002, 4326, 8, 45).hex()):
            self.assertIsNone(revisione.punto(no), no)

    def test_il_filtro_dei_canali_contiene_solo_numeri(self):
        self.assertEqual(revisione.filtro_canali([]), "")
        f = revisione.filtro_canali([2, 5])
        self.assertIn("get_bit(groups, length(groups) - 1 - 2) = 1", f)
        self.assertIn("get_bit(groups, length(groups) - 1 - 5) = 1", f)
        with self.assertRaises(ValueError):
            revisione.filtro_canali(["2); DROP TABLE cot_router; --"])

    def test_finestra(self):
        self.assertEqual(revisione.finestra_pulita("100", "200"), (100, 200))
        for da, a in ((None, 5), ("x", 5), (200, 100), (100, 100), (-5, 100), (100, 100 + 73 * 3600),
                      ("1; DROP TABLE x", 5)):
            with self.assertRaises(revisione.Rifiuto):
                revisione.finestra_pulita(da, a)

    def test_canali_chiesti(self):
        noti = [{"nome": "Squadra", "bit": 2}, {"nome": "Elicotteri", "bit": 5}]
        self.assertEqual(revisione.bit_puliti("", noti), ([], []))
        self.assertEqual(revisione.bit_puliti("5,2,5", noti), ([5, 2], ["Elicotteri", "Squadra"]))
        self.assertEqual(revisione.bit_puliti([2], noti), ([2], ["Squadra"]))
        for no in ("7", "2 OR 1=1", ["x"], {"a": 1}):
            with self.assertRaises(revisione.Rifiuto):
                revisione.bit_puliti(no, noti)

    def test_chi_e(self):
        d = '<detail><__group role="Team Lead" name="Cyan"/><contact endpoint="x" callsign="A &amp; B &quot;C&quot;"/></detail>'
        self.assertEqual(revisione.chi_e(d), ('A & B "C"', "Cyan", "Team Lead"))
        self.assertEqual(revisione.chi_e(None), ("", "", ""))

    def test_segnalibri(self):
        self.assertEqual(revisione.segnalibri_puliti([{"t": 20, "testo": " b "}, {"t": 10.04, "testo": "a"}]),
                         [{"t": 10.0, "testo": "a"}, {"t": 20.0, "testo": "b"}])
        for no in ("x", [{"testo": "senza istante"}], [{"t": True}], [{"t": float("inf")}], [{"t": 1, "testo": "x" * 201}],
                   [{"t": 1}] * 101):
            with self.assertRaises(revisione.Rifiuto):
                revisione.segnalibri_puliti(no)

    def _dati(self):
        return {"da": INIZIO, "a": INIZIO + 3600, "troncato": False, "conti": {"punti": 2, "chat": 1},
                "tracce": [{"uid": "u1", "nome": "A <1>", "tipo": "a-f-G", "squadra": "Cyan", "ruolo": "",
                            "punti": [[INIZIO + 1, 45.1, 8.1, 900], [INIZIO + 61, 45.2, 8.2, None]]}],
                "oggetti": [{"uid": "o1", "nome": "Punto & virgola", "tipo": "b-m-p", "t": INIZIO + 5, "lat": 45.3, "lon": 8.3}],
                "chat": [{"t": INIZIO + 9, "da": "A", "a": "tutti", "stanza": "s", "testo": "ciao <b>", "lat": 45.1, "lon": 8.1},
                         {"t": INIZIO + 10, "da": "B", "a": "tutti", "stanza": "s", "testo": "senza posizione"}]}

    def test_archivio_salva_elenca_cambia_cancella(self):
        with tempfile.TemporaryDirectory() as base:
            a = revisione.Archivio(os.path.join(base, "interventi"))
            self.assertEqual(a.elenco(), [])
            scheda = a.salva(self._dati(), "Ricerca a Brinzio", "note", [{"t": INIZIO + 9.0, "testo": "x"}], ["Squadra"],
                             "akadmin", adesso=INIZIO + 99999)
            self.assertRegex(scheda["id"], r"^20261124-0800-[0-9a-f]{8}$")
            self.assertEqual((scheda["salvato_da"], scheda["canali"]), ("akadmin", ["Squadra"]))
            self.assertEqual([x["id"] for x in a.elenco()], [scheda["id"]])
            letto = a.leggi(scheda["id"])
            self.assertEqual(letto["tracce"][0]["punti"][1], [INIZIO + 61, 45.2, 8.2, None])
            self.assertEqual(letto["salvato"]["nome"], "Ricerca a Brinzio")
            cambiata = a.cambia(scheda["id"], "Nome nuovo", None, [{"t": 1.0, "testo": "y"}])
            self.assertEqual((cambiata["nome"], cambiata["note"], cambiata["segnalibri"]),
                             ("Nome nuovo", "note", [{"t": 1.0, "testo": "y"}]))
            self.assertEqual(sorted(os.listdir(a.cartella)), [scheda["id"] + ".dati.json.gz", scheda["id"] + ".json"])
            a.cancella(scheda["id"])
            self.assertEqual(os.listdir(a.cartella), [])
            for no in ("../../etc/passwd", "20261124-0800-zzzzzzzz", "", scheda["id"]):
                with self.assertRaises(revisione.Rifiuto):
                    a.leggi(no)
                with self.assertRaises(revisione.Rifiuto):
                    a.cancella(no)

    def test_kmz(self):
        with zipfile.ZipFile(io.BytesIO(revisione.kmz(self._dati(), "Prova & <titolo>"))) as z:
            self.assertEqual(z.namelist(), ["doc.kml"])
            kml = z.read("doc.kml").decode("utf-8")
        import xml.dom.minidom
        xml.dom.minidom.parseString(kml)                      # e' XML ben fatto anche con i segni strani nei nomi
        self.assertIn("<when>2026-11-24T08:00:01Z</when>", kml)
        self.assertIn("<gx:coord>8.2 45.2 0</gx:coord>", kml)
        self.assertIn("A &lt;1&gt;", kml)
        self.assertEqual(kml.count("<Placemark>"), 3)         # la traccia, l'oggetto, la chat con posizione

    def test_le_forme_disegnate(self):
        f = revisione.forma
        chiusa = ('<detail><link relation="c" point="45.1,8.1,0.0"/><link point="45.2, 8.1"/><link point="45.2,8.2"/>'
                  '<link point="45.1,8.1"/><strokeColor value="-16776961"/><contact callsign="Zona"/></detail>')
        self.assertEqual(f("u-d-f", chiusa, 45.15, 8.15),
                         {"tipo": "poligono", "punti": [[45.1, 8.1], [45.2, 8.1], [45.2, 8.2]], "colore": "#0000ff"})
        aperta = '<detail><link point="45.1,8.1"/><link point="45.2,8.1"/><link point="45.2,8.2"/></detail>'
        self.assertEqual(f("u-d-f", aperta, 45, 8), {"tipo": "linea", "punti": [[45.1, 8.1], [45.2, 8.1], [45.2, 8.2]]})
        quattro = aperta.replace("</detail>", '<link point="45.1,8.2"/></detail>')
        self.assertEqual(f("u-d-r", quattro, 45, 8)["tipo"], "poligono")              # un rettangolo e' sempre chiuso
        self.assertEqual(f("b-m-r", quattro, 45, 8)["tipo"], "linea")                 # un percorso no
        cerchio = f("u-d-c-c", '<detail><shape><ellipse major="250" minor="120.5" angle="30"/></shape></detail>', 45, 8)
        self.assertEqual(cerchio, {"tipo": "cerchio", "raggio": 250.0, "raggio2": 120.5, "angolo": 30.0})
        linea = f("u-rb-a", '<detail><range value="1000"/><bearing value="90"/></detail>', 45.0, 8.0)
        self.assertEqual(linea["punti"][0], [45.0, 8.0])
        self.assertAlmostEqual(linea["punti"][1][1], 8.0 + 1000 / (111195 * math.cos(math.radians(45))), 4)
        self.assertAlmostEqual(linea["punti"][1][0], 45.0, 3)
        # quello che non e' una forma resta un segnaposto; i vertici senza senso si saltano; mai piu' di tanti vertici
        for tipo, dettaglio in (("b-m-p-s-m", '<detail><contact callsign="x"/><link uid="a" relation="p-p"/></detail>'),
                                ("u-d-f", None), ("u-d-f", '<detail><link point="45.1,8.1"/></detail>'),
                                ("u-d-f", '<detail><link point="0,0"/><link point="95,8"/><link point="x,y"/></detail>'),
                                ("u-d-c-c", '<detail><shape><ellipse major="-5" minor="3"/></shape></detail>'),
                                ("u-d-c-c", '<detail><shape><ellipse minor="3"/></shape></detail>'),
                                ("u-rb-a", '<detail><range value="1000"/></detail>')):
            self.assertIsNone(f(tipo, dettaglio, 45, 8), dettaglio)
        tanti = "<detail>" + "".join(f'<link point="45.{n:05d},8.1"/>' for n in range(1, 3001)) + "</detail>"
        self.assertEqual(len(f("b-m-r", tanti, 45, 8)["punti"]), revisione.MASSIMO_VERTICI)
        # il colore e' sempre e solo sei cifre esadecimali: finisce nella pagina e nel file KMZ
        for valore, atteso in (("-1", "#ffffff"), ("0", "#000000"), ("4294901760", "#ff0000"), ("-16711936", "#00ff00")):
            self.assertEqual(f("u-d-f", aperta.replace("</detail>", f'<strokeColor value="{valore}"/></detail>'), 45, 8)["colore"], atteso)
        self.assertNotIn("colore", f("u-d-f", aperta.replace("</detail>", '<strokeColor value="rosso"/></detail>'), 45, 8))

    def test_il_contorno_di_un_cerchio(self):
        giro = revisione.contorno({"lat": 45.0, "lon": 8.0, "forma": {"tipo": "cerchio", "raggio": 500, "raggio2": 500, "angolo": 0}})
        self.assertEqual(len(giro), 48)
        for la, lo in giro:                                   # tutti a 500 metri dal centro, a meno di un metro
            metri = math.hypot((la - 45.0) * 111195, (lo - 8.0) * 111195 * math.cos(math.radians(45)))
            self.assertAlmostEqual(metri, 500, delta=1.5)
        self.assertEqual(revisione.spostato(45.0, 8.0, 0, 77), (45.0, 8.0))

    def test_kmz_con_le_forme(self):
        dati = self._dati()
        dati["oggetti"] += [
            {"uid": "z", "nome": "Zona <A>", "tipo": "u-d-f", "t": INIZIO + 6, "lat": 45.15, "lon": 8.15,
             "forma": {"tipo": "poligono", "punti": [[45.1, 8.1], [45.2, 8.1], [45.2, 8.2]], "colore": "#ff8000"}},
            {"uid": "l", "nome": "Linea", "tipo": "b-m-r", "t": INIZIO + 7, "lat": 45.1, "lon": 8.1,
             "forma": {"tipo": "linea", "punti": [[45.1, 8.1], [45.2, 8.2]]}},
            {"uid": "c", "nome": "Cerchio", "tipo": "u-d-c-c", "t": INIZIO + 8, "lat": 45.0, "lon": 8.0,
             "forma": {"tipo": "cerchio", "raggio": 300.0, "raggio2": 300.0, "angolo": 0.0}}]
        with zipfile.ZipFile(io.BytesIO(revisione.kmz(dati, "Forme"))) as z:
            kml = z.read("doc.kml").decode("utf-8")
        import xml.dom.minidom
        xml.dom.minidom.parseString(kml)
        self.assertEqual((kml.count("<Polygon>"), kml.count("<LineString>"), kml.count("<Point>")), (2, 1, 2))
        self.assertIn("<coordinates>8.1,45.1,0 8.1,45.2,0 8.2,45.2,0 8.1,45.1,0</coordinates>", kml)   # chiuso sul primo vertice
        self.assertIn("<LineStyle><color>ff0080ff</color>", kml)                                         # #ff8000, scritto aabbggrr
        self.assertIn("Zona &lt;A&gt;", kml)


class PattoConLoStack(unittest.TestCase):
    """Quello che takit-stack legge dalla pagina per sapere come sta (moduli/revisione/servizi/stato.py dello stack:
    l'ultima parte dell'installazione e il pulsante "Controlla la revisione"). I due programmi stanno in due repository:
    queste prove fermano una modifica fatta qui che romperebbe il controllo di la'. Cambiare un nome o un tipo di
    questi dati vuol dire cambiare il patto: si alza il numero nel file FORMATO e si adegua lo stack.
    Qui il database non c'e' (la parte con il database acceso e' in ConIlDatabase.test_patto_con_il_database_acceso)."""

    @classmethod
    def setUpClass(cls):
        cls.cartella = tempfile.mkdtemp(prefix="takit-revisione-patto-")
        cls.imp = revisione.Impostazioni({"REVISIONE_DB_INDIRIZZO": "127.0.0.1", "REVISIONE_DB_PORTA": str(porta_libera()),
                                          "REVISIONE_DB_PASSWORD": "x", "REVISIONE_DATI": cls.cartella,
                                          "REVISIONE_PORTA": str(porta_libera())})
        revisione.Pagina.log_message = lambda *_: None
        cls.server = revisione.avvia(cls.imp, "127.0.0.1")
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.cartella, ignore_errors=True)

    def chiedi(self, percorso):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.imp.porta}{percorso}", timeout=30) as r:
            self.assertEqual(r.status, 200)
            self.assertIn("application/json", r.headers["Content-Type"])
            return json.loads(r.read())

    def test_il_patto_e_il_numero_uno(self):
        with open(os.path.join(RADICE, "FORMATO"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "1\n")

    def test_salute(self):
        self.assertEqual(self.chiedi("/api/salute"), {"versione": revisione.VERSIONE})
        self.assertRegex(revisione.VERSIONE, r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")

    def test_la_pagina_si_apre(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.imp.porta}/", timeout=30) as r:
            self.assertEqual(r.status, 200)
            self.assertTrue(r.headers["Content-Type"].startswith("text/html"))
            testo = r.read().decode("utf-8")
        self.assertRegex(testo, r"<title>[^<]*Revisione[^<]*</title>")

    def test_stato_con_il_database_che_non_risponde(self):
        stato = self.chiedi("/api/stato")                     # risponde 200 anche cosi': il motivo e' nella risposta
        self.assertEqual(stato["versione"], revisione.VERSIONE)
        self.assertIs(stato["database"], False)
        self.assertIsInstance(stato["motivo"], str)
        self.assertTrue(stato["motivo"].strip())
        self.assertIs(type(stato["salvati"]), int)
        self.assertEqual(stato["fuso_del_tak"], 0)               # dalla 1.1.1 sempre 0: resta nel patto per lo stack


def patto_con_il_database_acceso(prova, stato):
    """I dati di /api/stato che lo stack legge quando va tutto bene."""
    prova.assertEqual(stato["versione"], revisione.VERSIONE)
    prova.assertIs(stato["database"], True)
    prova.assertIsInstance(stato["canali"], list)
    for c in stato["canali"]:
        prova.assertIsInstance(c["nome"], str)
        prova.assertIs(type(c["bit"]), int)
    for voce in ("primo", "ultimo"):                          # secondi dal 1970, oppure null se non c'e' nessuna posizione
        prova.assertIn(voce, stato)
        prova.assertTrue(stato[voce] is None or type(stato[voce]) is int, voce)
    prova.assertIs(type(stato["salvati"]), int)
    prova.assertEqual(stato["fuso_del_tak"], 0)


class Pacchetto(unittest.TestCase):
    """strumenti/pacchetto.sh: quello che lo stack scarica dalla release."""

    def fai(self):
        fuori = tempfile.mkdtemp(prefix="takit-revisione-pacchetto-")
        self.addCleanup(shutil.rmtree, fuori, ignore_errors=True)
        r = subprocess.run(["bash", os.path.join(RADICE, "strumenti", "pacchetto.sh"), fuori], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return fuori

    def test_dentro_c_e_quello_che_lo_stack_si_aspetta(self):
        import hashlib
        import tarfile
        fuori = self.fai()
        with tarfile.open(os.path.join(fuori, "takit-revisione.tar.gz")) as t:
            nomi = sorted(m.name for m in t.getmembers() if m.isfile())
            self.assertTrue(all(m.isfile() or m.isdir() for m in t.getmembers()))
            versione = t.extractfile("VERSIONE").read().decode().strip()
            formato = t.extractfile("FORMATO").read().decode().strip()
        self.assertEqual(nomi, ["FORMATO", "LICENSE", "VERSIONE", "app/icona.svg", "app/pagina.css", "app/pagina.html",
                                "app/pagina.js", "app/pg.py", "app/revisione.py", "utente.sql"])
        self.assertEqual((versione, formato), (revisione.VERSIONE, "1"))
        with open(os.path.join(fuori, "takit-revisione.tar.gz"), "rb") as f:
            impronta = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(fuori, "SHA256SUMS"), encoding="utf-8") as f:
            self.assertEqual(f.read(), f"{impronta}  takit-revisione.tar.gz\n")

    def test_due_volte_da_lo_stesso_file(self):
        uno, due = self.fai(), self.fai()
        with open(os.path.join(uno, "SHA256SUMS")) as a, open(os.path.join(due, "SHA256SUMS")) as b:
            self.assertEqual(a.read(), b.read())


def postgres():
    """I programmi di PostgreSQL, se ci sono."""
    for cartella in sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True) + [os.path.dirname(shutil.which("initdb") or "/x/x")]:
        if all(os.path.exists(os.path.join(cartella, p)) for p in ("initdb", "pg_ctl", "psql")):
            return cartella
    return None


def porta_libera():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DatabaseDiProva:
    """Un PostgreSQL vero in una cartella provvisoria, con le tabelle del TAK Server e l'utente della revisione."""

    def __init__(self):
        self.bin = postgres()
        self.base = tempfile.mkdtemp(prefix="takit-revisione-")
        self.porta = porta_libera()
        dati = os.path.join(self.base, "pg")
        subprocess.run([os.path.join(self.bin, "initdb"), "-D", dati, "-U", "postgres", "--auth-local=trust",
                        "--auth-host=scram-sha-256", "-E", "UTF8", "--locale=C"], check=True, capture_output=True)
        with open(os.path.join(dati, "pg_hba.conf"), "w", encoding="utf-8") as f:
            f.write("local all all trust\nhost all vecchio_modo 127.0.0.1/32 md5\nhost all all 127.0.0.1/32 scram-sha-256\n")
        subprocess.run([os.path.join(self.bin, "pg_ctl"), "-D", dati, "-w", "-l", os.path.join(self.base, "log"), "-o",
                        f"-p {self.porta} -k {self.base} -c listen_addresses=127.0.0.1 -c timezone=America/New_York", "start"],
                       check=True, capture_output=True)
        self.psql("CREATE DATABASE cot", "postgres")
        self.psql(TABELLE)
        self.psql(leggi("utente.sql").replace("@PASSWORD@", PASSWORD))
        self.psql("SET password_encryption = 'md5'; CREATE ROLE vecchio_modo LOGIN PASSWORD 'vecchia'; "
                  "GRANT SELECT ON groups TO vecchio_modo;")
        self.psql("\n".join(dati_finti()))

    def psql(self, testo, database="cot"):
        r = subprocess.run([os.path.join(self.bin, "psql"), "-h", self.base, "-p", str(self.porta), "-U", "postgres",
                            "-d", database, "-v", "ON_ERROR_STOP=1", "-q", "-f", "-"], input=testo, text=True,
                           capture_output=True)
        if r.returncode != 0:
            raise AssertionError(r.stderr[-800:])
        return r.stdout

    def impostazioni(self, cartella):
        return revisione.Impostazioni({"REVISIONE_DB_INDIRIZZO": "127.0.0.1", "REVISIONE_DB_PORTA": str(self.porta),
                                       "REVISIONE_DB_PASSWORD": PASSWORD, "REVISIONE_DATI": cartella,
                                       "REVISIONE_PORTA": str(porta_libera())})

    def chiudi(self):
        subprocess.run([os.path.join(self.bin, "pg_ctl"), "-D", os.path.join(self.base, "pg"), "-m", "immediate", "stop"],
                       capture_output=True)
        shutil.rmtree(self.base, ignore_errors=True)


@unittest.skipUnless(postgres(), "PostgreSQL non c'e'")
@unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "PostgreSQL non parte come amministratore")
class ConIlDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = DatabaseDiProva()
        cls.cartella = os.path.join(cls.db.base, "dati")
        os.makedirs(cls.cartella)
        cls.imp = cls.db.impostazioni(cls.cartella)
        revisione.Pagina.log_message = lambda *_: None            # le prove non riempiono lo schermo di righe
        cls.server = revisione.avvia(cls.imp, "127.0.0.1")
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.db.chiudi()

    # --- il collegamento
    def test_si_presenta_con_scram_e_con_md5(self):
        with self.imp.collegati() as db:
            self.assertEqual(db.tutte("SELECT current_user, 1 + 1, NULL"), [["takit_revisione", "2", None]])
            self.assertEqual(len(db.tutte("SELECT generate_series(1, 30000)")), 30000)
        with pg.Collegamento("127.0.0.1", self.db.porta, "cot", "vecchio_modo", "vecchia") as db:
            self.assertEqual(len(db.tutte("SELECT name FROM groups")), 3)

    def test_password_sbagliata_e_database_spento(self):
        with self.assertRaises(pg.ErroreDatabase):
            pg.Collegamento("127.0.0.1", self.db.porta, "cot", "takit_revisione", "sbagliata")
        with self.assertRaises(pg.ErroreDatabase):
            pg.Collegamento("127.0.0.1", self.db.porta, "cot", "vecchio_modo", "sbagliata")
        with self.assertRaises(pg.ErroreDatabase):
            pg.Collegamento("127.0.0.1", porta_libera(), "cot", "takit_revisione", PASSWORD, attesa=2)

    def test_l_utente_legge_tre_tabelle_e_non_scrive(self):
        with self.imp.collegati() as db:
            for domanda in ("SELECT * FROM segreta", "DELETE FROM cot_router", "UPDATE groups SET name = 'x'",
                            "INSERT INTO groups (name, bitpos) VALUES ('x', 9)", "CREATE TABLE mia (a int)",
                            "DROP TABLE cot_router"):
                with self.assertRaises(pg.ErroreDatabase, msg=domanda):
                    db.tutte(domanda)
                self.assertEqual(db.tutte("SELECT 1"), [["1"]])            # dopo un errore il collegamento serve ancora
        self.assertEqual(self.db.psql("SELECT count(*) FROM cot_router WHERE uid = 'UCL-VARESE'").split()[-3], "30")   # e niente e' stato toccato

    # --- le domande
    def test_la_finestra_intera(self):
        with self.imp.collegati() as db:
            d = revisione.leggi_finestra(db, INIZIO, INIZIO + 9000, [])
        nomi = [t["nome"] for t in d["tracce"]]
        self.assertEqual(nomi, ["I-EITC", "Radio 12", 'Squadra "C" & cane', "UCL Varese", "VARESE 1", "VARESE 2",
                                "VARESE 4", "VARESE 5"])
        per_nome = {t["nome"]: t for t in d["tracce"]}
        self.assertEqual(len(per_nome["VARESE 1"]["punti"]), 450)                  # la riga a 0/0 non c'e'
        self.assertEqual(len(per_nome["VARESE 2"]["punti"]), 375)                  # il buco di 25 minuti
        self.assertEqual(per_nome["VARESE 4"]["squadra"], "Yellow")
        primo = per_nome["VARESE 1"]["punti"][0]
        self.assertEqual(primo[0], INIZIO + 1)                                     # l'ora giusta anche se il database e' a New York
        self.assertAlmostEqual(primo[1], 45.8597, 2)
        self.assertEqual(primo[3], 900)
        self.assertEqual(d["conti"]["senza_posizione"], 1)
        self.assertEqual([(o["nome"], o["tipo"], o["t"], o.get("forma", {}).get("tipo")) for o in d["oggetti"]],
                         [("Zona di ricerca", "u-d-f", INIZIO + 900, "poligono"),
                          ("Area del campo base", "u-d-c-c", INIZIO + 1200, "cerchio"),
                          ("Sentiero 1", "b-m-r", INIZIO + 1500, "linea"), ("segno-1", "u-d-p", INIZIO + 1600, None),
                          ("Rotta elicottero", "u-rb-a", INIZIO + 5200, "linea"),
                          ("Ritrovamento", "b-m-p-s-m", INIZIO + 5700, None)])
        forme = {o["uid"]: o["forma"] for o in d["oggetti"] if "forma" in o}
        self.assertEqual(forme["zona-1"], {"tipo": "poligono", "colore": "#ff0000",        # l'ultima versione: quattro vertici
                                           "punti": [[45.862, 8.796], [45.87, 8.796], [45.87, 8.806], [45.862, 8.806]]})
        self.assertEqual(forme["cerchio-1"], {"tipo": "cerchio", "raggio": 300.0, "raggio2": 300.0, "angolo": 0.0, "colore": "#ffff00"})
        self.assertEqual(len(forme["percorso-1"]["punti"]), 3)
        self.assertEqual(forme["linea-1"]["punti"][0], [45.848, 8.78])
        self.assertEqual((d["conti"]["oggetti"], d["conti"]["forme"]), (6, 4))
        self.assertEqual(len(d["chat"]), 12)
        self.assertEqual(d["chat"][0]["t"], INIZIO + 60)
        self.assertEqual(d["chat"][8]["testo"][:7], "Trovato")
        self.assertIn("lat", d["chat"][0])
        self.assertNotIn("lat", d["chat"][1])
        self.assertFalse(d["troncato"])

    def test_un_pezzo_di_finestra_e_i_canali(self):
        with self.imp.collegati() as db:
            self.assertEqual([c for c in revisione.canali(db) if c["nome"] == "Elicotteri"], [{"nome": "Elicotteri", "bit": 5}])
            pezzo = revisione.leggi_finestra(db, INIZIO + 5400, INIZIO + 6000, [])
            solo_eli = revisione.leggi_finestra(db, INIZIO, INIZIO + 9000, [ELICOTTERI])
            solo_squadra = revisione.leggi_finestra(db, INIZIO, INIZIO + 9000, [SQUADRA])
            vuota = revisione.leggi_finestra(db, INIZIO - 7200, INIZIO - 3600, [])
        self.assertTrue(all(INIZIO + 5400 <= p[0] < INIZIO + 6000 for t in pezzo["tracce"] for p in t["punti"]))
        self.assertEqual([c["t"] - INIZIO for c in pezzo["chat"]], [5650, 5720])
        self.assertEqual([t["nome"] for t in solo_eli["tracce"]], ["I-EITC", "UCL Varese"])
        self.assertEqual([c["da"] for c in solo_eli["chat"]], ["I-EITC"])
        self.assertNotIn("I-EITC", [t["nome"] for t in solo_squadra["tracce"]])
        self.assertEqual(len(solo_squadra["tracce"]), 7)                           # anche la prima riga, con 32768 bit
        self.assertEqual(len([t for t in solo_squadra["tracce"] if t["nome"] == "VARESE 1"][0]["punti"]), 450)
        self.assertEqual((vuota["tracce"], vuota["chat"], vuota["oggetti"]), ([], [], []))

    def test_il_fuso_del_database_non_sposta_la_finestra(self):
        """Il database di prova ha l'orologio di New York (5 ore indietro), come quello del TAK Server sul laboratorio,
        che scrive i suoi registri in EST. servertime ha il fuso (TAK Server, V8): la finestra chiesta deve essere
        esattamente quella, al secondo, e non cinque ore dopo. Fino alla 1.1.0 lo era solo con il database in ora
        universale (12/12/2026)."""
        t0 = INIZIO + 500000
        self.db.psql("INSERT INTO cot_router (uid, cot_type, servertime, event_pt, groups) VALUES "
                     + ", ".join(f"('BORDO-{n}', 'a-f-G-U-C', to_timestamp({t0 + n}), {_sql(ewkb(45.86, 8.79))}, B'{bit([SQUADRA])}')"
                                 for n in (-1, 0, 599, 600)) + ";")
        try:
            with self.imp.collegati() as db:
                self.assertEqual(db.tutte("SHOW timezone"), [["UTC"]])
                d = revisione.leggi_finestra(db, t0, t0 + 600, [])
                e = revisione.estremi(db)
        finally:
            self.db.psql("DELETE FROM cot_router WHERE uid LIKE 'BORDO-%'")
        self.assertEqual(sorted((t["uid"], t["punti"][0][0]) for t in d["tracce"]),
                         [("BORDO-0", t0), ("BORDO-599", t0 + 599)])
        self.assertEqual(e["ultimo"], t0 + 600)
        # e anche se il ruolo non avesse l'impostazione di utente.sql: la sessione la mette da sola
        self.db.psql("ALTER ROLE takit_revisione RESET timezone;")
        try:
            with self.imp.collegati() as db:
                self.assertEqual(db.tutte("SHOW timezone"), [["UTC"]])
        finally:
            self.db.psql("ALTER ROLE takit_revisione SET timezone = 'UTC';")

    def test_il_ruolo_ha_l_ora_universale(self):
        with pg.Collegamento("127.0.0.1", self.db.porta, "cot", "takit_revisione", PASSWORD) as db:   # senza i SET del programma
            self.assertEqual(db.tutte("SHOW timezone"), [["UTC"]])

    # --- la pagina
    def chiedi(self, percorso, metodo="GET", corpo=None, intestazioni=None):
        richiesta = urllib.request.Request(f"http://127.0.0.1:{self.imp.porta}{percorso}", method=metodo,
                                           data=None if corpo is None else json.dumps(corpo).encode(),
                                           headers=dict({"Accept-Encoding": "gzip"}, **(intestazioni or {})))
        try:
            with urllib.request.urlopen(richiesta, timeout=30) as r:
                dati, codice, testa = r.read(), r.status, r.headers
        except urllib.error.HTTPError as e:
            dati, codice, testa = e.read(), e.code, e.headers
        if testa.get("Content-Encoding") == "gzip":
            dati = gzip.decompress(dati)
        if "json" in (testa.get("Content-Type") or ""):
            dati = json.loads(dati)
        return codice, dati, testa

    def test_pagina_e_regole(self):
        codice, corpo, testa = self.chiedi("/")
        self.assertEqual(codice, 200)
        self.assertIn(b"<title>Revisione", corpo)
        self.assertIn("frame-ancestors 'none'", testa["Content-Security-Policy"])
        self.assertIn("script-src 'self'", testa["Content-Security-Policy"])
        self.assertEqual(self.chiedi("/pagina.js")[0], 200)
        self.assertEqual(self.chiedi("/api/salute")[1], {"versione": revisione.VERSIONE})
        for no in ("/revisione.py", "/../revisione.py", "/pg.py", "/api/niente", "/api/interventi/..%2F..%2Fetc%2Fpasswd"):
            self.assertEqual(self.chiedi(no)[0], 404, no)

    def test_stato(self):
        codice, stato, _ = self.chiedi("/api/stato")
        self.assertEqual(codice, 200)
        self.assertTrue(stato["database"])
        self.assertEqual(stato["primo"], INIZIO)
        self.assertIn({"nome": "Squadra", "bit": 2}, stato["canali"])

    def test_patto_con_il_database_acceso(self):
        codice, stato, _ = self.chiedi("/api/stato")
        self.assertEqual(codice, 200)
        patto_con_il_database_acceso(self, stato)
        self.assertIs(type(stato["primo"]), int)
        self.db.psql("CREATE TABLE da_parte_patto AS SELECT * FROM cot_router; DELETE FROM cot_router;")
        try:                                                  # senza nessuna posizione: null, non un errore
            vuoto = self.chiedi("/api/stato")[1]
        finally:
            self.db.psql("INSERT INTO cot_router SELECT * FROM da_parte_patto; DROP TABLE da_parte_patto;")
        patto_con_il_database_acceso(self, vuoto)
        self.assertEqual((vuoto["primo"], vuoto["ultimo"]), (None, None))

    def test_finestra_dalla_pagina(self):
        codice, d, _ = self.chiedi(f"/api/finestra?da={INIZIO}&a={INIZIO + 9000}&canali=5")
        self.assertEqual(codice, 200)
        self.assertEqual((d["canali"], [t["nome"] for t in d["tracce"]]), (["Elicotteri"], ["I-EITC", "UCL Varese"]))
        for no in (f"/api/finestra?da={INIZIO}", f"/api/finestra?da={INIZIO}&a={INIZIO + 80 * 3600}",
                   f"/api/finestra?da={INIZIO}&a={INIZIO + 60}&canali=99",
                   f"/api/finestra?da={INIZIO}&a={INIZIO + 60}&canali=2);DROP%20TABLE%20groups;--"):
            codice, d, _ = self.chiedi(no)
            self.assertEqual(codice, 400, no)
            self.assertIn("errore", d)
        codice, corpo, testa = self.chiedi(f"/api/finestra.kmz?da={INIZIO}&a={INIZIO + 9000}")
        self.assertEqual(codice, 200)
        self.assertIn("revisione-20261124-0800.kmz", testa["Content-Disposition"])
        self.assertEqual(zipfile.ZipFile(io.BytesIO(corpo)).namelist(), ["doc.kml"])

    def test_salvare_un_intervento_e_ritrovarlo_dopo_che_il_tak_server_ha_cancellato(self):
        nostra = {"X-Takit-Revisione": "1", "Content-Type": "application/json", "X-Authentik-Username": "akadmin"}
        corpo = {"nome": "Ricerca al Campo dei Fiori", "note": "prova", "da": INIZIO + 5000, "a": INIZIO + 7000,
                 "canali": [2], "segnalibri": [{"t": INIZIO + 5650, "testo": "Ritrovamento"}]}
        # senza l'intestazione della pagina, o da un'altra origine, non si salva e non si cancella
        self.assertEqual(self.chiedi("/api/interventi", "POST", corpo, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.chiedi("/api/interventi", "POST", corpo, dict(nostra, Origin="https://altro.example"))[0], 403)
        self.assertEqual(self.chiedi("/api/interventi", "POST", dict(corpo, nome=""), nostra)[0], 400)
        self.assertEqual(self.chiedi("/api/interventi", "POST", dict(corpo, da=INIZIO - 9000, a=INIZIO - 8000), nostra)[0], 400)
        codice, scheda, _ = self.chiedi("/api/interventi", "POST", corpo,
                                        dict(nostra, Origin=f"http://127.0.0.1:{self.imp.porta}"))
        self.assertEqual(codice, 201, scheda)
        self.assertEqual((scheda["salvato_da"], scheda["canali"], scheda["conti"]["chat"]), ("akadmin", ["Squadra"], 4))
        ident = scheda["id"]
        self.assertEqual([x["id"] for x in self.chiedi("/api/interventi")[1]["interventi"]], [ident])
        # il TAK Server cancella: la copia salvata resta
        self.db.psql("CREATE TABLE da_parte AS SELECT * FROM cot_router; CREATE TABLE da_parte_chat AS SELECT * FROM cot_router_chat; "
                     "DELETE FROM cot_router; DELETE FROM cot_router_chat;")
        try:
            self.assertEqual(self.chiedi(f"/api/finestra?da={INIZIO}&a={INIZIO + 9000}")[1]["tracce"], [])
            codice, salvato, _ = self.chiedi(f"/api/interventi/{ident}")
            self.assertEqual(codice, 200)
            self.assertEqual(len(salvato["tracce"]), 7)
            self.assertEqual(salvato["salvato"]["segnalibri"], [{"t": INIZIO + 5650.0, "testo": "Ritrovamento"}])
            self.assertEqual([c["da"] for c in salvato["chat"]], ["UCL Varese", "VARESE 5", "UCL Varese", "VARESE 5"])
            self.assertEqual(self.chiedi(f"/api/interventi/{ident}.kmz")[0], 200)
        finally:
            self.db.psql("INSERT INTO cot_router SELECT * FROM da_parte; INSERT INTO cot_router_chat SELECT * FROM da_parte_chat; "
                         "DROP TABLE da_parte; DROP TABLE da_parte_chat;")
        self.assertEqual(self.chiedi(f"/api/interventi/{ident}", "PUT", {"note": "cambiate"})[0], 403)
        codice, cambiata, _ = self.chiedi(f"/api/interventi/{ident}", "PUT", {"note": "cambiate", "segnalibri": []}, nostra)
        self.assertEqual((codice, cambiata["note"], cambiata["segnalibri"], cambiata["nome"]),
                         (200, "cambiate", [], "Ricerca al Campo dei Fiori"))
        self.assertEqual(self.chiedi(f"/api/interventi/{ident}", "DELETE")[0], 403)
        self.assertEqual(self.chiedi(f"/api/interventi/{ident}", "DELETE", None, nostra)[0], 200)
        self.assertEqual(self.chiedi(f"/api/interventi/{ident}")[0], 404)
        self.assertEqual(self.chiedi("/api/interventi")[1]["interventi"], [])

    def test_con_il_database_spento_la_pagina_lo_dice(self):
        spenta = revisione.Impostazioni({"REVISIONE_DB_INDIRIZZO": "127.0.0.1", "REVISIONE_DB_PORTA": str(porta_libera()),
                                         "REVISIONE_DB_PASSWORD": "x", "REVISIONE_DATI": self.cartella,
                                         "REVISIONE_PORTA": str(porta_libera())})
        server = revisione.avvia(spenta, "127.0.0.1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def chiedi(percorso):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{spenta.porta}{percorso}", timeout=30) as r:
                        return r.status, json.loads(r.read())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read())
            codice, stato = chiedi("/api/stato")
            self.assertEqual((codice, stato["database"]), (200, False))
            self.assertIn("non risponde", stato["motivo"])
            codice, risposta = chiedi(f"/api/finestra?da={INIZIO}&a={INIZIO + 60}")
            self.assertEqual(codice, 502)
            self.assertIn("database del TAK Server", risposta["errore"])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
