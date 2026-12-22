#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interfaccia web locale per il motore di ricerca affari su Subito.it e Vinted.it.

Avvio:
    python web_ui.py                 # apre il browser su http://127.0.0.1:8766/
    python web_ui.py --no-open       # non apre il browser automaticamente
    python web_ui.py --port 9000

Mostra una pagina in stile motore di ricerca: si inserisce l'oggetto da cercare,
si scelgono i siti da interrogare (Subito.it e Vinted.it, entrambi selezionati
di default) e si segue l'avanzamento della scansione (anello + barra lineare).
Al termine vengono mostrati gli annunci validi ordinati per prezzo crescente,
esclusi i prezzi clickbait da 0 €/1 €, con prezzo medio di vendita, prezzo
ottimale per rivendere velocemente e guadagno stimato.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from urllib.parse import urlparse

import motore as core

BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "web_ui_assets"
DEFAULT_PORT = 8766
MAX_PAGES = core.MAX_PAGINE
MAX_QUERY_LEN = 120
MAX_BODY_BYTES = 16_384
MAX_ANNUNCI_UI = 600

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/stili.css": ("stili.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "application/javascript; charset=utf-8"),
}

RESULT_FILES = {
    "report.html": "text/html; charset=utf-8",
    "offerte.csv": "text/csv; charset=utf-8",
    "offerte.json": "application/json; charset=utf-8",
    "tutte_le_offerte.csv": "text/csv; charset=utf-8",
}

FILE_URLS = {
    "report": "report.html",
    "csv": "offerte.csv",
    "json": "offerte.json",
    "csv_tutte": "tutte_le_offerte.csv",
}


# ---------------------------------------------------------------------------
# Stato della scansione (condiviso tra thread worker e richieste HTTP)
# ---------------------------------------------------------------------------
class _StateLogHandler(logging.Handler):
    """Cattura i messaggi di log del motore e li aggiunge al log mostrato in pagina."""

    def __init__(self, manager: "ScanManager") -> None:
        super().__init__()
        self.manager = manager
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:
            try:
                msg = record.getMessage()
            except Exception:
                return
        self.manager.append_log(msg)


