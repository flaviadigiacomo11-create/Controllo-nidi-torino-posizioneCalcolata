
import io
import os
import re
import sys
import time
import unicodedata
from urllib.parse import urljoin

import requests
import pdfplumber
from bs4 import BeautifulSoup


# ============================================================
# CONFIGURAZIONE
# ============================================================

PAGINA_COMUNE = (
    "https://www.comune.torino.it/schede-informative/"
    "graduatoria-nidi-dinfanzia-comunali-convenzione-sezioni-primavera-convenzione"
)

CODICE_UTENTE = "NID-45718-2026"
FREQUENZA = "Tempo lungo"

NIDI = [
    {
        "nome": "Il Cerchio",
        "indirizzo": "Servais 62",
    },
    {
        "nome": "Peter Pan",
        "indirizzo": "Beaumont 58",
    },
    {
        "nome": "Gianni Rodari",
        "indirizzo": "Fossano 16/B",
    },
]

TIMEOUT = 60
TENTATIVI_DOWNLOAD = 3

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
    )
}


# ============================================================
# FUNZIONI GENERALI
# ============================================================

def normalizza(testo):
    """Normalizza testo per confronti robusti."""
    testo = unicodedata.normalize("NFKD", str(testo))
    testo = "".join(
        c for c in testo
        if not unicodedata.combining(c)
    )
    testo = testo.lower()
    testo = re.sub(r"\s+", " ", testo)
    return testo.strip()


def scarica_con_retry(url):
    """Scarica un PDF con più tentativi."""
    ultimo_errore = None

    for tentativo in range(1, TENTATIVI_DOWNLOAD + 1):
        try:
            risposta = requests.get(
                url,
                headers=HEADERS,
                timeout=TIMEOUT
            )
            risposta.raise_for_status()

            contenuto = risposta.content

            if not contenuto.startswith(b"%PDF"):
                raise ValueError(
                    "Il contenuto scaricato non sembra essere un PDF."
                )

            return contenuto

        except Exception as errore:
            ultimo_errore = errore
            print(
                f"Tentativo {tentativo}/{TENTATIVI_DOWNLOAD} "
                f"fallito per {url}: {errore}"
            )

            if tentativo < TENTATIVI_DOWNLOAD:
                time.sleep(3 * tentativo)

    raise RuntimeError(
        f"Download non riuscito dopo "
        f"{TENTATIVI_DOWNLOAD} tentativi: {ultimo_errore}"
    )


# ============================================================
# INDIVIDUAZIONE AUTOMATICA DEI PDF
# ============================================================

def trova_pdf_nido(nome_nido):
    """
    Cerca nella pagina ufficiale il PDF Tempo Lungo
    del nido indicato.
    """

    risposta = requests.get(
        PAGINA_COMUNE,
        headers=HEADERS,
        timeout=TIMEOUT
    )
    risposta.raise_for_status()

    soup = BeautifulSoup(risposta.text, "html.parser")

    risultati = []

    for link in soup.find_all("a", href=True):

        testo_link = link.get_text(" ", strip=True)

        # Cerchiamo esclusivamente il collegamento Tempo Lungo.
        if "tempo lungo" not in normalizza(testo_link):
            continue

        # Il contesto del link contiene normalmente il nome del nido.
        contesto = link.find_parent("li")

        if contesto is None:
            contesto = link.parent

        testo_contesto = contesto.get_text(" ", strip=True)

        # Se il contesto è troppo piccolo, risaliamo nell'HTML.
        if normalizza(nome_nido) not in normalizza(testo_contesto):
            genitore = contesto.parent

            if genitore is not None:
                testo_contesto = genitore.get_text(" ", strip=True)

        if normalizza(nome_nido) not in normalizza(testo_contesto):
            continue

        if "tempo lungo" not in normalizza(testo_contesto):
            continue

        url_pdf = urljoin(PAGINA_COMUNE, link["href"])

        if url_pdf not in risultati:
            risultati.append(url_pdf)

    if len(risultati) == 0:
        raise RuntimeError(
            f"PDF Tempo Lungo non trovato per {nome_nido}."
        )

    if len(risultati) > 1:
        raise RuntimeError(
            f"Trovati più PDF per {nome_nido}: {risultati}"
        )

    return risultati[0]


