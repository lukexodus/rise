# Evidence record — Batac "Food Assistance" PhilGEPS duplicates (2024 emergency purchases)

- **Checked:** 2026-12-27 (UTC)
- **Why this record exists:** the PhilGEPS 2025-Q1 extract contains five award rows for what the City of Batac's own signed documents show were **two** emergency purchases. This is the concrete case that forced the importer's fail-closed reconciliation gates and its cross-title duplicate detection.
- **Handling rule:** evidence informs reconciliation only. It never overrides a gate, merges records, deletes rows, or changes an amount automatically. Signed PDFs are **not committed** to this public repository; they are referenced by public URL + SHA-256 so anyone can re-verify.

## 1. What the PhilGEPS 2025-Q1 extract says

All rows: Procuring Entity `CITY OF BATAC, ILOCOS NORTE`, Bid Reference No. `0` (placeholder), Award Date `02/10/2024`, line item No. `1`.

| Award ref | Published | Title (as published) | Item | Qty | ABC / Contract | Awardee (as published) | Generated notice ID |
|---|---|---|---|---|---|---|---|
| 5303164 | 14/01/2025 | PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES DURING CALAMITIES | WELL-MILLE RICE 10KG | 21,000 Bag | ₱11,130,000 | COUNTRY RICE MILL AND TRADING CORPORATION | `philgeps-b3abb0196605a1dfc9727015` (shared) |
| 5303156 | 14/01/2025 | same | WELL-MILLED RICE 10KG | 21,000 Bag | ₱11,130,000 | NEW JAVIER TRADING CORPORATION | `philgeps-b3abb0196605a1dfc9727015` (shared) |
| 5322924 | 23/01/2025 | same | WELL-MILLED RICE 10KG | 21,000 Bag | ₱11,130,000 | COUNTRY RICE MILL AND TRADING CORPORATION | `philgeps-cec3f3ccee3037339ddb924d` |
| 5301351 | 14/01/2025 | PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES **DDURING** CALAMITIES | GROCERY ITEMS | 1 Lot | ₱5,670,000 | NEW JAVIER TRADING CORPORATION | `philgeps-2f2520c8c073e9495ac434bc` |
| 5303037 | 14/01/2025 | PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES | GROCERY ITEMS (SARDINES & CORNED BEEF) | 1 Lot | ₱5,670,000 | NEW JAVIER TRADING CORPORATION | `philgeps-c81ba58ba5b4448ccbe2bbfe` |

Naively summed, these rows imply ₱11,130,000 × 3 + ₱5,670,000 × 2 = **₱44,730,000** of distinct budget/awards. That number is wrong (see below) and is exactly why headline totals are withheld instead of summed.

## 2. What the City of Batac's own documents show

Source: the LGU's official procurement portal, `https://procurement.batac.gov.ph/` (WordPress; posts under *Bids & Awards Bulletin*, each marked **"PhilGEPS Reference No.: Emergency"**). Post dates: **2024-10-02**. WordPress JSON API used for discovery: `/wp-json/wp/v2/search?search=food%20assistance` and `/wp-json/wp/v2/posts/<id>` (post IDs 6771, 6775, 6778, 6781, 6785, 6788).

### A. Well-Milled Rice — one award, ₱11,130,000

- **NOA (Notice of Award), OCT 02 2024:** addressed to **COUNTRY RICEMILL AND TRADING CORPORATION, Vintar Road, Laoag City, Ilocos Norte**. Accepts the quote submitted **October 1 2024** for "PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES DURING CALAMITIES" with total quoted price **Php 11,130,000.00**. Signed by Engr. Albert D. Chua, City Mayor; supplier conforme dated 10-2-24.
- **PO (Purchase Order, Annex 29), October 2, 2024:** supplier Country Ricemill and Trading Corporation; Mode of Procurement **NP-Emergency Purchase**; PR dated October 1, 2024. Item 1: **21,000 BAGS — WELL-MILLED RICE 10KG @ ₱530.00 = ₱11,130,000.00**. Total in words: "ELEVEN MILLION ONE HUNDRED THIRTY THOUSAND PESOS ONLY".
- **NTP (Notice to Proceed), Oct 2 2024:** same supplier.

### B. Canned Goods — one award, ₱5,670,000

- **NOA, OCT 02 2024:** addressed to **NEW JAVIER TRADING CORPORATION, Bantay, Ilocos Sur**. Accepts the October 1 2024 quote for the same program title with total quoted price **Php 5,670,000.00**.
- **PO, October 2, 2024:** supplier New Javier Trading Corporation; mode NP-Emergency Purchase. Items: **126,000 CANS sardines 155 g @ ₱23.00 = ₱2,898,000.00** and **63,000 CANS corned beef 175 g @ ₱44.00 = ₱2,772,000.00**; total **₱5,670,000.00**.
- **NTP, Oct 2 2024:** same supplier.

