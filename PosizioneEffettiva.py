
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
# ESTRAZIONE STATO
# ==========================================

STATI_GRADUATORIA = [
    "Cancellazione per attribuzione prima scelta",
    "Cancellato per accettazione",
    "Cancellazione per rinuncia",
    "Rinuncia automatica",
    "In graduatoria",
    "Rinunciato",
    "Accettato",
    "Ammesso"
]


def estrai_stato(riga):

    for stato in STATI_GRADUATORIA:

        if re.search(
            r"\b" + re.escape(stato) + r"\b",
            riga,
            re.IGNORECASE
        ):
            return stato

    return "STATO NON IDENTIFICATO"


# ==========================================
# ANALISI PDF E CALCOLO POSIZIONE EFFETTIVA
# ==========================================

def cerca_codice_in_pdf(url_pdf):

    print(f"Scarico {url_pdf}")

    r = requests.get(url_pdf, headers=headers, timeout=60)
    r.raise_for_status()

    contenuto = io.BytesIO(r.content)

    with pdfplumber.open(contenuto) as pdf:

        righe = []

        for pagina in pdf.pages:

            testo = pagina.extract_text() or ""

            righe.extend(testo.splitlines())

    # Individua tutte le righe contenenti codici candidati
    candidati = []

    for riga in righe:

        if re.search(r"\bNID-\d+-\d+\b", riga):

            campi = riga.split()

            if not campi:
                continue

            # La posizione nominale deve essere il primo campo
            if not campi[0].isdigit():
                continue

            posizione = int(campi[0])

            codice_match = re.search(
                r"\bNID-\d+-\d+\b",
                riga
            )

            codice_candidato = codice_match.group(0)

            stato = estrai_stato(riga)

            candidati.append({
                "posizione": posizione,
                "codice": codice_candidato,
                "stato": stato,
                "riga": riga.strip()
            })

    # Cerca la propria riga
    mio_candidato = None

    for candidato in candidati:

        if candidato["codice"] == CODICE:
            mio_candidato = candidato
            break

    if mio_candidato is None:
        return None

    posizione_nominale = mio_candidato["posizione"]
    stato_personale = mio_candidato["stato"]

    # Conta i candidati precedenti che non sono più
    # nello stato "In graduatoria"

    candidati_non_in_graduatoria = 0

    for candidato in candidati:

        if candidato["posizione"] < posizione_nominale:

            if candidato["stato"].lower() != "in graduatoria":

                candidati_non_in_graduatoria += 1

    # Calcolo posizione effettiva
    posizione_effettiva = (
        posizione_nominale - candidati_non_in_graduatoria
    )

    return {
        "posizione_nominale": posizione_nominale,
        "posizione_effettiva": posizione_effettiva,
        "stato": stato_personale,
        "candidati_non_in_graduatoria":
            candidati_non_in_graduatoria,
        "riga": mio_candidato["riga"]
    }


# ==========================================
# PROGRAMMA PRINCIPALE
# ==========================================

def main():

    print("=" * 60)
    print(f"Ricerca codice: {CODICE}")
    print("=" * 60)

    try:

        pdfs = trova_pdf()

        if not pdfs:
            print("Nessun PDF trovato.")
            return

        messaggio = "GRADUATORIE NIDI TORINO\n\n"
        messaggio += f"Codice: {CODICE}\n\n"

        for nido in NIDI_DA_CONTROLLARE:

            print()
            print("=" * 40)
            print(f"NIDO: {nido}")

            if nido not in pdfs:

                print("PDF NON TROVATO")

                messaggio += (
                    f"{nido}\n"
                    f"PDF NON TROVATO\n\n"
                )

                continue

            risultato = cerca_codice_in_pdf(pdfs[nido])

            if risultato:

                print("TROVATO")
                print(risultato["riga"])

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

                messaggio += (
                    f"{nido}\n"
                    f"Posizione nominale: "
                    f"{risultato['posizione_nominale']}\n"
                    f"Posizione effettiva: "
                    f"{risultato['posizione_effettiva']}\n"
                    f"Stato: {risultato['stato']}\n\n"
                )

            else:

                print("Codice non presente")

                messaggio += (
                    f"{nido}\n"
                    f"Codice NON TROVATO\n\n"
                )

        print("\nMESSAGGIO TELEGRAM:")
        print(messaggio)

        # INVIO SOLO TELEGRAM
        invia_telegram(messaggio)

    except Exception as e:

        print("ERRORE:", e)


if __name__ == "__main__":
    main()