# ============================================================
# RICONOSCIMENTO DELLA FASCIA D'ETA'
# ============================================================

def estrai_fascia_eta(testo_pagina):
    """
    Estrae la fascia d'età dalla testata della pagina.
    """

    testo = re.sub(r"\s+", " ", testo_pagina)

    match = re.search(
        r"Fascia\s+d['’]eta\s*:\s*(.*?)"
        r"\s*TIPO\s+FREQUENZA\s*:",
        testo,
        flags=re.IGNORECASE
    )

    if match:
        return normalizza(match.group(1))

    return None


# ============================================================
# PARSING DELLE PREFERENZE
# ============================================================

def parse_preferenza(testo):
    """
    Estrae:
    - numero preferenza
    - nome nido
    - frequenza
    - stato

    Esempio:
    1) Il Cerchio, Servais 62 (Via) -
       Tempo lungo - In graduatoria
    """

    testo = re.sub(r"\s+", " ", testo).strip()

    match = re.match(
        r"^\s*(\d+)\)\s*(.*?)\s*-\s*"
        r"(Tempo\s+(?:lungo|breve))\s*-\s*(.*?)\s*$",
        testo,
        flags=re.IGNORECASE
    )

    if not match:
        return None

    numero = int(match.group(1))
    descrizione_nido = match.group(2).strip()
    frequenza = match.group(3).strip()
    stato = match.group(4).strip()

    # Il nome del nido è la parte precedente all'indirizzo.
    nome_nido = descrizione_nido.split(",", 1)[0].strip()

    return {
        "numero": numero,
        "nome_nido": nome_nido,
        "frequenza": normalizza(frequenza),
        "stato": stato,
        "testo": testo,
    }


# ============================================================
# PARSING COMPLETO DEL PDF
# ============================================================

