# Telemetry event contract (schema_version 1)

Authoritative tables:

* client — [`src/tavotto/engine/telemetry.py`](../../src/tavotto/engine/telemetry.py) (`EVENTS`, `AUTO_PROPS`)
* proxy — [`services/telemetry_proxy/tavotto_telemetry_proxy/contract.py`](../../services/telemetry_proxy/tavotto_telemetry_proxy/contract.py)

The two tables are deliberately duplicated and kept in step by
`tests/test_telemetry_proxy.py::test_client_and_proxy_contracts_match`. A schema
compiler would remove ~40 lines of duplication and add a mechanism nobody reads;
a drift test costs one function. **If you change one side, change the other.**

Dashboard, alert and subscription drafts built on this contract (offline; nothing created online):
[`posthog-dashboard.md`](posthog-dashboard.md), [`posthog-manifest.json`](posthog-manifest.json).

## Ground rules

1. **Nothing is sent before explicit consent.** Consent is tri-state
   (`unset` / `enabled` / `disabled`); a missing setting is not consent. While
   consent is unset, no identifier is generated and no request is made.
2. **`TAVOTTO_NO_TELEMETRY=1` wins over everything**, including a saved
   `enabled`, and suppresses the first-run prompt.
3. **Consent is versioned, and the version is enforced.** Stored consent carries
   the `CONSENT_VERSION` it was given for. `enabled()` requires
   `saved_consent_version >= CONSENT_VERSION`; raise the constant and every
   existing consent stops being sufficient *that instant* — no event is sent
   until the user is asked again (`needs_reconsent` drives the prompt).
   Re-consenting **keeps the same `install_id`**: minting a new one would
   fabricate a wave of "new installs" on upgrade day, breaking every retention
   curve. Declining is not stale consent — someone who said no is not asked
   again on the next version bump.
4. **Delivery is best-effort and geographically uneven.** The endpoint is not
   reachable from mainland China, and the client drops events silently rather
   than failing — so mainland installs are *absent* from product metrics, not
   under-counted. Recorded as a known bias in [`yc-metrics.md`](yc-metrics.md);
   the deployment path that would fix it is in
   `services/telemetry_proxy/README.md`.
5. **Only allowlisted events and properties.** Unknown event → dropped by the
   client, rejected with 400 by the proxy. Unknown property → same. Values may
   only be `bool`, a bounded non-negative `int`, a short enum string, a date
   (`YYYY-MM-DD`), or a version string (`[0-9A-Za-z.+_-]{1,32}`). No nested
   objects or arrays exist anywhere in the schema, so user content cannot be
   smuggled through a container.
6. **Track success, not intent.** Events named `*_completed` fire after the work
   succeeded, never when it started.
7. **No autocapture, no session replay, no click tracking, no DOM capture.**

## `anonymous install ID != human identity`

`distinct_id` is a random UUIDv4 generated on the machine the first time
telemetry is enabled. It is not derived from hardware, OS identifiers, hostname,
username, or account. It is a *pseudonym for one installation*:

* the same person on a laptop and a desktop is **two** IDs;
* a reinstall that clears the config directory produces a **new** ID;
* two people sharing one machine account are **one** ID;
* people who never opted in have **no** ID at all and appear nowhere.

So the correct phrase for a count of distinct IDs is **"opted-in anonymous
installs"**, or "observed users" if you say clearly what observed means. It is a
lower bound on real users and is not a headcount. See
[`yc-metrics.md`](yc-metrics.md).

**Say "anonymous" carefully.** The ID is stable across restarts *on purpose* —
without that, D7/D30 retention could not be computed at all. So events from one
installation are linkable to each other over time; they are simply not linkable
to a person, account, network address, or any *specific* device — `platform` and
`arch` are coarse buckets, not machine identifiers. That is **pseudonymous**, not
anonymised in the data-protection sense. In the product UI "anonymous usage
statistics" is the phrase users actually understand, and the honesty is carried
by the sentence next to it, which states that the identifier persists across
restarts. In anything written for investors, a website, or a policy document,
prefer **"opt-in anonymous install telemetry"** or **"pseudonymous,
installation-level"** — and never imply that individual events cannot be
correlated across sessions.

