# Commercial edition rights policy

> This document is an engineering/licensing artefact, not legal advice.

## Scope

This document defines the rights boundary that Tavotto Pro, the separately
licensed paid edition, has to respect. It was first written in August 2026,
before any such edition existed; this revision (2026-12-12, for 1.0) records
what now exists and which of the original conditions are met.

## What exists as of 1.0

Tavotto Pro is a paid edition sold by subscription or as a one-time purchase.
It is made of three parts, and only one of them is closed source:

| Part | Where it lives | Licence |
|---|---|---|
| **Licence and activation** — activation codes, the signed licence token, the daily refresh, the feature checks (`license.has`) | This repository (`src/tavotto/engine/license.py`, [ADR 0193](../adr/0193-paid-edition-license.md), [ADR 0230](../adr/0230-pro-perpetual-license.md)) | AGPL-3.0-only |
| **The host for Pro components** — download, signature check, install, start/stop, fallback, and the public stdin/stdout protocol ([ADR 0198](../adr/0198-closed-source-pro-extension.md)) | This repository (`src/tavotto/engine/prohost.py`, `proinstall.py`; an open example extension under `tests/fixtures/pro_echo/`) | AGPL-3.0-only |
| **Pro components** — the computations behind Pro features such as one-click layout | Private repository `Tavotto/pro`, shipped as signed, separately downloaded executables | Proprietary |

The hosted AI service offered with Pro (Tavotto Agent) runs on servers and is
not distributed software; it is outside this document.

The boundary that makes this arrangement possible, as decided in ADR 0198:

- **Closed code runs only as a separate process.** No process of the AGPL
  program imports or `dlopen`s it, and no closed JavaScript or WebAssembly is
  loaded into the app's web view. The two sides talk only through the public
  protocol, in JSON lines.
- **Pro components return data, never control.** They receive numbers and
  structures (no scripts, data files, paths or figure text) and return edits in
  the same document format that manual editing writes. They make no network
  requests.
- **Pro results are ordinary document data.** A project edited with Pro opens,
  edits, undoes and exports the same without a licence or without the
  components installed.
- **Features already released free stay free** ([ADR 0193](../adr/0193-paid-edition-license.md) §1,
  and the public promise on the website). Pro only charges for new capabilities.

## Status of the original conditions

The August verdict was **`READY_WITH_BLOCKERS`**. Item by item:

| # | Original blocker | Status at 1.0 |
|---|---|---|
| 1 | **PyMuPDF** (AGPL / Artifex commercial) in the runtime closure | **Resolved 2026-09-22** ([ADR 0072](../adr/0072-default-render-backend-cutover-and-pymupdf-retirement.md)): replaced by RenderCore; `scripts/ci/retirement_scan.py` keeps it out. |
| 2 | Rights holder not configured | **Resolved 2026-08-28**: Jiaqi Wan, a natural person, under Hong Kong SAR law. |
| 3 | No signature provider connected | **Resolved**: online signing is live at [cla.tavotto.com](https://cla.tavotto.com) ([ADR 0172](../adr/0172-cla-live-eligibility.md)), and `cla-check` runs on every PR and merge group. |
| 4 | Distributed artefacts carry no notices ([#182](https://github.com/Tavotto/Tavotto/issues/182)) | **Resolved for 1.0**: every desktop installer ships `THIRD_PARTY_NOTICES.txt`, generated from the package managers' own metadata, and CI fails if a GPL / AGPL / LGPL component appears outside the reviewed list (`scripts/ci/third_party_notices.py`). |
| 5 | Two AI-suggested (Copilot Autofix) edits unreviewed | **Open.** Seven lines in one file; bounded and trivially reimplementable. |
| 6 | Rights-holder encumbrance unverified | **Open.** Only the rights holder can answer. |

## Principles for Tavotto Pro

These are binding constraints on how Pro may be assembled, not aspirations.
They were written before Pro existed and apply to it unchanged.

### 1. Only include code Tavotto has the rights to relicense

A proprietary edition may include:

- **Tavotto-owned code** — copyright held by the rights holder; and
- **Contributions carrying sufficient commercial relicensing rights** — that is,
  contributions covered by a signed CLA at a non-draft version, recorded in
  the ledger with the version and hash signed.

Nothing else. In particular, a contribution merged under AGPL-3.0-only without a
CLA grant is **not** eligible, however small, however long ago, and however
convenient.

### 2. Every third-party dependency must independently pass a commercial audit

The CLA has no effect on third-party components. A dependency that is fine in
the AGPL edition is not thereby fine in a proprietary one — PyMuPDF is exactly
that case. Each must be re-examined against the terms of the proprietary
distribution, not inherited from the community build.

### 3. The AGPL community history stays AGPL

Everything released under AGPL-3.0-only remains available under AGPL-3.0-only.
A commercial edition is an *addition*, never a withdrawal. Published releases
are not relicensed, taken down, or retroactively restricted.

This is also a CLA obligation, not merely a promise: Section 2.3 binds Tavotto
to keep licensing each contribution under the licence in force on its submission
date.

### 4. A proprietary branch must never silently absorb a contribution lacking the required rights

The failure mode is a merge that nobody examines: an AGPL-only contribution
flows from community into proprietary because the branches are routinely synced.
The defence is that eligibility is a **recorded property of each contribution**,
established at merge time by the CLA gate — not a judgement someone makes months
later while resolving a conflict.

Tavotto Pro does not work this way: it is not a branch of this repository. The
private repository is separate, nothing is synced or copied into it from here
(principle 8), and the AGPL program and the Pro components meet only through the
public protocol. If that arrangement ever changes so that code flows from this
repository into a closed one, the enforcement mechanism must be built *before*
the first sync, not after.

### 5. `community-only` must be a supported outcome

Some contribution will eventually arrive that Tavotto wants but cannot
relicense: a contributor declines the CLA, or code arrives under a
copyleft-compatible-but-not-relicensable licence.

The system must allow marking it **`community-only`** — merged into the AGPL
edition and excluded from any separately licensed one unless and until the
necessary rights are obtained. It must never be forced into Pro, and it must
never be rejected merely because the label is inconvenient.

Under current policy every external PR requires a CLA, so this should be rare.
"Rare" is not "impossible", and a policy with no path for it will be quietly
violated the first time it happens.

### 6. A change of rights holder is itself a rights event

If the CLA is accepted by an individual and Tavotto's IP later moves to a
company, the rights received under signed CLAs must be transferred explicitly
along with copyright, trademarks, commercial licensing rights and any patent
rights — Section 6.3 of both agreements requires an assignee to agree in writing
to abide by them. A proprietary edition assembled *after* such a transfer but
*without* it having been done properly would rest on rights the new entity does
not hold. This repository does not draft that assignment; it has to be
handled at the time. See
[CLA_VERSIONING.md](CLA_VERSIONING.md#rights-transfer-if-the-holder-ever-changes).

### 7. No trademark rights travel with the code

An AGPL copyright licence is not a trademark licence. A proprietary edition and
its naming are governed by [`TRADEMARKS.md`](../../TRADEMARKS.md) independently.

### 8. Closed code is written only by the rights holder

The private repository contains only code whose copyright the rights holder owns
(ADR 0198 §2). Code written by anyone else is not copied from this repository
into it, whatever its size; shared logic goes through the public protocol
instead. Its third-party dependencies are limited to licences that allow
closed-source distribution, and the private repository's CI checks this.

## What remains open

1. The Copilot Autofix edits and the rights-holder encumbrance question
   (items 5 and 6 above).
2. A re-baseline of
   [COMMERCIALIZATION_DEPENDENCY_AUDIT.md](COMMERCIALIZATION_DEPENDENCY_AUDIT.md)
   against the dependency set that 1.0 ships, including the private
   repository's own dependencies.