def leggi_record_pdf(contenuto_pdf):
    """
    Ricostruisce i record dei candidati.

    CORREZIONE IMPORTANTE:
    Nel testo estratto dal PDF la preferenza 1) può comparire
    PRIMA della riga con posizione e codice del candidato.

    Quindi:
    - la preferenza 1) viene conservata temporaneamente;
    - viene assegnata al successivo candidato individuato;
    - le preferenze 2), 3), ecc. vengono assegnate al candidato
      già aperto;
    - quando compare una nuova preferenza 1), il record precedente
      viene chiuso.

    La fascia d'età viene mantenuta separata per ogni record.
    """

    record_finali = []

    candidato_corrente = None
    prima_preferenza_in_attesa = None

    fascia_corrente = None

    regex_candidato = re.compile(
        r"^\s*(\d+)\s+"
        r"(NID-\d+-\d+)\s+"
        r"(\d+)\s*$"
    )

    regex_preferenza = re.compile(
        r"^\s*(\d+)\)\s*(.*)$"
    )

    def chiudi_candidato():
        nonlocal candidato_corrente

        if candidato_corrente is not None:
            record_finali.append(candidato_corrente)

        candidato_corrente = None

    with pdfplumber.open(io.BytesIO(contenuto_pdf)) as pdf:

        for pagina in pdf.pages:

            testo_pagina = pagina.extract_text()

            if not testo_pagina:
                continue

            nuova_fascia = estrai_fascia_eta(testo_pagina)

            if nuova_fascia:

                if (
                    fascia_corrente is not None
                    and nuova_fascia != fascia_corrente
                ):
                    chiudi_candidato()
                    prima_preferenza_in_attesa = None

                fascia_corrente = nuova_fascia

            righe = testo_pagina.splitlines()

            for riga in righe:

                riga = riga.strip()

                if not riga:
                    continue

                # ------------------------------------------------
                # 1. RIGA DEL CANDIDATO
                # ------------------------------------------------

                match_candidato = regex_candidato.match(riga)

                if match_candidato:

                    chiudi_candidato()

                    posizione = int(match_candidato.group(1))
                    codice = match_candidato.group(2)
                    punteggio = int(match_candidato.group(3))

                    candidato_corrente = {
                        "posizione": posizione,
                        "codice": codice,
                        "punteggio": punteggio,
                        "fascia_eta": fascia_corrente,
                        "preferenze": {},
                    }

                    # La preferenza 1) precedente appartiene
                    # proprio a questo candidato.
                    if prima_preferenza_in_attesa is not None:

                        candidato_corrente["preferenze"][1] = (
                            prima_preferenza_in_attesa
                        )

                        prima_preferenza_in_attesa = None

                    continue

                # ------------------------------------------------
                # 2. RIGA DI UNA PREFERENZA
                # ------------------------------------------------

                match_preferenza = regex_preferenza.match(riga)

                if match_preferenza:

                    numero = int(match_preferenza.group(1))
                    contenuto = match_preferenza.group(2).strip()

                    testo_preferenza = (
                        f"{numero}) {contenuto}"
                    )

                    # Nuova preferenza 1).
                    if numero == 1:

                        if (
                            candidato_corrente is not None
                            and 1 not in candidato_corrente["preferenze"]
                        ):
                            # Caso alternativo: la preferenza 1)
                            # viene estratta dopo la riga candidato.
                            candidato_corrente["preferenze"][1] = (
                                testo_preferenza
                            )

                        else:
                            # Caso verificato nei PDF:
                            # la preferenza 1) precede il candidato
                            # successivo.
                            chiudi_candidato()

                            prima_preferenza_in_attesa = (
                                testo_preferenza
                            )

                    else:

                        if candidato_corrente is not None:

                            candidato_corrente["preferenze"][numero] = (
                                testo_preferenza
                            )

                    continue

                # ------------------------------------------------
                # 3. EVENTUALI RIGHE SPEZZATE
                # ------------------------------------------------

                # Se una preferenza è stata spezzata su più righe,
                # aggiungiamo la continuazione all'ultima preferenza.
                if candidato_corrente is not None:

                    if candidato_corrente["preferenze"]:

                        numeri = list(
                            candidato_corrente["preferenze"].keys()
                        )

                        ultimo_numero = max(numeri)

                        if not re.search(
                            r"Pagina\s+\d+\s+di\s+\d+",
                            riga,
                            flags=re.IGNORECASE
                        ):
                            candidato_corrente["preferenze"][
                                ultimo_numero
                            ] += " " + riga

                elif prima_preferenza_in_attesa is not None:

                    prima_preferenza_in_attesa += " " + riga

        chiudi_candidato()

    if not record_finali:
        raise RuntimeError(
            "Nessun candidato trovato nel PDF. "
            "Possibile errore di estrazione del documento."
        )

    return record_finali


# ============================================================
# RICERCA DELLA PREFERENZA ESATTA
# ============================================================

def trova_stato_preferenza(record, nome_nido):
    """
    Restituisce lo stato della preferenza corrispondente
    ESATTAMENTE al nido richiesto e a Tempo Lungo.

    Non considera le preferenze di altri nidi.
    """

    preferenze = record["preferenze"]

    trovate = []

    for numero in sorted(preferenze.keys()):

        preferenza = parse_preferenza(
            preferenze[numero]
        )

        if preferenza is None:
            continue

        if (
            normalizza(preferenza["nome_nido"])
            == normalizza(nome_nido)
            and preferenza["frequenza"]
            == normalizza(FREQUENZA)
        ):
            trovate.append(preferenza["stato"])

    if len(trovate) == 0:
        return None

    if len(trovate) > 1:
        raise RuntimeError(
            f"Più preferenze corrispondenti per {nome_nido} "
            f"nel candidato {record['codice']}."
        )

    return trovate[0]


# ============================================================
# CALCOLO DELLA POSIZIONE EFFETTIVA
# ============================================================

