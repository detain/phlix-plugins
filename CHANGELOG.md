# Changelog

All notable changes to this repo — the Phlix official plugin **catalog** and the
automation that regenerates `plugins.json`. Format loosely follows Keep a
Changelog. This file started 2026-10-30, retrospectively: the trust-hardening
wave below shipped behavior breaks with no changelog to point at (review
`phlix-plugins__writer` M-PHLIX-PLUGINS-26). `plugins.json` pin churn from the
updater's own bot commits is deliberately NOT logged here — the git history is
that record.

## v2.6.0 - 2026-12-10
Catalog release roll v2.6.0 — 443 commits atop the v2.5.0 peel (50 content + 393 updater checksum rolls): review→fix waves w02L9/w06L10 (machine-derived README table, partial-tarball refusal, verified/deprecated/yanked docs truth, daily re-attestation), the plugins-catalog fix round of 2026-11-11 (cron-window clearing, README truth pass, census/pin-drift tripwires), the Actions-v7 / ajv-formats-3.0.1 / coverage-7.17.3 dependency upgrades, and the registry execution wave (S-registry-02/03/04/05/17/18/28: explicit channel markers + channel-consistency gate law, the updater extracted from the YAML heredoc into scripts/update-checksums.php with a fixture-driven --sim harness, the verified-carry age cap, bare phantom-mint retirement-as-data with its near-duplicate name law, first-release summary minting, and the operator-facing truth pass). Servers pinned to CatalogSourceResolver::OFFICIAL_PINNED_REF='v2.5.0' are unaffected — adopting this snapshot is an explicit server-const change.

- 2026-12-23 (S-plugins-024, finding plugins-014): arithmetic erratum — the rollup above states '443 commits atop the v2.5.0 peel (50 content + 393 updater checksum rolls)'; re-measured in this commit, `git rev-list --count v2.5.0..v2.6.0` = 444 (51 content + 393 updater checksum rolls). Append-only errata: the released entry text is left untouched; this note is the correction.

