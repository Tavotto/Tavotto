# docs/legal/

> These documents are engineering/licensing artefacts, not legal advice. Final
> commercial licensing and trademark decisions should be reviewed by qualified
> counsel.

## Four different questions

They get confused with each other constantly. They are not the same question and
they do not have the same answer.

```
LICENSE              →  what USERS may do with Tavotto
                        AGPL-3.0-only. Unchanged.

CLA                  →  what CONTRIBUTORS grant to Tavotto
                        You keep your copyright. Tavotto gets a broad licence.

TRADEMARKS           →  who may use the NAME and LOGO
                        Separate from copyright. The AGPL does not cover it.

Dependency audit     →  what THIRD-PARTY code permits
                        Not affected by the CLA. Not Tavotto's to relicense.
```

The mistake worth naming: **"we own the code, so we can license it however we
like."** That holds for layer 1 only. A contribution someone else wrote is
layer 2 (the CLA governs it), and Flask, React and pikepdf are layer 3 (nothing
Tavotto signs changes their terms).

## The documents

| File | Answers |
|---|---|
| [LICENSING.md](LICENSING.md) | How the three layers fit together. **Start here.** |
| [CLA_INDIVIDUAL.md](CLA_INDIVIDUAL.md) | The individual contributor agreement. Harmony 1.0, CLA form, Option Five. |
| [CLA_CORPORATE.md](CLA_CORPORATE.md) | The entity agreement, for employer-owned work. |
| [CLA_VERSIONING.md](CLA_VERSIONING.md) | How a signature stays bound to the exact text signed. |
| [CLA_AUTOMATION_SETUP.md](CLA_AUTOMATION_SETUP.md) | How the CI check works, its security model, and the manual steps left. |
| [IP_PROVENANCE.md](IP_PROVENANCE.md) | Who actually wrote what is in this repository. The audit. |
| [COMMERCIALIZATION_DEPENDENCY_AUDIT.md](COMMERCIALIZATION_DEPENDENCY_AUDIT.md) | Every distributed third-party component, classified GREEN / REVIEW / BLOCKER. |
| [COMMERCIAL_EDITION_RIGHTS_POLICY.md](COMMERCIAL_EDITION_RIGHTS_POLICY.md) | What Tavotto Pro consists of, the rules it must obey, and which legal items are still open. |
| [TRADEMARK_REGISTRATION_READINESS.md](TRADEMARK_REGISTRATION_READINESS.md) | Evidence that exists if a filing is ever pursued. |

Also: [`LICENSE`](../../LICENSE), [`TRADEMARKS.md`](../../TRADEMARKS.md) and
[`CONTRIBUTING.md`](../../CONTRIBUTING.md) at the repository root.

## Current state, in one table

| | |
|---|---|
| Community licence | **AGPL-3.0-only**, unchanged, and staying that way |
| Rights baseline | At the audited baseline: **422/423** commits reachable from that baseline come from one rights holder; **no external human contribution**; no third-party source copied in |
| CLA model | Contributor **keeps copyright**; Tavotto gets a sublicensable licence + the right to offer separately licensed editions |
| Rights holder | **Jiaqi Wan**, a natural person, under **Hong Kong SAR** law, contactable at <support@tavotto.com>. No company involved; none was required. |
| CLA status | **`1.0` — final and signable.** Online signing is live at [https://cla.tavotto.com](https://cla.tavotto.com) (`tavotto-cla-v1`, [ADR 0172](../adr/0172-cla-live-eligibility.md)); Individual CLA signatures take effect once countersigned by the rights holder. Corporate CLAs are handled manually. |
| Signature authority | **The signing service ([https://cla.tavotto.com](https://cla.tavotto.com)).** The repository stores no signer data. The exemption list in [`.github/cla-policy.json`](../../.github/cla-policy.json) (by immutable GitHub account ID) covers only the rights holder, two bots (Dependabot, GitHub Actions), and prior countersigned paper agreements ([ADR 0183](../adr/0183-cla-paper-signatures-as-exemptions.md), `countersigned_paper`); no new paper agreements are added. |
| CI enforcement | **Live.** `cla-check` queries the signing service on every PR and merge group, and feeds the existing `CI fast gate` without adding a new required check. Fails closed if the service is unreachable; reads policy and agreement texts from the default branch. |
| Trademark | **Tavotto™**, unregistered. ® is not used and CI fails if it appears |
| Tavotto Pro | **Live since 1.0.** Licence handling and the component host are AGPL in this repository; the Pro components are closed source in a private repository and run only as separate processes ([ADR 0198](../adr/0198-closed-source-pro-extension.md)). The original dependency blocker (PyMuPDF) left the closure on 2026-09-22. Open items are listed in [COMMERCIAL_EDITION_RIGHTS_POLICY.md](COMMERCIAL_EDITION_RIGHTS_POLICY.md#what-remains-open). |

## The two things a maintainer should not get wrong

**A DCO is not a CLA.** A Developer Certificate of Origin certifies that the
signer had the right to submit the code under the project's existing licence.
It grants no copyright, conveys no relicensing rights, and cannot support a
separately licensed edition. Tavotto has never operated a DCO. The single
`Signed-off-by` trailer in the history is Dependabot's own convention, not
evidence of one.

**The CLA does not launder dependencies.** However complete Tavotto's rights
over its own code become, pikepdf is still MPL-2.0 and React is still MIT (and
PyMuPDF, now retired from the closure, was still AGPL/commercial). A proprietary
build must pass a fresh third-party audit regardless.