def calcola_posizione_effettiva(record_pdf, nome_nido):
    """
    Regole di calcolo:

    1. Individua il candidato con il codice dell'utente.
    2. Recupera la sua posizione nominale.
    3. Considera esclusivamente i candidati precedenti.
    4. Considera esclusivamente la stessa fascia d'età.
    5. Per ogni candidato precedente controlla SOLO la
       preferenza relativa al nido e alla frequenza del PDF.
    6. Conta esclusivamente gli stati "In graduatoria".
    7. Posizione effettiva = candidati ancora in graduatoria + 1.

    Se mancano dati o posizioni, interrompe il calcolo.
    """

    candidati_utente = [
        r for r in record_pdf
        if r["codice"] == CODICE_UTENTE
    ]

    if len(candidati_utente) == 0:
        raise RuntimeError(
            f"Codice {CODICE_UTENTE} non trovato nel PDF."
        )

    if len(candidati_utente) > 1:
        raise RuntimeError(
            f"Codice {CODICE_UTENTE} presente più volte nel PDF."
        )

    utente = candidati_utente[0]

    posizione_nominale = utente["posizione"]
    fascia_utente = utente["fascia_eta"]

    if not fascia_utente:
        raise RuntimeError(
            "Fascia d'età del candidato non identificata."
        )

    stato_utente = trova_stato_preferenza(
        utente,
        nome_nido
    )

    if stato_utente is None:
        raise RuntimeError(
            f"Non trovo la preferenza esatta "
            f"{nome_nido} - {FREQUENZA} "
            f"per il codice utente."
        )

    # Solo candidati precedenti, nella stessa fascia d'età.
    precedenti = [
        r for r in record_pdf
        if (
            r["fascia_eta"] == fascia_utente
            and r["posizione"] < posizione_nominale
        )
    ]

    # Controllo di completezza: devono esserci tutte le
    # posizioni precedenti, senza buchi o duplicati.
    posizioni = [r["posizione"] for r in precedenti]

    if len(posizioni) != len(set(posizioni)):
        raise RuntimeError(
            "Posizioni duplicate nella fascia d'età."
        )

    attese = set(range(1, posizione_nominale))
    presenti = set(posizioni)

    mancanti = sorted(attese - presenti)

    if mancanti:
        raise RuntimeError(
            "Parsing incompleto: mancano le posizioni "
            f"precedenti {mancanti[:20]}."
        )

    ancora_in_graduatoria = 0
    non_piu_in_graduatoria = 0
    senza_preferenza = 0

    dettagli = []

    for candidato in precedenti:

        stato = trova_stato_preferenza(
            candidato,
            nome_nido
        )

        if stato is None:
            senza_preferenza += 1
            continue

        if normalizza(stato) == "in graduatoria":

            ancora_in_graduatoria += 1

        else:

            non_piu_in_graduatoria += 1

        dettagli.append({
            "posizione": candidato["posizione"],
            "codice": candidato["codice"],
            "stato": stato,
        })

    posizione_effettiva = (
        ancora_in_graduatoria + 1
    )

    return {
        "nido": nome_nido,
        "posizione_nominale": posizione_nominale,
        "posizione_effettiva": posizione_effettiva,
        "stato_utente": stato_utente,
        "fascia_eta": fascia_utente,
        "precedenti_analizzati": len(precedenti),
        "ancora_in_graduatoria": ancora_in_graduatoria,
        "non_piu_in_graduatoria": non_piu_in_graduatoria,
        "senza_preferenza": senza_preferenza,
    }


# ============================================================
# CONTROLLO DI UN SINGOLO NIDO
# ============================================================

def controlla_nido(nido):

    nome_nido = nido["nome"]

    print(f"\nControllo: {nome_nido}")

    url_pdf = trova_pdf_nido(nome_nido)

    print(f"PDF trovato: {url_pdf}")

    contenuto_pdf = scarica_con_retry(url_pdf)

    record = leggi_record_pdf(contenuto_pdf)

    risultato = calcola_posizione_effettiva(
        record,
        nome_nido
    )

    risultato["url_pdf"] = url_pdf

    return risultato


