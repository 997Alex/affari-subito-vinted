# Affari Subito ↔ Vinted · compra basso, rivendi in fretta

Programma Python con **interfaccia web locale** che cerca un oggetto su **Subito.it** e/o **Vinted.it**, raccoglie gli annunci, **scarta i prezzi clickbait da 0 € e 1 €** (insieme a quelli non pertinenti, agli accessori e a quelli senza prezzo), li ordina **dal più economico al più caro** e calcola:

- **prezzo medio di vendita** degli annunci validi;
- **prezzo ottimale** a cui rimettere in vendita l'articolo per venderlo velocemente guadagnando;
- **guadagno stimato** e **ROI** per ogni annuncio, con il bollino 💎 **Affare** per le occasioni migliori.

L'interfaccia è in stile motore di ricerca: hero con barra di ricerca e **caselle per scegliere i siti** (Subito.it e Vinted.it, entrambe spuntate di default), barra di avanzamento **lineare + anello**, fasi, contatori, log in tempo reale e pagina risultati con report e file scaricabili.

---

## Requisiti

- **Python 3.10 o superiore** (testato con Python 3.11)
- **Connessione a Internet**
- Un browser installato: **Microsoft Edge**, **Google Chrome** oppure il Chromium di Playwright

## Installazione

```powershell
cd affari-subito-vinted
pip install -r requirements.txt
```

Le dipendenze sono `playwright`, `beautifulsoup4` e `lxml`. `avvia.bat` installa automaticamente i pacchetti se mancano.

> Subito.it e Vinted.it bloccano le richieste HTTP semplici (protezioni anti-bot e pagine generate via JavaScript): il programma usa **Playwright** in modalità senza finestra (`headless`) con un browser vero. L'ordine di avvio è: **Microsoft Edge** → **Google Chrome** → **Chromium di Playwright**. Se non hai né Edge né Chrome, installa Chromium con:
>
> ```powershell
> python -m playwright install chromium
> ```

---

## Avvio rapido (interfaccia web)

**Doppio clic su `avvia.bat`**. Si apre il browser su `http://127.0.0.1:8766/`:

1. scrivi l'**oggetto da cercare** (es. `iphone 13`, `ps5`, `bici da corsa`);
2. scegli su quali siti cercare con le caselle **Subito.it** e **Vinted.it** (entrambe spuntate all'avvio; se provi a togliere l'ultima spunta, il sito viene riselezionato con un avviso — almeno uno è obbligatorio);
3. scegli quante **pagine per sito** scansionare (1, 2, 3 o 5; default 2);
4. premi **Cerca**: vedi l'anello con la percentuale, la barra lineare, le fasi (Connessione → Ricerca Subito.it → Ricerca Vinted.it → Analisi e calcolo prezzi → Risultati pronti), i contatori (annunci trovati, validi, esclusi, occasioni) e il log in tempo reale. La fase del sito non selezionato viene nascosta;
5. al termine i risultati compaiono nella stessa pagina.