## 3. Document inventory (public URLs + SHA-256, verified 2026-12-27)

Landing pages:
- `https://procurement.batac.gov.ph/bids-and-awards/2024/noa-purchase-of-food-assistance-for-affected-families-during-calamities-well-milled-rice/`
- `https://procurement.batac.gov.ph/bids-and-awards/2024/po-purchase-of-food-assistance-for-affected-families-during-calamities-well-milled-rice/`
- `https://procurement.batac.gov.ph/bids-and-awards/2024/noa-purchase-of-food-assistance-for-affected-families-during-calamities-canned-goods/`
- `https://procurement.batac.gov.ph/bids-and-awards/2024/po-purchase-of-food-assistance-for-affected-families-during-calamities-canned-goods/`

PDFs (all under `https://procurement.batac.gov.ph/wp-content/uploads/2024/12/`):

| File | SHA-256 |
|---|---|
| `NOA-Emergency-...-Well-Milled-Rice.pdf` | `59bb52c33db23174b7aadc9d346e4d62037904172cf8234abd107c2028815213` |
| `PO-Emergency-...-Well-Milled-Rice.pdf` | `53483038e10f004990a3afb2ca3c74c93b4b2f515a85e1771544f70b188956cb` |
| `NTP-Emergency-...-Well-Milled-Rice.pdf` | `ff83b8946710fbb45777064a7f7f8457116d9faec2a38c212db3b3dfd78bf488` |
| `NOA-Emergency-...-Canned-Goods.pdf` | `3f2377d40332dbd2f80fbd31132a5a7c45b580b1d24d677e020d5c390622d0c2` |
| `PO-Emergency-...-Canned-Goods.pdf` | `67637ecf5938eeb5af9b79d8a3f81171598c8715ef4b3ee89d9e101ae24b6bf9` |
| `NTP-Emergency-...-Canned-Goods.pdf` | `bd8f4eb6f6fe01f2dd6ba53c524ec36becacb69ae1658f72fe410051b56b2965` |

(The full file names are the long descriptive names linked from the landing pages and embedded in `provenance.identity_evidence` in the generated JSON.)

## 4. Conclusions and open questions

1. **The three rice records (5303156, 5303164, 5322924) describe one documented ₱11,130,000 award**, not three. Two name Country Ricemill (matching the NOA/PO); one (`5303156`) names **New Javier** for rice at ₱11,130,000, which **conflicts** with the signed documents — New Javier's documented award is the ₱5,670,000 canned-goods PO.
2. **The two canned-goods records (5301351, 5303037) describe one documented ₱5,670,000 award.** They have *different titles* (one contains the typo "DDURING"), which is why same-title duplicate detection alone missed them; the importer now also flags identical supplier/award-date/amount signatures across different titles.
3. **No earlier bid notice was found** in the 2024 Q3/Q4 PhilGEPS extracts (scanned 2026-12-27; 2024-Q4 sha256 `2266e5f97fafc121828197ac5297d48f21053c219c7f42ea307e22f982007ce9`, 512,719 rows; 2024-Q3 sha256 `20ecb0818896325e555435fd0e529cc27d9a0bc14d2711f90222b38745760584`, 469,108 rows; zero Batac food-assistance rows in either). This is consistent with emergency procurement posted late, in 2025 Q1.
4. **Open, for the LGU/BAC to confirm:** which PhilGEPS award records are erroneous duplicates, whether `5303156` is a data-entry error, and the correct contract-end date (the extract shows both 06/10/2024 and 08/10/2024). Until then the importer keeps these notices **gated and all affected totals withheld**; it does not publish an "adjusted" total of its own inference.
5. **Product implication:** `procurement.batac.gov.ph` (NOA/NTP/PO documents + WP-JSON API) is a strong candidate primary source for a future RISE slice focused on *actual awards and purchase orders* rather than budget notices. It is a separate source with its own provenance and legal review; it is not yet imported.

## 5. Addendum — independent re-verification (2026-12-28, portal shape-test probing)

- All six PDFs were re-downloaded from the live portal and **every SHA-256 matches the pins in §3 exactly** — the primary sources are unchanged and independently re-verifiable. The six WP-JSON posts (IDs 6771/6775/6778/6781/6785/6788) still carry the "PhilGEPS Reference No. : Emergency" marker and one PDF link each.
- **Extraction caveat discovered (binding for any future importer):** the embedded PDF text layers are untrustworthy on all six documents — three (Well-Milled Rice NOA/PO/NTP) are mirrored OCR garbage, three (Canned Goods) carry OCR errors. Page-image OCR (`pdftoppm` + `tesseract`) recovers all critical fields and matches §2 exactly; accounting identities hold (qty × unit cost = line amount; Σ lines = total; amount in words == digits). Handwritten PO numbers OCR as garbage and must fail closed. Full findings and the binding design rules: `docs/decisions.md` D27.
