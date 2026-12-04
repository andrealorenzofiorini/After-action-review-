"""Un collegamento a PostgreSQL fatto con la sola libreria di Python: quanto basta per fare domande e leggere righe.

Perche' scritto qui: la pagina della revisione gira nell'immagine ufficiale di Python, senza niente di installato
sopra (nessuna immagine da costruire, niente scaricato da altri al momento dell'installazione). Di PostgreSQL usa il
"protocollo 3" nella forma piu' semplice: una domanda di testo, righe di testo. Sa presentarsi con una password nei
tre modi che un server puo' chiedere (in chiaro, md5, SCRAM-SHA-256).

Chi lo usa non mette mai dentro una domanda un testo arrivato da fuori: solo numeri interi (vedi revisione.py).
"""
import base64
import hashlib
import hmac
import os
import socket
import struct
from typing import Dict, Iterator, List, Optional, Tuple


class ErroreDatabase(Exception):
    """Il database ha rifiutato il collegamento o la domanda."""


def _md5(password: str, utente: str, sale: bytes) -> str:
    dentro = hashlib.md5((password + utente).encode()).hexdigest()
    return "md5" + hashlib.md5(dentro.encode() + sale).hexdigest()


class Collegamento:
    def __init__(self, indirizzo: str, porta: int, database: str, utente: str, password: str, attesa: float = 30.0):
        self.utente, self.password = utente, password
        try:
            self.filo = socket.create_connection((indirizzo, porta), timeout=attesa)
        except OSError as e:
            raise ErroreDatabase(f"il database non risponde a {indirizzo}:{porta} ({e})")
        self.resto = b""
        try:
            self._presentati(database)
        except Exception:
            self.chiudi()
            raise

    # --- pezzi del protocollo -------------------------------------------------------------------------------
    def _manda(self, tipo: bytes, corpo: bytes) -> None:
        self.filo.sendall(tipo + struct.pack("!I", len(corpo) + 4) + corpo)

    def _leggi_esatti(self, quanti: int) -> bytes:
        while len(self.resto) < quanti:
            try:
                pezzo = self.filo.recv(65536)
            except OSError as e:
                raise ErroreDatabase(f"il collegamento al database si è interrotto ({e})")
            if not pezzo:
                raise ErroreDatabase("il database ha chiuso il collegamento")
            self.resto += pezzo
        fuori, self.resto = self.resto[:quanti], self.resto[quanti:]
        return fuori

    def _messaggio(self) -> Tuple[bytes, bytes]:
        testa = self._leggi_esatti(5)
        lungo = struct.unpack("!I", testa[1:])[0]
        if lungo < 4 or lungo > (1 << 30):
            raise ErroreDatabase("risposta del database non riconosciuta")
        return testa[:1], self._leggi_esatti(lungo - 4)

    @staticmethod
    def _errore(corpo: bytes) -> str:
        campi = {}
        for pezzo in corpo.split(b"\x00"):
            if pezzo:
                campi[pezzo[:1]] = pezzo[1:].decode("utf-8", "replace")
        return campi.get(b"M", "errore senza testo")

    def _presentati(self, database: str) -> None:
        voci = ("user", self.utente, "database", database, "client_encoding", "UTF8",
                "application_name", "takit-revisione")
        corpo = struct.pack("!I", 196608) + b"".join(v.encode() + b"\x00" for v in voci) + b"\x00"
        self.filo.sendall(struct.pack("!I", len(corpo) + 4) + corpo)
        scram: Dict[str, bytes] = {}
        while True:
            tipo, corpo = self._messaggio()
            if tipo == b"E":
                raise ErroreDatabase(self._errore(corpo))
            if tipo == b"R":
                modo = struct.unpack("!I", corpo[:4])[0]
                if modo == 0:
                    continue
                if modo == 3:
                    self._manda(b"p", self.password.encode() + b"\x00")
                elif modo == 5:
                    self._manda(b"p", _md5(self.password, self.utente, corpo[4:8]).encode() + b"\x00")
                elif modo == 10:
                    if b"SCRAM-SHA-256" not in corpo[4:].split(b"\x00"):
                        raise ErroreDatabase("il database chiede un modo di presentarsi che questo programma non conosce")
                    scram["casuale"] = base64.b64encode(os.urandom(18))
                    scram["primo"] = b"n=,r=" + scram["casuale"]
                    primo = b"n,," + scram["primo"]
                    self._manda(b"p", b"SCRAM-SHA-256\x00" + struct.pack("!I", len(primo)) + primo)
                elif modo == 11:
                    self._manda(b"p", self._scram_secondo(scram, corpo[4:]))
                elif modo == 12:
                    atteso = b"v=" + base64.b64encode(scram["firma_del_server"])
                    if not hmac.compare_digest(corpo[4:], atteso):
                        raise ErroreDatabase("il database non ha dimostrato di conoscere la password")
                else:
                    raise ErroreDatabase(f"il database chiede un modo di presentarsi non previsto ({modo})")
            elif tipo == b"Z":
                return
            # S (impostazioni), K (chiave per interrompere), N (avvisi): non servono

    def _scram_secondo(self, scram: Dict[str, bytes], dal_server: bytes) -> bytes:
        campi = dict(p.split(b"=", 1) for p in dal_server.split(b","))
        if not campi[b"r"].startswith(scram["casuale"]):
            raise ErroreDatabase("risposta del database non valida durante la presentazione")
        sale, giri = base64.b64decode(campi[b"s"]), int(campi[b"i"])
        salata = hashlib.pbkdf2_hmac("sha256", self.password.encode(), sale, giri)
        chiave_client = hmac.new(salata, b"Client Key", hashlib.sha256).digest()
        chiave_server = hmac.new(salata, b"Server Key", hashlib.sha256).digest()
        senza_prova = b"c=biws,r=" + campi[b"r"]
        tutto = scram["primo"] + b"," + dal_server + b"," + senza_prova
        firma = hmac.new(hashlib.sha256(chiave_client).digest(), tutto, hashlib.sha256).digest()
        prova = bytes(a ^ b for a, b in zip(chiave_client, firma))
        scram["firma_del_server"] = hmac.new(chiave_server, tutto, hashlib.sha256).digest()
        return senza_prova + b",p=" + base64.b64encode(prova)

    # --- quello che si usa ----------------------------------------------------------------------------------
    def righe(self, domanda: str) -> Iterator[List[Optional[str]]]:
        """Fa una domanda e da' le righe una alla volta, ogni valore come testo (None per un valore vuoto)."""
        self._manda(b"Q", domanda.encode("utf-8") + b"\x00")
        errore = None
        while True:
            tipo, corpo = self._messaggio()
            if tipo == b"D":
                if errore is not None:
                    continue
                quante = struct.unpack("!H", corpo[:2])[0]
                posto, riga = 2, []
                for _ in range(quante):
                    lungo = struct.unpack("!i", corpo[posto:posto + 4])[0]
                    posto += 4
                    if lungo < 0:
                        riga.append(None)
                    else:
                        riga.append(corpo[posto:posto + lungo].decode("utf-8", "replace"))
                        posto += lungo
                yield riga
            elif tipo == b"E":
                errore = self._errore(corpo)
            elif tipo == b"Z":
                if errore is not None:
                    raise ErroreDatabase(errore)
                return

    def tutte(self, domanda: str) -> List[List[Optional[str]]]:
        return list(self.righe(domanda))

    def chiudi(self) -> None:
        try:
            self.filo.sendall(b"X" + struct.pack("!I", 4))
        except OSError:
            pass
        try:
            self.filo.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.chiudi()