Tempi indicativi: con 2 pagine su entrambi i siti servono circa 15–40 secondi (c'è una breve pausa tra le pagine per non stressare i siti).

Dalla barra in alto dei risultati puoi cercare subito un altro oggetto, cambiare siti o pagine, oppure tornare alla ricerca iniziale con il logo o il pulsante **↺ Nuova ricerca**. Il server ascolta **solo in locale** (`127.0.0.1`); si chiude con `CTRL+C` nella finestra del terminale o chiudendo la finestra.

In alternativa, da terminale:

```powershell
python web_ui.py                    # avvia l'interfaccia web e apre il browser
python web_ui.py --port 9000        # porta personalizzata (default 8766)
python web_ui.py --no-open          # non apre il browser automaticamente
python web_ui.py --output-dir risultati_prova
```

### Opzioni dell'interfaccia web (`web_ui.py`)

| Opzione | Default | Descrizione |
|---|---|---|
| `--port N` | `8766` | Porta locale; se occupata viene usata automaticamente la successiva libera |
| `--host INDIRIZZO` | `127.0.0.1` | Indirizzo di ascolto (default: solo questo computer) |
| `--no-open` | disattivo | Non apre il browser automaticamente all'avvio |
| `--page-delay SECONDI` | `1.0` | Pausa tra le pagine dello stesso sito |
| `--output-dir CARTELLA` | `risultati` | Cartella dove salvare report e file |

L'interfaccia usa solo il server HTTP incluso in Python (nessuna libreria web aggiuntiva). Se ricarichi la pagina durante una ricerca, il polling riprende da solo e mostra lo stato aggiornato; a ricerca finita la pagina risultati viene ripristinata.

---

## Cosa mostra la pagina dei risultati

- **Schede riepilogo**: Prezzo ottimale (vendita veloce), Prezzo medio di vendita, Annunci validi, Occasioni con guadagno, Prezzo più basso.
- **Annunci in ordine di prezzo crescente** (prima il più economico), con i due siti mescolati:
  - **prezzo dell'annuncio in evidenza** e, subito sotto, il **costo totale d'acquisto** (prezzo + commissione di protezione acquirenti); la spedizione è mostrata a parte e non entra nel calcolo del guadagno;
  - bollini: sito (Subito/Vinted), valutazione (💎 Affare, ✅ In guadagno, ➖ Prezzo di mercato, ⛔ Sopra il prezzo ottimale), condizione;
  - **guadagno stimato**, **ROI**, zona, venditore, preferiti (Vinted), spedizione;
  - miniatura e link **Vedi su Subito.it / Vinted.it** che apre l'annuncio originale.
- **🎯 Strategia di rivendita** (in fondo alla lista, raggiungibile anche dal pulsante in alto): prezzo medio, prezzo mediano, prezzo ottimale spiegati, **tabella per sito** e conteggio degli esclusi.
- **Report e file generati**: report HTML completo e file CSV/JSON scaricabili.

### Prezzo medio di vendita, prezzo mediano e prezzo ottimale

I calcoli usano **solo gli annunci validi e pertinenti** (quindi già senza prezzi 0/1 €, senza non pertinenti, senza accessori e senza annunci senza prezzo):

| Voce | Formula |
|---|---|
| **Prezzo medio di vendita** | media aritmetica dei prezzi (`prezzo_eur`) degli annunci validi |
| **Prezzo mediano** | valore centrale dei prezzi ordinati (meno sensibile ai prezzi estremi) |
| **Base** | il più prudente tra media e mediana (`min(media, mediana)`); con un solo annuncio valido, la media |
| **Prezzo ottimale** | `base × (1 − 5%)` arrotondato a una **cifra psicologica** (…9) senza superarlo |

Arrotondamento a cifra psicologica:

- se il valore è **≥ 10 €**: si prende il multiplo di 10 inferiore e si aggiunge 9 (es. 237,50 → 229 €; 100 → 89 €; 20 → 19 €);
- se il valore è **< 10 €**: si prende l'intero inferiore meno 0,01 (es. 9,50 → 8,99 €), con un minimo di 2 €.

In parole semplici: il prezzo ottimale è **qualche punto sotto il prezzo tipico di mercato**, presentato con una cifra che invoglia all'acquisto. Serve a rivendere in fretta senza tenere l'articolo fermo a guadagnare zero.

### Guadagno stimato, ROI e valutazione

- **Costo totale d'acquisto** = prezzo dell'annuncio + commissione di protezione acquirenti (su Subito è `/item_shipping_buyer_protection_cost`; su Vinted è il prezzo totale combinato mostrato in vetrina).
- **Guadagno stimato** = `prezzo ottimale − costo totale`.
- **ROI** = `guadagno stimato / costo totale × 100`.

| Valutazione | Condizione |
|---|---|
| 💎 **Affare** | guadagno > 0 e ROI ≥ 30% |
| ✅ **In guadagno** | guadagno > 0 (ROI < 30%) |
| ➖ **Prezzo di mercato** | guadagno ≤ 0 ma costo totale ≤ prezzo medio |
| ⛔ **Sopra il prezzo ottimale** | guadagno ≤ 0 e costo totale > prezzo medio |

Le **occasioni** sono gli annunci con guadagno positivo (Affare + In guadagno).

> La spedizione non è inclusa nel guadagno stimato perché su Subito è spesso forfettaria (spesso 0,99 € con TuttoSubito) e su Vinted non sempre è indicata in vetrina. Il guadagno è una **stima** basata sui prezzi richiesti dagli altri annunci: non tiene conto di commissioni di vendita, sconti trattabili o tempi di vendita reali.

---

## Filtri applicati

1. **Prezzi 0 € / 1 € esclusi**: qualsiasi annuncio sotto 2 € è considerato clickbait o prezzo fasullo e scartato (motivo `prezzo_0_1`). La soglia è modificabile da riga di comando con `--prezzo-minimo`.
2. **Senza prezzo**: su Subito alcuni annunci non espongono il prezzo (es. "chiedi prezzo"); vengono scartati (`senza_prezzo`).
3. **Pertinenza alla ricerca**: il titolo (e per Vinted anche il titolo originale dell'annuncio) deve contenere **tutte le parole significative** della ricerca (`non_pertinente`).
   - Si ignorano articoli, preposizioni e parole generiche di condizione (`nuovo`, `usato`, `ottimo`, `con garanzia`, …).
   - `128gb` equivale a `128 GB` (cifre e lettere vengono separate); `13` non corrisponde a `130`; plurali e prefissi lunghi sono tollerati (`cuffie` ↔ `cuffia`).
   - `ps5` viene riconosciuto come `PlayStation 5` (alias `ps` ↔ `playstation`).
4. **Accessori e ricambi**: vengono scartati (`accessorio`) gli annunci di accessori/ricambi, cioè quelli:
   - che iniziano con una parola da accessorio (`cover`, `custodia`, `coque`, `pellicola`, `vetro`, `scocca`, `telaio`, `batteria`, `display`, `cavo`, `caricatore`, `supporto`, …);
   - che contengono **in qualsiasi punto** del titolo (anche quello originale Vinted) parole tipiche di accessori come `cover`, `case`/`cases`, `coque`, `custodia`, `pellicola`, `bumper`, `scocca`, `telaio`, `ricambio`, `handyhülle`/`hülle`, `housse`, `funda`, `protector`, `salvaschermo`;
   - che contengono `compatibile`.

   Restano invece validi gli annunci del prodotto con accessorio incluso o assente: `iPhone 13 128GB + cover`, `cover inclusa`, `con custodia`, `2 pellicole`, `inklusive Hülle`, `senza cover`, `cover non inclusa`. Non vengono penalizzate parole "sensibili" a metà titolo che descrivono il prodotto (es. "iPhone 13 - vetro posteriore rotto", "batteria 90%", "display originale"). Se stai cercando proprio un accessorio (es. `cover iphone 13`, `custodia iphone 13`), il filtro non si applica.
5. **Ordinamento**: prezzi crescenti (`prezzo_eur`, a parità `prezzo_totale_eur`, poi titolo), con i risultati dei siti selezionati uniti in un'unica classifica.

Le stesse statistiche (esclusi compresi) sono disponibili anche nella tabella per sito della pagina risultati e nel report HTML.

---

## File generati

Ogni ricerca salva in `risultati/` (o nella cartella indicata con `--output-dir`):

| File | Contenuto |
|---|---|
| `report.html` | Report autonomo (CSS incluso) con riepilogo, strategia, tabella per sito e tutti gli annunci cliccabili |
| `offerte.csv` | Annunci validi ordinati per prezzo (`;` come separatore, UTF-8 con BOM, decimali con virgola) |
| `offerte.json` | Dati completi: metadati, statistiche, annunci validi, elenco completo con esiti ed esclusioni |
| `tutte_le_offerte.csv` | Tutti gli annunci scaricati, validi ed esclusi, con motivo dell'eventuale esclusione |
| `debug/…html` + `.png` | Solo se qualcosa va storto nella lettura di un sito: pagina e screenshot per la diagnosi |

I risultati di una nuova ricerca sovrascrivono quelli precedenti nella stessa cartella. Se una ricerca non riesce del tutto, i file precedenti non vengono toccati.

---

## Avvio da riga di comando (senza interfaccia web)

```powershell
python motore.py "iphone 13"
```

Cerca su entrambi i siti con 2 pagine per sito, stampa il riepilogo in console e salva report e file. Se non indichi l'oggetto, lo chiede.

### Opzioni di `motore.py`

| Opzione | Default | Descrizione |
|---|---|---|
| `query` | – (lo chiede all'avvio) | Oggetto da cercare (es. `"iphone 13"`) |
| `--siti SITO [SITO ...]` | `subito vinted` | Siti da interrogare: `subito`, `vinted` (uno o entrambi) |
| `--pagine N` | `2` | Pagine di ricerca per sito, da 1 a 5 |
| `--prezzo-minimo EUR` | `2` | Esclude gli annunci sotto questa soglia (di default esclude 0 € e 1 €) |
| `--pausa SECONDI` | `1.0` | Pausa tra le pagine dello stesso sito |
| `--output-dir CARTELLA` | `risultati` | Cartella di output |
| `--verbose` | disattivo | Log più dettagliati |

### Esempi

```powershell
# Cerca su entrambi i siti, 2 pagine per sito
python motore.py "iphone 13"

# Solo Subito.it, 3 pagine
python motore.py "ps5" --siti subito --pagine 3

# Solo Vinted.it, 1 pagina, cartella dedicata
python motore.py "bici da corsa" --siti vinted --pagine 1 --output-dir risultati_bici

# Accessori: il filtro accessori non si applica se li cerchi esplicitamente
python motore.py "cover iphone 13" --siti vinted --pagine 1
```

---

## Struttura del progetto

```
affari-subito-vinted\
├── avvia.bat               # avvio rapido: controlla Python e dipendenze, lancia l'interfaccia web
├── web_ui.py               # server HTTP locale (porta 8766) e gestione della scansione in background
├── motore.py               # motore: scraping Playwright, parser, filtri, statistiche, export, CLI
├── requirements.txt        # playwright, beautifulsoup4, lxml
├── web_ui_assets\
│   ├── index.html          # pagina dell'interfaccia (ricerca, scansione, risultati)
│   ├── stili.css           # stile grafico
│   └── app.js              # logica frontend: ricerca, polling, avanzamento, risultati
├── risultati\              # generata dalle ricerche (report.html, CSV, JSON, debug\)
└── README.md
```

### Come funziona il motore

- **Subito.it**: apre `https://www.subito.it/annunci-italia/vendita/usato/?q=...&o=N`, attende il caricamento e legge i dati strutturati `script#__NEXT_DATA__` (annunci, prezzo, condizione, spedizione, protezione acquirenti, zona, venditore, immagine, link). Circa 30 annunci per pagina.
- **Vinted.it**: apre `https://www.vinted.it/catalog?search_text=...&page=N`, attende la griglia `[data-testid="grid-item"]` e legge titolo, titolo originale (dal testo nascosto dell'annuncio), condizione, prezzo, prezzo totale combinato, preferiti, immagine e link (fino a 96 annunci per pagina).
- I due parser sono indipendenti dai selettori grafici fragili: se una pagina cambia formato o viene bloccata, il sito viene segnalato come non leggibile (con avviso se l'altro sito funziona) e viene salvata una copia HTML/screenshot in `risultati/debug/` per la diagnosi.
- Se **nessun sito** restituisce risultati, l'interfaccia mostra l'errore con i suggerimenti.

---

## Risoluzione problemi

| Problema | Soluzione |
|---|---|
| `Playwright non è installato` | `pip install -r requirements.txt`, poi riavvia |
| `Nessun browser utilizzabile per Playwright` | Installa Microsoft Edge/Google Chrome oppure esegui `python -m playwright install chromium` |
| `Subito.it ha bloccato o rifiutato la richiesta` | Riprova più tardi, riduci le pagine o cambia rete/IP; controlla cosa è stato salvato in `risultati/debug/` |
| `Vinted.it non ha restituito annunci riconoscibili` | Vinted a volte cambia il layout o applica una verifica; riprova tra qualche minuto o usa solo Subito.it |
| Un solo sito fallisce | La ricerca va avanti con l'altro sito: trovi un avviso in pagina con il dettaglio |
| La pagina non si aggiorna | Verifica che la finestra di `web_ui.py` sia ancora aperta e ricarica il browser |
| Porta occupata | Il programma passa da solo alla porta successiva libera; l'indirizzo esatto è stampato all'avvio e aperto nel browser |
| Nessun risultato valido | Aumenta le pagine, usa una ricerca più semplice (marca + modello) o riprova più tardi |

---

## Limitazioni e avvertenze

- **Stime indicative**: prezzi medi, prezzo ottimale e guadagno dipendono dagli annunci presenti in quel momento e non garantiscono una vendita. Verifica sempre condizioni reali, accessori inclusi, spedizione, reputazione del venditore e regole delle piattaforme.
- **Dati in continua evoluzione**: Subito.it e Vinted.it aggiornano continuamente annunci, prezzi e struttura delle pagine; il programma può richiedere aggiornamenti dei parser se i siti cambiano.
- **Uso personale e responsabile**: rispetta i termini di servizio dei siti e non impostare pause troppo brevi o numeri di pagine eccessivi.
- **Nessuna affiliazione**: questo strumento è indipendente e non è affiliato a Subito.it, Vinted.it, Microsoft, Google o Playwright.
- I file `offerte.json` e `offerte.csv` contengono i dati scaricati pubblicamente in quel momento: non condividere informazioni personali dei venditori.
