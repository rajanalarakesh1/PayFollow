"""PayFollow demo server and approval log."""
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import uuid
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from agent import process

ROOT = Path(__file__).resolve().parent
SAMPLES = {
    "payment": ("csv", "payment.csv"), "clarify": ("txt", "clarify.txt"),
    "promise": ("txt", "promise.txt"), "dispute": ("txt", "dispute.txt"),
    "invoice": ("pdf", "invoice.pdf"),
}
load_dotenv(ROOT / ".env")
DATABASE = Path(os.getenv("PAYFOLLOW_DB", ROOT / "payfollow.sqlite3"))


def database():
    conn = sqlite3.connect(DATABASE)
    conn.execute("""CREATE TABLE IF NOT EXISTS decisions (
        id TEXT PRIMARY KEY, payload TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0,
        payment_key TEXT, invoice_reconciled TEXT)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_payment ON decisions(payment_key)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_reconciliation ON decisions(invoice_reconciled)")
    return conn


def decode(fmt, data):
    if fmt not in {"txt", "csv", "pdf"}:
        raise ValueError("Choose a text, CSV or PDF file.")
    if fmt == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError("Invalid PDF.")
        with tempfile.NamedTemporaryFile(suffix=".pdf") as file:
            file.write(data)
            file.flush()
            result = subprocess.run(["pdftotext", "-layout", "-f", "1", "-l", "2", file.name, "-"],
                                    capture_output=True, timeout=10, check=False)
        if result.returncode or not result.stdout.strip():
            raise ValueError("Use a PDF with selectable text and the supplied invoice layout.")
        data = result.stdout
    text = data.decode("utf-8-sig")
    if not text.strip() or len(text) > 12000:
        raise ValueError("Use a non-empty source under 12,000 characters.")
    return text


def approve(decision_id):
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT payload, approved FROM decisions WHERE id=?", (decision_id,)).fetchone()
        if row is None:
            raise ValueError("Decision not found.")
        outcome, approved = json.loads(row[0]), row[1]
        if approved:
            return outcome
        if not outcome["ready_for_approval"]:
            raise ValueError("Approval requires a passing guard verdict.")
        invoice = outcome["match"]["invoice_id"]
        if invoice and conn.execute("SELECT 1 FROM decisions WHERE invoice_reconciled=?", (invoice,)).fetchone():
            raise ValueError("This invoice already has an approved reconciliation.")
        reconciliation = outcome["action"] == "reconcile_payment"
        outcome["state"] = "approved"
        if reconciliation:
            outcome["ledger_update"] = {"invoice_id": invoice, "status": "reconciled", "balance_paise": 0}
        outcome["outbox_message"] = outcome["draft_message"]
        try:
            conn.execute("""UPDATE decisions SET approved=1, payload=?, payment_key=?, invoice_reconciled=?
                         WHERE id=?""", (json.dumps(outcome), outcome["extracted"]["utr"] if reconciliation else None,
                                         invoice if reconciliation else None, decision_id))
        except sqlite3.IntegrityError as exc:
            raise ValueError("This payment has already been reconciled.") from exc
        return outcome


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path != "/payfollow-source.zip":
            return super().do_GET()
        files = ["README.md", "LICENSE", "requirements.txt", ".env.example", ".gitignore",
                 "agent.py", "server.py", "test_payfollow.py",
                 "web/index.html", "web/style.css", "web/app.js",
                 "web/PayFollow.pptx", "web/submission.txt"]
        files.extend("samples/" + filename for _, filename in SAMPLES.values())
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for filename in files:
                archive.write(ROOT / filename, filename)
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", 'attachment; filename="payfollow-source.zip"')
        self.send_header("Content-Length", str(buffer.tell()))
        self.end_headers()
        self.wfile.write(buffer.getvalue())

    def reply(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        route = urlsplit(self.path).path
        try:
            if route.startswith("/api/approve/"):
                self.reply(approve(route.rsplit("/", 1)[-1]))
                return
            if route.startswith("/api/sample/"):
                choice = SAMPLES.get(route.rsplit("/", 1)[-1])
                if choice is None:
                    raise ValueError("Unknown sample.")
                fmt, filename = choice
                data = (ROOT / "samples" / filename).read_bytes()
            elif route == "/api/analyze":
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 2_000_000:
                    raise ValueError("Upload a file up to 2 MB.")
                fmt = self.headers.get("X-Format", "")
                data = self.rfile.read(length)
            else:
                self.reply({"error": "Unknown endpoint."}, 404)
                return
            outcome = process(fmt, decode(fmt, data))
            outcome["id"] = uuid.uuid4().hex
            with database() as conn:
                conn.execute("BEGIN IMMEDIATE")
                invoice = outcome["match"]["invoice_id"]
                previous = conn.execute(
                    "SELECT id FROM decisions WHERE invoice_reconciled=?", (invoice,)
                ).fetchone() if invoice else None
                if previous:
                    outcome.update(action="hold_reconciled",
                                   reason="An approved payment already closed this invoice.",
                                   prior_approval_id=previous[0], draft_message=None,
                                   ready_for_approval=False)
                conn.execute("INSERT INTO decisions(id, payload) VALUES (?,?)",
                             (outcome["id"], json.dumps(outcome)))
            self.reply(outcome)
        except (ValueError, subprocess.TimeoutExpired) as exc:
            self.reply({"error": str(exc)}, 400)
        except FileNotFoundError:
            self.reply({"error": "Install Poppler (pdftotext) to read invoice PDFs."}, 503)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "3000"))
    host = os.getenv("HOST", "127.0.0.1")
    ThreadingHTTPServer((host, port), partial(Handler, directory=ROOT / "web")).serve_forever()
