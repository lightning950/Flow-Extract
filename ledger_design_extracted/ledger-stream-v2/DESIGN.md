# Ledger Stream v2 — review workspace

Open `index.html` in a browser. No build step. Sample data lives in `scripts/data.js`; every name, phone and ID in it is fictional.

## Where the patterns come from

I couldn't browse Dribbble or Mobbin from here (both load their shots with JavaScript, and Mobbin needs a sign-in), so this draws on the conventions of shipped products those sites are full of:

| Pattern | Seen in | Used here |
|---|---|---|
| Light zinc greys, ink-black primary button, one brand colour reserved for links and focus | Vercel, Linear, Mercury | Whole palette; Approve is ink, not blue |
| Sidebar: workspace switcher, search with shortcut, nav with counts, saved views, usage meter, profile | Linear, Ramp, Attio | Left sidebar, collapses to icons below 1480px |
| Inbox list with avatar, two-line row and one status badge | Ramp bills, Front, Linear inbox | Middle column |
| Detail header: breadcrumb, "1 of 4" pager, title with status, actions on the right | Ramp, Stripe | Approve and Reject live here, not in a footer |
| Soft badges with a status dot and a 1px tinted border | Untitled UI kit | All statuses |
| Alert with an icon in a feathered circle | Untitled UI kit | Mismatch and low-confidence callouts |
| Properties list (label left, inline-editable value right) | Linear, Attio, Notion | Details section |
| Floating toolbar over a canvas | Figma, Rossum, PDF viewers | Page, zoom, fields toggle |
| Activity timeline with a note box | Ramp, Stripe, Linear | Activity tab, records your edits |

## What changed from v1

- Real app chrome: navigation, saved views, account and usage, so it reads as a product rather than one screen.
- Every colour pair re-checked; v1 failed four of them (see `CONTRAST.md`).
- Line items in a bordered table with a grey header row; low-confidence rows tinted with the confidence shown inline.
- Missing values show "Add GSTIN" in brand blue instead of a faded placeholder.
- Vendor avatars with stable colours, so repeat vendors are recognisable at a glance.
- Activity log that records each correction, which an AP audit trail needs.

## Try this flow

1. Harbour Stays opens with a ₹1,300 mismatch; the document shows an "advance paid" line the extraction missed.
2. Click **Add "advance paid on 02 Sep"**. The callout turns green and Approve unlocks.
3. Open **Activity** to see your edit logged, then press **A** to approve and move on.
4. **J / K** move through the inbox, **/** or **Ctrl K** search, **F** toggles field highlights, the moon icon switches theme.

## Responsive

- Above 1480px: full sidebar, inbox, document and data panel.
- 1180 to 1480px: sidebar collapses to icons.
- Below 1180px: a "Extracted data / Document" switch replaces the side-by-side view.
- Below 820px: sidebar hides, inbox stacks above the detail.

## Files

```
index.html          page shell
styles/tokens.css   colour, type, spacing, radius, shadow tokens (light + dark)
styles/app.css      layout and components
scripts/data.js     sample documents
scripts/app.js      rendering and interactions
screenshots/        reference renders at 1680, 1366, 1100 and 390px
CONTRAST.md         full contrast audit
```

Type: Inter (tabular figures on) for the app, Source Serif 4 only inside the rendered document. Fonts load from Google Fonts and fall back to the system sans offline.
