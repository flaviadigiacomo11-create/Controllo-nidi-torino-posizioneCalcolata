
import io
import re
import requests
import pdfplumber
from bs4 import BeautifulSoup

CODICE = "NID-45718-2026"

URL = "https://www.comune.torino.it/schede-informative/graduatoria-nidi-dinfanzia-comunali-convenzione-sezioni-primavera-convenzione"

NIDI_DA_CONTROLLARE = [
    "Il Cerchio",
    "Peter Pan",
    "Gianni Rodari"
]

# Denominazione esatta delle preferenze nei PDF
NOMI_COMPLETI_NIDI = {
    "Il Cerchio": "Il Cerchio, Servais 62 (Via)",
    "Peter Pan": "Peter Pan, Beaumont 58 (Via)",
    "Gianni Rodari": "Gianni Rodari, Fossano 16/B (Via)"
}

headers = {
    "User-Agent": "Mozilla/5.0"
}


# ==========================================
# CONFIGURAZIONE TELEGRAM
# ==========================================

def invia_telegram(messaggio):

    TELEGRAM_TOKEN = "INSERISCI_TOKEN_BOT"
    TELEGRAM_CHAT_ID = "INSERISCI_CHAT_ID_GRUPPO"

    url_telegram = (
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    )

    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": messaggio
    }

    risposta = requests.post(
        url_telegram,
        data=payload,
        timeout=30
    )

    risposta.raise_for_status()

    risultato = risposta.json()

    if not risultato.get("ok"):
        raise Exception(f"Errore Telegram: {risultato}")

    print("Messaggio Telegram inviato correttamente.")


# ==========================================
# RICERCA PDF
# ==========================================

def trova_pdf():

    r = requests.get(URL, headers=headers, timeout=30)
    r.raise_for_status()

    soup = BeautifulSoup(r.text, "html.parser")

    pdf_trovati = {}

    for li in soup.find_all("li"):

        testo_completo = li.get_text(" ", strip=True)

        for nido in NIDI_DA_CONTROLLARE:

            if nido.lower() in testo_completo.lower():

                for link in li.find_all("a", href=True):

                    testo_link = link.get_text(" ", strip=True)

                    if "tempo lungo" in testo_link.lower():

                        href = link["href"]

                        if href.startswith("/"):
                            href = "https://www.comune.torino.it" + href

                        pdf_trovati[nido] = href

                        print(f"Trovato PDF {nido}")
                        print(href)

    return pdf_trovati


# ==========================================
# ESTRAZIONE DEI SINGOLI CANDIDATI
# ==========================================

def rileva_frequenza_pdf(testo):

    intestazione = testo[:5000].lower()

    match = re.search(
        r"tempo\s+(lungo|breve)",
        intestazione
    )

    if not match:
        raise ValueError(
            "Impossibile identificare Tempo Lungo o Tempo Breve "
            "nell'intestazione del PDF."
        )

    return "Tempo " + match.group(1).capitalize()
def estrai_candidati(testo):

    candidati = []

    # Ogni candidato inizia con:
    # POSIZIONE + CODICE + PUNTEGGIO

    pattern = re.compile(
        r"(?<!\d)(\d{1,3})\s+"
        r"(NID-\d+-\d+)\s+"
        r"(\d{4,6})(?!\d)"
    )

    corrispondenze = list(pattern.finditer(testo))

    for i, match in enumerate(corrispondenze):

        inizio = match.start()

        if i + 1 < len(corrispondenze):
            fine = corrispondenze[i + 1].start()
        else:
            fine = len(testo)

        record = testo[inizio:fine]

        candidati.append({
            "posizione": int(match.group(1)),
            "codice": match.group(2),
            "punteggio": int(match.group(3)),
            "testo": record
        })

    return candidati


# ==========================================
# ESTRAZIONE DELLO STATO DELLA PREFERENZA
# ==========================================