## `download != user`

GitHub asset download counts and PyPI download counts are collected by a
scheduled job, not by the application, and carry the constant distinct ID
`distribution_metrics`. They are never mixed into user cohorts. A download can
be a reinstall, a CI job, a mirror, a curious person who never launched the app.
Call them **distribution downloads**.

## Automatic properties (on every product event)

| Property | Type | Values | Notes |
|---|---|---|---|
| `schema_version` | int | `1` | envelope field; the proxy copies it into the forwarded properties |
| `app_version` | version | e.g. `0.8.0` | `tavotto.__version__` |
| `platform` | enum | `macos` `windows` `linux` `other` | normalized; never `platform.platform()` |
| `arch` | enum | `arm64` `x86_64` `other` | normalized from `platform.machine()` |
| `distribution` | enum | `desktop` `pipx` `pip` `source` `unknown` | reuses `engine/diagnostics.install_kind()`, the single authority — not a second copy of install detection |

Deliberately absent: `platform.platform()`, kernel build, hostname, full Python
executable path, locale, timezone, screen size. Each adds fingerprinting surface
and answers no question we actually have.

## Events

| Event | Captured at | Where | Properties |
|---|---|---|---|
| `telemetry_enabled` | the first time *this* anonymous ID enables telemetry | server (`engine/telemetry.set_consent`) | `source`: `first_run` \| `settings` |
| `app_started` | a real application service is starting | server (`app.main()`, both branches) | `app_mode`: `desktop` \| `browser` |
| `figure_opened` | user enters the in-figure editing workflow for a panel | client (`store/actions.enterElementEdit`) | `asset_kind`: `pdf` \| `raster`; `editable`: bool |
| `figure_edit_completed` | one semantic edit lands in the undo history | client (`store/documentStore.pushHistory`) | `edit_kind`: `text` \| `series` \| `axes` \| `annotation` \| `layout` \| `style` \| `other`; `patch_count`: int ≤ 1000 |
| `canvas_created` | a canvas is successfully created | client (`documentStore.addCanvas` / `duplicateCanvas`) | `creation_kind`: `blank` \| `project` \| `duplicate` |
| `preflight_completed` | preflight finished computing | client (`components/ExportDialog`) for the canvas; server (`codex-plugin/mcp/tavotto_mcp/bridge.run_preflight`) for the Codex MCP tool | `errors`, `warnings`, `not_verifiable`, `suggestions`: int ≤ 1000; `passed`: bool |
| `export_completed` | an export job ended `done` **or** `partial` — i.e. at least one requested image was written (**not** "every requested file"; before 2026-10-15 this row said so wrongly). `pdf` / `png` say which of those two formats were really written | server (`app._export_telemetry`, called from `app.api_export` and the `export.progress` publisher of `app.api_export_start`) | `pdf`, `png`, `with_proof`: bool; `panel_count`: int ≤ 1000 |
| `export_result` | **introduced 2026-10-15 (first release after v0.18.0)**. An *accepted* export job reached its terminal state — exactly one per job, from `exportjob._emit` via `ExportJob.on_terminal`, so sync / background / early-exit failures / user cancel all share one origin. Not sent: requests rejected before acceptance (HTTP 4xx), `overwrite=ask` name conflicts (`conflict`: nothing was done; the resubmit is the attempt) | server (`app._export_result_telemetry` → `engine/exporttelemetry.properties`) | `outcome`: `done` \| `partial` \| `failed` \| `cancelled`; `scope`: `canvas` \| `original`; `pdf`, `png`, `eps`, `tiff`, `svg`, `with_report`: bool — what was **requested**; `delivered`: int ≤ 8 — image files actually written; `stage` (not on `done`): `prepare` \| `source` \| `compile` \| `compose` \| `raster` \| `inspect` \| `publish` \| `report` — where it failed or stopped; `error_class` (`failed` / `partial` only): `request` \| `environment` \| `backend` \| `artifact_rejected` \| `source_changed` \| `report` \| `other` — a coarse fold of the error code, never the code text or exception |
| `ai_assistant_invoked` | `engine_ai.run()` returned a session | server (`app.api_ai_run`) | `agent`: `codex` \| `claude` \| `other` |
| `mcp_tool_call` | **introduced 2026-10-18 (consent version 3, ADR 0134 §MCP)**. One `tools/call` handled by the Tavotto MCP server (Codex plugin and the other hosts share it). Duration covers the tool only, not the workspace-approval prompt before it. Calls the embedded canvas makes on the user's behalf (`origin="canvas"`) are **not** counted — the canvas emits no telemetry. Arguments and results are **never** sent | MCP server process (`tavotto_mcp/server.py` `_call_tool_counted` → `usage.properties` → `bridge.note_tool_call`) | `tool`: one of the ten `tavotto_*` tool names \| `other`; `outcome`: `ok` \| `tool_error` \| `protocol_error` \| `internal_error`; `error_class`: `none` \| `workspace` \| `needs_input` \| `request` \| `environment` \| `render` \| `other` — a coarse fold of the plugin's stable error code, never the code text; `duration_bucket`: `lt_1s` \| `1_5s` \| `5_30s` \| `30_120s` \| `gt_120s`; `host`: `codex` \| `claude` \| `other` (from the MCP `clientInfo.name`, which itself is not sent); `elided`: bool — the result was trimmed to the host's size budget |
| `ai_fix_session` | **introduced with consent version 5 (ADR 0221 revision §13-7)**. A built-in AI repair session settled (fixed / not fixed / failed / cancelled / handed to convert) — exactly one per session, from `fixsession._settle` → `fixsession._emit_telemetry`. Only closed lists and bounded counts; no file name, path, script, error text, model/user text, model name, address or session id | server (`engine/fixsession._settle` → `engine/fixsession._emit_telemetry`) | `outcome`: `fixed` \| `not_fixed` \| `failed` \| `cancelled` \| `convert`; `reason`: the stable finish code (`none` \| `max_turns` \| `budget` \| `tool_error_loop` \| … \| `other`); `steps`: int ≤ 1000; `loop_nudged`: bool (false until the §13-3 nudge exists); `problem_shape`: the failure shape the session started from (`hints` shape codes \| `none` \| `other`); `fix_kind`: the tool whose change took effect last when fixed (`write_launcher` \| `set_run_arguments` \| `install_packages` \| … \| `none` \| `other`); `attempts`, `rollbacks`: int ≤ 1000; `package` / `package_version`: the first package the AI tried to install or pin, **only** if it is in the shipped public-package list (`depresolve` curated map, 107 names; hyphens in enum values become underscores, e.g. `scikit_learn`; vendor ids likewise), else `other` with no version (version only for an exact `==` pin of a plain PEP 440 shape); `provider`: an `ai_catalog` vendor id \| `custom` (an address the user typed) \| `cli_codex` \| `cli_claude` \| `other`; flattened bounded counts: `calls_<tool>` / `fails_<tool>` (tool names = `fixtools.REGISTRY`), `code_<code>` (stable result codes, `ok` = success, anything outside the list = `other`), `last_error_tool`, `last_error_code`. Lists live in `engine/fixtelemetry.py` and are checked against the registry / code literals / catalog by `tests/test_fixtelemetry.py` |
| `data_figure_result` | **introduced with consent version 6 (ADR 0231 phase 3)**. One data-to-figure attempt reached an end state — from exactly three server exits: (A) an adoption commit finished (a replayed `deduped` request sends nothing), (B) an AI table-preparation session first landed on `failed` / `cancelled`, (C) the first time, per process, a given table was found undrawable (`ask` / `candidates` are not end states and send nothing). Independent of the `ai.data_figure.feedback` switch (that only governs the diagnostics-bundle section); never sent from the onboarding stage copy. There is deliberately no `data_figure_started` (no attempt id to join on). Only closed lists, bands and bounded counts; no file name, path, sheet name, column name, cell value, user/AI text, script, error text, session id, prompt or model name | server (`engine/ai_data_service.commit` — shared by the data page, the Codex plugin tools and the built-in assistant since ADR 0236 —, `engine/ai_data_prepare_session._finish_round`, `engine/ai_data_propose._note_feedback` → `engine/datafigsettle`) | `outcome`: `drawn` \| `mismatch` (drawn but the data check disagrees) \| `not_drawn` (commit did not land) \| `prepare_failed` \| `prepare_cancelled` \| `nothing`; `data_check`: `verified` \| `unverifiable` \| `mismatch` \| `unknown` \| `none` (B and not-landed); `reason`: `none` \| `other` \| a stable code from the closed list in `engine/datafigtelemetry.py` (commit failure codes, AI-preparation reasons, the undrawable reasons); `source`: `direct` \| `prepared`; `file_kind`: `csv` \| `tsv` \| `text` \| `xvg` \| `jsonl` \| `xlsx` \| `sniffed` \| `other` \| `none` (a category, never the raw suffix); `size_bucket` / `rows_bucket` / `cols_bucket`: bands (`none` when no table summary exists, e.g. B); `family`: the 12 figure families \| `none` \| `other`; `mark`: the 18 marks (the first main layer) \| `none` \| `other`; `candidates`, `chosen_rank`: int ≤ 50; `merged`, `large`: bool; `rounds`: int ≤ 20 (AI-preparation rounds used, 0 for direct). Lists are derived from / checked against the source constants by `tests/test_datafigtelemetry.py` |
| `pro_feature_result` | **introduced with consent version 7 (2026-12-11; the only change in 7)**. A run of a paid feature reached its end — exactly one per run, recorded at the view boundary of the `/api/pro/…/plan` routes by the `_pro_recorded` decorator in `app.py` (vocabulary and pure functions in `engine/protelemetry.py`), which reads only `ok` and `code` of the response (so every exit of the route is covered, including ones added later). **Not a run, not recorded:** `not_licensed` (whether the route gate or the engine raised it), a request rejected with 4xx before it started, `HTTPException`. An uncaught exception is recorded as `failed` / `other` and re-raised. Not sent without consent / on a stale consent version / with the hard switch / from the onboarding stage copy (the attributes are not even computed). Recording never raises and never changes the response. Only closed lists and bounded counts; no file name, path, figure text, data, figure / canvas / panel id, error text or package name. **Consent version 9 (2026-12-22) adds three features recorded by `engine/prousage.py`** (no new fields; a failure reason is always `other`): `change_plan_revise` when an annotation revision settles (`changeplan.finish`; a superseded generation hands the record to its successor, an abandoned one is not recorded, “continue” is free and not recorded); `mechanism_diagram` when a plan containing a paid `glyph` / `graph` item succeeds (desktop vector-edit thread, or `vectoredit.commit` after writing for MCP) — **successes only**, so it has no failure rate; `review_share` when a **new** review link sent with the Pro allowance pass settles (updates, cancellations and links on the free allowance are not recorded). Not covered (no run end): `/api/pro/submission-check/export/start`, `/folder`, `/report` | server (`app._pro_recorded` on `app.api_pro_quick_layout_plan` and `app.api_pro_submission_check_plan`) | `feature`: `quick_layout_multi` \| `quick_layout_figure` (quick layout inside one figure) \| `submission_check` \| (consent version 9) `change_plan_revise` \| `mechanism_diagram` \| `review_share`; `outcome`: `done` \| `failed`; `reason`: `none` \| `other` \| `figure_obstacle` \| `invalid_plan` \| `journal_unknown` \| `not_converged` \| `page_too_small` \| `pro_outdated` \| `render_failed` \| `too_few` \| `unavailable` (a code outside the list is `other`, never raw text); `figures`: int ≤ 100; `elapsed_bucket`: `lt_1s` \| `1_5s` \| `5_30s` \| `30_120s` \| `gt_120s`; `unmet_edge`, `unmet_page_edge`, `unmet_gap`, `unmet_overlap`, `unmet_label_overlap`, `unmet_align`, `unmet_scale`, `unmet_other`: bool — only on `reason = not_converged`, which metric classes failed (`unmet_other` = a figure-mode-only metric: `width`, `obstacle`, `inset_edge`, `inset_overlap`, `label_offset`); all `false` otherwise. Lists are checked against the source by `tests/test_protelemetry.py` |
| `script_run_result` | **introduced with consent version 8 (2026-12-14; the only change in 8; baseline for ADR 0239)**. A script run the user started reached its end — exactly one per run (one run = every attempt from the user's click until the last one settles, including a silent safe→native fallback and a user-confirmed one), sent from the single place where the last attempt of a run settles: `prepsession.SessionService._done_callback` → `_run_ended` (vocabulary and pure functions in `engine/runtelemetry.py`; the worker child process knows nothing about it). **End states only:** `succeeded` / `failed` / `cancelled`. A run waiting on the user (the browser failure card offering “allow and run”) sends nothing yet: when the user confirms, the record goes out when the confirmed attempt settles; if nobody answers, the failed end state is sent when the next run of the same session starts. A result that needs user input is not an end. Report polling never sends. Not sent without consent / on a stale consent version / with the hard switch / from the onboarding stage copy (the attributes are not even computed). Recording never raises. Only closed lists, bounded counts and booleans; no file name, path, script or data content, error text, operation name, session or attempt id. Not covered: runs that never reach the preparation session (`tavotto run` CLI, the MCP / agent run paths, the legacy `/api/engine/preparation` endpoint) | server (`engine/prepsession.SessionService._run_ended` / `_flush_pending_run` → `_emit_run`) | `outcome`: `succeeded` \| `failed` \| `cancelled`; `executions`: int ≤ 20 (real executions in the run; at most 3 today); `native_runs`: int ≤ 20 (how many of them ran as-is / native); `fell_back`: bool (some attempt's change-set contains the execution profile, i.e. safe→native); `asked_user`: bool (the failure card asked the user to confirm); `code`: `none` \| `other` \| a stable failure code from the closed list in `engine/runtelemetry.py` (the last attempt's code); `declined`: `none` \| `other` \| why a possible fallback did not happen (`execpolicy.REASONS`, e.g. `not_desktop_initiated`); `app_mode`: `desktop` (started from the desktop window) \| `browser` (browser tab / API client); `elapsed_bucket`: `lt_1s` \| `1_5s` \| `5_30s` \| `30_120s` \| `gt_120s` (first claim to end state); `blocked_savefig` / `blocked_write` / `blocked_delete` / `blocked_rename` / `blocked_probe` (stat / exists / getsize-style probes) / `blocked_listdir` / `blocked_other`: bool each — which kind of file operation the safe run blocked, from the failed attempt's `failure_fidelity` (`blocked` / `intercepted` kinds and `signals` vias; delete and delete_dir fold into delete) |
| `update_completed` | an update finished installing | server (`engine/updater.apply_upgrade`) for pip/pipx; client (`store/updateStore.installDesktop`) for the desktop shell | `update_kind`: `desktop` \| `pip` \| `pipx`; `target_version`: version (omitted when unknown) |
| `project_refresh_completed` | the unified project refresh **succeeded** (`app.refresh_project`, the single funnel for manual / watcher / Codex / AI) | server | `source`: `watcher` \| `manual` \| `codex` \| `ai` (refreshes caused by probe, manual registration or opening a project are **not** captured); `changed_bucket`: `none` \| `one` \| `few` (2–5) \| `many` (6+) — script + asset change count, bucketed |
| `project_readiness_opened` | the readiness center is opened from a named entry point and the report has arrived | client (`store/projectReadinessStore.openCenter`) | `source`: `banner` \| `panel` \| `quickedit` \| `palette`; `status_bucket`: `all_editable` \| `mixed` \| `layout_only` (a project with zero figures sends nothing) |
| `tutorial_started` | the getting-started guide actually starts (ADR 0229): opened from an entry point when not already in progress, or — when it appeared on its own — the first "Continue" (resuming is not a start) | client (`lib/onboarding/tutorial.runTutorialEntry` / `storyStationDone`) | `source`: `picker` \| `help` \| `settings` \| `palette` \| `canvas` (the proxy also still accepts `replay` from released clients — the old tutorial's "watch again", removed by ADR 0229; current clients never send it); `tutorial_version`: int ≤ 1000 (`ONBOARDING_FLOW_VERSION`) |
| `tutorial_step_completed` | the user left a station of the getting-started guide with its main "Continue" button (ADR 0229), at most once per station per run; reaching the finish page sends `done`. Skipping the refine step, going back and skipping the whole guide send nothing | client (`lib/onboarding/tutorial.storyStationDone` / `finishStory`) | `step_id`: one of the ids in `web/src/lib/onboarding/stepIds.ts` — the station names `data` \| `script` \| `figure` \| `open` \| `refine` \| `assistant` \| `export` and `done` (`tests/test_telemetry_integrations.py` keeps the client enum in step with that file). The proxy additionally still accepts the legacy values `welcome`, the eight flow-v2 coachmark ids and the three flow-v3/v4 ids `demo_import` \| `demo_move_legend` \| `demo_change_title` (receive-only, listed in the proxy contract's `LEGACY_ENUM_VALUES`): released clients still send them with `tutorial_version` 1–4; `tutorial_version` |
| `tutorial_completed` | the main button on the guide's finish page (the real first step, or "Back to <project>") | client (`lib/onboarding/tutorial.finishStory`) | `tutorial_version` |
| `context_bar_multi_used` | a multi-selection context-bar action succeeded (the same action from the inspector or the palette is not counted) | client (`lib/activityTelemetry`, the only activity-signal → telemetry mapping) | `action_id`: `align_left` \| `align_center` \| `align_right` \| `align_top` \| `align_middle` \| `align_bottom` \| `distribute_h` \| `distribute_v` \| `same_width` \| `same_height` \| `group` \| `ungroup` \| `more`; `selection_size_bucket`: `2` \| `3_5` \| `6_plus` |
| `document_saved` | a document write to disk finished | client (`store/documentStore.scheduleDiskWrite`) | `trigger`: `manual` \| `autosave`; `outcome`: `ok` \| `conflict` \| `failed` |
| `recovery_action` | the user decided on the crash-recovery banner | client (`documentStore.recoverLocalCopy` / `discardLocalCopy`) | `action`: `restore` \| `keep_main` |
| `package_action` | a managed-environment package job reached a terminal state | server (`app.api_packages_run` progress hook) | `action`: `install` \| `update` \| `remove`; `outcome`: `ok` \| `failed` \| `cancelled`. **No package name** — it could reveal a private project's dependencies |

The nine events in the second half were added in **`CONSENT_VERSION` 2** (2026-09-02).
Consent stored for version 1 stopped being sufficient the moment that constant was
raised; those installs are asked again and keep their `install_id`.

### `CONSENT_VERSION` 3 (2026-10-16, ADR 0134)

One bump covers three new collection scopes:

1. the `export_result` event (table above);
2. the **optional error summary** on a diagnostics report the user explicitly sends
   (`engine/diagsummary.py` → `POST /v1/reports/init` `error_summary`). It is **not** a
   telemetry event and never goes through the proxy: it is a consent snapshot
   (`telemetry_consent`, `no_telemetry_env`, `scope_version`, `purposes`) plus one fact
   (internal component / operation / stable error code). No `install_id`, no timestamps.
3. the `mcp_tool_call` event (table above). The MCP server reads the same saved consent as the
   desktop app and has no consent prompt of its own: plugin-only users who never answered the
   desktop prompt are `unset` and send nothing. On exit it waits at most 1.5 s for the queue
   to drain, then drops whatever is left.

Consent stored for version 2 stopped being sufficient the moment the constant was raised:
no event of any kind (including `export_result`) is sent until the user is asked again;
re-consent keeps the `install_id`; users who declined are not asked again and stay
silent. `export_result` rows exist only from the first release that carries version 3,
and only for installs that re-consented, so its counts are not comparable with
`export_completed` over the same period.

### Explicitly forbidden on every event

file names · stems · script names · paths · project or canvas names · document
titles · gids · element labels · axis labels · legend text · any figure text ·
data values · prompts · AI output · diffs · session IDs · export directories ·
exported file names · release notes · exception text · stack traces · IP ·
user agent · hostname · username · e-mail · locale · **package names · package
logs · private index URLs · tutorial project / document ids · panel ids · exact
project size**.

None of these appear as an allowlisted property name, which is why they cannot
be sent — not because callers remember not to. Regression tests:
`tests/test_telemetry_api.py` (an AI request full of secret-looking text) and
`tests/test_export_endpoint.py` (a stem with confidential-looking words).

## Instrumentation-boundary notes

**Why export and AI are captured server-side.** The frontend knows when the user
*clicked*; the backend knows when the work *succeeded*. `export_completed` fires
after the job ended `done` or `partial` (some requested file is on disk); a
failed or cancelled export produces no `export_completed`. Since 2026-10-15 those
outcomes are visible through `export_result` instead.

**`export_result` vs `export_completed`.** `export_completed` is unchanged and must
not be back-filled into `export_result`: events before the introduction date have no
terminal-state counterpart, and the two are not joinable per attempt (there is no
shared attempt id on purpose — the id would be a durable correlation key). Read them
as two distributions: `export_result` outcome mix = "of the terminal events we
received, how many were done / partial / failed / cancelled". It is **not** a crash
rate: lost events (offline, sidecar down), still-running jobs and opt-out are all
invisible. No `export_started` exists: an acceptance-count denominator would need an
idempotent attempt id and would invite exactly the unjoinable start-vs-result
comparison warned about above. Same for
`ai_assistant_invoked`, which fires only after `engine_ai.run()` hands back a
session.

**Why `figure_edit_completed` is one call site.** It sits in
`documentStore.pushHistory`, the single funnel that both `commit()` and
`endTxn()` pass through. One drag = one transaction = one history entry = **one
event**, not 120 `pointermove` frames. Any new editing action is covered
automatically. The fake-realtime preview plane never touches it (it does not
commit), which is exactly right: a preview is not an edit.

**Why `edit_kind` is coarse.** It is derived from the history label's *key* — a
stable identifier developers write in source — through a closed lookup table in
`web/src/lib/telemetry.ts`, defaulting to `other`. The label *text* is never
used: it is translated and interpolated with the user's own file and property
names. The known coarseness: `setProp` / `clearProp` are the generic entry points
for every in-figure element property, so font size, colour, tick config and
visibility all land in `style`. Splitting them further would require putting
matplotlib property names into the payload, which is exactly what the allowlist
exists to prevent. `series` is currently reachable only in principle; no label
maps to it yet, and that is recorded here rather than faked.

**Why `preflight_completed` has two capture points.** Tavotto has two preflight
evaluators by design (CLAUDE.md): the TypeScript one drives the canvas and the
export dialog, the Python one drives the Codex MCP tools, and Flask has no
preflight endpoint at all. Each is instrumented at its own completion boundary —
the canvas one fires once per export-dialog open, when the memoized result is
available (not on every profile change inside the dialog); the MCP one fires
inside `run_preflight` after `summarize()`. They cover disjoint user flows, so
this is coverage rather than double counting. Both send the same four counts and
nothing else.

**Why the activity bus is not forwarded wholesale.** `web/src/lib/activity.ts`
carries eighteen local signals for onboarding; exactly one mapping
(`lib/activityTelemetry.ts`) turns three of them (`selection.aligned` /
`selection.grouped` / `selection.ungrouped`) into `context_bar_multi_used`, and only
when the action was started from the floating context bar. The other fifteen kinds
are tested one by one to map to nothing. Direction is one-way: activity → telemetry
(behind consent and the server allowlist); telemetry never drives the UI.

**Why `project_refresh_completed` is server-side and skips some reasons.** All four
refresh paths (manual button, watcher, Codex MCP tool, built-in assistant) end in
`app.refresh_project`, so one capture point covers them and a failed refresh produces
nothing. Refreshes that are side effects of another action (probe success, manual
registration, opening a project) are not user "refreshes" and are not counted.

**Why tutorial events carry only ids and a version.** The tutorial's project id,
document id and hint bookkeeping stay on the machine; `step_id` is a developer-written
closed set and `tutorial_version` says which flow the id belongs to.

**Why the embedded Codex canvas sends nothing.** The MCP widget bundles the same
frontend code, but nothing calls `setTelemetryEnabled` there, so
`captureTelemetry` is a no-op. The widget has no sidecar session and no consent
context of its own; inheriting one would be a surprise. Recorded here so it is a
decision rather than an accident.

## Distribution metrics (proxy-only, bearer-authenticated)

Sent by `scripts/collect_distribution_metrics.py` from a scheduled GitHub
Actions job. `distinct_id` is the constant `distribution_metrics`, and these
events always set `$process_person_profile: false` so they never create a person.

| Event | Properties |
|---|---|
| `github_release_asset_snapshot` | `release_id`, `release_tag`, `asset_id`, `asset_role` (`installer` \| `updater` \| `update_check` \| `wheel` \| `sdist` \| `plugin` \| `plugin_manifest` \| `checksum` \| `other`), `platform` (`macos` \| `windows` \| `linux` \| `any` \| `other`), `download_count_total`, `observed_date`, `snapshot_key` |
| `pypi_daily_downloads` | `date`, `downloads`, `category` (`without_mirrors`), `snapshot_key` |
| `github_repo_snapshot` | `stars`, `forks`, `observed_date`, `snapshot_key` |

`download_count_total` is GitHub's **cumulative** counter, so every row is a
snapshot; period downloads are a difference between snapshots. `asset_id` — not
the filename — is the asset identity, so history survives an asset being deleted
and re-uploaded.

**Three of these roles are polls, not downloads.** `update_check`
(`latest.json`) and `plugin_manifest` (`codex-plugin.json`) are fetched by the
updater and the plugin host on a schedule; a machine that never upgrades still
contributes one every time. `updater` (`Tavotto.app.tar.gz`, `*-setup.nsis.zip`)
is a real transfer but the auto-updater starts it, not a person. Measured on
2026-08-27: `codex-plugin.json` was **3382 of 3387** requests in the old combined
`plugin` role, and `latest.json` **44 of 66** in the old combined `updater` role.
Folding either back in overstates adoption by orders of magnitude, so
[`yc-dashboard.json`](yc-dashboard.json) puts them in a separate
*Infrastructure / Automated Traffic* section and forbids summing them into
Downloads, Users, or Installs.

**Rows written before 2026-08-27 carry the old roles** and are not
retroactively reclassified. `asset_role` is a label on a row; the asset's
identity is `asset_id`. Resolve each `asset_id`'s role from its most recent
snapshot and aggregate over all of its rows — filtering rows by `asset_role`
first splits a reclassified asset in two, and a date filter makes it worse, not
better. See `role_resolution` in [`yc-dashboard.json`](yc-dashboard.json).

## Deduplication

Every forwarded event carries a `uuid`. For distribution snapshots it is
`uuid5(namespace, snapshot_key)`, so re-running the collector produces the same
event UUID. **PostHog's public documentation does not guarantee idempotent
deduplication on that field**, so do not rely on it: every snapshot also carries
a stable `snapshot_key`, and the dashboard queries in
[`yc-dashboard.json`](yc-dashboard.json) deduplicate on it explicitly. Product
events use a random UUID per event and are not deduplicated.

## Person profiles

Product events are forwarded with person profiles left on (PostHog's default),
because the analysis unit *is* the anonymous distinct ID and retention/funnel
insights are built on it. Tavotto never calls `identify`, never sets a person
property, and never attaches an email, name, or profile — the person record
contains a random UUID and nothing else. `POSTHOG_PERSON_PROFILES=anonymous`
switches product events to `$process_person_profile: false` if you prefer
cheaper anonymous events; the trade-off is that some person-based insights
degrade, which upstream does not enumerate precisely, so it is not the default.
`$geoip_disable: true` is always set.

## Changing this contract

1. Bump nothing for an additive property — add it to both tables and to the table
   above.
2. Bump `schema_version` for anything the proxy would misinterpret; the proxy
   rejects unknown versions, so **deploy the proxy first, release the client
   second** (see `services/telemetry_proxy/README.md`).
3. If the *scope* of collection materially widens, bump `CONSENT_VERSION` too and
   re-ask: what people agreed to was the old scope.
