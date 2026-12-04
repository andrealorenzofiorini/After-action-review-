# Revisione degli interventi (after action review) per TAK

Una pagina che fa rivedere un intervento finito: su una mappa e una linea del tempo, chi era dove e che cosa si è
scritto in chat. Legge il database del TAK Server senza poterlo cambiare.

È un modulo di [takit-stack](https://github.com/andrealorenzofiorini/Takit-stack): lo stack lo scarica da qui, lo
controlla e lo accende. Qui c'è solo il programma; l'installazione sta nello stack (`moduli/revisione`).

## Che cosa fa

- Scelta di giorno, orario e canali.
- Mappa con le scie, una riga per nominativo sulla linea del tempo (con i tratti senza posizioni), chat che scorrono
  insieme al replay.
- Segnalibri sui momenti importanti.
- "Salva questo intervento": una copia della finestra di tempo, che resta anche dopo che il TAK Server ha cancellato
  i dati (conservazione dei dati).
- Esportazione KMZ e verbale in Markdown.

## Com'è fatto

| Dove | Che cosa |
|---|---|
| `app/revisione.py` | Il programma: pagina, domande al database, interventi salvati, KMZ |
| `app/pg.py` | Il collegamento a PostgreSQL, con la sola libreria di Python |
| `app/pagina.html`, `.css`, `.js` | La pagina, senza librerie esterne |
| `utente.sql` | L'utente del database che può solo leggere tre tabelle (`cot_router`, `cot_router_chat`, `groups`) |
| `FORMATO` | Il patto con lo stack: cambia solo se cambia quello che lo stack deve fare per installarlo |
| `prove/` | Le prove, anche contro un PostgreSQL vero se c'è |
| `strumenti/pacchetto.sh` | Fa il pacchetto della release |

Solo libreria standard di Python (3.10 o più recente). Gira nell'immagine ufficiale di Python, senza installare niente.

Impostazioni, tutte da variabili: `REVISIONE_DB_INDIRIZZO`, `REVISIONE_DB_PORTA`, `REVISIONE_DB_NOME`,
`REVISIONE_DB_UTENTE`, `REVISIONE_DB_PASSWORD`, `REVISIONE_DATI`, `REVISIONE_PORTA`.

La pagina non ha un login suo: va messa dietro a un login (nello stack: Authentik, solo amministratori).

## Prove

```
python3 -m unittest discover -s prove -p "prova_*.py"
```

Le prove con PostgreSQL non partono da amministratore (`root`).

## Versioni

La versione è scritta in `app/revisione.py` (`VERSIONE`). A ogni modifica su `main`, se le prove passano e quella
versione non ha ancora una release, GitHub la crea da solo con `takit-revisione.tar.gz` e `SHA256SUMS`.
Per rilasciare: alzare `VERSIONE` e pubblicare su `main`.

## Licenza

AGPL-3.0-or-later. L'idea della linea del tempo con le chat viene da Pinecone (MilUX); nessun codice preso da lì.