def estrai_stato_preferenza(record, nome_nido, frequenza):

    preferenze = list(
        re.finditer(r"(?<!\d)(\d{1,2})\)\s*", record)
    )

    for i, match in enumerate(preferenze):

        inizio = match.end()

        if i + 1 < len(preferenze):
            fine = preferenze[i + 1].start()
        else:
            fine = len(record)

        preferenza = record[inizio:fine]

        preferenza = re.sub(
            r"Pagina\s+\d+\s+di\s+\d+.*$",
            "",
            preferenza,
            flags=re.IGNORECASE | re.DOTALL
        )

        # Verifica il nido
        if nome_nido.casefold() not in preferenza.casefold():
            continue

        # Verifica la frequenza esatta del PDF
        pattern_frequenza = (
            r"\b" + re.escape(frequenza) + r"\b"
        )

        match_frequenza = re.search(
            pattern_frequenza,
            preferenza,
            flags=re.IGNORECASE
        )

        if not match_frequenza:
            continue

        # Lo stato si trova subito dopo la frequenza
        testo_successivo = preferenza[match_frequenza.end():]

        testo_successivo = re.sub(
            r"^\s*[-–—]\s*",
            "",
            testo_successivo
        )

        testo_successivo = re.sub(
            r"\s+",
            " ",
            testo_successivo
        ).strip()

        # Il primo campo dopo la frequenza è lo stato
        if testo_successivo:
            return testo_successivo.split(" - ")[0].strip()

    return None


# ==========================================
# ANALISI PDF E CALCOLO POSIZIONE
# ==========================================

def cerca_codice_in_pdf(url_pdf, nome_nido):

    print(f"\nScarico {url_pdf}")

    r = requests.get(
        url_pdf,
        headers=headers,
        timeout=60
    )

    r.raise_for_status()

    contenuto = io.BytesIO(r.content)

    testo_completo = ""

    with pdfplumber.open(contenuto) as pdf:

        for pagina in pdf.pages:

            testo_pagina = pagina.extract_text() or ""

            testo_completo += testo_pagina + "\n"

    # Estrae i singoli candidati
    candidati = estrai_candidati(testo_completo)

    print(
        f"Candidati estratti dal PDF: {len(candidati)}"
    )

    # Cerca il proprio codice
    mio_candidato = None

    for candidato in candidati:

        if candidato["codice"] == CODICE:

            mio_candidato = candidato
            break

    if mio_candidato is None:

        print("Codice non trovato.")

        return None

    posizione_nominale = mio_candidato["posizione"]

    # Stato della propria preferenza per il nido
    stato_personale = estrai_stato_preferenza(
        mio_candidato["testo"],
        nome_nido
    )

    if stato_personale is None:

        raise ValueError(
            f"Preferenza Tempo lungo di {nome_nido} "
            f"non trovata per {CODICE}"
        )

    # ======================================
    # CONTEGGIO DEI CANDIDATI PRECEDENTI
    # ======================================

    candidati_non_in_graduatoria = 0
    candidati_in_graduatoria = 0

    for candidato in candidati:

        # Considera esclusivamente le posizioni
        # numericamente precedenti alla propria

        if not (
            1 <= candidato["posizione"] < posizione_nominale
        ):
            continue

        # Legge lo stato SOLO della preferenza
        # relativa al nido che stiamo controllando

        stato = estrai_stato_preferenza(
            candidato["testo"],
            nome_nido
        )

        # Se il candidato non ha questa preferenza
        # non viene considerato in questo conteggio

        if stato is None:
            continue

        if stato.casefold() == "in graduatoria":

            candidati_in_graduatoria += 1

        else:

            candidati_non_in_graduatoria += 1

    # Controllo di sicurezza
    if candidati_non_in_graduatoria > posizione_nominale - 1:

        raise ValueError(
            "Errore nel conteggio: candidati non in graduatoria "
            "superiori alle posizioni precedenti."
        )

    posizione_effettiva = (
        posizione_nominale - candidati_non_in_graduatoria
    )

    return {
        "posizione_nominale": posizione_nominale,
        "posizione_effettiva": posizione_effettiva,
        "stato": stato_personale,
        "candidati_non_in_graduatoria":
            candidati_non_in_graduatoria,
        "candidati_in_graduatoria":
            candidati_in_graduatoria,
        "frequenza": frequenza
    }
