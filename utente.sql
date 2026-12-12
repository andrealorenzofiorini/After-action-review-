-- L'utente con cui la pagina della revisione legge il database del TAK Server. Lo applica servizi/prepara.sh, da
-- dentro il contenitore del database, a ogni installazione (si puo' rilanciare: rimette tutto com'e' scritto qui).
-- Puo' solo leggere tre tabelle. Non puo' scrivere, creare, cancellare, ne' leggere il resto (utenti, missioni, file).
-- @PASSWORD@ e' sostituito con il segreto REVISIONE_DB_PASSWORD (solo lettere, cifre, "_" e "-").
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'takit_revisione') THEN
    CREATE ROLE takit_revisione;
  END IF;
END
$$;
ALTER ROLE takit_revisione LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '@PASSWORD@';
ALTER ROLE takit_revisione SET default_transaction_read_only = on;
ALTER ROLE takit_revisione SET statement_timeout = '90s';
-- Ora universale: servertime ha il fuso, e il database del TAK Server ha l'orologio di New York. Un orario scritto senza
-- fuso sarebbe letto come ora di New York (dalla 1.1.1; il programma lo mette anche alla sessione).
ALTER ROLE takit_revisione SET timezone = 'UTC';
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM takit_revisione;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM takit_revisione;
GRANT USAGE ON SCHEMA public TO takit_revisione;
GRANT SELECT ON cot_router, cot_router_chat, groups TO takit_revisione;
