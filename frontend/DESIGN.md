# DESIGN.md: FlowExtract (invoice review tool)

Source of truth for all UI work in this project. If code disagrees with this file, fix the code. If a request needs a rule broken, say so and ask first.

## 1. Character

A dense, quiet, text-first tool for people who review invoices all day. Reference points: Linear, Stripe Dashboard, Mercury, Vercel. It should feel like software made by a small team that cares, not a dashboard template.

Priorities, in order:
1. Speed of review (keyboard first, nothing between the reviewer and the fix)
2. Trust in numbers (alignment, consistent formatting, show the math)
3. Calm (one thing demands attention at a time)
4. Looks (comes from restraint, not decoration)

## 2. Hard bans (these are the "AI slop" tells)

- No initials-in-coloured-squares avatars.
- No rounded card around every list item.
- No pill/badge on every row. Status is a 6px dot, only on rows that need action.
- No icon-in-a-circle warning cards.
- No gradients, glows, glassmorphism, or purple/blue-violet accents.
- No emoji in the UI.
- No boxed segmented controls for tabs. Use text tabs with a 2px underline.
- No two primary buttons on one screen. One filled button (Approve). Everything else ghost or text.
- No repeated status text. "Action required" is never written more than once per screen.
- No placeholder-looking values ("Optional", "N/A") styled like real data.
- No lorem-ipsum-style marketing copy. Labels are short and literal.
- No border radius above 8px except full circles (dots).
- No drop shadows on in-flow elements. Shadows only for floating layers (menus, dialogs).

## 3. Tokens

Dark is the default theme. One neutral family, no tinted greys.

```css
:root[data-theme="dark"] {
  --bg: #0E0E11;
  --surface: #141418;
  --subtle: #1A1A1F;
  --muted: #202026;

  --border: rgba(255,255,255,0.08);
  --border-strong: rgba(255,255,255,0.16);
  --control: rgba(255,255,255,0.04);

  --text: #ECECEF;
  --text-2: #A0A0AA;
  --text-3: #70707A;

  --btn-bg: #ECECEF;
  --btn-fg: #141418;
  --btn-hover: #FFFFFF;

  --warn-fg: #F2B84B; --warn-bg: rgba(242,184,75,0.10); --warn-line: rgba(242,184,75,0.25);
  --err-fg:  #FF8078; --err-bg:  rgba(255,90,80,0.10);  --err-line:  rgba(255,90,80,0.28);
  --ok-fg:   #4FCB8F; --ok-bg:   rgba(79,203,143,0.10); --ok-line:   rgba(79,203,143,0.25);

  --shadow-lg: 0 12px 28px -6px rgba(0,0,0,.6);
  color-scheme: dark;
}
```

Light theme: mirror the same variable names. Invert surfaces, keep borders at about 8% black, keep one accent (none by default).

Never hardcode a colour in a component. Use a variable. If one is missing, add it here first.

### Colour meaning
- Amber = needs review (default attention state)
- Red = blocking error only (cannot approve until fixed)
- Green = confirmed/passed, used sparingly (a checkmark, never a big green badge)
- White/neutral = everything else. The interface should be mostly grey text on dark.

## 4. Type

- UI: **Geist Variable**. Numbers and IDs: **Geist Mono Variable**.
- Base size 13px. Scale: 11.5 / 13 / 15 / 20. Nothing else.
- Weights: 400 and 500 only. 600 for the page title at most.
- All amounts, dates, invoice numbers, GSTIN: mono + `font-variant-numeric: tabular-nums`, right-aligned in columns.
- Sentence case everywhere. No ALL CAPS except tiny 11px column headers with letter-spacing 0.04em.

## 5. Spacing and shape

- 4px base grid. Allowed steps: 4, 8, 12, 16, 24, 32.
- Radius: 4px for inputs and buttons, 6px for menus and dialogs. Nothing else.
- Borders are 1px `var(--border)`. Dividers over boxes: separate things with a line, not a container.
- Row height in lists: 48px max. Table rows: 32-36px.

## 6. Formatting rules (data)

- Currency: `Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" })`, created once at module level.
- Dates: `Intl.DateTimeFormat("en-IN", { day: "2-digit", month: "short", year: "numeric" })` everywhere. One format only.
- Empty field: show a muted `Add` or an em dash, never the word "Optional" as a value.
- Show variances as math, not prose:

```
Line items   729.97
Subtotal     794.97
Difference    65.00   Jump to line items
```

## 7. Components

### Invoice list
Rows with 1px dividers. Left to right: 6px status dot (only if needs review), vendor + invoice number stacked, amount + date stacked right-aligned. Selected row: 2px left bar in `--text` plus `--muted` background. No outline, no radius.

### Tabs
Text only. Active tab has `--text` colour and a 2px bottom border. Counts are plain muted numbers beside the label.

### Header (invoice detail)
Vendor name, then one muted line: number, date. Right side: Reject (ghost), Approve (filled, shows `A` shortcut as plain muted text). The status is stated once, here or in the review panel, not both.

### Review panel
Order: the problem first (inline variance math), then fields, then line items. Fields are label/value rows with a 1px divider. Per-field confidence is a tiny dot, not a percentage badge. Clicking a field highlights its source box on the PDF.

### Line items table
Right-aligned numeric columns, sticky header, a sum row at the bottom that turns amber when it does not match the document subtotal.

### Buttons
- Primary: filled `--btn-bg`, one per screen.
- Secondary: transparent, 1px `--border-strong`.
- Ghost: text only, underline on hover.
- Focus: 2px outline, 2px offset, `--text`. Never remove focus rings.

## 8. Interaction

- Keyboard: `A` approve, `R` reject, `J`/`K` next/previous in the review queue, `/` focus search, `Esc` clear/close.
- "1 of N" steps through the review queue, not all invoices.
- Transitions: 120ms ease-out for colour and background only. No bounce, no slide-in, no skeleton shimmer longer than the actual load.
- Respect `prefers-reduced-motion`.

## 9. Accessibility floor

- Text contrast at least 4.5:1 (small text), 3:1 (large). Do not use `--text-3` for anything the reviewer must read to make a decision.
- All interactive elements are real `<button>`, `<a>`, `<input>`. No `div onClick`.
- Lists of selectable items use `role="listbox"` and `aria-selected`.
- Status is never colour-only. The dot has a `title` and an `aria-label`.

## 10. Stack conventions

- TypeScript strict. No `any`. Props typed with `type Props = {...}`.
- Styling through CSS variables from this file. No inline hex values.
- Formatters and constants live at module level, never inside components.
- One component per file, named export, file name equals component name.
