---
name: "AI Travel Companion"
description: "Calm, precise airline-operations light theme for an AI travel agent harness where the model proposes and the harness decides."
---

## Overview

**AI Travel Companion** is a calm, precise, airline-operations workspace built to make every AI agent guardrail, policy gate, and verification check transparent to travellers, engineers, and recruiters. The interface treats agent execution like flight dispatch: structured, auditable, and free of ornament.

The visual language is **Minimalist Operational**: crisp white surfaces on an ice-slate canvas (`#F5F8F9`), deep navy ink (`#10212E`), hairline `#DCE5E9` borders, and almost no shadow. Deep teal (`#0B5D6B`) is reserved strictly for primary actions and selected items. Status hues—green (`#1F7A50`), amber (`#A86608`), and red (`#B83A2E`)—are never decorative and are always paired with an icon and a word.

**Strict exclusions:** No purple gradients, no glass or backdrop-blur effects, no robots, no emoji, and no stock photos.

## Colors

Light-theme-only palette anchored on cool slate-white surfaces and deep navy typography. Status colors carry semantic meaning only and always appear alongside an icon and label.

```yaml
colors:
  background: "#F5F8F9"
  surface: "#FFFFFF"
  surface-subtle: "#E9F2F5"
  on-surface: "#10212E"
  on-surface-secondary: "#5A6B78"
  border: "#DCE5E9"
  primary: "#0B5D6B"
  on-primary: "#FFFFFF"
  primary-container: "#D6F6FF"
  on-primary-container: "#00363F"
  primary-tint: "#F8FDFF"
  success: "#1F7A50"
  on-success: "#FFFFFF"
  success-container: "#C0FFD7"
  on-success-container: "#003921"
  success-tint: "#F5FFF5"
  warning: "#A86608"
  on-warning: "#FFFFFF"
  warning-container: "#FFEEE0"
  on-warning-container: "#492900"
  error: "#B83A2E"
  on-error: "#FFFFFF"
  error-container: "#FFEDEA"
  on-error-container: "#690002"
```

## Typography

**Hanken Grotesk** drives all interface labels, headings, and conversational copy with clean geometric clarity. **JetBrains Mono** is used for flight IDs (`F102`), airport codes (`BLR`, `GOI`), times (`14:00-15:15`), booking references (`DEMO-0001`), durations, and harness execution logs, with `tabular-nums` applied to all numeric figures.

```yaml
typography:
  display-lg:
    fontFamily: "Hanken Grotesk"
    fontSize: 40px
    fontWeight: 700
    lineHeight: 46px
    letterSpacing: -0.75px
  display-lg-mobile:
    fontFamily: "Hanken Grotesk"
    fontSize: 30px
    fontWeight: 700
    lineHeight: 36px
    letterSpacing: -0.5px
  headline-lg:
    fontFamily: "Hanken Grotesk"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 30px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Hanken Grotesk"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: -0.1px
  title-sm:
    fontFamily: "Hanken Grotesk"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 20px
  body-md:
    fontFamily: "Hanken Grotesk"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 21px
  body-sm:
    fontFamily: "Hanken Grotesk"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 19px
  label-md:
    fontFamily: "Hanken Grotesk"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
  label-sm:
    fontFamily: "Hanken Grotesk"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
  mono-md:
    fontFamily: "JetBrains Mono"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
  mono-sm:
    fontFamily: "JetBrains Mono"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 16px
```

## Layout & Spacing

Desktop-first `1440px` workspace built on a strict **8px grid**. App screens use a persistent `240px` left navigation sidebar, a fluid center workspace (`flex-1`), and where applicable a `360px` right-hand Harness Activity inspector panel. The landing page omits the sidebar and uses a centered `1200px` max-width editorial container.

```yaml
spacing:
  unit: 8px
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 32px
  2xl: 48px
  sidebar: 240px
  inspector: 360px
```

## Elevation & Depth

Flat, low-contrast structural separation. Surfaces sit on the `#F5F8F9` canvas with `1px solid #DCE5E9` hairline borders and almost no shadow. Selected states use a `1.5px` or `2px` `#0B5D6B` border with a subtle `#F8FDFF` tint rather than drop shadows.

## Shapes

Consistent **10px** corners across cards, boarding-pass flight containers, inputs, and panels. Buttons and status chips use `8px` or `10px` corners; only small inline pills or status dots use `full` radius. Flight cards feature a slim boarding-pass silhouette with a vertical perforated dashed divider (`1px dashed #DCE5E9`) separating flight details from the fare and action column.

```yaml
rounded:
  sm: 6px
  DEFAULT: 10px
  md: 10px
  lg: 12px
  full: 9999px
```

## Motion & Micro-interaction

Crisp, mechanical state feedback with no looping animations or decorative motion.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  panel-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

Direct, factual, operational copy. Headings and buttons use sentence case. Never use buzzwords, exclamation marks, or marketing fluff. All flight IDs, fares, timestamps, and booking references come verbatim from the harness specification (`F102`, `DEMO-0001`, `₹5,000`). Every status badge pairs an icon with a plain-English word (`Grounding check passed`, `Policy: ask`, `Failed check`, `Blocked`).

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
- **Table** → `@components/table.html` — `table-standard`, `table-interactive`, `table-selectable`
