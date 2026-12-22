#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Motore di ricerca "affari" su Subito.it e Vinted.it.

Cerca un oggetto su Subito.it e/o Vinted.it, scarica gli annunci delle pagine
richieste (tramite un browser automatico Playwright: Microsoft Edge, Chrome o
Chromium in modalità senza finestra), scarta i prezzi clickbait da 0 € / 1 € e
gli annunci non pertinenti alla ricerca, ordina i risultati per prezzo
crescente e calcola:

  - prezzo medio di vendita   -> media aritmetica dei prezzi validi
  - prezzo mediano            -> valore centrale dei prezzi validi
  - prezzo ottimale           -> prezzo per rivendere velocemente guadagnando:
                                 -5% sul valore piu prudente tra media e mediana,
                                 arrotondato a una cifra psicologica (...9)
  - guadagno stimato          -> prezzo ottimale - costo totale d'acquisto
                                 (prezzo + commissione di protezione acquirenti)

Uso da riga di comando:
    python motore.py "iphone 13" --siti subito vinted --pagine 2

Uso come modulo (interfaccia web):
    import motore
    risultato = motore.run_scan(args, progress_cb=callback)
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import re
import statistics
import sys
import time
import traceback
import unicodedata
from datetime import datetime
from html import escape as html_escape
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import quote_plus, urljoin

BASE_DIR = Path(__file__).resolve().parent
VERSION = "1.0"

SITI_VALIDI = ("subito", "vinted")
SITI_NOMI = {"subito": "Subito.it", "vinted": "Vinted.it"}
SITI_COLORI = {"subito": "#d8232a", "vinted": "#007782"}

DEFAULT_QUERY = "iphone 13"
DEFAULT_PAGES = 2
MAX_PAGINE = 5

PREZZO_MINIMO_EUR = 2.0  # esclude 0 € e 1 € (prezzi clickbait / fasulli)
SCONTO_OTTIMALE = 0.05  # il prezzo ottimale parte dal 5% sotto il prezzo tipico
SOGLIA_AFFARE_ROI = 30.0  # ROI (%) minimo per il bollino "Affare"
PAGINA_DELAY = 1.0  # pausa (s) tra una pagina e la successiva dello stesso sito

# Timeout (ms)
NAV_TIMEOUT_MS = 45_000
ATTESA_SUBITO_MS = 2_200
ATTESA_VINTED_MS = 1_200
ATTESA_VINTED_DOPO_GRIGLIA_MS = 900
TIMEOUT_GRIGLIA_VINTED_MS = 15_000

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

URL_SUBITO_RICERCA = "https://www.subito.it/annunci-italia/vendita/usato/?q={q}"
URL_VINTED_RICERCA = "https://www.vinted.it/catalog?search_text={q}"
VINTED_SELECTOR_GRIGLIA = '[data-testid="grid-item"]'

MOTIVI_ESCLUSIONE = {
    "prezzo_0_1": "Prezzo 0/1 € (clickbait)",
    "senza_prezzo": "Prezzo non disponibile",
    "non_pertinente": "Titolo non pertinente alla ricerca",
    "accessorio": "Accessorio o ricambio (non il prodotto cercato)",
}

# Parole che, all'inizio del titolo, indicano un accessorio/ricambio (es. cover, custodia, scocca):
# vengono escluse dai risultati solo se l'utente non le sta cercando esplicitamente.
PAROLE_ACCESSORIO = {
    "cover", "custodia", "custodie", "case", "coque", "bumper", "pellicola", "pellicole",
    "vetro", "vetri", "compatibile", "compatibili", "compatibilita", "scocca", "scocche",
    "telaio", "telai", "coperchio", "coperchi", "cavo", "cavi", "caricatore", "caricatori",
    "alimentatore", "adattatore", "supporto", "supporti", "staffa", "lcd", "display",
    "schermo", "touch", "batteria", "batterie", "ricambio", "ricambi", "accessorio",
    "accessori", "protezione", "mascherina", "lente", "lenti", "connettore", "flat",
    "sim", "scheda", "madre", "fondello", "vassoio", "leggio", "box", "scatola",
    "scatole", "astuccio", "astucci", "boite", "boites", "caja", "cajas",
}

# Parole che indicano un accessorio/ricambio anche in mezzo al titolo (es. "mobile phone cases",
# "Handyhülle", "custodia trasparente"): un annuncio di un accessorio cita spesso il modello
# cercato solo dentro il titolo. Restano valide le offerte in cui l'accessorio è un omaggio
# incluso (es. "iPhone 13 128GB + cover", "cover inclusa", "con custodia").
PAROLE_ACCESSORIO_OVUNQUE = {
    "cover", "covers", "case", "cases", "coque", "coques", "custodia", "custodie",
    "bumper", "bumpers", "pellicola", "pellicole", "scocca", "scocche", "coperchio",
    "coperchi", "telaio", "telai", "ricambio", "ricambi", "handyhulle", "handyhullen",
    "hulle", "hullen", "housse", "housses", "etui", "funda", "fundas", "carcasa",
    "carcasas", "hoesje", "hoesjes", "protector", "protectors", "protettore",
    "protettori", "protettiva", "protettivo", "mascherina", "mascherine",
    "salvaschermo", "proteggischermo",
}
# Accessori al plurale: se preceduti da un numero ("2 pellicole", "+2 cavi") sono quasi
# sempre accessori inclusi nel bundle; al singolare ("iPhone 13 case") no.
_PAROLE_ACCESSORIO_PLURALI = {
    "covers", "cases", "coques", "custodie", "pellicole", "scocche", "coperchi",
    "telai", "ricambi", "handyhullen", "hullen", "housses", "fundas", "carcasas",
    "hoesjes", "protectors", "protettori", "mascherine", "bumpers",
}
# Imballi/scatole: di per sé NON indicano un accessorio ("iPhone 13 con scatola originale"
# è un telefono). Diventano sospetti solo se vuoti o da soli ("scatola vuota", "empty box",
# "boîte vide", "solo scatola") oppure se sono la prima parola del titolo.
PAROLE_IMBALLO = {
    "box", "scatola", "scatole", "astuccio", "astucci", "boite", "boites", "caja",
    "cajas", "boitier", "imballo", "imballaggio", "packaging", "confezione", "confezioni",
}
_PAROLE_VUOTO = {
    "vuota", "vuoto", "vuote", "vuoti", "empty", "vide", "vacia", "vacio", "leer",
    "solo", "only", "just", "soltanto",
}
# Parole che, subito prima o dopo un accessorio, indicano che è un omaggio/inclusione.
_PAROLE_BUNDLE_PRIMA = {"con", "senza", "mit", "inklusive", "inkl", "plus", "piu", "e", "ed", "and", "und", "et"}
_PAROLE_BUNDLE_DOPO = {"inclusa", "incluso", "incluse", "inclusi", "gratis", "omaggio", "regalo"}

VALUTAZIONI = {
    "affare": "Affare",
    "guadagno": "In guadagno",
    "mercato": "Prezzo di mercato",
    "caro": "Sopra il prezzo ottimale",
}

ALIAS_TOKEN = {
    # sigle diffuse negli annunci marketplace
    "ps": ("playstation",),
    "playstation": ("ps",),
}

MARCATORI_BLOCCO = (
    "access denied",
    "please wait. enable javascript",
    "datadome",
    "captcha-delivery",
    "cf-chl",
    "just a moment",
    "attention required",
    "request unsuccessful",
    "verify you are human",
    "sono un robot",
    "sono un essere umano",
)

MARCATORI_VINTED_VUOTO = (
    "nessun risultato",
    "non abbiamo trovato",
    "nessun annuncio",
    "0 risultati",
    "prova a modificare la ricerca",
    "prova con altre parole",
)

# Parole ignorate nel filtro di pertinenza (articoli, preposizioni, condizioni generiche)
STOPWORDS = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "di", "a", "da", "in",
    "con", "su", "per", "tra", "fra", "e", "ed", "o", "od", "che", "del", "dello",
    "della", "dei", "degli", "delle", "al", "allo", "alla", "ai", "agli", "alle",
    "dal", "dallo", "dalla", "dai", "dagli", "dalle", "nel", "nello", "nella",
    "nei", "negli", "nelle", "sul", "sullo", "sulla", "sui", "sugli", "sulle",
    "the", "and", "for", "with", "of", "to", "in", "on",
}
PAROLE_CONDIZIONE = {
    "nuovo", "nuova", "nuovi", "nuove", "usato", "usata", "usati", "usate",
    "ricondizionato", "ricondizionata", "ricondizionati", "ricondizionate",
    "come", "ottimo", "ottima", "ottimi", "ottime", "buono", "buona", "buoni",
    "buone", "perfetto", "perfetta", "funzionante", "originale", "originali",
    "economico", "economica", "economici", "economiche", "conveniente",
    "convenienti", "migliore", "migliori", "vendita", "online", "italia",
}

COLONNE_OFFERTE = [
    "posizione", "sito", "titolo", "titolo_originale", "prezzo_eur",
    "prezzo_totale_eur", "spedizione_eur", "condizione", "zona", "venditore",
    "tipo_venditore", "preferiti", "guadagno_stimato_eur", "roi_pct",
    "valutazione", "link", "data_annuncio", "rilevato_il",
]
COLONNE_TUTTE = [
    "sito", "titolo", "prezzo_eur", "prezzo_totale_eur", "condizione", "zona",
    "link", "esito", "motivo_esclusione", "rilevato_il",
]

log = logging.getLogger("affari")


# ---------------------------------------------------------------------------
# Errori
# ---------------------------------------------------------------------------
class ErroreSito(Exception):
    """Errore durante la lettura di un sito (pagina non riconosciuta, timeout...)."""


class SitoBloccatoError(ErroreSito):
    """Il sito ha risposto con un blocco, una verifica o un captcha."""


class ErroreBrowser(Exception):
    """Playwright o un browser utilizzabile non sono disponibili."""


