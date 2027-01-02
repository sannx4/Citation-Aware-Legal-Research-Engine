# Offline verification — Days 021–025

Baseline: commit 26699683376e9f6b62445dad79e3eeac71558490 and the exact previously delivered Days 011–020 ZIP. Guarded updates to five source files applied in a fresh local reconstruction.

**81 tests passed** in Linux Python 3.12, PyMuPDF 1.26.6, with local English Tesseract available:
- 33 Days 001–010 regressions
- 25 Days 011–020 regressions
- 23 new document quality tests (including actual Tesseract on a generated scan)

On Windows the optional real-Tesseract test may skip, and platform behavior needs local verification.

The integrated synthetic demo produced:
- Four pages (three native pages unchanged; one OCR candidate).
- 36 layout line units, six cleanup exclusions, six role spans, 18 entity candidates.
- One page routed to OCR review; it was not silently promoted.

Synthetic segmentation development benchmark:
- Four invented documents, 19 gold spans, 19 predicted spans.
- 17/19 exact actor matches (89.47%); two uncertain court phrases remain UNKNOWN.
- No observed party/quote-to-court violations on this narrow fixture.
- Decision F1 0.667; reasoning F1 0.8; unknown F1 0.833; other supported classes F1 1.0.
- Original section and role modules on the same fixture returned 17 predictions with 17 inconsistent text/offset pairs and zero exact span + role matches. This is an offset contract failure, not a general classification accuracy estimate. Old module did not provide actor labels.

The development labels were authored with the implementation, so these are not independent held-out results. No real-source ingestion, commercial rights approval, actual judgment OCR benchmark, or real-language/statute accuracy evaluation was performed. The Windows acceptance report and independent real data evaluation remain pending.
