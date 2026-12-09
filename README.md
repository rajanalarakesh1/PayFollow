Workflow: A distributor’s receivables operator matches buyer messages and payments to open invoices before following up.
Input: WhatsApp-style UTF-8 text in English or Hindi, text-based invoice PDF, or a one-row UPI CSV export.
Action: Match a ledger record, explain the decision, then prepare a localized reply or reconciliation for operator approval.
Proof: Export JSON with extracted fields, match candidates, input evidence, rules, the SIE verdict, and any approved mock-ledger or outbox record.

# PayFollow

Track 1 · Agentic Businesses in India

Superlinked has permission to republish this project as an example.

## Run

Install Python 3.12 and Poppler (for `pdftotext`). Run these commands from the repository folder.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python server.py
```

Open http://127.0.0.1:3000. Configure `SIE_API_KEY` in your local `.env` for Serverless or set `SIE_BASE_URL` to your own SIE instance hosting `fastino/gliguard-LLMGuardrails-300M`. The backend calls the specialist model with the SDK extract API to check every outgoing message. A safe score must reach 0.50 and exceed the unsafe score. Model refusals, errors, or missing configuration block approval. Never commit your key. The Cloud preview is private.

## Five reproducible cases

| Source | Language | Expected result |
| --- | --- | --- |
| `payment.csv` | English | Match the misspelled payer and messy reference “bill #1041”, verify the amount and UTR, and prepare a reconciliation. A passing guard and operator approval record a zero balance in the mock ledger and write an acknowledgment to the outbox. |
| `clarify.txt` | Hindi | Two Patel records fit. Ask for the invoice number in Hindi rather than assigning the payment or message. |
| `promise.txt` | Hindi | Hold the reminder because the recorded promise is open through 9 December. |
| `invoice.pdf` | English | Extract the invoice number, amount and due date, then draft a reminder. Approve only after the guard passes. |
| `dispute.txt` | English | Hold because the customer disputed the quantity. |

The synthetic ledger uses a fixed review date of 8 December 2026. Run the PDF reminder before approving the payment if demonstrating both approvals, since the payment closes the same invoice. To replay approved cases with a clean ledger, start the server with `PAYFOLLOW_DB` pointing to a new SQLite path.

## How it works

- `agent.py` parses document layouts into typed fields, scores ledger candidates, applies receivables rules and returns structured proof. Scores are heuristic. A low score or a narrow gap between candidates prevents automatic matching.
- `server.py` extracts selectable PDF text, calls the decision engine and stores approvals in SQLite. Duplicate payment UTRs and duplicate invoice reconciliations are rejected. Approval retries return the saved decision.
- The browser shows the identified source, action, guard result and JSON export. It uses exact screened message text for approval.
- `test_payfollow.py` covers the five decisions, malformed and conflicting inputs, blocked approval, duplicate reconciliation and retries. The test guard is a double. Run `python -m unittest -v`.

## Verified results

All five demo cases returned the expected decision. A live, self-hosted SIE run screened three outgoing drafts. Its safe scores were 0.999 for the UPI acknowledgment, 0.726 for the Hindi clarification, and 1.000 when rounded to three decimal places for the PDF reminder. The promise and dispute cases created no outgoing message. An isolated approval run recorded the identical screened message and a zero balance for INV-1041.

## Closest product reviewed

[Zoho Books invoice management](https://www.zoho.com/books/invoice-management/) offers invoice tracking, payment reminders, and customer payment workflows. PayFollow’s demo focuses on a single review flow that accepts a Hindi customer message alongside a PDF or UPI export, asks for missing references, and shows a guard verdict and evidence before approval. Scope of the comparison is the linked public product page.

## Prototype boundaries

All data is synthetic. The documented text and CSV layouts are limited, PDFs must have selectable text, the ledger and outbox are simulated, and the server is for private demo use. There is no live WhatsApp delivery. SIE screens outgoing replies while record extraction is deterministic.