# ---------------------------------------------------------------------------
# Utility di base
# ---------------------------------------------------------------------------
def setup_logging(verbose: bool = False) -> None:
    """Configura il logger del motore (console)."""
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    log.propagate = False
    for h in list(log.handlers):
        log.removeHandler(h)
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)


def clean_text(value: Any) -> str:
    """Ripulisce un testo: spazi compatti, niente spazi unificatori."""
    if value is None:
        return ""
    s = str(value).replace("\xa0", " ").replace("\u200b", " ").replace("\n", " ").replace("\r", " ")
    return re.sub(r"\s+", " ", s).strip()


def fmt_num(value: Optional[float]) -> str:
    """Numero con due decimali e virgola italiana (per CSV)."""
    if value is None:
        return ""
    return f"{float(value):.2f}".replace(".", ",")


def fmt_it(value: Optional[float], decimali: int = 2) -> str:
    """Numero in formato italiano con separatore delle migliaia (per log/report)."""
    if value is None:
        return "n.d."
    s = f"{float(value):,.{decimali}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_eur(value: Optional[float]) -> str:
    if value is None:
        return "n.d."
    return fmt_it(value) + " €"


def parse_price(text: Any) -> Optional[float]:
    """Converte un prezzo italiano in float: '1.250,00 €' -> 1250.0, '150 €' -> 150.0."""
    if text is None:
        return None
    s = str(text).replace("\xa0", " ").replace("€", " ")
    m = re.search(r"\d[\d.,]*", s)
    if not m:
        return None
    raw = m.group(0).strip(".,")
    if not raw:
        return None
    try:
        if "," in raw:
            intero, _, decimali = raw.rpartition(",")
            intero = re.sub(r"\D", "", intero) or "0"
            decimali = re.sub(r"\D", "", decimali)[:2] or "0"
            return round(float(intero + "." + decimali), 2)
        if "." in raw:
            parti = raw.split(".")
            if len(parti[-1]) == 3 and all(1 <= len(p) <= 3 for p in parti):
                # 1.250 -> migliaia; 1.250.000 -> milioni
                return float("".join(parti))
            return round(float(raw), 2)
        return round(float(raw), 2)
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Filtro di pertinenza (tutti i termini della ricerca devono comparire nel titolo)
# ---------------------------------------------------------------------------
def _norm_words(text: Any) -> list[str]:
    """Minuscole, senza accenti, solo lettere/numeri; separa cifre e lettere (128gb -> 128 gb)."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", s)
    return [w for w in s.split() if w]


def token_ricerca(query: str) -> list[str]:
    """Parole significative della ricerca (senza articoli/preposizioni/condizioni generiche)."""
    parole = _norm_words(query)
    if not parole:
        return []
    tokens: list[str] = []
    for w in parole:
        if w in STOPWORDS or w in PAROLE_CONDIZIONE:
            continue
        if w not in tokens:
            tokens.append(w)
    return tokens or list(dict.fromkeys(parole))


def _varianti_parola(w: str) -> set[str]:
    """Semplici varianti singolare/plurale italiane."""
    varianti = {w}
    if len(w) >= 4:
        if w.endswith("ia"):
            varianti.add(w[:-2] + "e")
        elif w.endswith("ie"):
            varianti.add(w[:-2] + "a")
        elif w.endswith("a"):
            varianti.add(w[:-1] + "e")
        elif w.endswith("o"):
            varianti.add(w[:-1] + "i")
        elif w.endswith("e"):
            varianti.add(w[:-1] + "i")
        elif w.endswith("i"):
            varianti.update({w[:-1] + "o", w[:-1] + "e"})
    return varianti


def _parola_corrisponde(token: str, parola: str, varianti: set[str]) -> bool:
    if token == parola:
        return True
    if token.isdigit() or len(token) <= 2:
        return False  # numeri e sigle brevi: corrispondenza esatta (13 non deve combaciare con 130)
    if parola in varianti:
        return True
    if len(token) >= 4 and len(parola) >= 4:
        if parola.startswith(token) or token.startswith(parola):
            return True
        k = min(len(token), len(parola))
        if k >= 5 and token[: k - 1] == parola[: k - 1]:
            return True
    return False


def e_pertinente(testo: str, tokens: Iterable[str]) -> bool:
    """True se il titolo contiene tutte le parole significative della ricerca."""
    tokens = list(tokens)
    if not tokens:
        return True
    parole = _norm_words(testo)
    if not parole:
        return False
    for token in tokens:
        varianti = _varianti_parola(token) | set(ALIAS_TOKEN.get(token, ()))
        if not any(_parola_corrisponde(v, w, _varianti_parola(v)) for w in parole for v in varianti):
            return False
    return True


# ---------------------------------------------------------------------------
# Normalizzazione annuncio
# ---------------------------------------------------------------------------
def _nuovo_listing(
    *,
    sito: str,
    id_: str,
    titolo: str,
    titolo_originale: str = "",
    prezzo: Optional[float],
    totale: Optional[float] = None,
    spedizione: Optional[float] = None,
    protezione: Optional[float] = None,
    condizione: str = "",
    condizione_breve: str = "",
    link: str = "",
    immagine: str = "",
    localita: str = "",
    venditore: str = "",
    venditore_tipo: str = "",
    preferiti: Optional[int] = None,
    data_annuncio: str = "",
    spedizione_disponibile: Optional[bool] = None,
) -> dict[str, Any]:
    if totale is None:
        totale = prezzo
    return {
        "sito": sito,
        "sito_nome": SITI_NOMI.get(sito, sito),
        "id": str(id_),
        "titolo": clean_text(titolo),
        "titolo_originale": clean_text(titolo_originale),
        "prezzo_eur": round(float(prezzo), 2) if prezzo is not None else None,
        "prezzo_totale_eur": round(float(totale), 2) if totale is not None else None,
        "spedizione_eur": round(float(spedizione), 2) if spedizione is not None else None,
        "protezione_eur": round(float(protezione), 2) if protezione is not None else None,
        "condizione": clean_text(condizione),
        "condizione_breve": clean_text(condizione_breve),
        "link": link or "",
        "immagine": immagine or "",
        "localita": clean_text(localita),
        "venditore": clean_text(venditore),
        "venditore_tipo": venditore_tipo or "",
        "preferiti": preferiti,
        "data_annuncio": clean_text(data_annuncio),
        "spedizione_disponibile": spedizione_disponibile,
        "rilevante": None,
        "posizione": None,
        "guadagno_stimato_eur": None,
        "roi_pct": None,
        "valutazione": "",
        "escluso_motivo": None,
        "escluso_motivo_testo": "",
    }


# ---------------------------------------------------------------------------
# Parser Subito.it (script __NEXT_DATA__)
# ---------------------------------------------------------------------------
def _feature_value(features: Any, *keys: str) -> Optional[str]:
    if not isinstance(features, dict):
        return None
    for key in keys:
        f = features.get(key)
        if not isinstance(f, dict):
            continue
        valori = f.get("values")
        if valori and isinstance(valori[0], dict):
            v = valori[0].get("value")
            if v not in (None, ""):
                return str(v)
    return None


def _subito_ad_to_listing(ad: dict[str, Any]) -> dict[str, Any]:
    feats = ad.get("features") or {}
    prezzo = parse_price(_feature_value(feats, "/price"))
    condizione = _feature_value(feats, "/item_condition") or ""
    condizione_breve = condizione.split(" - ")[0].strip() if condizione else ""
    spedizione = parse_price(
        _feature_value(feats, "/item_shipping_cost_tuttosubito", "/item_shipping_cost")
    )
    protezione = parse_price(_feature_value(feats, "/item_shipping_buyer_protection_cost"))
    totale = round(prezzo + (protezione or 0.0), 2) if prezzo is not None else None

    spedibile_txt = (_feature_value(feats, "/item_shippable") or "").strip().lower()
    if spedibile_txt.startswith("s"):
        spedibile: Optional[bool] = True
    elif spedibile_txt.startswith("n"):
        spedibile = False
    else:
        spedibile = None

    geo = ad.get("geo") or {}
    citta = (geo.get("town") or {}).get("value") or (geo.get("city") or {}).get("value") or ""
    regione = (geo.get("region") or {}).get("value") or ""
    localita = ", ".join(x for x in (citta, regione) if x)

    adv = ad.get("advertiser") or {}
    negozio = bool(adv.get("company") or adv.get("shopName"))
    venditore = adv.get("shopName") or adv.get("name") or ""
    venditore_tipo = "negozio" if negozio else "privato"

    immagini = ad.get("images") or []
    immagine = ""
    if immagini and isinstance(immagini[0], dict):
        immagine = immagini[0].get("cdnBaseUrl") or immagini[0].get("url") or ""
        if "images.sbito.it/" in immagine and "?" not in immagine:
            # Il CDN di Subito richiede una regola di ridimensionamento: senza, risponde 400.
            immagine += "?rule=vertical-mini-card-2x-auto"

    urls = ad.get("urls") or {}
    link = urls.get("default") or urls.get("mobile") or ""
    if link.startswith("/"):
        link = "https://www.subito.it" + link
    urn = str(ad.get("urn") or "")
    m = re.search(r"-(\d+)\.htm", link)
    id_ = m.group(1) if m else (urn or link)

    return _nuovo_listing(
        sito="subito",
        id_=id_,
        titolo=ad.get("subject") or "",
        prezzo=prezzo,
        totale=totale,
        spedizione=spedizione,
        protezione=protezione,
        condizione=condizione,
        condizione_breve=condizione_breve,
        link=link,
        immagine=immagine,
        localita=localita,
        venditore=venditore,
        venditore_tipo=venditore_tipo,
        data_annuncio=ad.get("date") or "",
        spedizione_disponibile=spedibile,
    )


def parse_subito_html(html_testo: str) -> Optional[dict[str, Any]]:
    """Estrae gli annunci dalla pagina di ricerca Subito.it.

    Ritorna None se la pagina non contiene i dati attesi (__NEXT_DATA__).
    """
    if not html_testo:
        return None
    try:
        from bs4 import BeautifulSoup
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("beautifulsoup4 non è installato: esegui pip install -r requirements.txt") from exc

    soup = BeautifulSoup(html_testo, "lxml")
    tag = soup.find("script", id="__NEXT_DATA__")
    if tag is None or not tag.string:
        return None
    try:
        data = json.loads(tag.string)
    except (ValueError, TypeError):
        return None
    initialState = (
        ((data.get("props") or {}).get("pageProps") or {}).get("initialState") or {}
    )
    items = initialState.get("items")
    if not isinstance(items, dict):
        return None
    lista = items.get("originalList") or items.get("galleryList") or []
    if not isinstance(lista, list):
        return None
    if items.get("hasError") and not lista:
        return None
    search = initialState.get("search") or {}
    annunci = []
    for ad in lista:
        if not isinstance(ad, dict):
            continue
        try:
            annunci.append(_subito_ad_to_listing(ad))
        except Exception:
            log.debug("Annuncio Subito non interpretabile, ignorato", exc_info=True)
    return {
        "annunci": annunci,
        "totale": items.get("total"),
        "pagine_totali": items.get("totalPages"),
        "pagina": search.get("page"),
    }


# ---------------------------------------------------------------------------
# Parser Vinted.it (DOM dell'HTML renderizzato)
# ---------------------------------------------------------------------------
def _estrai_titolo_vinted(etichetta: str) -> str:
    """Dal testo nascosto 'iphone 13, brand: Apple, modello: ..., condizioni: ...' estrae il titolo."""
    m = re.search(
        r",\s*(?:brand|modello|condizioni|taglia|colore|stato|marca|materiale)\s*:",
        etichetta,
        re.I,
    )
    if m:
        return clean_text(etichetta[: m.start()])
    return clean_text(etichetta.split(",")[0])


def _vinted_card_to_listing(card: Any, soup: Any) -> Optional[dict[str, Any]]:
    overlay = card.select_one('a[data-testid$="--overlay-link"]')
    if overlay is None:
        return None
    href = overlay.get("href") or ""
    m = re.search(r"/items/(\d+)", href)
    if not m:
        return None
    pid = m.group(1)

    def testo(sel: str) -> str:
        el = card.select_one(sel)
        return clean_text(el.get_text(" ", strip=True)) if el is not None else ""

    titolo = testo(f'[data-testid="product-item-id-{pid}--description-title"]') or testo(
        '[data-testid$="--description-title"]'
    )
    condizione = testo(f'[data-testid="product-item-id-{pid}--description-subtitle"]') or testo(
        '[data-testid$="--description-subtitle"]'
    )
    prezzo_txt = testo(f'[data-testid="product-item-id-{pid}--price-text"]') or testo(
        '[data-testid$="--price-text"]'
    )
    totale_txt = testo('[data-testid="total-combined-price"]')
    prezzo = parse_price(prezzo_txt)
    totale = parse_price(totale_txt)
    if totale is None:
        totale = prezzo

    preferiti: Optional[int] = None
    fav_txt = testo('[data-testid="favourite-count-text"]')
    if fav_txt:
        fm = re.search(r"\d[\d.]*", fav_txt)
        if fm:
            try:
                preferiti = int(fm.group(0).replace(".", ""))
            except ValueError:
                preferiti = None

    img_el = card.select_one(f'img[data-testid="product-item-id-{pid}--image--img"]') or card.select_one("img")
    immagine = ""
    if img_el is not None:
        immagine = img_el.get("src") or img_el.get("data-src") or ""
        if not immagine:
            srcset = img_el.get("srcset") or ""
            if srcset:
                immagine = srcset.split(",")[0].strip().split(" ")[0]

    titolo_originale = ""
    for id_el in (overlay.get("aria-labelledby") or "").split():
        el = soup.find(id=id_el)
        if el is not None:
            etichetta = clean_text(el.get_text(" ", strip=True))
            if etichetta:
                titolo_originale = _estrai_titolo_vinted(etichetta)
                break

    if not titolo:
        titolo = titolo_originale or f"Articolo Vinted {pid}"

    link = urljoin("https://www.vinted.it/", href)
    return _nuovo_listing(
        sito="vinted",
        id_=pid,
        titolo=titolo,
        titolo_originale=titolo_originale,
        prezzo=prezzo,
        totale=totale,
        condizione=condizione,
        condizione_breve=condizione.split(" ")[0] if condizione else "",
        link=link,
        immagine=immagine,
        preferiti=preferiti,
    )


def parse_vinted_html(html_testo: str) -> dict[str, Any]:
    """Estrae gli annunci dalla pagina catalogo Vinted.it."""
    if not html_testo:
        return {"annunci": [], "elementi": 0, "senza_risultati": False}
    try:
        from bs4 import BeautifulSoup
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("beautifulsoup4 non è installato: esegui pip install -r requirements.txt") from exc

    soup = BeautifulSoup(html_testo, "lxml")
    cards = soup.select(VINTED_SELECTOR_GRIGLIA)
    annunci = []
    for card in cards:
        try:
            ann = _vinted_card_to_listing(card, soup)
        except Exception:
            log.debug("Annuncio Vinted non interpretabile, ignorato", exc_info=True)
            ann = None
        if ann is not None:
            annunci.append(ann)
    basso = html_testo.lower()
    senza_risultati = any(m in basso for m in MARCATORI_VINTED_VUOTO)
    return {"annunci": annunci, "elementi": len(cards), "senza_risultati": senza_risultati}


# ---------------------------------------------------------------------------
# Filtri, statistiche, prezzo ottimale
# ---------------------------------------------------------------------------
def _accessorio_in_bundle(parole: list[str], i: int) -> bool:
    """True se la parola accessorio in posizione i è un omaggio/inclusione (es. '+ cover', 'con custodia')."""
    if i > 0 and parole[i - 1] in _PAROLE_BUNDLE_PRIMA:
        # "con custodia", "mit Hülle", "inklusive Hülle", "+ cavo"
        return True
    if i > 0 and parole[i - 1].isdigit():
        # "con 2 pellicole" (quantità dopo con/mit/...) oppure "2 pellicole" (plurale)
        if i >= 2 and parole[i - 2] in _PAROLE_BUNDLE_PRIMA:
            return True
        if parole[i] in _PAROLE_ACCESSORIO_PLURALI:
            return True
    if i + 1 < len(parole) and parole[i + 1] in _PAROLE_BUNDLE_DOPO:
        return True
    # "cover in omaggio", "in regalo"
    if i + 2 < len(parole) and parole[i + 1] == "in" and parole[i + 2] in ("omaggio", "regalo", "dotazione"):
        return True
    # "cover non inclusa" / "cover non presente": il titolo parla del prodotto, non dell'accessorio
    if i + 2 < len(parole) and parole[i + 1] == "non" and parole[i + 2] in ("inclusa", "incluso", "incluse", "inclusi", "presente"):
        return True
    return False


def e_accessorio(listing: dict[str, Any], token: list[str]) -> bool:
    """True se il titolo (o il titolo originale) indica un accessorio/ricambio.

    Vengono scartati:
      - i titoli che iniziano con una parola da accessorio ('Cover iPhone 13', 'Scocca ...');
      - i titoli che contengono ovunque parole tipiche di accessori ('mobile phone cases',
        'Handyhülle', 'custodia trasparente', 'coque ...'), perché spesso citano il modello
        cercato solo come compatibilità;
      - i titoli con 'compatibile'.
    Restano validi gli annunci del prodotto con accessorio incluso/omesso
    ('iPhone 13 256GB + cover', 'cover inclusa', 'con custodia', 'senza cover').
    Se la ricerca contiene già una parola da accessorio (es. 'cover iphone 13') il filtro
    non si applica.
    """
    if any(t in PAROLE_ACCESSORIO or t in PAROLE_ACCESSORIO_OVUNQUE for t in token):
        return False
    for testo in (listing.get("titolo"), listing.get("titolo_originale")):
        if not testo:
            continue
        # "+" diventa "con" così "128GB + cover" viene riconosciuto come bundle
        parole = _norm_words(re.sub(r"\+", " con ", str(testo)))
        if not parole:
            continue
        if parole[0] in PAROLE_ACCESSORIO:
            return True
        for i, w in enumerate(parole):
            if w in ("compatibile", "compatibili"):
                return True
            if w in PAROLE_IMBALLO:
                # "empty box", "scatola vuota", "boîte vide", "solo box": imballo vuoto, non il prodotto
                vicini = parole[max(0, i - 1):i] + parole[i + 1:i + 2]
                if any(v in _PAROLE_VUOTO or v.startswith(("vuot", "empty", "vide", "vacia", "leer")) for v in vicini):
                    return True
                continue
            if w in PAROLE_ACCESSORIO_OVUNQUE and not _accessorio_in_bundle(parole, i):
                return True
    return False


def valuta_annuncio(listing: dict[str, Any], token: list[str], min_price: float = PREZZO_MINIMO_EUR) -> Optional[str]:
    """Ritorna il motivo di esclusione dell'annuncio, oppure None se è valido."""
    prezzo = listing.get("prezzo_eur")
    if prezzo is None:
        return "senza_prezzo"
    if prezzo < min_price - 1e-9:
        return "prezzo_0_1"
    testo = f"{listing.get('titolo') or ''} {listing.get('titolo_originale') or ''}"
    if not e_pertinente(testo, token):
        return "non_pertinente"
    if e_accessorio(listing, token):
        return "accessorio"
    return None