class ScanManager:
    def __init__(self, output_dir: Path, *, page_delay: float = core.PAGINA_DELAY) -> None:
        self.output_dir = output_dir
        self.page_delay = page_delay

        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._reset_locked()

    # ------------------------------------------------------------ stato
    def _reset_locked(self) -> None:
        self.status = "idle"
        self.query = ""
        self.sites: list[str] = list(core.SITI_VALIDI)
        self.pages = core.DEFAULT_PAGES
        self.fase = ""
        self.avanzamento = 0.0
        self.messaggio = ""
        self.inizio_mono: Optional[float] = None
        self.fine_mono: Optional[float] = None
        self.trovati = 0
        self.validi = 0
        self.esclusi = 0
        self.affari = 0
        self.log: list[str] = []
        self.risultati: Optional[dict[str, Any]] = None
        self.errore: Optional[str] = None
        self.debug_presente = False

    def append_log(self, msg: str) -> None:
        lines = [ln.rstrip() for ln in str(msg).splitlines() if ln.strip()]
        if not lines:
            return
        with self._log_lock:
            with self._lock:
                for ln in lines:
                    self.log.append(ln[:600])
                if len(self.log) > 150:
                    del self.log[:-150]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            tempo = 0.0
            if self.inizio_mono is not None:
                fine = self.fine_mono if self.fine_mono is not None else time.monotonic()
                tempo = max(0.0, fine - self.inizio_mono)
            return {
                "status": self.status,
                "query": self.query,
                "siti": list(self.sites),
                "pages": self.pages,
                "fase": self.fase,
                "avanzamento": round(float(self.avanzamento), 4),
                "messaggio": self.messaggio,
                "tempo_trascorso": round(tempo, 1),
                "trovati": self.trovati,
                "validi": self.validi,
                "esclusi": self.esclusi,
                "affari": self.affari,
                "log": list(self.log[-70:]),
                "risultati": self.risultati,
                "errore": self.errore,
                "debug_presente": self.debug_presente,
            }

    # ------------------------------------------------------------ avvio
    def start(self, query: str, pages: int, sites: list[str]) -> tuple[bool, dict[str, Any]]:
        """Avvia una scansione. Restituisce (avviata, snapshot)."""
        with self._lock:
            if self.status == "running":
                return False, self.snapshot()
            self._reset_locked()
            self.status = "running"
            self.query = query
            self.pages = pages
            self.sites = list(sites)
            self.fase = "connessione"
            self.messaggio = "Avvio della ricerca…"
            self.avanzamento = 0.0
            self.inizio_mono = time.monotonic()
            self._thread = threading.Thread(
                target=self._worker,
                args=(query, pages, list(sites)),
                name="ricerca-affari",
                daemon=True,
            )
            self._thread.start()
            return True, self.snapshot()

    # ------------------------------------------------------------ callback
    def on_progress(self, ev: dict[str, Any]) -> None:
        with self._lock:
            fase = str(ev.get("fase") or self.fase)
            if ev.get("fase"):
                self.fase = fase
            if "avanzamento" in ev and ev["avanzamento"] is not None:
                try:
                    raw = max(0.0, min(1.0, float(ev["avanzamento"])))
                except (TypeError, ValueError):
                    raw = None
                if raw is not None:
                    if fase == "completato":
                        raw = 1.0
                    self.avanzamento = max(self.avanzamento, min(1.0, raw))
            if ev.get("messaggio"):
                self.messaggio = str(ev["messaggio"])
            for key in ("trovati", "validi", "esclusi", "affari"):
                if key in ev and ev[key] is not None:
                    try:
                        setattr(self, key, int(ev[key]))
                    except (TypeError, ValueError):
                        pass

    # ------------------------------------------------------------ worker
    def _worker(self, query: str, pages: int, sites: list[str]) -> None:
        args = SimpleNamespace(
            query=query,
            pages=pages,
            siti=list(sites),
            output_dir=str(self.output_dir),
            page_delay=self.page_delay,
            min_price=core.PREZZO_MINIMO_EUR,
            verbose=False,
        )
        try:
            result = core.run_scan(args, progress_cb=self.on_progress)
        except Exception as exc:  # errore imprevisto: non lasciare mai la UI bloccata
            core.log.error(f"Errore imprevisto durante la ricerca: {exc}")
            core.log.debug(traceback.format_exc())
            with self._lock:
                self.status = "error"
                self.errore = f"Errore imprevisto: {exc}"
                self.fase = "errore"
                self.messaggio = self.errore
                self.debug_presente = False
                self.fine_mono = time.monotonic()
            return

        if not result.get("ok"):
            with self._lock:
                self.status = "error"
                self.errore = result.get("errore") or "Ricerca non riuscita"
                self.fase = "errore"
                self.messaggio = self.errore
                self.debug_presente = bool(result.get("debug_presente"))
                self.fine_mono = time.monotonic()
            return

        payload = self._build_payload(result)
        st = result.get("statistiche") or {}
        n_validi = int(st.get("annunci_validi") or 0)
        with self._lock:
            self.risultati = payload
            self.errore = None
            self.status = "done"
            self.fase = "completato"
            self.avanzamento = 1.0
            self.trovati = int(st.get("annunci_scaricati") or 0)
            self.validi = n_validi
            self.esclusi = int(st.get("esclusi_totale") or 0)
            self.affari = int(st.get("occasioni") or 0)
            if n_validi:
                testo = (
                    f"Ricerca completata: {n_validi} annunci validi · prezzo medio {core.fmt_eur(st.get('prezzo_medio_eur'))} · "
                    f"prezzo ottimale {core.fmt_eur(st.get('prezzo_ottimale_eur'))} · {int(st.get('occasioni') or 0)} occasioni"
                )
            else:
                testo = "Ricerca completata: nessun annuncio valido e pertinente trovato"
            if payload.get("avvisi"):
                testo = "Ricerca completata con avvisi — " + testo
            self.messaggio = testo
            self.fine_mono = time.monotonic()

    # ------------------------------------------------------------ payload UI
    def _build_payload(self, result: dict[str, Any]) -> dict[str, Any]:
        meta = result.get("meta") or {}
        annunci = list(result.get("annunci") or [])
        totale = len(annunci)
        if len(annunci) > MAX_ANNUNCI_UI:
            annunci = annunci[:MAX_ANNUNCI_UI]
        return {
            "query": meta.get("query") or "",
            "siti": list(meta.get("siti") or []),
            "data_ora": meta.get("data_ora") or "",
            "pagine_richieste": int(meta.get("pagine_richieste") or 0),
            "meta": meta,
            "statistiche": result.get("statistiche") or {},
            "annunci": annunci,
            "annunci_totali": totale,
            "avvisi": [str(x) for x in (result.get("avvisi") or [])],
            "file": {k: f"/risultati/{name}" for k, name in FILE_URLS.items()},
            "debug_presente": bool(result.get("debug_presente")),
        }


