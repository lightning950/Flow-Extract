# Contrast audit

WCAG 2.2 AA targets: **4.5:1** for text, **3:1** for control borders and focus rings.

## 1. Your current UI (measured from the screenshot's pixels)

| Element | Text | Background | Ratio | Result |
|---|---|---|---|---|
| Top bar labels, queue IDs and dates | `#90A1B9` | `#0D1629` | 6.86 | Pass |
| Issue body text | `#CAD5E2` | `#0B0B1A` | 13.12 | Pass |
| "1 issue" badge | `#FFB90C` | `#201C1F` | 9.78 | Pass |
| "STP Verified" | `#03D492` | `#080E22` | 9.89 | Pass |
| "PDF" tag in queue | `#62748E` | `#080E22` | 4.02 | **Fail** |
| Search placeholder | `#62748E` | `#020618` | 4.23 | **Fail** |
| "Qty / Rate / Total" column labels | `#62748E` | `#0F172B` | 3.74 | **Fail** |
| Extracted GSTIN value | `#78808E` | `#0F172B` | 4.48 | **Fail** |
| "Optional" placeholder | `#78808E` | `#0F172B` | 4.48 | **Fail** |

What the numbers say:
- Most text passes. The failures sit on the smallest, faintest labels.
- The extracted GSTIN is drawn in exactly the same grey as the "Optional" placeholder, so real data looks empty or disabled. That's a hierarchy bug as much as a contrast one.
- Almost every secondary element shares one grey (`#90A1B9`), so labels, IDs, dates and metadata all carry equal weight. Nothing recedes.
- Neon amber and mint run at about 10:1 against near-black. They pass, but at that intensity every badge competes with the content for attention.

## 2. My first redesign (v1), for honesty

| Pair | Ratio | Result |
|---|---|---|
| Tertiary text (refs, dates) `#7A8599` on white | 3.72 | Fail |
| Review amber `#B4630A` on `#FDF3E3` | 4.04 | Fail |
| Input border `#BCC5D0` on white | 1.74 | Fail (needs 3:1) |
| Dark tertiary `#7484A0` on `#161E2E` | 4.41 | Fail |

## 3. v2 tokens

| Pair | Light | Dark |
|---|---|---|
| Primary text on surface | 17.72 | 16.58 |
| Secondary text on surface | 7.73 | 8.85 |
| Tertiary text on surface (lowest text tier) | 5.28 | 6.06 |
| Tertiary text on subtle grey | 4.80 | 5.65 |
| Brand link on surface | 5.67 | 7.63 |
| Warning badge | 5.33 | 9.25 |
| Success badge | 5.59 | 8.59 |
| Error badge | 6.05 | 7.53 |
| Input border (3:1 target) | 3.29 | 3.61 |
| Focus ring (3:1 target) | 5.67 | 7.63 |
| Primary button | 17.72 | 16.12 |

## 4. Rendered-page check

Every visible text node and placeholder in the running prototype was measured against its real composited background (not just token pairs).

- Light: 122 elements, lowest ratio **4.72**, 0 failures
- Dark: 103 elements, lowest ratio **5.22**, 0 failures

Excluded on purpose: the disabled Approve button (WCAG exempts inactive controls) and the rendered source document (it represents a customer's PDF).

## Rules the palette follows

1. Three text tiers only (primary, secondary, tertiary), and the faintest one still passes 4.5:1 on every surface it sits on.
2. Extracted data is always primary text. Placeholders use the brand colour ("Add GSTIN") so empty reads as an action, never as faded data.
3. Status colours appear only as small soft badges with a dot. They never carry body text or large fills.
4. Input borders are a separate, darker token from decorative dividers, so form fields meet 3:1 while dividers stay quiet.
