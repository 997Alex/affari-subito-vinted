(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const viste = {
    ricerca: $("vista-ricerca"),
    scansione: $("vista-scansione"),
    risultati: $("vista-risultati"),
  };

  const FASI = ["connessione", "subito", "vinted", "analisi", "completato"];
  const NOMI_FASE = {
    connessione: "Connessione",
    subito: "Ricerca Subito.it",
    vinted: "Ricerca Vinted.it",
    analisi: "Analisi e calcolo prezzi",
    completato: "Completato",
    errore: "Errore",
  };
  const SITI_INFO = {
    subito: { nome: "Subito.it", breve: "Subito" },
    vinted: { nome: "Vinted.it", breve: "Vinted" },
  };
  const VALUTAZIONI = {
    affare: "💎 Affare",
    guadagno: "✅ In guadagno",
    mercato: "➖ Prezzo di mercato",
    caro: "⛔ Sopra il prezzo ottimale",
  };
  const COPPIE_SITI = [
    { valore: "subito", ids: ["sito-subito", "sito-2-subito"] },
    { valore: "vinted", ids: ["sito-vinted", "sito-2-vinted"] },
  ];
  const MAX_ANNUNCI = 600;

  const ICON_LINK =
    '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M11 6H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  let statoCorrente = null;
  let timerPoll = null;
  let pollingAttivo = false;
  let ultimoLog = "";
  let ricercaInCorsoPost = false;
  let timerToast = null;

  // ------------------------------------------------------------------ utils
  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  function safeUrl(u) {
    if (!u) return "";
    try {
      const x = new URL(String(u), window.location.origin);
      if (x.protocol === "http:" || x.protocol === "https:") return x.href;
    } catch (e) { /* url non valido */ }
    return "";
  }

  function isNum(n) {
    return n !== null && n !== undefined && n !== "" && !isNaN(Number(n));
  }

  function fmtEur(n) {
    if (!isNum(n)) return "n.d.";
    try {
      return new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR" }).format(Number(n));
    } catch (e) {
      return Number(n).toFixed(2).replace(".", ",") + " €";
    }
  }

  function fmtNum(n, dec) {
    if (!isNum(n)) return "n.d.";
    const d = dec || 0;
    try {
      return new Intl.NumberFormat("it-IT", { minimumFractionDigits: d, maximumFractionDigits: d }).format(Number(n));
    } catch (e) {
      return Number(n).toFixed(d).replace(".", ",");
    }
  }

  function fmtSconto(n) {
    const v = isNum(n) ? Number(n) : 5;
    return String(Math.round(v * 10) / 10).replace(".", ",");
  }

  function fmtTempo(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(sec / 60);
    const r = sec % 60;
    return m + ":" + String(r).padStart(2, "0");
  }

  function fmtData(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    try {
      return d.toLocaleString("it-IT", { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" });
    } catch (e) {
      return d.toLocaleString();
    }
  }

  function trunc(s, n) {
    s = String(s == null ? "" : s);
    return s.length > n ? s.slice(0, n - 1).trimEnd() + "…" : s;
  }

  function nomeSito(sito, fallback) {
    if (SITI_INFO[sito]) return SITI_INFO[sito].nome;
    return fallback || sito || "";
  }

  function mostraVista(nome) {
    Object.keys(viste).forEach((k) => viste[k].classList.toggle("hidden", k !== nome));
    if (nome !== "scansione") window.scrollTo({ top: 0, behavior: "auto" });
    // Il cambio vista riparte senza ancora nell'URL (es. dopo "Vai a prezzo medio e prezzo ottimale").
    if (window.location.hash) {
      try { history.replaceState(null, "", window.location.pathname + window.location.search); } catch (e) { /* ignore */ }
    }
  }

  function mostraErroreRicerca(msg) {
    const el = $("errore-ricerca");
    if (!el) return;
    if (!msg) { el.classList.add("hidden"); el.textContent = ""; return; }
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function mostraToast(msg) {
    const el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.remove("hidden");
    if (timerToast) clearTimeout(timerToast);
    timerToast = setTimeout(() => {
      el.classList.add("hidden");
      timerToast = null;
    }, 3400);
  }

  // ------------------------------------------------------------------ siti
  function sitiSelezionati() {
    return COPPIE_SITI.filter((c) => {
      const el = $(c.ids[0]);
      return el && el.checked;
    }).map((c) => c.valore);
  }

  function impostaSiti(siti) {
    const sel = new Set(Array.isArray(siti) ? siti : []);
    COPPIE_SITI.forEach((c) => c.ids.forEach((id) => {
      const el = $(id);
      if (el) el.checked = sel.has(c.valore);
    }));
  }

  function collegaSiti() {
    COPPIE_SITI.forEach((c) => {
      c.ids.forEach((id) => {
        const el = $(id);
        if (!el) return;
        el.addEventListener("change", () => {
          if (!el.checked) {
            // Controlla se l'altro sito (nell'altra coppia) è ancora selezionato.
            const altroSitoSelezionato = COPPIE_SITI.some((altra) => {
              if (altra === c) return false;
              return altra.ids.some((altroId) => {
                const e2 = $(altroId);
                return e2 && e2.checked;
              });
            });
            if (!altroSitoSelezionato) {
              // Non si può restare senza siti: ripristina la spunta e avvisa.
              el.checked = true;
              mostraToast("Seleziona almeno un sito tra Subito.it e Vinted.it.");
              return;
            }
          }
          c.ids.forEach((altroId) => {
            const altro = $(altroId);
            if (altro && altro !== el) altro.checked = el.checked;
          });
        });
      });
    });
  }

  // ------------------------------------------------------------------ ricerca
  async function avviaRicerca(query, pagine, siti, contesto) {
    query = String(query || "").trim();
    pagine = parseInt(pagine, 10) || 2;
    siti = Array.isArray(siti) ? siti.slice() : [];

    if (!query) {
      const msg = "Inserisci l'oggetto da cercare (es. iphone 13, ps5, bici da corsa).";
      if (contesto === "ricerca") { mostraErroreRicerca(msg); $("input-query").focus(); }
      else { mostraToast(msg); $("input-query-2").focus(); }
      return;
    }
    if (!siti.length) {
      const msg = "Seleziona almeno un sito tra Subito.it e Vinted.it.";
      if (contesto === "ricerca") mostraErroreRicerca(msg); else mostraToast(msg);
      return;
    }
    if (ricercaInCorsoPost) return;
    ricercaInCorsoPost = true;
    if (contesto === "ricerca") mostraErroreRicerca("");

    const btn1 = $("btn-cerca");
    const btn2 = $("btn-cerca-2");
    btn1.disabled = true;
    btn2.disabled = true;
    try {
      const resp = await fetch("/api/cerca", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: query, pages: pagine, sites: siti }),
      });
      let data = null;
      try { data = await resp.json(); } catch (e) { /* risposta non JSON */ }

      if (resp.status === 409) {
        // Una scansione è già in corso: mostra lo stato di quella in corso.
        mostraToast("Una ricerca è già in corso: mostro i risultati appena pronti.");
        if (data && data.stato) {
          ultimoLog = "";
          gestisciStato(data.stato);
          avviaPolling();
        }
        return;
      }
      if (!resp.ok) {
        const msg = (data && (data.errore || data.messaggio)) || "Impossibile avviare la ricerca (HTTP " + resp.status + ").";
        if (contesto === "ricerca") mostraErroreRicerca(msg); else mostraToast(msg);
        return;
      }
      const stato = (data && data.stato) || data;
      ultimoLog = "";
      if (stato && typeof stato === "object" && stato.status) {
        gestisciStato(stato);
      } else {
        const nomi = siti.map((s) => nomeSito(s)).join(" + ");
        $("scan-query").textContent = "Ricerca: «" + query + "» · " + pagine + (pagine === 1 ? " pagina" : " pagine") + " per sito · " + nomi;
        $("scan-messaggio").textContent = "Avvio della ricerca…";
        $("log-body").innerHTML = "";
        mostraVista("scansione");
      }
      avviaPolling();
    } catch (err) {
      const msg = "Server locale non raggiungibile. Verifica che web_ui.py sia in esecuzione.";
      if (contesto === "ricerca") mostraErroreRicerca(msg); else mostraToast(msg);
    } finally {
      ricercaInCorsoPost = false;
      btn1.disabled = false;
      btn2.disabled = false;
    }
  }

  // ------------------------------------------------------------------ polling
  function fermaPolling() {
    pollingAttivo = false;
    if (timerPoll) { clearTimeout(timerPoll); timerPoll = null; }
  }

  function avviaPolling() {
    fermaPolling();
    pollingAttivo = true;
    const tick = async () => {
      if (!pollingAttivo) return;
      try {
        const resp = await fetch("/api/stato", { cache: "no-store" });
        if (resp.ok) {
          const s = await resp.json();
          gestisciStato(s);
          if (s.status !== "running") { pollingAttivo = false; return; }
        }
      } catch (e) { /* riprova al giro successivo */ }
      if (pollingAttivo) timerPoll = setTimeout(tick, 450);
    };
    tick();
  }

  function gestisciStato(s) {
    if (!s) return;
    statoCorrente = s;
    if (s.status === "running") {
      if (viste.scansione.classList.contains("hidden")) {
        ultimoLog = "";
        mostraVista("scansione");
      }
      renderScansione(s);
    } else if (s.status === "done") {
      renderRisultati(s);
      mostraVista("risultati");
    } else if (s.status === "error") {
      renderErrore(s);
      mostraVista("risultati");
    } else {
      mostraVista("ricerca");
    }
  }

  // ------------------------------------------------------------------ scansione
  function classeLog(r) {
    if (/^(Errore|Blocco|Traceback)/i.test(r)) return "riga errore";
    if (/\b(errore imprevisto|ha bloccato|ha rifiutato|non riuscit|non riconosciut|non leggibil|pagina vuota|nessun sito ha restituito)\b/i.test(r)) return "riga errore";
    if (/^(Ricerca completata|Report e file esportati)/i.test(r)) return "riga ok";
    return "riga";
  }

  function renderScansione(s) {
    const pct = Math.max(0, Math.min(100, Math.round((Number(s.avanzamento) || 0) * 100)));
    const ring = $("ring");
    ring.style.setProperty("--p", String(pct));
    ring.classList.toggle("quasi-fatta", pct >= 99);
    $("ring-pct").textContent = pct + "%";

    $("barra").setAttribute("aria-valuenow", String(pct));
    $("barra-fill").style.width = pct + "%";

    const q = s.query || "";
    const pag = Number(s.pages) || 0;
    const siti = Array.isArray(s.siti) ? s.siti : [];
    const nomiSiti = siti.map((x) => nomeSito(x)).join(" + ");
    $("scan-query").textContent = "Ricerca: «" + q + "»" +
      (pag > 0 ? " · " + pag + (pag === 1 ? " pagina" : " pagine") + " per sito" : "") +
      (nomiSiti ? " · " + nomiSiti : "");

    const fase = s.fase || "connessione";
    $("scan-titolo").textContent = fase === "completato" ? "Scansione completata!" : "Scansione in corso…";
    $("scan-messaggio").textContent = s.messaggio || "Attendere prego…";
    $("scan-fase").textContent = "Fase: " + (NOMI_FASE[fase] || fase);
    $("scan-tempo").textContent = "Tempo: " + fmtTempo(s.tempo_trascorso);

    const idxFase = FASI.indexOf(fase);
    document.querySelectorAll("#steps li").forEach((li) => {
      const step = li.getAttribute("data-step");
      const saltato = (step === "subito" || step === "vinted") && siti.length > 0 && siti.indexOf(step) < 0;
      li.classList.toggle("saltato", saltato);
      const i = FASI.indexOf(step);
      const fatto = !saltato && (fase === "completato" || (idxFase >= 0 && i < idxFase));
      const attivo = !saltato && fase !== "completato" && idxFase >= 0 && i === idxFase;
      li.classList.toggle("fatto", fatto);
      li.classList.toggle("attivo", attivo);
    });

    $("st-trovati").textContent = String(Number(s.trovati) || 0);
    $("st-validi").textContent = String(Number(s.validi) || 0);
    $("st-esclusi").textContent = String(Number(s.esclusi) || 0);
    $("st-affari").textContent = String(Number(s.affari) || 0);

    const righe = Array.isArray(s.log) ? s.log : [];
    const firma = righe.join("\n");
    if (firma !== ultimoLog) {
      ultimoLog = firma;
      const box = $("log-body");
      box.innerHTML = righe.map((r) => '<div class="' + classeLog(r) + '">' + esc(r) + "</div>").join("");
      box.scrollTop = box.scrollHeight;
    }
  }

  // ------------------------------------------------------------------ risultati
  function classeCondizione(cond) {
    const c = String(cond || "").toLowerCase();
    if (!c) return "altro";
    if (c.indexOf("ricondizionat") >= 0 || c.indexOf("rinnov") >= 0) return "ricondizionato";
    if (c.indexOf("come nuovo") >= 0) return "usato";
    if (c.indexOf("nuov") >= 0) return "nuovo";
    if (/usat|ottim|buon|discret|soddisfac|medi|sufficient|difett|rovinat/.test(c)) return "usato";
    return "altro";
  }

  function cardAnnuncio(r, idx) {
    const sito = r.sito === "vinted" ? "vinted" : "subito";
    const info = SITI_INFO[sito] || { nome: r.sito_nome || sito, breve: sito };
    const url = safeUrl(r.link);
    const img = safeUrl(r.immagine);
    const titolo = r.titolo || ("Annuncio " + (r.id || ""));
    const titoloHtml = url
      ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(titolo) + "</a>"
      : esc(titolo);
    const orig = r.titolo_originale || "";
    const origHtml = orig && orig.toLocaleLowerCase("it") !== String(titolo).toLocaleLowerCase("it")
      ? '<div class="ann-orig">Titolo originale: ' + esc(orig) + "</div>"
      : "";

    const badges = [];
    badges.push('<span class="badge sito-' + sito + '">' + esc(info.nome) + "</span>");
    const val = String(r.valutazione || "");
    if (val && VALUTAZIONI[val]) {
      badges.push('<span class="badge val-' + val + '">' + VALUTAZIONI[val] + "</span>");
    }
    const cond = r.condizione_breve || r.condizione || "";
    if (cond) {
      badges.push('<span class="badge ' + classeCondizione(r.condizione || cond) + '" title="' + esc(r.condizione || cond) + '">' + esc(cond) + "</span>");
    }

    const pz = isNum(r.prezzo_eur) ? Number(r.prezzo_eur) : null;
    const pt = isNum(r.prezzo_totale_eur) ? Number(r.prezzo_totale_eur) : pz;
    const prezzo = pz !== null ? pz : pt;

    let detPrezzo = "";
    if (pz !== null) {
      // Il prezzo grande è quello dell'annuncio (lo stesso su cui è ordinata la lista);
      // il costo totale con l'eventuale commissione di protezione acquirenti è qui sotto.
      let txt = "Costo totale d'acquisto: <b>" + esc(fmtEur(pz)) + "</b>";
      if (pt !== null && pt - pz > 0.005) {
        txt += " + commissione protezione acquirenti <b>" + esc(fmtEur(pt - pz)) + "</b> = <b>" + esc(fmtEur(pt)) + "</b>";
      } else if (pt !== null) {
        txt += " · nessuna commissione aggiuntiva";
      }
      detPrezzo = '<div class="ann-prezzo-det">' + txt + "</div>";
    }

    const dettagli = [];
    if (isNum(r.guadagno_stimato_eur)) {
      const g = Number(r.guadagno_stimato_eur);
      const cls = g > 0 ? "positivo" : (g < 0 ? "negativo" : "");
      const segno = g > 0 ? "+" : (g < 0 ? "−" : "");
      dettagli.push('<span class="voce">Guadagno stimato: <b class="' + cls + '">' + esc(segno + fmtEur(Math.abs(g))) + "</b></span>");
      if (isNum(r.roi_pct)) {
        dettagli.push('<span class="voce">ROI: <b class="' + cls + '">' + esc(fmtNum(r.roi_pct, 1) + "%") + "</b></span>");
      }
    }
    if (r.localita) dettagli.push('<span class="voce">Zona: <b>' + esc(r.localita) + "</b></span>");
    if (r.venditore) {
      const tipo = r.venditore_tipo === "negozio" ? "negozio" : (r.venditore_tipo === "privato" ? "privato" : "");
      dettagli.push('<span class="voce">Venditore: <b>' + esc(r.venditore) + "</b>" + (tipo ? " (" + tipo + ")" : "") + "</span>");
    }
    if (isNum(r.preferiti)) {
      dettagli.push('<span class="voce">Preferiti: <b>' + esc(Number(r.preferiti)) + "</b></span>");
    }
    if (isNum(r.spedizione_eur)) {
      const sp = Number(r.spedizione_eur);
      dettagli.push(
        '<span class="voce" title="Spedizione mostrata a parte: non entra nel calcolo del guadagno stimato">Spedizione: <b>' +
        esc(sp > 0 ? fmtEur(sp) : "gratuita") + "</b></span>"
      );
    } else if (r.spedizione_disponibile === false) {
      dettagli.push('<span class="voce">Spedizione: <b>solo ritiro a mano</b></span>');
    }

    const thumbInner = '<span class="ann-thumb-ph">' + esc(info.breve) + "</span>" +
      (img ? '<img src="' + esc(img) + '" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.remove()">' : "");
    const thumb = url
      ? '<a class="ann-thumb ' + sito + '" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" aria-label="Apri l\'annuncio su ' + esc(info.nome) + '">' + thumbInner + "</a>"
      : '<div class="ann-thumb ' + sito + '">' + thumbInner + "</div>";

    const azioni = url
      ? '<div class="ann-azioni"><a class="btn-link primario" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + ICON_LINK + " Vedi su " + esc(info.nome) + "</a></div>"
      : "";

    const rank = isNum(r.posizione) ? Number(r.posizione) : idx + 1;
    const clsVal = val && VALUTAZIONI[val] ? " " + val : "";

    return (
      '<article class="annuncio' + clsVal + '">' +
        thumb +
        '<div class="ann-contenuto">' +
          '<div class="ann-top">' +
            '<div class="ann-prezzo">' +
              '<span class="ann-rank">#' + esc(rank) + "</span>" +
              '<span class="prezzo-annuncio">' + esc(fmtEur(prezzo)) + "</span>" +
            "</div>" +
            '<div class="ann-badges">' + badges.join("") + "</div>" +
          "</div>" +
          detPrezzo +
          '<h4 class="ann-titolo">' + titoloHtml + "</h4>" +
          origHtml +
          (dettagli.length ? '<div class="ann-dettagli">' + dettagli.join("") + "</div>" : "") +
          azioni +
        "</div>" +
      "</article>"
    );
  }

  function bloccoStrategia(st) {
    const perSito = st.per_sito && typeof st.per_sito === "object" ? st.per_sito : {};
    const p = [];
    p.push('<section class="strategia" id="blocco-strategia">');
    p.push(
      '<div class="strat-head"><span class="strat-ico">🎯</span><div>' +
      "<h3>Strategia di rivendita: prezzo medio, prezzo ottimale e guadagno</h3>" +
      "<p>Compra basso, rivendi in fretta: ecco a quanto rimettere in vendita l'articolo e quanto puoi guadagnare.</p>" +
      "</div></div>"
    );

    const media = st.prezzo_medio_eur;
    const mediana = st.prezzo_mediano_eur;
    const ottimale = st.prezzo_ottimale_eur;
    const base = st.base_ottimale_eur;
    const sconto = fmtSconto(st.sconto_ottimale_pct);
    const roiSoglia = isNum(st.soglia_affare_roi_pct) ? String(Number(st.soglia_affare_roi_pct)) : "30";
    const nValidi = Number(st.annunci_validi) || 0;

    if (isNum(media)) {
      p.push('<div class="strat-grid">');
      p.push(
        '<div class="strat-box"><span class="k">Prezzo medio di vendita</span><span class="v">' + esc(fmtEur(media)) + "</span>" +
        '<span class="s">media aritmetica di ' + esc(nValidi) + (nValidi === 1 ? " annuncio valido" : " annunci validi") + "</span></div>"
      );
      p.push(
        '<div class="strat-box"><span class="k">Prezzo mediano</span><span class="v">' + esc(fmtEur(mediana)) + "</span>" +
        '<span class="s">valore centrale: metà annunci costa meno, metà di più</span></div>'
      );
      p.push(
        '<div class="strat-box forte"><span class="k">Prezzo ottimale per vendere veloce</span><span class="v">' + esc(fmtEur(ottimale)) + "</span>" +
        '<span class="s">−' + esc(sconto) + "% su " + esc(fmtEur(base)) + ", arrotondato a …9</span></div>"
      );
      p.push("</div>");
      p.push('<div class="strat-note">');
      p.push(
        "<p><b>Prezzo medio di vendita: " + esc(fmtEur(media)) + "</b> — è la media aritmetica dei prezzi richiesti per gli annunci " +
        "validi e pertinenti alla ricerca (esclusi i prezzi clickbait da 0 €/1 €, gli annunci non pertinenti, gli accessori e quelli senza prezzo). " +
        "La <b>mediana</b> è " + esc(fmtEur(mediana)) + ": meno sensibile ai prezzi estremi, indica quanto chiede davvero il mercato.</p>"
      );
      p.push(
        "<p><b>Prezzo ottimale per rivendere velocemente: " + esc(fmtEur(ottimale)) + "</b> — parte dal valore più prudente tra media e mediana (" +
        esc(fmtEur(base)) + "), toglie il " + esc(sconto) + "% e arrotonda a una cifra psicologica (…9). È il prezzo a cui rimettere in vendita " +
        "l'articolo per attirare subito un acquirente, incassare in fretta e non tenerlo fermo a guadagnare zero.</p>"
      );
      p.push(
        "<p><b>Guadagno stimato = prezzo ottimale − costo totale d'acquisto</b>: il costo totale è il prezzo dell'annuncio più la commissione " +
        "di protezione acquirenti (la spedizione è mostrata a parte e non entra nel calcolo). Gli annunci con guadagno positivo sono le " +
        "<b>occasioni</b>; il bollino 💎 <b>Affare</b> indica un ROI ≥ " + esc(roiSoglia) + "%.</p>"
      );
      p.push("</div>");
    } else {
      p.push(
        '<p class="strat-vuoto">Nessun annuncio valido e pertinente: non è possibile calcolare il prezzo medio di vendita e il prezzo ottimale. ' +
        "Prova con una ricerca più generica, con più pagine oppure riprova più tardi.</p>"
      );
    }

    const chiavi = Object.keys(perSito);
    if (chiavi.length) {
      p.push(
        '<div class="tabella-wrap"><table class="tabella-siti"><thead><tr>' +
        "<th>Sito</th><th class=\"num\">Scaricati</th><th class=\"num\">Validi</th><th class=\"num\">Prezzo medio</th>" +
        "<th class=\"num\">Mediana</th><th class=\"num\">Minimo</th><th class=\"num\">Massimo</th>" +
        "<th class=\"num\">Esclusi 0/1 €</th><th class=\"num\">Non pertinenti</th><th class=\"num\">Accessori</th><th class=\"num\">Senza prezzo</th>" +
        "</tr></thead><tbody>"
      );
      chiavi.forEach((sito) => {
        const d = perSito[sito] || {};
        const clsSito = sito === "vinted" ? "vinted" : "subito";
        let cella = '<span class="badge sito-' + clsSito + '">' + esc(nomeSito(sito, d.nome)) + "</span>";
        if (d.errore) cella += '<div class="ann-orig">⚠️ ' + esc(trunc(String(d.errore), 80)) + "</div>";
        p.push(
          "<tr><td>" + cella + "</td>" +
          '<td class="num">' + esc(Number(d.annunci_scaricati) || 0) + "</td>" +
          '<td class="num">' + esc(Number(d.validi) || 0) + "</td>" +
          '<td class="num">' + esc(fmtEur(d.prezzo_medio_eur)) + "</td>" +
          '<td class="num">' + esc(fmtEur(d.prezzo_mediano_eur)) + "</td>" +
          '<td class="num">' + esc(fmtEur(d.prezzo_minimo_eur)) + "</td>" +
          '<td class="num">' + esc(fmtEur(d.prezzo_massimo_eur)) + "</td>" +
          '<td class="num">' + esc(Number(d.esclusi_prezzo_0_1) || 0) + "</td>" +
          '<td class="num">' + esc(Number(d.esclusi_non_pertinenti) || 0) + "</td>" +
          '<td class="num">' + esc(Number(d.esclusi_accessori) || 0) + "</td>" +
          '<td class="num">' + esc(Number(d.esclusi_senza_prezzo) || 0) + "</td></tr>"
        );
      });
      p.push("</tbody></table></div>");
    }

    const nEsc = Number(st.esclusi_totale) || 0;
    if (nEsc > 0) {
      const voci = [
        (Number(st.esclusi_prezzo_0_1) || 0) + " con prezzo 0/1 € (clickbait)",
        (Number(st.esclusi_non_pertinenti) || 0) + " non pertinenti alla ricerca",
        (Number(st.esclusi_accessori) || 0) + " accessori/ricambi",
        (Number(st.esclusi_senza_prezzo) || 0) + " senza prezzo",
      ];
      p.push(
        '<p class="strat-esclusi"><b>Esclusi ' + esc(nEsc) + (nEsc === 1 ? " annuncio" : " annunci") + ":</b> " +
        esc(voci.join(", ")) + ". Restano solo gli annunci realmente pertinenti, con un prezzo reale.</p>"
      );
    }

    p.push("</section>");
    return p.join("");
  }

  function renderRisultati(s) {
    const d = s.risultati || {};
    const st = d.statistiche || {};
    const siti = Array.isArray(d.siti) ? d.siti.slice() : [];

    // Sincronizza i controlli in alto con la ricerca appena eseguita
    if (siti.length) impostaSiti(siti);
    $("input-query-2").value = d.query || "";
    const selP = $("select-pagine-2");
    const pag = String(d.pagine_richieste || 2);
    if ([].some.call(selP.options, (o) => o.value === pag)) selP.value = pag; else selP.value = "2";

    const annunci = (Array.isArray(d.annunci) ? d.annunci.slice() : []).sort((a, b) => {
      const pa = isNum(a.prezzo_eur) ? Number(a.prezzo_eur) : Infinity;
      const pb = isNum(b.prezzo_eur) ? Number(b.prezzo_eur) : Infinity;
      if (pa !== pb) return pa - pb;
      const ta = isNum(a.prezzo_totale_eur) ? Number(a.prezzo_totale_eur) : Infinity;
      const tb = isNum(b.prezzo_totale_eur) ? Number(b.prezzo_totale_eur) : Infinity;
      if (ta !== tb) return ta - tb;
      return String(a.titolo || "").localeCompare(String(b.titolo || ""), "it");
    });
    const annunciTotali = Number(d.annunci_totali) || annunci.length;
    const nValidi = Number(st.annunci_validi) || 0;
    const nScaricati = Number(st.annunci_scaricati) || 0;
    const nEsclusi = Number(st.esclusi_totale) || 0;
    const nOccasioni = Number(st.occasioni) || 0;
    const nAffari = Number(st.affari) || 0;
    const roiSoglia = isNum(st.soglia_affare_roi_pct) ? String(Number(st.soglia_affare_roi_pct)) : "30";
    const sconto = fmtSconto(st.sconto_ottimale_pct);
    const primo = annunci.length ? annunci[0] : null;

    const parti = [];

    // Intestazione
    const nomeSiti = siti.map((x) => nomeSito(x)).join(" + ");
    const quando = fmtData(d.data_ora);
    const pagineTxt = (Number(d.pagine_richieste) || 0) + ((Number(d.pagine_richieste) || 0) === 1 ? " pagina" : " pagine");
    parti.push('<div class="res-head">');
    parti.push("<h2>Risultati per <em>«" + esc(d.query || "") + "»</em></h2>");
    parti.push(
      '<p class="res-sub">' +
      (nomeSiti ? "Ricerca su " + esc(nomeSiti) : "Ricerca") +
      (quando ? " del " + esc(quando) : "") +
      " · " + esc(pagineTxt) + " per sito · " +
      esc(nScaricati) + " annunci scaricati, " + esc(nValidi) + " validi, " + esc(nEsclusi) + " esclusi.</p>"
    );
    parti.push(
      '<div class="ann-azioni">' +
      '<a class="btn-link primario" href="#blocco-strategia">🎯 Vai a prezzo medio e prezzo ottimale</a>' +
      '<button type="button" class="btn-link" id="btn-nuova-ricerca-2">↺ Nuova ricerca</button>' +
      "</div>"
    );
    parti.push("</div>");

    // Avvisi (es. un sito non raggiungibile, pagine parziali)
    const avvisi = Array.isArray(d.avvisi) ? d.avvisi : [];
    if (avvisi.length) {
      parti.push(
        '<div class="avviso"><b>Avvisi:</b><ul>' +
        avvisi.map((a) => "<li>" + esc(a) + "</li>").join("") +
        "</ul></div>"
      );
    }
    if (d.debug_presente) {
      parti.push('<div class="avviso">Sono stati salvati file di diagnosi (HTML e screenshot) nella cartella <code>risultati/debug/</code>.</div>');
    }

    // Schede riepilogo
    parti.push('<div class="cards">');
    parti.push(
      '<div class="card-stat evidenza"><div class="k">Prezzo ottimale (vendita veloce)</div><div class="v">' + esc(fmtEur(st.prezzo_ottimale_eur)) + "</div>" +
      '<div class="s">−' + esc(sconto) + "% sul prezzo tipico, cifra psicologica (…9)</div></div>"
    );
    parti.push(
      '<div class="card-stat"><div class="k">Prezzo medio di vendita</div><div class="v">' + esc(fmtEur(st.prezzo_medio_eur)) + "</div>" +
      '<div class="s">media di ' + esc(nValidi) + " annunci validi · mediana " + esc(fmtEur(st.prezzo_mediano_eur)) + "</div></div>"
    );
    parti.push(
      '<div class="card-stat"><div class="k">Annunci validi</div><div class="v">' + esc(nValidi) + "</div>" +
      '<div class="s">su ' + esc(nScaricati) + " scaricati · " + esc(nEsclusi) + " esclusi</div></div>"
    );
    parti.push(
      '<div class="card-stat verde"><div class="k">Occasioni con guadagno</div><div class="v">' + esc(nOccasioni) + "</div>" +
      '<div class="s">di cui ' + esc(nAffari) + " affari con ROI ≥ " + esc(roiSoglia) + "%</div></div>"
    );
    parti.push(
      '<div class="card-stat"><div class="k">Prezzo più basso</div><div class="v">' + esc(fmtEur(st.prezzo_minimo_eur)) + "</div>" +
      '<div class="s">' + esc(primo ? trunc(primo.titolo || "", 52) + (primo.sito ? " · " + nomeSito(primo.sito) : "") : "nessun annuncio valido") + "</div></div>"
    );
    parti.push("</div>");

    // Lista annunci
    parti.push(
      '<div class="sezione-titolo"><h3>Annunci in ordine di prezzo (dal più basso)</h3>' +
      '<span class="conteggio">' + esc(annunci.length) + (annunci.length === 1 ? " annuncio" : " annunci") +
      " · prezzi 0/1 €, non pertinenti e accessori esclusi</span></div>"
    );
    if (annunci.length) {
      parti.push('<div class="annunci">' + annunci.map((r, i) => cardAnnuncio(r, i)).join("") + "</div>");
      if (annunciTotali > annunci.length) {
        parti.push(
          '<p class="strat-esclusi">In pagina sono mostrati i primi ' + esc(annunci.length) + " annunci su " + esc(annunciTotali) +
          ": l'elenco completo è nel report HTML e nei file CSV/JSON.</p>"
        );
      }
    } else {
      parti.push(
        '<div class="vuoto"><span class="emoji">🔍</span><h4>Nessun annuncio valido e pertinente trovato</h4>' +
        "<p>Nessun risultato ha superato i filtri: vengono esclusi i prezzi 0 €/1 €, gli annunci senza prezzo, quelli non pertinenti alla ricerca e gli accessori/ricambi. " +
        "Prova ad aumentare le pagine, a scrivere una parola chiave più semplice (marca + modello) oppure a riprovare più tardi.</p></div>"
      );
    }

    // Strategia di rivendita (in fondo alla lista)
    parti.push(bloccoStrategia(st));

    // File generati
    const file = d.file || {};
    const linkFile = (href, icona, etichetta, download) => {
      const u = safeUrl(href);
      if (!u) return "";
      return '<a class="file-link" href="' + esc(u) + '"' + (download ? " download" : ' target="_blank" rel="noopener noreferrer"') + ">" +
        '<span class="ico">' + icona + "</span><span>" + esc(etichetta) + '</span><span class="freccia">→</span></a>';
    };
    const bloccoFile = [
      linkFile(file.report, "📄", "Report HTML completo", false),
      linkFile(file.csv, "📥", "Offerte valide (CSV)", true),
      linkFile(file.json, "📥", "Offerte valide e dati completi (JSON)", true),
      linkFile(file.csv_tutte, "📥", "Tutte le offerte, incluse le escluse (CSV)", true),
    ].filter(Boolean);
    if (bloccoFile.length) {
      parti.push('<div class="azioni-finali"><h4>Report e file generati</h4>' + bloccoFile.join("") + "</div>");
    }

    parti.push(
      '<footer class="piede">Dati provenienti da Subito.it e Vinted.it, aggiornati alla data della ricerca. ' +
      "Strumento indipendente non affiliato a Subito.it né a Vinted.it. I prezzi sono stime indicative: " +
      "verifica sempre condizioni, spedizione e reputazione del venditore.</footer>"
    );

    $("risultati-contenuto").innerHTML = parti.join("");
    const btnNuova = $("btn-nuova-ricerca-2");
    if (btnNuova) btnNuova.addEventListener("click", tornaAllaRicerca);
  }

  function renderErrore(s) {
    const err = s.errore || "Errore sconosciuto";
    const problemaBrowser = /playwright|browser|chromium|edge|chrome/i.test(err);
    $("risultati-contenuto").innerHTML =
      '<div class="err-view">' +
        '<div class="emoji">⚠️</div>' +
        "<h2>Ricerca non riuscita</h2>" +
        '<div class="riquadro-err">' + esc(err) + "</div>" +
        (s.debug_presente ? "<p>La pagina HTML e lo screenshot di diagnosi sono stati salvati nella cartella <code>risultati/debug/</code>.</p>" : "") +
        "<p>I risultati di eventuali ricerche precedenti non sono stati modificati.</p>" +
        '<ul class="suggerimenti">' +
          "<li>Riprova tra qualche minuto.</li>" +
          "<li>Riduci il numero di pagine da scansionare.</li>" +
          "<li>Se un solo sito è bloccato, prova a cercare solo sull'altro.</li>" +
          (problemaBrowser ? "<li>Installa un browser: esegui <code>python -m playwright install chromium</code> (oppure verifica Microsoft Edge / Google Chrome).</li>" : "") +
          "<li>Se il problema persiste, riavvia l'applicazione o cambia rete/IP.</li>" +
        "</ul>" +
        '<div><button type="button" class="btn-link primario" id="btn-nuova-ricerca">Nuova ricerca</button></div>' +
      "</div>";
    const btn = $("btn-nuova-ricerca");
    if (btn) btn.addEventListener("click", tornaAllaRicerca);
  }

  function tornaAllaRicerca() {
    fermaPolling();
    const q = ($("input-query-2").value || "").trim();
    if (q) $("input-query").value = q;
    $("input-query-2").value = "";
    mostraErroreRicerca("");
    mostraVista("ricerca");
    aggiornaPulsantePulisci();
    $("input-query").focus();
  }

  // ------------------------------------------------------------------ eventi
  function aggiornaPulsantePulisci() {
    $("btn-pulisci").classList.toggle("hidden", !$("input-query").value);
  }

  function collegaEventi() {
    const inp = $("input-query");
    inp.addEventListener("input", aggiornaPulsantePulisci);
    $("btn-pulisci").addEventListener("click", () => {
      inp.value = "";
      aggiornaPulsantePulisci();
      inp.focus();
    });

    $("form-ricerca").addEventListener("submit", (e) => {
      e.preventDefault();
      const q = inp.value.trim();
      if (!q) {
        mostraErroreRicerca("Inserisci l'oggetto da cercare (es. iphone 13, ps5, bici da corsa).");
        inp.focus();
        return;
      }
      avviaRicerca(q, $("select-pagine").value, sitiSelezionati(), "ricerca");
    });

    $("form-ricerca-2").addEventListener("submit", (e) => {
      e.preventDefault();
      const inp2 = $("input-query-2");
      const q = inp2.value.trim();
      if (!q) {
        mostraToast("Inserisci l'oggetto da cercare.");
        inp2.focus();
        return;
      }
      avviaRicerca(q, $("select-pagine-2").value, sitiSelezionati(), "risultati");
    });

    $("logo-home").addEventListener("click", tornaAllaRicerca);
    $("logo-home").addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); tornaAllaRicerca(); }
    });

    // Sincronizza il selettore pagine tra le due barre
    $("select-pagine").addEventListener("change", () => { $("select-pagine-2").value = $("select-pagine").value; });
    $("select-pagine-2").addEventListener("change", () => { $("select-pagine").value = $("select-pagine-2").value; });

    // Evidenzia subito il testo della ricerca quando si cambia sito dai risultati
    collegaSiti();
  }

  async function init() {
    collegaEventi();
    try {
      const resp = await fetch("/api/stato", { cache: "no-store" });
      if (resp.ok) {
        const s = await resp.json();
        gestisciStato(s);
        if (s.status === "running") avviaPolling();
      }
    } catch (e) {
      mostraErroreRicerca("Server locale non raggiungibile. Avvia web_ui.py e ricarica la pagina.");
    }
    aggiornaPulsantePulisci();
    if (!viste.ricerca.classList.contains("hidden")) inpFocus();
  }

  function inpFocus() {
    try { $("input-query").focus(); } catch (e) { /* ignore */ }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