# ---------------------------------------------------------------------------
# Server HTTP locale
# ---------------------------------------------------------------------------
class LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # Su Windows SO_REUSEADDR permetterebbe di legare una porta già occupata:
    # lo disattiviamo per rilevare correttamente i conflitti e cambiare porta.
    allow_reuse_address = False

    def __init__(self, server_address: tuple[str, int], manager: ScanManager) -> None:
        self.manager = manager
        super().__init__(server_address, LocalHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # I browser chiudono spesso le connessioni keep-alive in modo brusco:
        # questi errori di rete non sono problemi dell'applicazione, niente traceback in console.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class LocalHandler(BaseHTTPRequestHandler):
    server_version = "AffariSubitoVintedLocale/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ utility
    @property
    def manager(self) -> ScanManager:
        return self.server.manager  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Silenzia il log delle richieste (il polling ogni 450 ms sarebbe rumoroso).
        return

    def _headers(self, status: int, content_type: str, length: int, extra: Optional[dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send_bytes(self, status: int, body: bytes, content_type: str, extra: Optional[dict[str, str]] = None) -> None:
        try:
            self._headers(status, content_type, len(body), extra)
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _send_json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_text(self, status: int, text: str, content_type: str = "text/plain; charset=utf-8") -> None:
        self._send_bytes(status, text.encode("utf-8"), content_type)

    def _not_found(self, message: str = "Risorsa non trovata") -> None:
        self._send_text(404, message)

    # ------------------------------------------------------------ GET
    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in STATIC_FILES:
            self._serve_static(*STATIC_FILES[path])
            return
        if path == "/api/stato":
            self._send_json(200, self.manager.snapshot())
            return
        if path == "/api/salute":
            self._send_json(200, {"ok": True})
            return
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        if path.startswith("/risultati/"):
            name = path[len("/risultati/"):]
            self._serve_result(name)
            return
        self._not_found()

    def _serve_static(self, filename: str, content_type: str) -> None:
        file_path = ASSETS_DIR / filename
        try:
            body = file_path.read_bytes()
        except OSError:
            self._send_text(500, f"File dell'interfaccia mancante: {file_path}")
            return
        self._send_bytes(200, body, content_type)

    def _serve_result(self, name: str) -> None:
        content_type = RESULT_FILES.get(name)
        if content_type is None:
            self._not_found("File non consentito")
            return
        file_path = self.manager.output_dir / name
        try:
            body = file_path.read_bytes()
        except OSError:
            self._not_found("Risultato non ancora disponibile")
            return
        self._send_bytes(200, body, content_type)

    # ------------------------------------------------------------ POST
    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path != "/api/cerca":
            self._not_found()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(400, {"ok": False, "errore": "Richiesta non valida."})
            return
        try:
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("corpo non valido")
        except Exception:
            self._send_json(400, {"ok": False, "errore": "Richiesta non valida."})
            return

        try:
            query = self._valida_query(data.get("query"))
            pages = self._valida_pages(data.get("pages"))
            sites = self._valida_siti(data.get("sites"))
        except ValueError as exc:
            self._send_json(400, {"ok": False, "errore": str(exc)})
            return

        started, stato = self.manager.start(query, pages, sites)
        if not started:
            self._send_json(
                409,
                {
                    "ok": False,
                    "errore": "Una ricerca è già in corso: attendi che termini oppure ricarica la pagina.",
                    "stato": stato,
                },
            )
            return
        self._send_json(202, {"ok": True, "stato": stato})

    @staticmethod
    def _valida_query(value: Any) -> str:
        query = core.clean_text(value)
        if not query:
            raise ValueError("Inserisci l'oggetto da cercare.")
        if len(query) > MAX_QUERY_LEN:
            raise ValueError(f"La parola chiave è troppo lunga (massimo {MAX_QUERY_LEN} caratteri).")
        return query

    @staticmethod
    def _valida_pages(value: Any) -> int:
        try:
            pages = int(value)
        except (TypeError, ValueError):
            raise ValueError("Numero di pagine non valido.")
        if pages < 1 or pages > MAX_PAGES:
            raise ValueError(f"Le pagine devono essere comprese tra 1 e {MAX_PAGES}.")
        return pages

    @staticmethod
    def _valida_siti(value: Any) -> list[str]:
        if value is None:
            return list(core.SITI_VALIDI)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)):
            raise ValueError("Selezione dei siti non valida.")
        siti = core.normalizza_siti(value)
        if not siti:
            raise ValueError("Seleziona almeno un sito tra Subito.it e Vinted.it.")
        return siti


# ---------------------------------------------------------------------------
# Avvio
# ---------------------------------------------------------------------------
def bind_server(host: str, preferred_port: int, manager: ScanManager, attempts: int = 25) -> LocalHTTPServer:
    last_exc: Optional[OSError] = None
    for offset in range(attempts):
        port = preferred_port + offset
        try:
            return LocalHTTPServer((host, port), manager)
        except OSError as exc:
            last_exc = exc
            # Indirizzo occupato o porta non disponibile: prova la successiva.
            continue
    raise OSError(f"Impossibile trovare una porta libera da {preferred_port} a {preferred_port + attempts - 1}: {last_exc}")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Interfaccia web locale: cerca affari su Subito.it e Vinted.it con barra di avanzamento e risultati in pagina."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Indirizzo di ascolto (default: 127.0.0.1, solo locale)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta locale (default: {DEFAULT_PORT})")
    parser.add_argument("--no-open", action="store_true", help="Non aprire automaticamente il browser")
    parser.add_argument("--output-dir", default=str(BASE_DIR / "risultati"), help="Cartella dei risultati (default: risultati/)")
    parser.add_argument(
        "--page-delay",
        type=float,
        default=core.PAGINA_DELAY,
        help=f"Pausa in secondi tra le pagine dello stesso sito (default: {core.PAGINA_DELAY})",
    )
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
    if args.port < 1 or args.port > 65535:
        parser.error("--port deve essere compreso tra 1 e 65535")
    if args.page_delay < 0:
        parser.error("--page-delay deve essere >= 0")

    if not (ASSETS_DIR / "index.html").is_file():
        print(f"Errore: cartella dell'interfaccia mancante: {ASSETS_DIR}", file=sys.stderr)
        return 1

    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    manager = ScanManager(output_dir, page_delay=args.page_delay)

    # Log del motore: console + buffer mostrato nella pagina di ricerca.
    core.setup_logging(False)
    core.log.addHandler(_StateLogHandler(manager))

    try:
        server = bind_server(args.host, args.port, manager)
    except OSError as exc:
        print(f"Errore nell'avvio del server locale: {exc}", file=sys.stderr)
        return 1

    host, port = server.server_address[0], server.server_address[1]
    url = f"http://{host}:{port}/"
    print()
    print("=" * 70)
    print("  AFFARI SUBITO ↔ VINTED - interfaccia web locale")
    print("=" * 70)
    print(f"  Indirizzo:  {url}")
    print(f"  Risultati:  {output_dir}")
    print("  Chiudi con CTRL+C in questa finestra (o chiudendo il terminale).")
    print("=" * 70)
    try:
        import playwright  # noqa: F401
    except Exception:
        print("  ATTENZIONE: Playwright non è installato. Esegui: pip install -r requirements.txt")
    print()

    if not args.no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\nChiusura dell'interfaccia web…")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
