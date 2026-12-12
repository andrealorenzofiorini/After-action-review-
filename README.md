# Revisione degli interventi (after action review) per TAK

Una pagina che fa rivedere un intervento finito: su una mappa e una linea del tempo, chi era dove e che cosa si è
scritto in chat. Legge il database del TAK Server senza poterlo cambiare.

È un modulo di [takit-stack](https://github.com/andrealorenzofiorini/Takit-stack): lo stack lo scarica da qui, lo
controlla e lo accende. Qui c'è solo il programma; l'installazione sta nello stack (`moduli/revisione`).

## Che cosa fa

- Scelta di giorno, orario e canali.
- Mappa con le scie, una riga per nominativo sulla linea del tempo (con i tratti senza posizioni), chat che scorrono
  insieme al replay.
- Le forme disegnate sulla mappa (zone, rettangoli, cerchi, linee, percorsi) compaiono nel momento in cui sono state
  messe, con il loro colore. Di una forma cambiata più volte si vede l'ultima versione.
- La linea del tempo si ingrandisce (pulsanti − e +, oppure Ctrl e rotella) fino a due minuti: la striscia in cima
  mostra dove si è, e trascinandola ci si sposta. Durante il replay la vista segue il cursore.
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

## Patto con lo stack

Lo stack non guarda dentro il programma: per sapere come sta fa due domande alla pagina, e si fida delle risposte.
Sono fissate dalle prove `PattoConLoStack` e `test_patto_con_il_database_acceso`.

| Domanda | Risposta (JSON, sempre 200) |
|---|---|
| `GET /api/salute` | `{"versione": "X.Y.Z"}` |
| `GET /api/stato` | `versione` (testo), `database` (vero o falso), `salvati` (intero), `fuso_del_tak` (intero, dalla 1.1.1 sempre `0`: resta per gli stack che lo leggono). Con `database` vero: `canali` (elenco di `{nome, bit}`), `primo` e `ultimo` (secondi dal 1970, oppure `null` se non c'è nessuna posizione). Con `database` falso: `motivo` (testo) |
| `GET /` | La pagina: risposta 200, `text/html`, con "Revisione" nel `<title>`. Lo stack la apre per sapere se si vede davvero (dalla `2.4.6`) |

Cambiare un nome o un tipo di questi dati, i file del pacchetto o quello che `utente.sql` si aspetta vuol dire
cambiare il patto: si alza il numero in `FORMATO` e si adegua lo stack prima di rilasciare. Aggiungere dati nuovi no.

## Orari

`servertime` ha il fuso in `cot_router` (dalla V8 del TAK Server) e in `cot_router_chat`, e lo scrive il database: è un
istante. Il programma lo confronta con istanti e lavora in ora universale, anche se il database del TAK Server ha un
altro orologio (sul laboratorio, New York). Le prove girano con il database di prova a New York apposta.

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

AGPL-3.0-or-later. I colori e l'icona sono quelli del marchio takit. L'idea della linea del tempo con le chat viene da Pinecone (MilUX); nessun codice preso da lì.