def cerca_codice_in_pdf(url_pdf, nome_nido):

    print(f"\nScarico {url_pdf}")

    r = requests.get(
        url_pdf,
        headers=headers,
        timeout=60
    )

    r.raise_for_status()

    contenuto = io.BytesIO(r.content)

    testo_completo = ""

    with pdfplumber.open(contenuto) as pdf:

        for pagina in pdf.pages:
            testo_completo += (pagina.extract_text() or "") + "\n"

    # Identifica la categoria del PDF
    frequenza = rileva_frequenza_pdf(testo_completo)

    print(f"Nido: {nome_nido}")
    print(f"Frequenza PDF: {frequenza}")

    # Estrae i candidati
    candidati = estrai_candidati(testo_completo)

    # Elimina eventuali duplicati dello stesso codice
    candidati_unici = {}

    for candidato in candidati:
        candidati_unici[candidato["codice"]] = candidato

    candidati = list(candidati_unici.values())

    # Individua il candidato
    mio_candidato = next(
        (
            c for c in candidati
            if c["codice"] == CODICE
        ),
        None
    )

    if mio_candidato is None:
        return None

    posizione_nominale = mio_candidato["posizione"]

    # Stato della propria preferenza
    stato_personale = estrai_stato_preferenza(
        mio_candidato["testo"],
        NOMI_COMPLETI_NIDI[nome_nido],
        frequenza
    )

    if stato_personale is None:
        raise ValueError(
            f"Stato della preferenza non leggibile per {nome_nido} "
            f"- {frequenza}"
        )

    candidati_non_in_graduatoria = 0
    candidati_in_graduatoria = 0

    codici_controllati = set()

    for candidato in candidati:

        posizione = candidato["posizione"]

        # Solo posizioni precedenti alla propria
        if not (1 <= posizione < posizione_nominale):
            continue

        if candidato["codice"] in codici_controllati:
            continue

        codici_controllati.add(candidato["codice"])

        stato = estrai_stato_preferenza(
            candidato["testo"],
            NOMI_COMPLETI_NIDI[nome_nido],
            frequenza
        )

        # Esclude chi non ha la preferenza richiesta
        if stato is None:
            continue

        if stato.casefold() == "in graduatoria":
            candidati_in_graduatoria += 1
        else:
            candidati_non_in_graduatoria += 1

    # Controllo di sicurezza
    if candidati_non_in_graduatoria > posizione_nominale - 1:
        raise ValueError(
            "Errore nel conteggio: candidati non in graduatoria "
            "superiori alle posizioni precedenti."
        )

    posizione_effettiva = (
        posizione_nominale - candidati_non_in_graduatoria
    )

    return {
        "posizione_nominale": posizione_nominale,
        "posizione_effettiva": posizione_effettiva,
        "stato": stato_personale,
        "candidati_non_in_graduatoria":
            candidati_non_in_graduatoria,
        "candidati_in_graduatoria":
            candidati_in_graduatoria,
        "frequenza": frequenza
    }


# ==========================================
# PROGRAMMA PRINCIPALE
# ==========================================

def main():

    print("=" * 60)
    print(f"RICERCA CODICE: {CODICE}")
    print("=" * 60)

    try:

        pdfs = trova_pdf()

        if not pdfs:

            print("Nessun PDF trovato.")
            return

        messaggio = "GRADUATORIE NIDI TORINO\n\n"

        messaggio += f"Codice: {CODICE}\n\n"

        for nido in NIDI_DA_CONTROLLARE:

            print("\n" + "=" * 50)
            print(f"NIDO: {nido}")

            if nido not in pdfs:

                messaggio += (
                    f"{nido}\n"
                    f"PDF NON TROVATO\n\n"
                )

                continue

            risultato = cerca_codice_in_pdf(
                pdfs[nido],
                NOMI_COMPLETI_NIDI[nido]
            )

            if risultato is None:

                messaggio += (
                    f"{nido}\n"
                    f"CODICE NON TROVATO\n\n"
                )

                continue

            print(
                "Posizione nominale:",
                risultato["posizione_nominale"]
            )

            print(
                "Posizione effettiva:",
                risultato["posizione_effettiva"]
            )

            print(
                "Stato:",
                risultato["stato"]
            )

            print(
                "Candidati non più in graduatoria:",
                risultato["candidati_non_in_graduatoria"]
            )

            print(
                "Candidati ancora in graduatoria:",
                risultato["candidati_in_graduatoria"]
            )

            messaggio += (
                f"{nido}\n"
                f"Posizione nominale: "
                f"{risultato['posizione_nominale']}\n"
                f"Posizione effettiva: "
                f"{risultato['posizione_effettiva']}\n"
                f"Stato: {risultato['stato']}\n\n"
            )

        print("\n" + "=" * 50)
        print("MESSAGGIO TELEGRAM:")
        print(messaggio)

        # INVIO SOLO TELEGRAM
        invia_telegram(messaggio)

    except Exception as e:

        print("ERRORE:", e)


if __name__ == "__main__":
    main()