def prezzo_psicologico(valore: float) -> float:
    """Arrotonda un prezzo a una cifra psicologica ('...9') senza superare il valore dato."""
    x = max(2.0, float(valore))
    if x >= 10.0:
        v = int(x // 10) * 10 + 9
        if v > x:
            v -= 10
        return float(max(2, v))
    return round(max(2.0, math.floor(x) - 0.01), 2)


def _sintesi_prezzi(prezzi: list[float]) -> dict[str, Any]:
    if not prezzi:
        return {"n": 0, "minimo": None, "massimo": None, "media": None, "mediana": None}
    return {
        "n": len(prezzi),
        "minimo": round(min(prezzi), 2),
        "massimo": round(max(prezzi), 2),
        "media": round(sum(prezzi) / len(prezzi), 2),
        "mediana": round(float(statistics.median(prezzi)), 2),
    }


def calcola_statistiche(
    validi: list[dict[str, Any]],
    tutte: list[dict[str, Any]],
    siti: list[str],
    esiti_siti: dict[str, dict[str, Any]],
    sconto: float = SCONTO_OTTIMALE,
) -> dict[str, Any]:
    """Calcola prezzi medi/mediani/ottimali e i conteggi di validi ed esclusi."""
    sintesi = _sintesi_prezzi([float(l["prezzo_eur"]) for l in validi if l.get("prezzo_eur") is not None])
    prezzo_ottimale: Optional[float] = None
    base: Optional[float] = None
    if sintesi["n"]:
        if sintesi["n"] >= 2:
            base = min(sintesi["media"], sintesi["mediana"])
        else:
            base = sintesi["media"]
        prezzo_ottimale = prezzo_psicologico(base * (1.0 - sconto))

    esclusi = [l for l in tutte if l.get("escluso_motivo")]
    per_sito: dict[str, Any] = {}
    for sito in siti:
        suoi = [float(l["prezzo_eur"]) for l in validi if l.get("sito") == sito and l.get("prezzo_eur") is not None]
        sint_s = _sintesi_prezzi(suoi)
        suoi_tutti = [l for l in tutte if l.get("sito") == sito]
        esito = esiti_siti.get(sito) or {}
        per_sito[sito] = {
            "nome": SITI_NOMI.get(sito, sito),
            "annunci_scaricati": len(suoi_tutti),
            "validi": sint_s["n"],
            "prezzo_minimo_eur": sint_s["minimo"],
            "prezzo_medio_eur": sint_s["media"],
            "prezzo_mediano_eur": sint_s["mediana"],
            "prezzo_massimo_eur": sint_s["massimo"],
            "esclusi_prezzo_0_1": sum(1 for l in suoi_tutti if l.get("escluso_motivo") == "prezzo_0_1"),
            "esclusi_non_pertinenti": sum(1 for l in suoi_tutti if l.get("escluso_motivo") == "non_pertinente"),
            "esclusi_accessori": sum(1 for l in suoi_tutti if l.get("escluso_motivo") == "accessorio"),
            "esclusi_senza_prezzo": sum(1 for l in suoi_tutti if l.get("escluso_motivo") == "senza_prezzo"),
            "pagine_fatte": int(esito.get("pagine_fatte") or 0),
            "totale_dichiarato": esito.get("totale_dichiarato"),
            "errore": esito.get("errore"),
            "avviso": esito.get("avviso"),
        }

    return {
        "annunci_scaricati": len(tutte),
        "annunci_validi": sintesi["n"],
        "esclusi_totale": len(esclusi),
        "esclusi_prezzo_0_1": sum(1 for l in esclusi if l.get("escluso_motivo") == "prezzo_0_1"),
        "esclusi_non_pertinenti": sum(1 for l in esclusi if l.get("escluso_motivo") == "non_pertinente"),
        "esclusi_accessori": sum(1 for l in esclusi if l.get("escluso_motivo") == "accessorio"),
        "esclusi_senza_prezzo": sum(1 for l in esclusi if l.get("escluso_motivo") == "senza_prezzo"),
        "prezzo_minimo_eur": sintesi["minimo"],
        "prezzo_massimo_eur": sintesi["massimo"],
        "prezzo_medio_eur": sintesi["media"],
        "prezzo_mediano_eur": sintesi["mediana"],
        "prezzo_ottimale_eur": prezzo_ottimale,
        "base_ottimale_eur": round(base, 2) if base is not None else None,
        "sconto_ottimale_pct": round(sconto * 100.0, 1),
        "soglia_affare_roi_pct": SOGLIA_AFFARE_ROI,
        "affari": 0,
        "occasioni": 0,
        "per_sito": per_sito,
    }


def annota_guadagni(validi: list[dict[str, Any]], statistiche: dict[str, Any]) -> None:
    """Aggiunge a ogni annuncio posizione, guadagno stimato, ROI e valutazione."""
    ottimale = statistiche.get("prezzo_ottimale_eur")
    media = statistiche.get("prezzo_medio_eur")
    affari = 0
    occasioni = 0
    for i, l in enumerate(validi, 1):
        l["posizione"] = i
        costo = l.get("prezzo_totale_eur")
        if costo is None:
            costo = l.get("prezzo_eur")
        if ottimale is not None and costo is not None and costo > 0:
            guadagno = round(ottimale - costo, 2)
            roi = round(guadagno / costo * 100.0, 1)
            l["guadagno_stimato_eur"] = guadagno
            l["roi_pct"] = roi
            if guadagno > 0 and roi >= SOGLIA_AFFARE_ROI:
                l["valutazione"] = "affare"
                affari += 1
                occasioni += 1
            elif guadagno > 0:
                l["valutazione"] = "guadagno"
                occasioni += 1
            elif media is not None and costo <= media:
                l["valutazione"] = "mercato"
            else:
                l["valutazione"] = "caro"
        else:
            l["guadagno_stimato_eur"] = None
            l["roi_pct"] = None
            l["valutazione"] = ""
    statistiche["affari"] = affari
    statistiche["occasioni"] = occasioni


# ---------------------------------------------------------------------------
# Browser automatico + scraping
# ---------------------------------------------------------------------------
def _sembra_bloccato(html_testo: str) -> bool:
    inizio = (html_testo or "")[:40000].lower()
    return any(m in inizio for m in MARCATORI_BLOCCO)


def _salva_debug(pagina: Any, output_dir: Path, prefisso: str) -> bool:
    """Salva HTML e screenshot della pagina per diagnosi in risultati/debug/."""
    try:
        cartella = Path(output_dir) / "debug"
        cartella.mkdir(parents=True, exist_ok=True)
        base = f"{time.strftime('%Y%m%d_%H%M%S')}_{prefisso}"
        try:
            contenuto = pagina.content()
            (cartella / (base + ".html")).write_text(contenuto or "", encoding="utf-8")
        except Exception:
            pass
        try:
            pagina.screenshot(path=str(cartella / (base + ".png")), full_page=False, timeout=10_000)
        except Exception:
            pass
        log.info("Pagina di diagnosi salvata in %s", cartella)
        return True
    except Exception:
        return False


def _avvia_browser(p: Any) -> tuple[Any, str]:
    """Avvia un browser Chromium senza finestra: Edge, poi Chrome, poi Chromium di Playwright."""
    errori: list[str] = []
    argomenti = [
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    for etichetta, kwargs in (
        ("Microsoft Edge", {"channel": "msedge"}),
        ("Google Chrome", {"channel": "chrome"}),
        ("Chromium (Playwright)", {}),
    ):
        try:
            browser = p.chromium.launch(headless=True, args=argomenti, **kwargs)
            return browser, etichetta
        except Exception as exc:
            prima_riga = (str(exc).splitlines() or [""])[0][:140]
            errori.append(f"{etichetta}: {prima_riga}")
    raise ErroreBrowser(
        "Nessun browser utilizzabile per Playwright ("
        + "; ".join(errori)
        + "). Installa Microsoft Edge/Google Chrome oppure esegui: python -m playwright install chromium"
    )


def _apri_e_leggi_subito(pagina: Any, url: str) -> dict[str, Any]:
    risposta = pagina.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    codice = risposta.status if risposta is not None else 0
    pagina.wait_for_timeout(ATTESA_SUBITO_MS)
    html_testo = pagina.content()
    if codice in (401, 403, 429) or _sembra_bloccato(html_testo):
        raise SitoBloccatoError(
            f"Subito.it ha bloccato o rifiutato la richiesta (HTTP {codice or 'n/d'})."
        )
    dati = parse_subito_html(html_testo)
    if dati is None:
        pagina.wait_for_timeout(1800)
        html_testo = pagina.content()
        if _sembra_bloccato(html_testo):
            raise SitoBloccatoError("Subito.it ha mostrato una pagina di verifica invece dei risultati.")
        dati = parse_subito_html(html_testo)
    if dati is None:
        raise ErroreSito("Pagina di ricerca Subito.it non riconosciuta (dati degli annunci assenti).")
    return dati


def _apri_e_leggi_vinted(pagina: Any, url: str) -> dict[str, Any]:
    risposta = pagina.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    codice = risposta.status if risposta is not None else 0
    pagina.wait_for_timeout(ATTESA_VINTED_MS)
    try:
        pagina.wait_for_selector(VINTED_SELECTOR_GRIGLIA, timeout=TIMEOUT_GRIGLIA_VINTED_MS)
    except Exception:
        pass
    pagina.wait_for_timeout(ATTESA_VINTED_DOPO_GRIGLIA_MS)
    html_testo = pagina.content()
    if codice in (401, 403, 429) or _sembra_bloccato(html_testo):
        raise SitoBloccatoError(
            f"Vinted.it ha bloccato o rifiutato la richiesta (HTTP {codice or 'n/d'})."
        )
    if not html_testo or len(html_testo) < 2000:
        raise ErroreSito("Vinted.it ha restituito una pagina vuota o troppo corta.")
    dati = parse_vinted_html(html_testo)
    if dati["elementi"] == 0 and not dati["senza_risultati"]:
        try:
            testo_pagina = pagina.inner_text("body", timeout=5000).lower()
        except Exception:
            testo_pagina = ""
        if not any(m in testo_pagina for m in MARCATORI_VINTED_VUOTO):
            raise ErroreSito("Vinted.it non ha restituito annunci riconoscibili.")
    return dati


def _scrape_subito(
    pagina: Any,
    query: str,
    pagine_max: int,
    pausa: float,
    emetti: Callable[..., None],
    output_dir: Path,
    diagnostica: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    annunci: list[dict[str, Any]] = []
    visti: set[str] = set()
    info: dict[str, Any] = {
        "pagine_fatte": 0,
        "totale_dichiarato": None,
        "pagine_totali": None,
        "avviso": None,
    }
    url_base = URL_SUBITO_RICERCA.format(q=quote_plus(query))
    for n in range(1, pagine_max + 1):
        emetti((n - 1) / pagine_max, f"Subito.it · caricamento pagina {n} di {pagine_max}…")
        url = url_base + (f"&o={n}" if n > 1 else "")
        try:
            dati = _apri_e_leggi_subito(pagina, url)
        except SitoBloccatoError as exc:
            if n == 1:
                diagnostica["debug_presente"] = _salva_debug(pagina, output_dir, "subito") or diagnostica["debug_presente"]
                raise
            info["avviso"] = f"{exc} Risultati limitati alle prime {n - 1} pagine."
            break
        except ErroreSito:
            if n == 1:
                diagnostica["debug_presente"] = _salva_debug(pagina, output_dir, "subito") or diagnostica["debug_presente"]
                raise
            info["avviso"] = f"Pagina {n} di Subito.it non leggibile. Risultati limitati alle prime {n - 1} pagine."
            break
        except Exception as exc:
            diagnostica["debug_presente"] = _salva_debug(pagina, output_dir, "subito") or diagnostica["debug_presente"]
            dettaglio = (str(exc).splitlines() or [""])[0][:160]
            msg = f"Errore durante il caricamento di Subito.it (pagina {n}): {type(exc).__name__}: {dettaglio}"
            if n == 1:
                raise ErroreSito(msg) from exc
            info["avviso"] = msg + f" Risultati limitati alle prime {n - 1} pagine."
            break

        for ad in dati["annunci"]:
            if ad["id"] in visti:
                continue
            visti.add(ad["id"])
            annunci.append(ad)
        info["pagine_fatte"] = n
        info["totale_dichiarato"] = dati.get("totale")
        info["pagine_totali"] = dati.get("pagine_totali")
        totale_txt = dati.get("totale") if dati.get("totale") is not None else "n.d."
        log.info("Subito.it · pagina %d: %d annunci (totale stimato dal sito: %s)", n, len(dati["annunci"]), totale_txt)
        emetti(n / pagine_max, f"Subito.it · pagina {n} di {pagine_max}: {len(dati['annunci'])} annunci")
        if not dati["annunci"]:
            break
        pagine_totali = info.get("pagine_totali")
        if isinstance(pagine_totali, int) and n >= pagine_totali:
            break
        if n < pagine_max:
            pagina.wait_for_timeout(int(max(0.0, pausa) * 1000))
    return annunci, info


def _scrape_vinted(
    pagina: Any,
    query: str,
    pagine_max: int,
    pausa: float,
    emetti: Callable[..., None],
    output_dir: Path,
    diagnostica: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    annunci: list[dict[str, Any]] = []
    visti: set[str] = set()
    info: dict[str, Any] = {
        "pagine_fatte": 0,
        "totale_dichiarato": None,
        "pagine_totali": None,
        "avviso": None,
    }
    url_base = URL_VINTED_RICERCA.format(q=quote_plus(query))
    for n in range(1, pagine_max + 1):
        emetti((n - 1) / pagine_max, f"Vinted.it · caricamento pagina {n} di {pagine_max}…")
        url = url_base + (f"&page={n}" if n > 1 else "")
        try:
            dati = _apri_e_leggi_vinted(pagina, url)
        except SitoBloccatoError as exc:
            if n == 1:
                diagnostica["debug_presente"] = _salva_debug(pagina, output_dir, "vinted") or diagnostica["debug_presente"]
                raise
            info["avviso"] = f"{exc} Risultati limitati alle prime {n - 1} pagine."
            break
        except ErroreSito:
            if n == 1:
                diagnostica["debug_presente"] = _salva_debug(pagina, output_dir, "vinted") or diagnostica["debug_presente"]
                raise
            info["avviso"] = f"Pagina {n} di Vinted.it non leggibile. Risultati limitati alle prime {n - 1} pagine."
            break
        except Exception as exc:
            diagnostica["debug_presente"] = _salva_debug(pagina, output_dir, "vinted") or diagnostica["debug_presente"]
            dettaglio = (str(exc).splitlines() or [""])[0][:160]
            msg = f"Errore durante il caricamento di Vinted.it (pagina {n}): {type(exc).__name__}: {dettaglio}"
            if n == 1:
                raise ErroreSito(msg) from exc
            info["avviso"] = msg + f" Risultati limitati alle prime {n - 1} pagine."
            break

        nuovi = 0
        for ann in dati["annunci"]:
            if ann["id"] in visti:
                continue
            visti.add(ann["id"])
            annunci.append(ann)
            nuovi += 1
        info["pagine_fatte"] = n
        if dati["elementi"] == 0:
            log.info("Vinted.it · pagina %d: nessun risultato", n)
            emetti(n / pagine_max, f"Vinted.it · pagina {n} di {pagine_max}: nessun annuncio")
            break
        log.info("Vinted.it · pagina %d: %d annunci", n, nuovi)
        emetti(n / pagine_max, f"Vinted.it · pagina {n} di {pagine_max}: {nuovi} annunci")
        if not dati["annunci"]:
            break
        if n < pagine_max:
            pagina.wait_for_timeout(int(max(0.0, pausa) * 1000))
    return annunci, info


def _scrape_sito(
    pagina: Any,
    sito: str,
    query: str,
    pagine_max: int,
    pausa: float,
    emetti: Callable[..., None],
    output_dir: Path,
    diagnostica: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if sito == "subito":
        return _scrape_subito(pagina, query, pagine_max, pausa, emetti, output_dir, diagnostica)
    return _scrape_vinted(pagina, query, pagine_max, pausa, emetti, output_dir, diagnostica)


# ---------------------------------------------------------------------------
# Scansione completa
# ---------------------------------------------------------------------------
def normalizza_siti(valore: Any) -> list[str]:
    """Accetta lista/stringa di siti e restituisce quelli validi, senza duplicati."""
    if valore is None:
        return list(SITI_VALIDI)
    if isinstance(valore, str):
        parti = re.split(r"[\s,;+]+", valore.strip().lower())
    else:
        try:
            parti = [str(x).strip().lower() for x in valore]
        except TypeError:
            parti = []
    siti: list[str] = []
    for p in parti:
        if p in SITI_VALIDI and p not in siti:
            siti.append(p)
    return siti


def _stato_iniziale_output() -> dict[str, str]:
    return {
        "report": "report.html",
        "csv": "offerte.csv",
        "json": "offerte.json",
        "csv_tutte": "tutte_le_offerte.csv",
    }


def run_scan(args: Any, progress_cb: Optional[Callable[[dict[str, Any]], None]] = None) -> dict[str, Any]:
    """Esegue una ricerca completa su Subito.it e/o Vinted.it.

    args: namespace/oggetto con query, siti, pages, output_dir, page_delay, min_price, verbose
    progress_cb: funzione chiamata con eventi {"fase", "avanzamento", "messaggio", ...}
    Ritorna un dizionario con "ok": True e i risultati, oppure "ok": False e "errore".
    """
    t0 = time.monotonic()
    query = clean_text(getattr(args, "query", "") or "")
    if not query:
        return {"ok": False, "errore": "Inserisci l'oggetto da cercare.", "debug_presente": False}
    if len(query) > 120:
        query = query[:120]

    siti = normalizza_siti(getattr(args, "siti", None))
    if not siti:
        return {
            "ok": False,
            "errore": "Seleziona almeno un sito tra Subito.it e Vinted.it.",
            "debug_presente": False,
        }
    try:
        pages = int(getattr(args, "pages", DEFAULT_PAGES) or DEFAULT_PAGES)
    except (TypeError, ValueError):
        pages = DEFAULT_PAGES
    pages = max(1, min(MAX_PAGINE, pages))
    pausa = float(getattr(args, "page_delay", PAGINA_DELAY) or 0.0)
    try:
        min_price = float(getattr(args, "min_price", PREZZO_MINIMO_EUR) or PREZZO_MINIMO_EUR)
    except (TypeError, ValueError):
        min_price = PREZZO_MINIMO_EUR
    output_dir = Path(getattr(args, "output_dir", None) or (BASE_DIR / "risultati")).expanduser().resolve()

    def emetti(fase: str, avanzamento: float, messaggio: str, **extra: Any) -> None:
        if progress_cb is None:
            return
        ev: dict[str, Any] = {
            "fase": fase,
            "avanzamento": max(0.0, min(1.0, float(avanzamento))),
            "messaggio": messaggio,
        }
        ev.update(extra)
        try:
            progress_cb(ev)
        except Exception:
            log.debug("Callback di avanzamento in errore", exc_info=True)

    diagnostica: dict[str, Any] = {"debug_presente": False}
    emetti("connessione", 0.0, "Avvio del browser automatico (Microsoft Edge / Chromium)…")
    log.info("Ricerca «%s» su %s · %d %s per sito", query, " + ".join(SITI_NOMI[s] for s in siti), pages, "pagina" if pages == 1 else "pagine")

    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        msg = (
            "Playwright non è installato. Esegui 'pip install -r requirements.txt' "
            "(oppure 'pip install playwright') e riavvia il programma."
        )
        log.error(msg)
        return {"ok": False, "errore": msg, "debug_presente": False}

    tutte: list[dict[str, Any]] = []
    esiti_siti: dict[str, dict[str, Any]] = {}
    avvisi: list[str] = []
    etichetta_browser = ""

    try:
        with sync_playwright() as p:
            browser, etichetta_browser = _avvia_browser(p)
            log.info("Browser automatico avviato: %s", etichetta_browser)
            contesto = browser.new_context(
                locale="it-IT",
                timezone_id="Europe/Rome",
                viewport={"width": 1366, "height": 900},
                user_agent=USER_AGENT,
            )
            contesto.set_default_navigation_timeout(NAV_TIMEOUT_MS)
            contesto.set_default_timeout(15_000)
            pagina = contesto.new_page()
            try:
                n_siti = len(siti)
                span = 0.94 / n_siti
                for idx, sito in enumerate(siti):
                    base_sito = 0.02 + idx * span
                    nome_sito = SITI_NOMI[sito]

                    def emetti_sito(
                        frazione: float,
                        messaggio: str,
                        trovati: Optional[int] = None,
                        _sito: str = sito,
                        _base: float = base_sito,
                    ) -> None:
                        extra: dict[str, Any] = {}
                        if trovati is not None:
                            extra["trovati"] = int(trovati)
                        emetti(_sito, _base + max(0.0, min(1.0, float(frazione))) * span, messaggio, **extra)

                    emetti_sito(0.0, f"{nome_sito} · apertura della ricerca…")
                    log.info("—— %s ——", nome_sito)
                    annunci_sito: list[dict[str, Any]] = []
                    try:
                        annunci_sito, info_sito = _scrape_sito(
                            pagina, sito, query, pages, pausa, emetti_sito, output_dir, diagnostica
                        )
                        info_sito["errore"] = None
                    except (SitoBloccatoError, ErroreSito) as exc:
                        msg = str(exc)
                        log.error("%s: %s", nome_sito, msg)
                        info_sito = {
                            "pagine_fatte": 0,
                            "totale_dichiarato": None,
                            "pagine_totali": None,
                            "avviso": None,
                            "errore": msg,
                        }
                        annunci_sito = []
                    except Exception as exc:
                        diagnostica["debug_presente"] = (
                            _salva_debug(pagina, output_dir, sito) or diagnostica["debug_presente"]
                        )
                        dettaglio = (str(exc).splitlines() or [""])[0][:160]
                        msg = f"Errore imprevisto su {nome_sito}: {type(exc).__name__}: {dettaglio}"
                        log.error(msg)
                        info_sito = {
                            "pagine_fatte": 0,
                            "totale_dichiarato": None,
                            "pagine_totali": None,
                            "avviso": None,
                            "errore": msg,
                        }
                        annunci_sito = []

                    esiti_siti[sito] = info_sito
                    tutte.extend(annunci_sito)
                    if info_sito.get("avviso"):
                        avvisi.append(f"{nome_sito}: {info_sito['avviso']}")
                        log.warning("%s: %s", nome_sito, info_sito["avviso"])
                    if info_sito.get("errore"):
                        avvisi.append(f"{nome_sito}: {info_sito['errore']}")
                    if annunci_sito:
                        emetti_sito(1.0, f"{nome_sito} · {len(annunci_sito)} annunci scaricati", trovati=len(tutte))
                    else:
                        emetti_sito(1.0, f"{nome_sito} · nessun annuncio scaricato", trovati=len(tutte))
                    if idx < n_siti - 1:
                        pagina.wait_for_timeout(int(max(0.0, pausa) * 1000))
            finally:
                try:
                    contesto.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except ErroreBrowser as exc:
        log.error(str(exc))
        return {"ok": False, "errore": str(exc), "debug_presente": bool(diagnostica.get("debug_presente"))}
    except Exception as exc:
        log.error("Errore imprevisto durante la ricerca: %s", exc)
        log.debug(traceback.format_exc())
        return {
            "ok": False,
            "errore": f"Errore imprevisto: {exc}",
            "debug_presente": bool(diagnostica.get("debug_presente")),
        }

    siti_ok = [s for s in siti if not (esiti_siti.get(s) or {}).get("errore")]
    if not siti_ok:
        dettagli = " | ".join(
            f"{SITI_NOMI[s]}: {(esiti_siti.get(s) or {}).get('errore') or 'errore sconosciuto'}" for s in siti
        )
        errore = f"Nessun sito ha restituito risultati. {dettagli}"
        log.error(errore)
        return {
            "ok": False,
            "errore": errore,
            "debug_presente": bool(diagnostica.get("debug_presente")),
        }

    # ---------------- Analisi: filtro, ordinamento, statistiche ----------------
    emetti("analisi", 0.96, "Filtro degli annunci (esclusi 0/1 € e non pertinenti) e calcolo dei prezzi…")
    log.info("—— Analisi dei risultati ——")
    token = token_ricerca(query)
    for l in tutte:
        motivo = valuta_annuncio(l, token, min_price=min_price)
        l["rilevante"] = motivo is None
        l["escluso_motivo"] = motivo
        if motivo == "prezzo_0_1" and abs(min_price - PREZZO_MINIMO_EUR) > 1e-9:
            l["escluso_motivo_testo"] = f"Prezzo sotto {fmt_it(min_price)} €"
        else:
            l["escluso_motivo_testo"] = MOTIVI_ESCLUSIONE.get(motivo, "") if motivo else ""

    validi = [l for l in tutte if not l.get("escluso_motivo")]
    infinito = float("inf")
    validi.sort(
        key=lambda l: (
            l.get("prezzo_eur") if l.get("prezzo_eur") is not None else infinito,
            l.get("prezzo_totale_eur") if l.get("prezzo_totale_eur") is not None else infinito,
            (l.get("titolo") or "").lower(),
        )
    )

    statistiche = calcola_statistiche(validi, tutte, siti, esiti_siti, sconto=SCONTO_OTTIMALE)
    annota_guadagni(validi, statistiche)

    log.info(
        "Annunci scaricati: %d · validi e pertinenti: %d · esclusi: %d (prezzo 0/1 €: %d, non pertinenti: %d, accessori/ricambi: %d, senza prezzo: %d)",
        statistiche["annunci_scaricati"],
        statistiche["annunci_validi"],
        statistiche["esclusi_totale"],
        statistiche["esclusi_prezzo_0_1"],
        statistiche["esclusi_non_pertinenti"],
        statistiche["esclusi_accessori"],
        statistiche["esclusi_senza_prezzo"],
    )
    if statistiche["prezzo_medio_eur"] is not None:
        log.info(
            "Prezzo medio di vendita: %s · prezzo mediano: %s · prezzo ottimale (vendita veloce): %s",
            fmt_eur(statistiche["prezzo_medio_eur"]),
            fmt_eur(statistiche["prezzo_mediano_eur"]),
            fmt_eur(statistiche["prezzo_ottimale_eur"]),
        )
        log.info(
            "Occasioni con guadagno stimato: %d su %d annunci validi (di cui %d affari con ROI ≥ %d%%)",
            statistiche["occasioni"],
            statistiche["annunci_validi"],
            statistiche["affari"],
            int(SOGLIA_AFFARE_ROI),
        )
    else:
        log.warning("Nessun annuncio valido e pertinente: impossibile calcolare prezzo medio e prezzo ottimale.")

    data_ora = datetime.now().astimezone().isoformat(timespec="seconds")
    result: dict[str, Any] = {
        "ok": True,
        "meta": {
            "query": query,
            "siti": siti,
            "pagine_richieste": pages,
            "data_ora": data_ora,
            "versione": VERSION,
            "token_ricerca": token,
            "prezzo_minimo_escluso_eur": min_price,
            "sconto_ottimale_pct": round(SCONTO_OTTIMALE * 100.0, 1),
            "soglia_affare_roi_pct": SOGLIA_AFFARE_ROI,
            "browser": etichetta_browser,
            "durata_sec": round(time.monotonic() - t0, 1),
        },
        "statistiche": statistiche,
        "annunci": validi,
        "tutte": tutte,
        "avvisi": avvisi,
        "file": _stato_iniziale_output(),
        "debug_presente": bool(diagnostica.get("debug_presente")),
    }

    try:
        write_outputs(result, output_dir)
        log.info("Report e file esportati in: %s", output_dir)
    except Exception as exc:
        msg = f"Impossibile salvare i file dei risultati in {output_dir}: {exc}"
        log.error(msg)
        result["avvisi"].append(msg)
        result["file"] = {}

    if result["annunci"]:
        messaggio_finale = (
            f"Ricerca completata: {len(result['annunci'])} annunci validi · "
            f"prezzo medio {fmt_eur(statistiche['prezzo_medio_eur'])} · "
            f"prezzo ottimale {fmt_eur(statistiche['prezzo_ottimale_eur'])} · "
            f"{statistiche['occasioni']} occasioni"
        )
    else:
        messaggio_finale = "Ricerca completata: nessun annuncio valido e pertinente trovato"
    emetti(
        "completato",
        1.0,
        messaggio_finale,
        trovati=statistiche["annunci_scaricati"],
        validi=statistiche["annunci_validi"],
        esclusi=statistiche["esclusi_totale"],
        affari=statistiche["occasioni"],
    )
    return result


# ---------------------------------------------------------------------------
# Esportazione: JSON, CSV, report HTML
# ---------------------------------------------------------------------------
def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_json(path: Path, data: Any) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, delimiter=";", extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def csv_offerte_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    rilevato = (result.get("meta") or {}).get("data_ora") or ""
    righe: list[dict[str, Any]] = []
    for r in result.get("annunci") or []:
        righe.append(
            {
                "posizione": r.get("posizione") if r.get("posizione") is not None else "",
                "sito": r.get("sito_nome") or r.get("sito") or "",
                "titolo": r.get("titolo") or "",
                "titolo_originale": r.get("titolo_originale") or "",
                "prezzo_eur": fmt_num(r.get("prezzo_eur")),
                "prezzo_totale_eur": fmt_num(r.get("prezzo_totale_eur")),
                "spedizione_eur": fmt_num(r.get("spedizione_eur")),
                "condizione": r.get("condizione") or "",
                "zona": r.get("localita") or "",
                "venditore": r.get("venditore") or "",
                "tipo_venditore": r.get("venditore_tipo") or "",
                "preferiti": r.get("preferiti") if r.get("preferiti") is not None else "",
                "guadagno_stimato_eur": fmt_num(r.get("guadagno_stimato_eur")),
                "roi_pct": fmt_num(r.get("roi_pct")),
                "valutazione": VALUTAZIONI.get(r.get("valutazione"), r.get("valutazione") or ""),
                "link": r.get("link") or "",
                "data_annuncio": r.get("data_annuncio") or "",
                "rilevato_il": rilevato,
            }
        )
    return righe


def csv_tutte_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    rilevato = (result.get("meta") or {}).get("data_ora") or ""
    righe: list[dict[str, Any]] = []
    for r in result.get("tutte") or []:
        escluso = bool(r.get("escluso_motivo"))
        righe.append(
            {
                "sito": r.get("sito_nome") or r.get("sito") or "",
                "titolo": r.get("titolo") or "",
                "prezzo_eur": fmt_num(r.get("prezzo_eur")),
                "prezzo_totale_eur": fmt_num(r.get("prezzo_totale_eur")),
                "condizione": r.get("condizione") or "",
                "zona": r.get("localita") or "",
                "link": r.get("link") or "",
                "esito": "escluso" if escluso else "valido",
                "motivo_esclusione": r.get("escluso_motivo_testo") or "",
                "rilevato_il": rilevato,
            }
        )
    return righe


def write_outputs(result: dict[str, Any], output_dir: Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "offerte.json", result)
    write_text(out / "report.html", build_report_html(result))
    write_csv(out / "offerte.csv", csv_offerte_rows(result), COLONNE_OFFERTE)
    write_csv(out / "tutte_le_offerte.csv", csv_tutte_rows(result), COLONNE_TUTTE)


def _badge_valutazione(val: str) -> str:
    etichette = {
        "affare": "💎 Affare",
        "guadagno": "✅ In guadagno",
        "mercato": "➖ Prezzo di mercato",
        "caro": "⛔ Sopra il prezzo ottimale",
    }
    if not val:
        return "—"
    return etichette.get(val, val)


def build_report_html(result: dict[str, Any]) -> str:
    """Report HTML autonomo (CSS incluso) con statistiche e annunci ordinati per prezzo."""
    e = html_escape
    meta = result.get("meta") or {}
    st = result.get("statistiche") or {}
    annunci = result.get("annunci") or []
    per_sito = st.get("per_sito") or {}
    query = meta.get("query") or ""
    siti_nomi = [SITI_NOMI.get(s, s) for s in (meta.get("siti") or [])]
    data_ora = meta.get("data_ora") or ""
    try:
        data_bella = datetime.fromisoformat(data_ora).strftime("%d/%m/%Y alle %H:%M")
    except Exception:
        data_bella = data_ora

    parti: list[str] = []
    parti.append("<!DOCTYPE html><html lang=\"it\"><head><meta charset=\"utf-8\">")
    parti.append("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">")
    parti.append(f"<title>Affari Subito ↔ Vinted · {e(query)}</title>")
    parti.append(
        """<style>
:root { --ink:#172033; --muted:#5f6b80; --line:#e2e6ee; --bg:#f5f6fa; --brand:#1d3f72; --subito:#d8232a; --vinted:#007782; --ok:#16794a; --ok-bg:#e3f5ea; --warn:#9a5b00; --warn-bg:#fff1d6; --err:#b3261e; --err-bg:#fdecea; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font:15px/1.55 "Segoe UI", system-ui, -apple-system, Roboto, Arial, sans-serif; }
.wrap { max-width: 1120px; margin: 0 auto; padding: 28px 18px 60px; }
header.top { margin-bottom: 18px; }
header.top h1 { margin: 0 0 6px; font-size: clamp(22px, 3vw, 30px); letter-spacing: -.5px; }
header.top h1 em { color: var(--brand); font-style: normal; }
header.top p { margin: 0; color: var(--muted); font-size: 13.5px; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 18px 0 22px; }
.card { background: #fff; border: 1px solid var(--line); border-radius: 14px; padding: 14px 16px; box-shadow: 0 2px 8px rgba(15,50,100,.05); }
.card .k { color: var(--muted); font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .3px; }
.card .v { font-size: 25px; font-weight: 800; letter-spacing: -.5px; color: var(--brand); margin-top: 2px; }
.card .s { color: var(--muted); font-size: 12px; margin-top: 2px; }
.card.forte { background: linear-gradient(160deg, #1d3f72, #10284a); border-color: transparent; }
.card.forte .k, .card.forte .s { color: #cfe0f5; }
.card.forte .v { color: #fff; }
.box { background: #fff; border: 1px solid var(--line); border-radius: 14px; padding: 18px 20px; margin-bottom: 18px; box-shadow: 0 2px 8px rgba(15,50,100,.05); }
.box h2 { margin: 0 0 8px; font-size: 18px; letter-spacing: -.2px; }
.box p { margin: 0 0 8px; font-size: 14px; color: #33415a; }
.box ul { margin: 6px 0 0; padding-left: 20px; font-size: 14px; color: #33415a; }
.box li { margin-bottom: 4px; }
.avviso { background: var(--warn-bg); border: 1px solid #f0d49c; color: var(--warn); border-radius: 12px; padding: 10px 14px; font-size: 13.5px; margin-bottom: 14px; }
table { width: 100%; border-collapse: collapse; }
.tab-wrap { overflow-x: auto; }
table.lista { background: #fff; border: 1px solid var(--line); border-radius: 14px; overflow: hidden; font-size: 13.5px; }
table.lista th { text-align: left; padding: 10px 10px; background: #f0f4f9; color: #41536c; font-size: 12px; text-transform: uppercase; letter-spacing: .3px; white-space: nowrap; }
table.lista td { padding: 10px 10px; border-top: 1px solid #eef2f7; vertical-align: top; }
table.lista td.num, table.lista th.num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
table.lista a { color: var(--brand); text-decoration: none; font-weight: 600; }
table.lista a:hover { text-decoration: underline; }
.sub { color: var(--muted); font-size: 12px; margin-top: 2px; }
.pill { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11.5px; font-weight: 700; white-space: nowrap; }
.pill.subito { background: #fdecec; color: #a3171e; }
.pill.vinted { background: #e3f4f5; color: #005961; }
.pill.affare { background: #16794a; color: #fff; }
.pill.guadagno { background: var(--ok-bg); color: var(--ok); }
.pill.mercato { background: #eef2f7; color: #41536c; }
.pill.caro { background: var(--err-bg); color: var(--err); }
.positivo { color: var(--ok); font-weight: 700; }
.negativo { color: var(--err); }
.mini { font-size: 12.5px; color: var(--muted); }
footer { margin-top: 26px; text-align: center; color: #8493a8; font-size: 12px; }
@media print { body { background: #fff; } .box, .card, table.lista { box-shadow: none; } }
</style></head><body><div class="wrap">"""
    )

    parti.append("<header class=\"top\">")
    parti.append(f"<h1>Affari Subito ↔ Vinted · risultati per <em>«{e(query)}»</em></h1>")
    parti.append(
        f"<p>Ricerca su {e(' + '.join(siti_nomi))} del {e(data_bella)} · {e(str(meta.get('pagine_richieste') or 0))} "
        f"{'pagina' if meta.get('pagine_richieste') == 1 else 'pagine'} per sito · "
        f"{e(str(st.get('annunci_scaricati') or 0))} annunci scaricati, {e(str(st.get('annunci_validi') or 0))} validi, "
        f"{e(str(st.get('esclusi_totale') or 0))} esclusi</p>"
    )
    parti.append("</header>")

    for av in result.get("avvisi") or []:
        parti.append(f"<div class=\"avviso\"><b>Attenzione:</b> {e(str(av))}</div>")

    # Card statistiche
    parti.append("<div class=\"cards\">")
    parti.append(
        f"<div class=\"card forte\"><div class=\"k\">Prezzo ottimale (vendita veloce)</div>"
        f"<div class=\"v\">{e(fmt_eur(st.get('prezzo_ottimale_eur')))}</div>"
        f"<div class=\"s\">−{e(str(st.get('sconto_ottimale_pct') or 5).rstrip('0').rstrip('.'))}% sul prezzo tipico, cifra psicologica (…9)</div></div>"
    )
    parti.append(
        f"<div class=\"card\"><div class=\"k\">Prezzo medio di vendita</div><div class=\"v\">{e(fmt_eur(st.get('prezzo_medio_eur')))}</div>"
        f"<div class=\"s\">media di {e(str(st.get('annunci_validi') or 0))} annunci validi · mediana {e(fmt_eur(st.get('prezzo_mediano_eur')))}</div></div>"
    )
    parti.append(
        f"<div class=\"card\"><div class=\"k\">Annunci validi</div><div class=\"v\">{e(str(st.get('annunci_validi') or 0))}</div>"
        f"<div class=\"s\">esclusi {e(str(st.get('esclusi_totale') or 0))}: {e(str(st.get('esclusi_prezzo_0_1') or 0))} a 0/1 €, "
        f"{e(str(st.get('esclusi_non_pertinenti') or 0))} non pertinenti, {e(str(st.get('esclusi_accessori') or 0))} accessori, "
        f"{e(str(st.get('esclusi_senza_prezzo') or 0))} senza prezzo</div></div>"
    )
    parti.append(
        f"<div class=\"card\"><div class=\"k\">Occasioni (guadagno stimato)</div><div class=\"v\">{e(str(st.get('occasioni') or 0))}</div>"
        f"<div class=\"s\">di cui {e(str(st.get('affari') or 0))} affari con ROI ≥ {e(str(int(SOGLIA_AFFARE_ROI)))}% · "
        f"prezzo più basso {e(fmt_eur(st.get('prezzo_minimo_eur')))}</div></div>"
    )
    parti.append("</div>")

    # Strategia
    parti.append("<section class=\"box\"><h2>💡 Strategia di rivendita</h2>")
    if st.get("prezzo_medio_eur") is not None:
        esempio_sotto = st.get("prezzo_ottimale_eur")
        parti.append(
            f"<p><b>Prezzo medio di vendita: {e(fmt_eur(st.get('prezzo_medio_eur')))}</b> — è la media aritmetica dei prezzi richiesti "
            f"per gli annunci validi e pertinenti alla ricerca (esclusi i prezzi clickbait da 0 €/1 €, gli annunci non pertinenti e quelli senza prezzo). "
            f"La <b>mediana</b> è {e(fmt_eur(st.get('prezzo_mediano_eur')))}.</p>"
        )
        parti.append(
            f"<p><b>Prezzo ottimale per vendere velocemente: {e(fmt_eur(esempio_sotto))}</b> — parte dal valore più prudente tra media e mediana "
            f"({e(fmt_eur(st.get('base_ottimale_eur')))}), toglie il {e(str(st.get('sconto_ottimale_pct') or 5).rstrip('0').rstrip('.'))}% "
            "e arrotonda a una cifra psicologica (…9): è il prezzo a cui rimettere in vendita l'articolo per attirare subito un acquirente "
            "senza tenerlo fermo a guadagnare zero.</p>"
        )
        parti.append(
            f"<p><b>Guadagno stimato = prezzo ottimale − costo totale d'acquisto</b> (prezzo + commissione di protezione acquirenti; "
            f"spedizione esclusa perché non sempre nota). Gli annunci con costo totale inferiore a {e(fmt_eur(esempio_sotto))} sono evidenziati "
            f"come occasioni; il bollino 💎 Affare indica un ROI ≥ {e(str(int(SOGLIA_AFFARE_ROI)))}%.</p>"
        )
    else:
        parti.append("<p>Nessun annuncio valido e pertinente: non è possibile calcolare il prezzo medio di vendita e il prezzo ottimale. "
                     "Prova con una ricerca più generica, più pagine o più tardi.</p>")
    parti.append("</section>")

    # Tabella per sito
    if per_sito:
        parti.append("<section class=\"box\"><h2>Dettaglio per sito</h2><div class=\"tab-wrap\"><table class=\"lista\">")
        parti.append(
            "<thead><tr><th>Sito</th><th class=\"num\">Annunci scaricati</th><th class=\"num\">Validi</th><th class=\"num\">Prezzo medio</th>"
            "<th class=\"num\">Mediana</th><th class=\"num\">Minimo</th><th class=\"num\">Massimo</th><th class=\"num\">Esclusi 0/1 €</th>"
            "<th class=\"num\">Non pertinenti</th><th class=\"num\">Accessori</th><th class=\"num\">Senza prezzo</th></tr></thead><tbody>"
        )
        for sito, d in per_sito.items():
            parti.append(
                f"<tr><td><span class=\"pill {e(sito)}\">{e(str(d.get('nome') or sito))}</span></td>"
                f"<td class=\"num\">{e(str(d.get('annunci_scaricati') or 0))}</td>"
                f"<td class=\"num\">{e(str(d.get('validi') or 0))}</td>"
                f"<td class=\"num\">{e(fmt_eur(d.get('prezzo_medio_eur')))}</td>"
                f"<td class=\"num\">{e(fmt_eur(d.get('prezzo_mediano_eur')))}</td>"
                f"<td class=\"num\">{e(fmt_eur(d.get('prezzo_minimo_eur')))}</td>"
                f"<td class=\"num\">{e(fmt_eur(d.get('prezzo_massimo_eur')))}</td>"
                f"<td class=\"num\">{e(str(d.get('esclusi_prezzo_0_1') or 0))}</td>"
                f"<td class=\"num\">{e(str(d.get('esclusi_non_pertinenti') or 0))}</td>"
                f"<td class=\"num\">{e(str(d.get('esclusi_accessori') or 0))}</td>"
                f"<td class=\"num\">{e(str(d.get('esclusi_senza_prezzo') or 0))}</td></tr>"
            )
        parti.append("</tbody></table></div></section>")

    # Lista annunci
    parti.append(f"<section class=\"box\"><h2>Articoli in ordine di prezzo (dal più basso)</h2>")
    if annunci:
        parti.append("<div class=\"tab-wrap\"><table class=\"lista\"><thead><tr>")
        parti.append(
            "<th>#</th><th>Sito</th><th>Articolo</th><th class=\"num\">Prezzo</th><th class=\"num\">Costo totale</th>"
            "<th>Condizione</th><th class=\"num\">Guadagno stimato</th><th class=\"num\">ROI</th><th>Valutazione</th><th>Zona</th>"
        )
        parti.append("</tr></thead><tbody>")
        for a in annunci:
            sito = a.get("sito") or ""
            guadagno = a.get("guadagno_stimato_eur")
            if guadagno is None:
                guadagno_html = "—"
            else:
                classe = "positivo" if guadagno > 0 else ("negativo" if guadagno < 0 else "")
                segno = "+" if guadagno > 0 else ("−" if guadagno < 0 else "")
                guadagno_html = f"<span class=\"{classe}\">{segno}{e(fmt_eur(abs(guadagno)))}</span>"
            roi = a.get("roi_pct")
            roi_html = f"{e(fmt_it(roi, 1))}%" if roi is not None else "—"
            titolo = e(a.get("titolo") or "")
            link = a.get("link") or ""
            titolo_html = (
                f"<a href=\"{e(link)}\" target=\"_blank\" rel=\"noopener noreferrer\">{titolo}</a>" if link else titolo
            )
            orig = a.get("titolo_originale") or ""
            orig_html = f"<div class=\"sub\">{e(orig)}</div>" if orig and orig.casefold() != (a.get("titolo") or "").casefold() else ""
            cond = e(a.get("condizione") or "")
            localita = e(a.get("localita") or "")
            costo_tot = a.get("prezzo_totale_eur")
            costo_html = e(fmt_eur(costo_tot))
            if a.get("spedizione_eur") is not None:
                costo_html += f"<div class=\"sub\">sped. {e(fmt_eur(a.get('spedizione_eur')))}</div>"
            parti.append(
                f"<tr><td class=\"num\">{e(str(a.get('posizione') or ''))}</td>"
                f"<td><span class=\"pill {e(sito)}\">{e(str(a.get('sito_nome') or sito))}</span></td>"
                f"<td>{titolo_html}{orig_html}</td>"
                f"<td class=\"num\"><b>{e(fmt_eur(a.get('prezzo_eur')))}</b></td>"
                f"<td class=\"num\">{costo_html}</td>"
                f"<td>{cond}</td>"
                f"<td class=\"num\">{guadagno_html}</td>"
                f"<td class=\"num\">{roi_html}</td>"
                f"<td><span class=\"pill {e(str(a.get('valutazione') or ''))}\">{e(_badge_valutazione(str(a.get('valutazione') or '')))}</span></td>"
                f"<td>{localita}</td></tr>"
            )
        parti.append("</tbody></table></div>")
        parti.append(
            f"<p class=\"mini\" style=\"margin-top:10px\">Mostrati {len(annunci)} annunci validi e pertinenti, ordinati per prezzo crescente. "
            "I link aprono l'annuncio originale sul sito.</p>"
        )
    else:
        parti.append("<p>Nessun annuncio valido e pertinente trovato con i filtri attuali.</p>")
    parti.append("</section>")

    parti.append(
        "<footer>Dati provenienti da Subito.it e Vinted.it, aggiornati alla data della ricerca. "
        "Strumento indipendente non affiliato a Subito.it né a Vinted.it. I prezzi sono stime indicative.</footer>"
    )
    parti.append("</div></body></html>")
    return "".join(parti)


# ---------------------------------------------------------------------------
# Riga di comando
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cerca affari su Subito.it e Vinted.it: annunci ordinati per prezzo, prezzo medio di vendita e prezzo ottimale."
    )
    parser.add_argument("query", nargs="?", help="Oggetto da cercare (es. \"iphone 13\")")
    parser.add_argument(
        "--siti",
        nargs="+",
        choices=SITI_VALIDI,
        default=list(SITI_VALIDI),
        help="Siti da cercare: subito, vinted (default: entrambi)",
    )
    parser.add_argument("--pagine", type=int, default=DEFAULT_PAGES, help=f"Pagine per sito, 1-{MAX_PAGINE} (default {DEFAULT_PAGES})")
    parser.add_argument(
        "--prezzo-minimo",
        type=float,
        default=PREZZO_MINIMO_EUR,
        help="Esclude gli annunci sotto questa soglia in euro (default 2: esclude 0 € e 1 €)",
    )
    parser.add_argument("--pausa", type=float, default=PAGINA_DELAY, help="Pausa in secondi tra le pagine (default 1.0)")
    parser.add_argument("--output-dir", default=str(BASE_DIR / "risultati"), help="Cartella dei risultati (default: risultati/)")
    parser.add_argument("--verbose", action="store_true", help="Log più dettagliati")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if not args.query:
        if sys.stdin is not None and sys.stdin.isatty():
            try:
                args.query = input(f"Oggetto da cercare [{DEFAULT_QUERY}]: ").strip() or DEFAULT_QUERY
            except (EOFError, KeyboardInterrupt):
                print()
                return 1
        else:
            parser.error("specifica l'oggetto da cercare")
    if args.pagine < 1 or args.pagine > MAX_PAGINE:
        parser.error(f"--pagine deve essere compreso tra 1 e {MAX_PAGINE}")
    if args.pausa < 0:
        parser.error("--pausa deve essere >= 0")
    args.siti = normalizza_siti(args.siti)
    args.page_delay = args.pausa
    args.min_price = args.prezzo_minimo
    args.pages = args.pagine
    setup_logging(bool(args.verbose))
    try:
        result = run_scan(args)
    except KeyboardInterrupt:
        print("\nRicerca interrotta dall'utente.")
        return 130
    if not result.get("ok"):
        print(f"Errore: {result.get('errore')}")
        return 1
    st = result.get("statistiche") or {}
    print()
    print("=" * 66)
    print(f"  RISULTATO · «{(result.get('meta') or {}).get('query')}»")
    print("=" * 66)
    print(f"  Annunci validi:           {st.get('annunci_validi', 0)}")
    print(f"  Prezzo medio di vendita:  {fmt_eur(st.get('prezzo_medio_eur'))}")
    print(f"  Prezzo mediano:           {fmt_eur(st.get('prezzo_mediano_eur'))}")
    print(f"  Prezzo ottimale:          {fmt_eur(st.get('prezzo_ottimale_eur'))}")
    print(f"  Occasioni (guadagno):     {st.get('occasioni', 0)} (di cui {st.get('affari', 0)} affari)")
    for nome, percorso in (result.get("file") or {}).items():
        print(f"  File {nome}: {Path(args.output_dir) / percorso}")
    print("=" * 66)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