# ============================================================
# TELEGRAM
# ============================================================

def invia_telegram(messaggio):

    token = os.environ.get("TELEGRAM_BOT_TOKEN")

    chat_ids = (
        os.environ.get("TELEGRAM_CHAT_IDS")
        or os.environ.get("TELEGRAM_CHAT_ID")
        or ""
    )

    if not token:
        raise RuntimeError(
            "Secret TELEGRAM_BOT_TOKEN mancante."
        )

    if not chat_ids.strip():
        raise RuntimeError(
            "Secret TELEGRAM_CHAT_ID o TELEGRAM_CHAT_IDS mancante."
        )

    destinatari = [
        x.strip()
        for x in chat_ids.split(",")
        if x.strip()
    ]

    url = (
        f"https://api.telegram.org/bot{token}/sendMessage"
    )

    for chat_id in destinatari:

        risposta = requests.post(
            url,
            json={
                "chat_id": chat_id,
                "text": messaggio,
                "disable_web_page_preview": True,
            },
            timeout=30
        )

        risposta.raise_for_status()

        dati = risposta.json()

        if not dati.get("ok"):
            raise RuntimeError(
                f"Errore Telegram per chat {chat_id}: {dati}"
            )

        print(f"Messaggio Telegram inviato a {chat_id}")


# ============================================================
# CREAZIONE DEL RIEPILOGO
# ============================================================

def crea_messaggio(risultati, errori):

    data = time.strftime("%d/%m/%Y %H:%M")

    righe = [
        "📊 CONTROLLO GRADUATORIE NIDI TORINO",
        f"Data controllo: {data}",
        f"Codice domanda: {CODICE_UTENTE}",
        "",
        "Nido | Posizione nominale | Posizione effettiva | Stato",
        "-----------------------------------------------",
    ]

    for risultato in risultati:

        righe.append(
            f"{risultato['nido']} | "
            f"{risultato['posizione_nominale']} | "
            f"{risultato['posizione_effettiva']} | "
            f"{risultato['stato_utente']}"
        )

    if errori:

        righe.extend([
            "",
            "⚠️ VERIFICA NON COMPLETATA",
            "Uno o più PDF non sono stati verificati:",
        ])

        for nome_nido, errore in errori:
            righe.append(
                f"- {nome_nido}: {errore}"
            )

    else:

        righe.extend([
            "",
            "✅ Controllo completato per tutti e tre i nidi.",
        ])

    righe.extend([
        "",
        "Criterio: vengono conteggiati soltanto i candidati "
        "precedenti ancora 'In graduatoria' nella preferenza "
        "esatta del nido e della frequenza.",
    ])

    return "\n".join(righe)


# ============================================================
# PROGRAMMA PRINCIPALE
# ============================================================

def main():

    risultati = []
    errori = []

    print("AVVIO CONTROLLO GRADUATORIE NIDI TORINO")

    for nido in NIDI:

        try:

            risultato = controlla_nido(nido)

            risultati.append(risultato)

            print(
                f"{risultato['nido']}: "
                f"nominale {risultato['posizione_nominale']}, "
                f"effettiva {risultato['posizione_effettiva']}, "
                f"stato {risultato['stato_utente']}"
            )

        except Exception as errore:

            print(
                f"ERRORE {nido['nome']}: {errore}"
            )

            errori.append((
                nido["nome"],
                str(errore)
            ))

    messaggio = crea_messaggio(
        risultati,
        errori
    )

    print("\n" + messaggio)

    # Invia comunque il riepilogo, anche se un PDF
    # non è stato possibile verificare.
    invia_telegram(messaggio)

    # GitHub Actions segnalerà l'esecuzione come fallita
    # se uno o più PDF non sono stati verificati.
    if errori:
        sys.exit(1)


if __name__ == "__main__":
    main()