### Changed — registry execution wave (S-registry-02/03/04/05/17/18/28, 2026-12-05)
- 2026-12-23 (S-plugins-024, finding plugins-014): moved here from '## Unreleased' — the rollup above declares this wave shipped and tag-pinned in v2.6.0, so the card must not read as post-release work; card text below unchanged.
- 2026-12-05 (S-registry-02, finding phlix-plugins-002): registry-side channel separation makes dev twins reachable. All 21 dev rows in plugins.json now carry an explicit `"channel": "dev"` marker (placed right after each `"version": "dev"` line, mirroring updater output shape); release rows stay channel-less. plugins.schema.json gains an optional `channel` enum property (["release","dev"]) plus an if/then/else consistency arm (explicit channel must agree with the channel implied by version); schemaVersion unchanged. scripts/catalog-gate.jq adds channel-consistency (folded into the malformed-entry map) and a new duplicate (name, channel) uniqueness refusal on derived channel (.channel // version-implied) — strictly stronger than the old (name, version) dedup + two-per-name cap, which passed a two-release-rows-per-name shape; canonical order law unchanged (updater sorts on the version literal). README documents the new field and the uniqueness law. tests/test_catalog.py gains TestChannelSeparation (15 tests: live-mark agreement, migration completeness, twin reachability by channel, schema accept/refuse matrix, gate positive/negative incl. discriminating second-release-row refusal): suite 183 → 198 passing; live-file gates green (jq gate rc0 'OK: 42 entries', jsonschema validate OK).
- 2026-12-04 (S-registry-03 part 1/3, finding phlix-plugins-004): the catalog updater leaves the YAML heredoc. scripts/update-checksums.php is the heredoc body extracted verbatim (php -l clean at 1601 lines; the live CI path is byte-identical behavior — same env seams, same robustness contract, and the pinned counts hold exactly: exit(1) inventory 9, logSafe sites 22, tarball-cleanup pairs 5/2), and update-checksums.yml becomes a thin caller ('run: php scripts/update-checksums.php' under the same step id/env — 'PHPEOF' now appears nowhere in .github/workflows; admission-PR, gate, and push-loop steps untouched). A --sim --fixtures --out --log seam was added on top (inert without the flag): a fixture document is materialized into the documented skip-fetch state layout under a scratch dir, the real Phase A/B/C machinery runs over it, stdout is captured to --log, the final sorted catalog is always written to --out with the live path's exact encode, and sim-usage failures exit 2 so status 1 stays reserved for the enumerated live robustness classes (scratch removal uses a deliberately distinct 'rm -rf -- escapeshellarg' literal from the pinned cleanup counts). The trust gate itself became testable: PHLIX_SIM_LINEAGE_JSON feeds releaseLineageOk a fixture-provided compare-status map keyed '<name> <oldRef> <newRef>' (unlisted pair → 'unknown' — fail-closed, exactly like a gh error live; the live shell_exec arm is byte-unchanged), and the roll-forward lineage condition fires when that map is present even under skip-fetch. Six committed fixtures in tests/fixtures/updater/ assert CONCRETE outcomes, not name-presence: carry_verified (verified=true carried across 1.0.0→1.1.0 with the hand-authored summary preserved, no TRUST lines), release_lineage_ok ('ahead' carries while a key-missing pair gets the exact TRUST 'lineage broken — old ref is not an ancestor of the new pin (force-push/rewrite?)' reset + carry=false roll-forward), reattested_verified ('identical' accepted, 'diverged' reset — same-status discrimination both arms in one run), same_version_trust_reset (recreated tag under the same 1.0.0 version: verified true→false with the 'tag recreated — same version, different commit (semver immutability trust event)' TRUST line, pin actually moved in the output), stale_remove (both stale rows @1.0.0/@1.2.0 removed by the exact REMOVE lines on the 2.0.0 roll-forward), dev_reset (a poisoned verified=true dev row forced back to the verified=false floor). tests/test_catalog.py: the string-marker law tripwires re-point from YAML text to the script (new updater_php fixture; the fetch-idiom/api-tarball/time-bounded scanners now include the php file; census-constants test splits YAML job-cap prose from script consts), the _extract_updater_php helper now returns the committed script (all 9 behavioral-sim call sites keep running the real merge under the env seams), and class TestUpdaterSimFixtures drives the six fixtures through the --sim harness (10 behavior tests). Gates at the tip 717a509 (pushed atop bot-tip 5cca85b after one lawful catalog-bot-rewind replay): php -l OK; the card acceptance chain (php -l && --sim carry_verified && jq -f scripts/catalog-gate.jq && pytest -q -k updater) green — 21 passed under -k updater, FULL suite 229 passed zero regressions, sim scratch auto-cleanup leak-free, the NEAR_DUP/retired-catalog gate families re-ran green untouched, zero new wire codes (fixture/out docs use only existing catalog keys). README 'Exercising the updater locally' rewritten for the committed script (sed-extraction recipe retired; env table kept verbatim; new fixture-driven --sim subsection documenting the fixture schema, lineage map, and exit-code split). Riders for 03b/03c: Phase C is still one ~1,400-line sequential flow inside the script (extract/split continues there), and the sim harness can next absorb the existing env-staging sims (roll-forward/census/admission) that still hand-materialize state dirs.
- Updater carry age cap for `verified` (phlix-plugins-005): a roll-forward whose pinned version moved more than `VERIFY_CARRY_MAX_STEPS` (3) release steps from the attested version — distance of the highest changed semver component (1.0.0→2.0.0 is one step, 1.0.0→1.0.4 is four) — no longer inherits the attestation: it resets to `false` with a loud `TRUST ... carry cap ...` line even on fast-forward lineage, and backwards/unparseable version moves fail closed the same way. Ships `tests/fixtures/updater/carry_cap.json` plus a self-verifying seam `php scripts/update-checksums.php --fixture-test carry_cap` (exit 2 on any divergence); README carry-law prose updated to the capped rule. [S-registry-04]
- Retirement is now data, not prose: the bare `phlix-plugin-phantom-mint` moved from `.admit` to `.retired` in the admission allowlist, its release and dev rows were removed from the catalog (42 entries / 21 names -> 40 / 20; the `-theme` twin and every other pin untouched), the updater now discovers-but-SKIPS retired names and PRUNES their catalog rows at write-back, the catalog gate refuses any entry under a retired name (RETIRED_NAMES mirroring the ledger), the plugin schema gains the optional per-entry `retired` boolean as fork/transitional vocabulary only — the official catalog carries none — and the README ruling points at the data. Owners asking "why is Phantom Mint gone from the catalog but the repo still has the topic?": retirement no longer waits on topic loss.
- Near-duplicate law flip executed as S-registry-17 prescribed: with the retired rows gone, the phantom-mint couple left `NEAR_DUP_ALLOWLIST` and `.near_duplicate` in the same wave (both empty today); re-admission needs a fresh owner ruling restoring `.admit`, the exemption pair, and `RETIRED_NAMES` together (tests pin the both-views lockstep).
- 2026-12-04 (S-registry-17, finding phlix-plugins-019): near-duplicate name pairs become an owner decision instead of a silently accepted catalog shape. scripts/catalog-gate.jq gains a structural refusal: over DISTINCT catalog names (each couple once, order-of-input irrelevant), one name being a PREFIX of the other (the squatter shape, e.g. phlix-plugin-trakt2 beside phlix-plugin-trakt) or the two becoming EQUAL after stripping '-'/'_' (the hyphen-fold shape) is refused with every offending couple named as `a <-> b` — unless the couple is listed in a new NEAR_DUP_ALLOWLIST def (executable law, canonical ascending pair order); OK message extended, invocation (`jq -e -r -f scripts/catalog-gate.jq plugins.json`) unchanged. The one exemption is the ruled pair ["phlix-plugin-phantom-mint","phlix-plugin-phantom-mint-theme"] per the 2026-11-12 owner ruling (bare name retired, row persists only while its repo is discovered), now also encoded as data in scripts/admission-allowlist.json under a new `.near_duplicate` key ({pair, ruling} rows, pair-sorted, unique; the PHP updater reads only admit/pending/retired and the queue-edit jq preserves unknown keys, so the addition is bot-safe). tests/test_catalog.py: the allowlist artifact-shape test now pins the 4-key form and validates .near_duplicate rows; new TestNearDuplicateGateLaw (8 tests, all matching -k near_dup): squatter refusal, hyphen-fold refusal (non-prefix fixture so the fold arm owns it), triple reports exactly the two prefix couples (trakt2<->trakt3 never), allowlisted mint fixture green, both gate teeth (empty def reeves the mint pair; listing the trakt couple admits that fixture), gate-def/admission-ledger lockstep (non-vacuous, mint couple required), and a live-catalog frontier test asserting plugins.json's collision set is EXACTLY the allowlist (a future bare-mint prune must drop its exemption in the same wave). Suite 198 → 206 passing; live gates green: `jq -f scripts/catalog-gate.jq plugins.json` rc0 'OK: 42 entries' and `python3 -m pytest tests/test_catalog.py -q -k near_dup` 8 passed; planted phlix-plugin-trakt2 scratch fixture convicted rc1 (then removed). README's 'Phantom Mint duplicate' ruling section already carries the human-facing truth — doc-currency note only: the README does not yet mention that new near-duplicates now gate by design (report-only row, README outside this step's card files).
- 2026-12-04 (S-registry-18, finding phlix-plugins-020): the catalog UI's blank cards get their copy, and the mint path stops being summary-blind. plugins.json: hand-authored one-line summaries for the 11 release entries that rendered empty (the 10 ui-theme releases + example) — appended after `tags` in the key order the existing curated entries already use; the finding's twelfth null (bare phlix-plugin-phantom-mint) no longer applies because e500c5eb retired that row, and the owner decision on the bare name stays untouched. Release entries with null summary: 12 → 0 (dev rows are out of the card's scope; the acceptance census filters them). update-checksums.yml: a first-release mint now adopts the tagged manifest's `summary` when there is nothing curated to carry — only a non-empty single-line value of at most 240 chars survives (oversized or newline-bearing junk is dropped, never truncated), and a curated carry always wins over upstream wording on roll-forward; the stale carryField docblock ('manifests carry no such fields') is corrected to the new truth. tests/test_catalog.py: the old verified-only summary pin (whose docblock claimed manifests never carry one — the false premise that hid the gap) becomes test_release_entries_have_summary, pinning EVERY non-dev entry to a non-empty summary; two new TestWorkflowContract sims run the extracted updater heredoc with real php to pin both halves of the law — roll-forward preserves the hand-authored one-liner with the upstream wording asserted absent from the whole output, and a fresh first release mints the manifest summary into the entry after `tags` while the junk manifest mints none. Gates at the tip: `jq '[.plugins[] | select(.version != "dev") | select(.summary == null)] | length'` → 0; `jq -f scripts/catalog-gate.jq plugins.json` rc0 'OK: 40 entries'; `python3 -m pytest tests/test_catalog.py -q -k summary` 3 passed; full battery 219 passed; the NEAR_DUP law family from e6caf12 and the retired-catalog family from e500c5eb re-ran green untouched (20 passed), and the updater's static pins (logSafe/exit counts) hold. Cross-repo riders (report-only, this card's prerequisites): phlix-shared's manifest schema should gain a `summary` field so upstreams can carry one, and theme/plugin repos wanting self-minted cards need the plugin.json field plus a new tag — no plugin.json in the estate carries `summary` today, so the mint arm is deliberately forward-looking while the curated catalog remains the source of truth. README suggestion for the next owner of that file (registry-28 lane, report-only): one sentence stating that a plugin's first release can carry its own one-line summary via plugin.json `summary` (single line, ≤240 chars).
- 2026-12-04 (S-registry-28, findings phlix-plugins-006/022/033/034/035/037): registry-side truth pass — verified semantics, legend, trust ladder, tags bound, regeneration wording. Docs/tests only; plugins.json, the updater, catalog-gate.jq, and the admission allowlist untouched. README: (1) [022] a legend blockquote now sits directly under the Plugins table — the Verified column marks a publisher-attested entry, is not an install gate, and the server installs any entry with a complete pin (ref + artifactSha256) while recomputing the wire verified from pin presence; (2) [035] the run-on intro sentence and the four-rung trust ladder prose are both bulleted (topic/visible, admission allowlist/catalog-eligible, pin+digest/installable, verified-attestation/content) with every token the mirror tests pin kept intact; (3) [037] the regeneration wording now says the validation leg 'checks every row below and the count line above regenerate identically' and states explicitly that it compares and fails only — it never rewrites the README (the update-checksums.yml section, which genuinely writes, keeps its wording); (4) [033] the tags field row now states both schema bounds — each tag at most 50 characters total, max 20 per entry — and flags them as schema-derived with a drift tripwire. plugins.schema.json: [034+006] the verified description records the rename intent — the key name is historical, the field carries attestation and never a gate, a future schemaVersion will rename it to attested to match the recomputed wire flag, and the rename (with a matching server wire field — the 006 rider) is tracked registry-side; [033] the tags description now spells out the 50-character total alongside the existing interior-count and per-entry cap. The schema pattern and maxItems bytes are unchanged, so the updater/schema/gate tag-contract agreement pins hold untouched. tests/test_catalog.py gains 3 tests in TestOperatorFacingFieldTruth: legend presence under the table ('publisher-attested entry', 'not an install gate', 'complete pin'), README tags row vs bounds re-derived live from the schema (pattern quantifier + maxItems → 50/20, so README drift from a future schema move reddens the suite), and a teeth test proving that pin is schema-driven not hardcoded (widening the interior quantifier in a deepcopy moves the derived bound). Suite 214 -> 217 passing (`python3 -m pytest tests/test_catalog.py -q`, rc0); live gates green: `jq -e -r -f scripts/catalog-gate.jq plugins.json` rc0 'OK: 40 entries', jsonschema validate OK, card acceptance greps ('complete pin', '50') ok. Planted convictions: README total bound 50->49 reddened the tags-bounds test; legend phrase swap reddened the legend test; both reverted green. Scope law honored: phantom-mint entries untouched (bare `phlix-plugin-phantom-mint` vs `-theme` twin stays the open owner decision — no catalog, updater, gate, or allowlist changes here).

### Changed — dependency upgrade (2026-11-13)
- 2026-12-23 (S-plugins-024, finding plugins-014): moved here from '## Unreleased' — these upgrades shipped in the v2.6.0 roll (Actions-v7 / ajv-formats-3.0.1 / coverage-7.17.3, named in the rollup above); card text below unchanged.
- Workflows: actions/checkout v6.1.0 -> v7.0.1, actions/setup-node v6.5.0 -> v7.1.0, actions/setup-python v5.6.0 -> v7.1.0 (SHA-pinned). Node 24 and Python 3.12 CI targets unchanged (still supported).
- requirements-test.txt: coverage 7.17.0 -> 7.17.3 (hashes refreshed); every other pin was already the latest release.
- Workflows + README: ajv-formats 2.1.1 -> 3.0.1 (ajv-cli stays 5.0.0, its latest; ajv-formats 3 peers ajv ^8, verified `plugins.json valid` locally).

## Unreleased

### Changed — dispatch trigger retirement (S-plugins-014, finding plugins-020, 2026-12-23)
- 2026-12-23 (S-plugins-014, finding plugins-020, review r1): the `repository_dispatch` type `plugin-push` trigger of `.github/workflows/update-checksums.yml` is **retired** — the 6-hourly cron and master pushes stand alone. The step's acceptance offered two arms (initiator allowlist, or drop the trigger); the first landing took the allowlist arm, and review proved it broke the estate: none of the eight plugin repos' `dispatch.yml` senders posts `client_payload.initiator`, so every live dispatch refused fail-closed and the operator's out-of-band re-pin channel died while the README still prescribed it. The drop arm needs no sender-side change anywhere: a stranded dispatch POST returns 204 and starts nothing, and the next cron run (≤6 h) re-pins. The guard step and the `scripts/dispatch-initiators.json` allowlist artifact are removed (no orphan vocabulary); README trigger prose and the hand-re-pin recipe now state the cron-standalone truth. tests/test_catalog.py `TestDispatchInitiatorGuard` keeps the fork pin: a live dispatch trigger implies the guard byte-exactly, a dropped trigger implies no surviving guard step AND no orphan allowlist, and the executable verdict legs skip with the trigger gone. **Operators:** replace any `gh api .../dispatches -f event_type=plugin-push` habit with push-and-wait (or the cron); sender workflows in the plugin repos can drop their dispatch leg in a later wave — a POST to a trigger-less repo is inert, not an error.

### Fixed — deferred minors (CAT-S3/CAT-S6, 2026-11-13)
- update-checksums.yml: the fetch census is now an `emitFetchCensus()` helper and also runs on the "all discovered repos skipped/failed" red exit, so the failing run prints it too (log-only; never gates).
- tests: the census is driven with (seconds, curl exit) samples incl. exit 28; the all-skipped census path and the CAT-3 pin-drift step (`set -u -o pipefail`, no curl-fed `sha256sum` pipe, fetchfail exit-1, fake-curl run) are pinned.

### Fixed — plugins-catalog fix program, round-2026-11-11 (2026-11-12)
- validate-catalog.yml: daily attestation cron `17 6 * * *` -> `47 6 * * *` UTC, clearing the updater's 06:00-06:30 run window (CAT-8).
- README truth pass (CAT-5/6/7/11/12): the bot-push trust-root note now names the
  daily schedule as the attestation trigger that re-validates bot-era content
  (pytest stays push/same-repo-PR only); the admission contract states the real
  discovery filter (org + topic + not archived) and separates the updater's
  pin-time manifest subset from the full phlix-shared schema check owned by the
  downstream blocking manifest job; the `signature` cohort is re-counted at the
  current pins (17 `null` incl. all twelve themes / 4 absent — the older entry
  below records the count as of its own date); `title` carry documents the
  three-tier ladder (own > carried sibling > derived); the simulation seam table
  stops claiming `PHLIX_DISCOVERY_JSON` "may not be set" by anything else and
  lists `GITHUB_WORKSPACE` as the write target to point at scratch.
- README: one-line footnote under the Plugins table records the owner ruling of
  2026-11-12 — the bare `phlix-plugin-phantom-mint` is retired, `phlix-plugin-phantom-mint-theme`
  is kept; the bare name remains in the generator-owned catalog while its repo is
  still discovered, and once the repo is archived or loses its `phlix-plugin` topic
  the updater keeps the entries unchanged, so they must then be hand-removed (see
  *Hand-repinning*) (CAT-10). The admission-contract line now notes manifest `name` is only
  compared when present at HEAD (the tagged re-check requires it).

### Fixed — review→fix wave 3, lane w06L10 (2026-11-06)
- README: the Plugins table was regenerated from `plugins.json` — twelve rows were
  stale at the review commit (AniDB 0.3.0→0.4.1, AniList 0.2.0→0.4.0, Example
  0.1.1→0.1.2, Last.fm 1.1.0→1.2.0, MusicBrainz 0.2.0→0.4.0, MyAnimeList
  0.2.0→0.3.0, OMDb 0.2.0→0.3.0, OpenSubtitles 0.2.0→0.6.0, Phantom Mint Theme
  dev-only→1.0.0, Phantom Violet Theme 1.0.0→1.0.1, Trakt 1.2.0→1.5.0) and the
  count line said 41 entries while the catalog carried 42. The stalest cell was
  operator-facing: Sample Theme was advertised `verified: true` after the updater
  had legitimately reset the attestation on a non-fast-forward pin move (review
  plugins-catalog__devops #1[M] + plugins-catalog__docmaint #3[M], PG-216).
- The mirror is durable, not hopeful: new `TestReadmeTableMirrorCatalog` derives
  every table row AND the count line from `plugins.json` and compares byte-exactly
  (reddened at exactly the twelve stale rows + the 41-vs-42 count before the
  README landed), so every future catalog wave forces a human re-sync — the
  updater rewrites the catalog on a 6-hour bot cadence and never touches README,
  which is how the table rotted. The projection is catalog-driven (a teeth test
  mutates a copy and requires exactly the bumped rows to move) and it honors the
  documented dev-only degradation instead of inventing a version.
- update-checksums.yml: `fetchTargetTarball()` now CAPTURES curl's transfer status
  (`-w '%{url_effective}\t%{exitcode}'`) and refuses any non-zero exit before the
  bytes are trusted, and adds a full `gzip -t` stream-integrity pass before
  `sha256sum`. Previously the exit code was thrown away: an HTTP 200 whose body was
  cut mid-stream — exactly what unauthenticated codeload throttling of shared
  runner IPs looks like — left a non-empty file starting with the gzip magic, so
  every old guard passed and the TRUNCATED bytes' digest could become the pinned
  `artifactSha256`. Reproduced locally (200 + half body: old size>0 and magic-byte
  guards both pass; `gzip -t` exits 1 and the new status guard exits 18) and the
  happy path re-proven live (trakt's pin fetched through the new guards hashes to
  the catalog digest) (devops #3[m], PG-217).
- README: the illustrative `plugins.json` entry no longer uses a real plugin name
  with real-shaped stale pins — the pin values are now the unmistakable synthetic
  placeholders (a×40 ref / 0×64 digest) the simulation fixtures already teach, and
  a tripwire refuses any regression toward a copy-pasteable pin
  (docmaint #7[i], PG-123).
- Prose currency: the updater size claim now matches the measured heredoc
  (~1,100 PHP lines, was "~900") (docmaint #5[m], PG-121); validate-catalog's
  pin-drift timeout/advisory comments say "one re-hash per catalog entry" instead
  of a stale "~41" (docmaint #6[m], PG-122); the fixture state-layout doc gained
  the `tagged_name_<name>.txt` line the loader actually reads (docmaint #8[i],
  PG-124).

### Fixed — review→fix wave 2, lane w02L9 (2026-11-06)
- README + schema: `verified` is now documented as what it actually is — a
  maintainer ATTESTATION the server never parses. The default-deny install gate is
  the `ref` + `artifactSha256` pin (`CatalogEntry::verified()` recomputes from pin
  presence; `PHLIX_PLUGINS_ALLOW_UNVERIFIED=1` is the operator override), which is
  also why always-`false` dev entries are installable — the old wording
  contradicted itself. Both test docstrings that recited the false flag-gating law
  were reworded to the pin truth (review plugins-catalog__docmaint #1[M] + #4[m],
  PG-119).
- README + schema: `deprecated`, `yanked` and `deprecationMessage` carry the honest
  "Catalog metadata only" label (the `minServerVersion` idiom): grep across
  phlix-server `src/` has zero consumers of the three fields — nothing warns
  operators, nothing hides entries from listings, nothing renders the message
  (docmaint #2[M], PG-120).
- Both truths are durable, not prose hopes: new `TestOperatorFacingFieldTruth`
  tripwires pin the README rows and schema descriptions to the pin-based reality
  and refuse the reintroduction of the old false claims (reddened at exactly the
  claimed phrases before the docs landed).
- validate-catalog.yml: a daily schedule trigger (`17 6 * * *` UTC) re-attests
  master continuously — the full data-trust legs (ajv schema, blocking pin-drift
  re-hash, manifest gate) run on schedule events; the pytest leg keeps its
  push/same-repo-PR guard (docmaint/devops #2[m] class, PG-116).
- update-checksums.yml Push step: `git fetch --deepen=50` before the rebase retry
  loop — the fetch-depth: 1 checkout could not find a merge base when master
  advanced by two or more commits mid-run (devops #4[i], PG-117); and
  `git diff --cached --stat` moved BEFORE the commit, where it can actually show
  the landed change instead of printing nothing (devops #5[i], PG-118). Both legs
  pinned by new `TestWorkflowContract` tripwires.
- README: the `signature` cohort shape split recorded as deliberate triage
  (LW-039) — five official repos carry the manifest key as `null` (including the
  copy-me example), four omit it; both shapes validate against the phlix-shared
  manifest contract and install identically (`SignatureVerifier` accepts
  missing/null as unsigned). Unnormalized by design pending the owner
  signature-policy ruling (estate reel LW-100).

### Changed — minors campaign batch W-min86 (2026-10-30, vein final)
- Update-checksums push trigger is `master`-only; the dead `main` entry (and the
  README's `master`/`main` prose) implied mixed-branch semantics the updater
  never had (M-PHLIX-PLUGINS-02).
- The updater now names — loudly, every run — catalog entries whose repos are
  absent from discovery. The keep-unchanged contract stands; silence was the
  defect. Automatic `verified: false`/yank of such entries remains an owner
  policy call (M-PHLIX-PLUGINS-11).
- Tags are bounded three ways with one shared law — schema
  (`items.pattern` + `maxItems: 20`), `scripts/catalog-gate.jq` mirror, and
  `computeSyncedTags()` (charset filter + sorted-order cap, every drop WARNed
  through `logSafe`) — so repo-topic farming can no longer mint unbounded
  published tag lists (M-PHLIX-PLUGINS-12).
- `minServerVersion` is now a REQUIRED entry field: an entry whose plugin
  cannot declare a minimum server version predates the install contract. A
  relaxed fork edits its own schema copy — the escape hatch is the fork
  (M-PHLIX-PLUGINS-13). Six test fixtures rotated to the new law while keeping
  each rejection discriminating on its own defect.

### Changed — minors campaign batch W-min85 (2026-10-30)
- Updater log hygiene (M-PHLIX-PLUGINS-10): every untrusted string that reaches
  the job log now passes through a new `logSafe()` — printable-ASCII only,
  GitHub Actions `::` workflow-command tokens defused, capped at 80 chars.
  Wrapped sites: discovery-failure raw dump, gh metadata error body,
  transfer/rename owner/full_name echo, rejected branch/ref echoes, tag name on
  release-fetch failure, manifest name/type rejections, the release-skip reason,
  the pre-guard invalid-repo-name echo, and the fork-guard effective-URL refusal.
- README: the pin recipe now states the codeload-versus-API digest law (the
  `api.github.com` tarball endpoint serves different bytes — the mix-up poisoned
  every pin once) next to the "recompute the digest" step
  (M-PHLIX-PLUGINS-21), and the automation is called by one actor noun, "the
  updater" (M-PHLIX-PLUGINS-20).
- Workflow header: the Robustness contract now enumerates all seven `exit(1)`
  causes including state-file write failure and the shape-invalid catalog
  (M-PHLIX-PLUGINS-24). Three new tripwire tests pin the sanitizer call sites,
  the exit inventory and both README laws.

### Changed — minors campaign batch W-min84 (2026-10-30)
- Removed the two tracked `coverage --cov-report=annotate` junk files
  (`tests/conftest.py,cover`, `tests/test_catalog.py,cover`); `.gitignore` now
  carries `*.cover` (M-PHLIX-PLUGINS-04).
- Completed the updater's local-simulation seam: Phase C's pristine catalog read
  now honors `PHLIX_STATE_DIR` (CI behavior byte-identical — it defaults to
  `/tmp`), and the README gained an "Exercising the updater locally" section
  documenting all four seam env vars with a verified extract-and-run recipe
  (M-PHLIX-PLUGINS-05).
- Resource caps + scratch hygiene (M-PHLIX-PLUGINS-09): `timeout-minutes` on all
  five jobs across both workflows; `--max-time` on every `curl -f` fetch; the
  updater now unlinks each fetched tarball and removes each extract dir once the
  digest and manifest are captured (and on every early-failure path). Four new
  workflow-contract tripwires pin all of this.

### Changed — minors campaign batch W-min82 (2026-10-30, review phlix-plugins minors)
- README: the Plugins table now lists **every** catalog name (it carried 8 of 21;
  the whole `ui-theme` family, `phlix-plugin-example`, and the `verified: true`
  sample-theme were absent) (M-PHLIX-PLUGINS-01/-16).
- README: entry-pairing law told truthfully — release+dev pairing can degrade to
  dev-only when a repo has no usable semver tag or its latest tag fails the
  install-contract gate (M-PHLIX-PLUGINS-18).
- plugins.json: sample-theme curated description spelling `colour` → `color`
  (single British outlier against the theme vocabulary's American `color-*`)
  (M-PHLIX-PLUGINS-26).
- CHANGELOG.md created (M-PHLIX-PLUGINS-26).

### Trust-hardening wave (2026-10-30, majors review `phlix-plugins__devops`/`__seceng`/`__writer`)
Behavior-affecting; **breaking** where flagged.
- `9ac5979` manifest+pin-drift loops can no longer vacuously pass on a broken/empty
  catalog — they fail loud (breaking: a previously-"green" empty run now fails).
- `443fad2` catalog gates travel with the bot push: new shared
  `scripts/catalog-gate.jq`, re-run inside `update-checksums` as a pre-push gate
  (breaking: a computed catalog violating order/dedup/shape now blocks the push).
- `c3c47cb` contain the CI trust surface (breaking: pytest no longer runs on fork
  PRs; `validate-catalog` push trigger scoped to `master`; pin-drift blocks pushes).
- `9f3dbbd` `verified: true` no longer survives recreated tags or
  non-fast-forward lineage — such moves reset it to `false` (re-attestation;
  breaking for trust carry-over; fetches/tarballs must stay `detain`-owned).
- `3719a41` executable tripwires pin the codeload-URL law, updater regex gates,
  trust guards, and the shared gate.
- `ee4a3a5` validator toolchain pinned: every `uses:` action at a full commit SHA,
  ajv at exact versions, requirements hash-locked and consumed with
  `--require-hashes` (breaking: un-annotated bump-style edits rejected by tests).
- `2697c41` the blocking manifest-schema fetch pinned to a `phlix-shared` release
  tag with a committed sha256 digest (breaking: floating-master contract drift
  now fails the job).
- `b63b26a` the updater aborts loudly outside the `detain` org (breaking for forks
  that enabled Actions: previously they were silently rewritten into a copy of
  the official catalog).
- `d403d85` README rewritten to tell the truth: the scheduled workflow is a catalog
  **generator**, the admission contract, triggers, bot-push no-retrigger, the
  release-tag publish flow, install-time-only server version enforcement, and the
  fork posture warning.
- `d96c44d` hash-lock corrected to the python<3.13 marker dependency actually in
  CI's 3.12 install closure.
