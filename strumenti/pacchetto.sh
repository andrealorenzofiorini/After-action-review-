#!/usr/bin/env bash
# Fa il pacchetto che takit-stack scarica dalla release: takit-revisione.tar.gz e il suo SHA256SUMS.
# Dentro: app/ (il programma, la pagina, il carattere del verbale con la sua licenza), utente.sql, FORMATO (il patto
# con lo stack), VERSIONE, LICENSE.
# Rifatto due volte da' lo stesso file, byte per byte: cosi' l'impronta si puo' controllare da un'altra macchina.
#   bash strumenti/pacchetto.sh [cartella di uscita, se manca: fuori/]
set -euo pipefail
RADICE=$(cd "$(dirname "$0")/.." && pwd)
FUORI=${1:-$RADICE/fuori}
versione=$(sed -n 's/^VERSIONE = "\([0-9][0-9.]*\)"$/\1/p' "$RADICE/app/revisione.py")
[[ "$versione" =~ ^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$ ]] || { echo "ERRORE: non trovo la versione in app/revisione.py" >&2; exit 1; }
lavoro=$(mktemp -d)
trap 'rm -rf "$lavoro"' EXIT
mkdir -p "$lavoro/app" "$FUORI"
for f in revisione.py pg.py verbale.py pagina.html pagina.css pagina.js icona.svg \
         AtkinsonHyperlegibleNext-Regular.ttf AtkinsonHyperlegibleNext-Bold.ttf OFL-AtkinsonHyperlegibleNext.txt; do
    install -m 644 "$RADICE/app/$f" "$lavoro/app/$f"
done
install -m 644 "$RADICE/utente.sql" "$RADICE/FORMATO" "$RADICE/LICENSE" "$lavoro/"
printf '%s\n' "$versione" > "$lavoro/VERSIONE"
chmod 644 "$lavoro/VERSIONE"; chmod 755 "$lavoro/app"
tar --sort=name --mtime='2026-01-01 00:00:00Z' --owner=0 --group=0 --numeric-owner --format=gnu \
    -C "$lavoro" -cf - FORMATO LICENSE VERSIONE app utente.sql | gzip -n -9 > "$FUORI/takit-revisione.tar.gz"
(cd "$FUORI" && sha256sum takit-revisione.tar.gz > SHA256SUMS)
echo "takit-revisione $versione: $(cut -d' ' -f1 "$FUORI/SHA256SUMS")"
