# Offline verification — Days 011–020
Tested against source files retrieved from commit `26699683376e9f6b62445dad79e3eeac71558490`.

- 33 existing commercial intake regression tests passed.
- 25 new source acquisition, review, provenance and OCR tests passed.
- Total: **58 passed** (Python 3.12.16 / PyMuPDF 1.26.6, Linux).
- Hash-guarded installer matched and applied six existing files.
- Offline source inventory: six candidates; zero approved.
- Offline acquisition dry-run against committed manifest: 56 selected, 56 blocked.
- Local pilot: zero reviewed real documents without approvals.
- Metadata normalization: 56 rows, no independently evidenced decision dates in the committed raw manifest.
- OCR metric fixture: four synthetic pages; not a real OCR benchmark.

No live automated fetch, independent legal rights verification, real corpus expansion, or Windows execution occurred in this test environment. Actual Windows acceptance must be run locally.
