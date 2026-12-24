# phlix-plugins

The default **plugin catalog** for [Phlix](https://github.com/detain/phlix-server).

`plugins.json` lists the official Phlix plugins and where to install them from.
The Phlix admin **Plugins** section loads this catalog by default — at a pinned
catalog **release tag**, not at `master` (see
[Publishing a catalog release](#publishing-a-catalog-release-what-servers-actually-read);
a merge to master is not live for operators until a tag is cut and the server's
pin follows it) — so you can browse and install plugins in one click, or add
another catalog URL, or paste a single plugin repo URL directly.

## Plugins

The catalog currently carries **20 plugin names / 40 entries**:

- a name normally appears twice in `plugins.json` — a semver `release` entry plus
  a `"dev"` twin (see the `version` field below; the dev twins are omitted from
  the table);
- the table below mirrors the release entries of [`plugins.json`](plugins.json)
  **at this commit** — a machine-derived view, one row per name: its release
  entry, or its dev entry as `— (dev-only)` when the release was lawfully skipped;
- a pytest tripwire — `TestReadmeTableMirrorCatalog` in
  [`tests/test_catalog.py`](tests/test_catalog.py) — **checks every row below and
  the count line above regenerate identically** straight from the catalog: it
  compares and fails only, it never rewrites this file. The suite reddens whenever
  README drifts from plugins.json (the updater rewrites the catalog on a 6-hour
  bot cadence and never touches this file; bot pushes never re-trigger CI, so the
  suite rides `validate-catalog.yml`'s daily schedule — README reaches a red gate
  within a day of drifting, with no human push needed).

`plugins.json` stays the source of truth, and remember `master` is not
operator-live until a catalog release tag is cut
([Publishing a catalog release](#publishing-a-catalog-release-what-servers-actually-read)).

| Plugin | Type | Release | Min Server | Verified | Repo |
|---|---|---|---|---|---|
| AniDB | `metadata-provider` | 0.4.1 | ≥ 1.2.0 | true | [phlix-plugin-anidb](https://github.com/detain/phlix-plugin-anidb) |
| AniList | `metadata-provider` | 0.4.0 | ≥ 1.2.0 | true | [phlix-plugin-anilist](https://github.com/detain/phlix-plugin-anilist) |
| Arctic Jade Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-arctic-jade-theme](https://github.com/detain/phlix-plugin-arctic-jade-theme) |
| Emerald Abyss Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-emerald-abyss-theme](https://github.com/detain/phlix-plugin-emerald-abyss-theme) |
| Example | `metadata-provider` | 0.1.2 | ≥ 0.10.0 | false | [phlix-plugin-example](https://github.com/detain/phlix-plugin-example) |
| Jade Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-jade-theme](https://github.com/detain/phlix-plugin-jade-theme) |
| Last.fm | `scrobbler` | 1.2.0 | ≥ 1.2.0 | true | [phlix-plugin-lastfm](https://github.com/detain/phlix-plugin-lastfm) |
| MusicBrainz | `metadata-provider` | 0.4.0 | ≥ 1.2.0 | true | [phlix-plugin-musicbrainz](https://github.com/detain/phlix-plugin-musicbrainz) |
| MyAnimeList | `metadata-provider` | 0.3.0 | ≥ 1.2.0 | true | [phlix-plugin-myanimelist](https://github.com/detain/phlix-plugin-myanimelist) |
| Mystic Jade Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-mystic-jade-theme](https://github.com/detain/phlix-plugin-mystic-jade-theme) |
| Obsidian Flame Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-obsidian-flame-theme](https://github.com/detain/phlix-plugin-obsidian-flame-theme) |
| OMDb | `metadata-provider` | 0.3.0 | ≥ 1.2.0 | true | [phlix-plugin-omdb](https://github.com/detain/phlix-plugin-omdb) |
| OpenSubtitles | `subtitle-provider` | 0.6.0 | ≥ 1.2.0 | true | [phlix-plugin-opensubtitles](https://github.com/detain/phlix-plugin-opensubtitles) |
| Phantom Mint Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-phantom-mint-theme](https://github.com/detain/phlix-plugin-phantom-mint-theme) |
| Phantom Violet Theme | `ui-theme` | 1.0.1 | ≥ 0.44.0 | false | [phlix-plugin-phantom-violet-theme](https://github.com/detain/phlix-plugin-phantom-violet-theme) |
| Sample Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-sample-theme](https://github.com/detain/phlix-plugin-sample-theme) |
| Spectral Dusk Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-spectral-dusk-theme](https://github.com/detain/phlix-plugin-spectral-dusk-theme) |
| Trakt | `scrobbler` | 1.5.0 | ≥ 1.2.0 | true | [phlix-plugin-trakt](https://github.com/detain/phlix-plugin-trakt) |
| Void Bloom Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-void-bloom-theme](https://github.com/detain/phlix-plugin-void-bloom-theme) |
| Volcanic Ember Theme | `ui-theme` | 1.0.0 | ≥ 0.44.0 | false | [phlix-plugin-volcanic-ember-theme](https://github.com/detain/phlix-plugin-volcanic-ember-theme) |

> **Verified column legend:** `true` marks a **publisher-attested entry** — a
> human catalog maintainer has reviewed it. The column is **not an install gate**:
> the server installs any entry with a **complete pin**
> (`ref` + `artifactSha256`) regardless of this column, and recomputes the wire
> `verified` from pin presence (see the `verified` field below).

> **Phantom Mint duplicate:** the catalog once carried two Phantom Mint `ui-theme` names. Owner ruling 2026-11-12: the bare `phlix-plugin-phantom-mint` is **retired** — install `phlix-plugin-phantom-mint-theme` (the kept, canonical repo). The ruling is now encoded as data (S-registry-05): the bare name lives in `.retired` of [`scripts/admission-allowlist.json`](scripts/admission-allowlist.json) (the retirement ledger — SSOT), the updater **skips** its discovery and **prunes** any rows it still holds on every run, [`scripts/catalog-gate.jq`](scripts/catalog-gate.jq) refuses any entry under a retired name via `RETIRED_NAMES` (hand-re-adds included), and [`plugins.schema.json`](plugins.schema.json) carries an optional `retired` keyword so external/transitional catalogs can express the same vocabulary. The bare rows are therefore gone from `plugins.json` (and from the machine-derived table above) even though the bare repo **still carries** the `phlix-plugin` topic (live-verified 2026-12-04) — convergence no longer waits on topic loss. The owner belt (strip the topic or archive `detain/phlix-plugin-phantom-mint`) is now optional hygiene — see *Hand-repinning*.

## Catalog format (`plugins.json`)

The document shape is described by [`plugins.schema.json`](plugins.schema.json)
(JSON Schema, Draft 2020-12) and validated in CI by
[`.github/workflows/validate-catalog.yml`](.github/workflows/validate-catalog.yml),
which also asserts entries are in canonical order (sorted by `name`, release before
the `dev` entry within a name) with unique (`name`, `version`) pairs and unique
(`name`, channel) pairs — every name resolves to at most one row per channel —
and that each
pinned plugin's `plugin.json` satisfies the phlix-shared manifest schema (the
same contract the server enforces at install time — fetched at a **pinned tag**
and checked against the schema as of that tag, sha256-digest-verified, never a
floating branch) — plus a `pytest` job that
runs the catalog test suite in `tests/test_catalog.py`, including tripwires that
pin the CI workflows' own trust laws. The structural half of that gate lives in
[`scripts/catalog-gate.jq`](scripts/catalog-gate.jq): the single-source filter the
updater ALSO re-runs on its computed file before every bot push. `schemaVersion`
is now `2`:
every entry **pins an exact commit** (`ref`) and the **sha256 of the codeload
tarball** for that commit (`artifactSha256`), so the Phlix server can verify the
bytes it downloads before installing. Installs always target that one immutable
commit, never a moving branch — including a `dev` entry: its commit is the
default branch's HEAD *as re-captured by the updater at the last refresh*, so the
dev channel follows the branch by re-pinning forward, not by asking installers
to resolve a branch name.

Every value below is a deliberately synthetic placeholder — the `ref` is 40 `a`s
and the `artifactSha256` is 64 `0`s, the same convention the simulation section
below feeds its fixtures with `printf` — so the illustrative shape can never be
mistaken for (or copy-pasted as) a live pin.

```json
{
  "schemaVersion": 2,
  "name": "Phlix Official Plugins",
  "plugins": [
    {
      "name": "phlix-plugin-synthetic",
      "title": "Synthetic",
      "type": "metadata-provider",
      "summary": "Illustrative entry — shows the JSON shape only.",
      "description": "Not a catalog member: the pin values are placeholders.",
      "repo": "https://github.com/detain/phlix-plugin-synthetic",
      "ref": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "artifactSha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "version": "1.0.0",
      "minServerVersion": "1.2.0",
      "verified": false,
      "deprecated": false,
      "yanked": false,
      "tags": ["example", "shape"]
    }
  ]
}
```

Catalog **top-level** fields (per `plugins.schema.json`):

| Field | Required | Meaning |
|---|---|---|
| `schemaVersion` | yes | Catalog format version — currently `2`. |
| `name` | yes | Human-readable catalog name (`"Phlix Official Plugins"`). |
| `plugins` | yes | The entries array below; at least one entry. |
| `description` | no | Optional long description of the catalog itself. |
| `homepage` | no | Optional catalog homepage URL. |

Per-**entry** fields (each object in `plugins`):

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | The plugin's manifest name (`^phlix-plugin-[a-z0-9][a-z0-9-]*$`). |
| `title` | yes | Display name. |
| `type` | yes | Plugin category — the full schema enum is `metadata-provider`, `scrobbler`, `subtitle-provider`, `notifier`, `player`, `integration`, `ui-theme`. (`ui-theme` — a plugin registering a `Phlix\Theming\ThemeSourceInterface` entry class — is the catalog's largest category by name count, 11 of the 20 current names.) |
| `repo` | yes | Human repo URL the plugin lives at (`github.com/detain/phlix-plugin-*`). |
| `ref` | yes | 40-char lowercase commit sha the entry is **pinned** to (not a branch/tag). |
| `artifactSha256` | yes | Bare 64-hex sha256 of `…/archive/<ref>.tar.gz` (no `sha256:` prefix). |
| `version` | yes | Semver at the pinned `ref` (from its `plugin.json`), or the literal `"dev"` for a plugin's dev-channel entry (HEAD of the default branch — re-pinned every catalog refresh, always `verified: false`). A plugin normally appears as a release entry plus, once the updater has seen it, a `dev` entry with the same `name` — **at most two entries per name**. The pairing can lawfully degrade to **dev-only**: a repo with no usable semver tag, or whose latest tag fails the install-contract gate (invalid/missing `plugin.json` at the tag), is kept as a dev entry while its release entry is skipped (the updater logs `SKIP <name>: release entry skipped … keeping dev entry only`). |
| `channel` | no | Release-channel marker: `"dev"` on dev entries, `"release"` on semver entries. **Optional** — the channel is fully implied by `version` (the literal `"dev"` is the dev channel; a semver is the release channel), and where `channel` is present it **must agree** with that implication (an `if`/`then`/`else` arm in `plugins.schema.json` carries the law; `scripts/catalog-gate.jq` mirrors it, and the gate additionally refuses two rows under one name deriving the same channel). The explicit marking exists so consumers can resolve a name's two rows BY CHANNEL instead of relying on sort position: a first-match-by-name lookup lands on the release twin, and the dev entry never delivers. All carried dev entries in the shipped catalog migrated to carry `"dev"`; fresh updater entries omit the key (the implied form stays valid). **Catalog metadata only:** the current server never parses this field. |
| `minServerVersion` | yes | Minimum Phlix server version the plugin declares (from its `phlix_min_server_version` at the pinned `ref`) — **required**: an entry whose plugin cannot declare it predates the install contract and does not belong in the official catalog (a relaxed fork edits its own schema copy — that is the escape hatch). **Catalog metadata only:** the current server does not include this field in its catalog wire shape and does not pre-gate the admin UI with it — it enforces compatibility at install time, after download, from the plugin's own manifest (`PluginLoader::satisfiesServerVersion`). |
| `maxServerVersion` | no | Maximum Phlix server version supported (exclusive upper bound). Same metadata-only status as `minServerVersion`. |
| `verified` | no | Catalog maintainer's **attestation** that a human reviewed this entry — **the current server does not read this boolean**: the install gate is the `ref` + `artifactSha256` pin (reset classes, the operator override env and the full law: [Trust fields](#trust-fields)). |
| `deprecated` | no | Whether the catalog maintainer marks this entry deprecated — **Catalog metadata only:** the current server does not parse it, so it changes nothing at install time (see [Trust fields](#trust-fields)). |
| `yanked` | no | Whether this version has been withdrawn by the catalog maintainer — **Catalog metadata only:** the current server does not parse it and does not hide entries from the listing, so today it blocks nothing (see [Trust fields](#trust-fields)). |
| `deprecationMessage` | no | Human-readable message intended for deprecated/yanked entries — **Catalog metadata only:** no current server or admin-UI surface reads it (see [Trust fields](#trust-fields)). |
| `retired` | no | Tombstone marker for an owner-retired identity — **vocabulary only:** the official catalog ships no such row, because retirement is enforced as data, per-**name**, in the admission-allowlist ledger (see [Trust fields](#trust-fields)). |
| `summary` / `description` | no | Short / long description — **optional per schema but suite-pinned required for release entries** (a blank summary is a permanently blank catalog card and reddens `test_release_entries_have_summary`; dev rows are exempt), and a first release mints its summary from the tagged `plugin.json` when the catalog has nothing curated to carry — curated text always wins, and a manifest value that is not a sane single line (blank, over 240 characters, or multi-line) is dropped whole, never truncated. |
| `author` | no | Catalog-declared author/owner. |
| `tags` | no | Bounded tags (lowercase-alnum `[._-]` charset, each tag at most 50 characters total, max 20 per entry — both bounds are the schema's, and a test re-derives them from [`plugins.schema.json`](plugins.schema.json), so this row reddens if the schema moves and README drifts); the updater unions repo topics (minus a dynamic majority-family denylist **and** an owner-curated static floor such as `media-server`/`plex`/`composer-package`) with curated tags (minus the static floor only). |

### Trust fields

Five entry fields speak about trust — `verified`, `deprecated`, `yanked`,
`deprecationMessage` and `retired` — and the field-table rows above carry only a
one-sentence definition of each. The law lives here.

**None of the five reaches enforcement today.** The server's `CatalogEntry`
parses eleven fields and drops all five, so the install gate is the **pin
itself**: the server verifies downloads against `ref` + `artifactSha256`,
recomputes the wire `verified` from pin presence (`CatalogEntry::verified()`) and
refuses only an incomplete pin — the operator override for that refusal is
`PHLIX_PLUGINS_ALLOW_UNVERIFIED=1`, and it is a server-side env on the operator's
box, not a catalog field. That is why dev-channel entries — always
`verified: false` — are still installable: they carry complete fresh pins.

**`verified` — the attestation, and what resets it.** Auto-discovered entries
start `false`; a human catalog maintainer's review flips it to `true`. The
updater RESETS a carried `true` to `false` as a re-attestation event whenever an
auto pin move is not a fast-forward of the previously pinned commit, a tag is
recreated (same version, different commit), or the roll-forward moves the pinned
version farther than the carry cap of `VERIFY_CARRY_MAX_STEPS` (3) release steps
from the attested one — an attestation too old to bound is never silently
inherited. A dev attestation can never launder trust onto a release row.

**`retired` — per-NAME, and enforced as data, not as a field.** The only
registry-side stop that works today is `.retired` in
[`scripts/admission-allowlist.json`](scripts/admission-allowlist.json) (the
retirement ledger — SSOT): the updater **skips** the name's discovery and
**prunes** any rows it still holds on every run, and
[`scripts/catalog-gate.jq`](scripts/catalog-gate.jq)'s `RETIRED_NAMES` arm
refuses any re-add, hand-re-adds included. So a `retired: true` row never ships
in `plugins.json` (the schema keyword exists for forked/transitional catalogs
that mark retirement in place), and the stop it buys is **whole-name**: it nukes
every entry of that plugin, release and dev alike.

**Blocking one released version — what an operator can do TODAY.** There is no
per-version kill-switch: `deprecated` / `yanked` are exactly that vocabulary, but
the server parses neither, so withdrawing one bad release has two options, and
neither is clean:

- **Retire the name** — add it to `.retired` in the admission allowlist (a human
  commit; the next updater run prunes both its rows and the gate refuses any
  re-add). This blocks the bad version, but it also blocks every other version
  of that plugin, including the good ones, and it cannot be scoped narrower.
- **Wait for the author's re-tag** — ask the plugin's author to cut the next
  semver tag; the 6-hourly updater re-pins the release entry forward and the
  stale-version cleanup removes the withdrawn row. This is the proportional
  answer, and it is not under the registry's control — the pin moves only when
  the author moves.

Deleting the row from `plugins.json` is not an option: the next updater run
re-mints it while the repo's topic and its admission-allowlist entry both hold.
And remember the whole catalog resolves at a pinned release tag
([Publishing a catalog release](#publishing-a-catalog-release-what-servers-actually-read)),
so even a landed revocation reaches installs only after the next tag and server
pin move.

**Tracked follow-up.** Turning `deprecated` / `yanked` into controls is a
**server-side parse** of those fields in phlix-server's `CatalogEntry` (and a
wire/UI surface for `deprecationMessage`) — the deferral this section discloses
rather than papers over. Until that lands, the honest reading of all five fields
is: vocabulary for humans and forks, controls for nothing.

**Manifest-side note (`signature`) — recorded triage.** The `signature` key in each
plugin's own `plugin.json` — the manifest `validate-catalog.yml`'s blocking manifest job checks
against the phlix-shared contract — is optional in the
phlix-shared manifest contract: either a `sha256:<64-hex>` string or `null`, never in the required
set, and the server's `SignatureVerifier` treats a missing key and a `null` value identically
(accepted as unsigned, with a warning log). The official cohort's manifest shape is split at the
pins this catalog carries (re-counted 2026-12-23 across all 20 names — 40 entries,
release and dev refs alike — each name's two refs agree): sixteen names carry `"signature": null` —
`phlix-plugin-anidb`,
`phlix-plugin-myanimelist`, `phlix-plugin-omdb`, `phlix-plugin-opensubtitles`,
`phlix-plugin-example` (the copy-me template new plugins start from) and all eleven `ui-theme`
plugins — while four carry no key at all (`phlix-plugin-trakt`, `phlix-plugin-lastfm`,
`phlix-plugin-anilist`, `phlix-plugin-musicbrainz`). Both shapes validate
and install identically, so this is cosmetic drift, not a defect — recorded here as **deliberately
unnormalized** pending the owner signature-policy ruling, which will decide
whether to normalize the cohort or retire the copy-me `null` from the example.

The official catalog is the trust root: any change to a `ref` is a reviewable
git diff, so a malicious silent rewrite of an install target is visible in
history. Operators adding their own catalog SHOULD pin `ref` + `artifactSha256`
or the server will refuse the install in default-deny mode.

One consequence of GitHub's event model worth knowing (and the reason the
updater carries its own gate): commits pushed by the updater's `GITHUB_TOKEN`
do **not** re-trigger workflows — GitHub skips workflow starts for bot pushes
made with that token. The bot's own pushes therefore pass only the structural
gate (`scripts/catalog-gate.jq`, re-run inside the updater as a pre-push step:
valid input, canonical order, pair uniqueness, schema-shape mirror,
dev-never-verified) at push time. `validate-catalog.yml` reaches bot-era content
by its other triggers: its three data-trust legs — ajv's full schema check, the
pin-drift re-hash and the blocking manifest-contract gate — **and the pytest
suite** run on every HUMAN
push and PR **and on a daily schedule** (`47 6 * * *` UTC, clear of the
updater's 06:00 run window), which re-attests `master` as of its checkout with
no human push needed; the pytest suite executes repo Python, and a schedule run
checks out master's own bytes, so it stays inside the M-06 boundary (fork PRs
still never run it). Only the updater-sim leg — it executes repo PHP — is
push/same-repo-PR only, **not on schedule**. So a bot-era
regression reaches a red gate at the next daily attestation, or sooner at the
next human push (e.g. the review push of a bot commit). Trust-boundary decisions the structural
gate cannot make (lineage of a carried `verified`, org ownership of a fetch
target) are enforced inside the updater itself — see its workflow header.

## How the catalog is regenerated (`update-checksums.yml`)

Despite the file name, the scheduled workflow
([`.github/workflows/update-checksums.yml`](.github/workflows/update-checksums.yml))
is a **catalog generator**, not a checksum fixer: it rebuilds every *discovered*
plugin's entry from the plugin repo's current state, then pushes when anything
moved.

Admission runs on a four-rung trust ladder, and each rung is curated by a
different actor:

- the **topic** (self-declared by a repo owner) makes a plugin *visible*;
- the **admission allowlist** (`scripts/admission-allowlist.json`, owner-curated
  through human commits) makes it *catalog-eligible*;
- the **pin + digest** (`ref` + `artifactSha256`, mechanical, re-verified on
  every download by the server) makes it *installable*;
- the **`verified` attestation** (a human catalog maintainer's review) vouches
  for its *content*.

- **Admission contract:** discovery makes a repo visible; admission is the
  second, curated gate. A repo enters the catalog iff it is in the `detain`
  org, carries the `phlix-plugin` topic, is **not archived** (the Phase A topic
  search keeps only `archived == false`; Phase B re-confirms the repo is still
  `detain`-owned at that name) **and** is listed in the admission allowlist
  [`scripts/admission-allowlist.json`](scripts/admission-allowlist.json) —
  owner-curated, human commits only, three lists: `.admit` (catalog-eligible),
  `.pending` (queued for review — an open proposal, no new one needed), and
  `.retired` (declined: never admitted, never re-queued, and any `plugins.json`
  rows the name still holds are PRUNED at write-back — `.retired` is the
  retirement ledger, so a retired identity never ages in place as an
  installable entry; S-registry-05). The gate is fail-closed: a missing file, unparseable JSON,
  or malformed list shape aborts the run rather than fall back to topic-only
  admission. A discovered
  repo that is simply unlisted never touches `plugins.json` — it is routed to
  a pending admission PR (next bullet). Before writing an entry the updater
  gates only the **pin-time subset**
  of the manifest contract: a parseable `plugin.json` whose `name` (if present;
  the tagged re-check requires it) equals the repo name and matches the
  plugin-name pattern, a `type` the catalog enum can represent, and a semver
  `phlix_min_server_version` (the release leg re-checks name / min-server /
  semver version on the TAGGED manifest and degrades to dev-only on failure).
  Full phlix-shared manifest-schema conformance is **not** checked by the
  updater — it is the downstream blocking manifest job in
  `validate-catalog.yml`, on human pushes/PRs and the daily schedule (see the
  trust-root note above). A repo that is archived or loses its topic drops out
  of discovery: its existing entries are kept unchanged (named every run in a
  `WARN … absent from discovery` line), not removed — unless the name is also
  `.retired`, whose rows the retirement prune deletes — see *Hand-repinning* below.
- **Pending admission proposals:** when discovery returns a valid plugin-named
  repo that is neither admitted, already queued (`.pending`), nor declined
  (`.retired`), the run records it in `pending-admissions.json` (a workspace
  artifact, not a catalog change) and a follow-up step opens one PR per name on
  its own branch `admission-pending/<name>` that adds the name to the
  allowlist's `.pending` list. Merging such a PR only **queues** the name;
  moving it into `.admit` admits it (the next scheduled run then catalogs it at
  the default-deny `verified: false` start state), moving it into `.retired`
  declines it permanently, and closing the PR without an allowlist edit simply
  means the next discovery run re-proposes it. The proposal step edits the
  allowlist through the GitHub contents API on the proposal branch — the
  generated `plugins.json` and its canonical gate are never touched by it —
  and it is a signal, never a gate: every per-name failure is a warning and a
  continue, so the checksum refresh stays green regardless.
- **Per discovered plugin:** a `release` entry at the latest semver tag (version
  read from that tag's `plugin.json`, `ref` = the tag commit, `artifactSha256` =
  sha256 of the codeload `archive/<ref>.tar.gz` bytes), plus a `dev` entry pinned
  to the default-branch HEAD (`version` literal `"dev"`, always
  `verified: false`). Release entries whose version no longer matches the latest
  tag are removed (stale-version cleanup); repo tags sync into `tags` on **both**
  the release and dev entries, minus a dynamic majority-family denylist and the
  owner-curated static floor.
- **Curated fields survive roll-forwards:** `title` (three tiers: the entry's
  own non-empty title > a curated title carried from a same-name sibling entry,
  release entries preferred > derived from the repo name), `summary`
  and `description` carry forward; `verified` carries only while the pin ADVANCES
  along fast-forward lineage AND the roll-forward stays within the carry age cap
  of `VERIFY_CARRY_MAX_STEPS` (3) release steps — the distance of the highest
  changed semver component between the pinned versions (1.0.0→2.0.0 is ONE step,
  1.0.0→1.0.4 is FOUR) — while a recreated tag (same version, new commit), a
  non-ancestor pin move, a past-cap jump, or a pin whose age cannot be bounded
  (a backwards move, or a pinned version outside the semver grammar) resets it
  to `false` (re-attestation, see the workflow header). New auto-discovered entries start `verified: false`.
- **Triggers:** a 6-hourly cron and a push to `master` (the only branch). The
  former `repository_dispatch` type `plugin-push` trigger is **retired**
  (plugins-020): it was fireable by every write-scope principal and no sender
  in the estate named its caller, so the run now starts only on the schedule or
  on a catalog push. A stray `POST /dispatches` still returns 204 and does
  nothing.
- **Shape:** one PHP-first job (`shell_exec` of `gh`/`curl`/`sha256sum` — no
  Python there by owner law), self-gated before push via
  `scripts/catalog-gate.jq` because its own `GITHUB_TOKEN` pushes do not re-run
  CI (see the trust-root note above).

### Hand-repinning — and what survives the bot

For plugins the updater **discovers** (the official set), pins are derived, not
authored:

- A release entry's `ref`/`artifactSha256`/`version` follow the plugin's
  **semver tags**. Hand-pinning a discovered release entry to an untagged commit
  is deleted or re-pinned by the bot on the very next run — the stale-version
  cleanup sees a version that doesn't match the latest tag.
- A `dev` entry re-pins to HEAD every run; hand edits there don't survive
  either (that is the channel's purpose).
- To move an official pin: cut the tag in the plugin repo (release), or push the
  default branch (dev) and let the next 6-hourly updater run re-pin it — the
  out-of-band `plugin-push` dispatch is retired (plugins-020), so a push waits
  on the cron, at most six hours. Do not edit `plugins.json` by
  hand for discovered plugins.

Entries the updater does **not** discover — your own fork's catalog, or a plugin
whose repo lost its topic — are never touched, and there the manual recipe is
authoritative. `ref` and `artifactSha256` **must always move in lockstep** —
they describe the same commit:

```bash
# 1. resolve the new commit sha
ref=$(git ls-remote https://github.com/detain/phlix-plugin-<x> HEAD | cut -f1)

# 2. recompute the tarball digest for THAT commit — CI-faithful legs, the same
#    idiom as the pin-drift job: download to a temp file with curl's OWN exit
#    deciding (-f fails on HTTP errors, --retry 3 rides out CDN hiccups,
#    --max-time bounds the fetch), prove the bytes are an intact gzip stream,
#    and only then hash the FILE. Never pipe the download into the hasher: a
#    pipeline reports the hasher's exit, so a failed fetch hashes the EMPTY
#    stream and mints a confident-but-fake digest (review CAT-3).
t=$(mktemp)
curl -fL --retry 3 --max-time 120 -o "$t" \
  "https://github.com/detain/phlix-plugin-<x>/archive/$ref.tar.gz" \
  && gzip -t "$t" \
  && sha=$(sha256sum "$t" | cut -d' ' -f1)
rm -f "$t"

# 3. read the plugin's semver at that ref (from its plugin.json) and update
#    "ref", "artifactSha256" and "version" together in plugins.json
```

Compute `artifactSha256` **only** from the archive-form tarball shown in step 2 —
`https://github.com/<owner>/<repo>/archive/<ref>.tar.gz`. GitHub's *API* tarball
endpoint (`https://api.github.com/repos/<owner>/<repo>/tarball/<ref>`) serves
**different bytes** for the same commit, so its digest never matches a
codeload-based pin and bumping with it poisons the entry (this exact mix-up
poisoned every pin in the catalog once; CI's pin-drift job hashes the
archive form).

Never bump `ref` without recomputing `artifactSha256` (and vice versa); CI
validates shape, sort order and every pinned plugin's `plugin.json` manifest,
the blocking pin-drift job re-hashes each pinned tarball on pushes, and the
server rejects an install whose downloaded bytes do not hash to the recorded
`artifactSha256`.

## Publishing a catalog release (what servers actually read)

Server-side Phlix does **not** track this repo's `master`. The stable channel
resolves the official catalog at an immutable release *tag* pinned in server
code — `CatalogSourceResolver::OFFICIAL_PINNED_REF` in
[phlix-server](https://github.com/detain/phlix-server) (operators can override
that ref with the `PHLIX_PLUGINS_CATALOG_REF` environment variable). Bot commits
and reviewed merges to `master` therefore change what *reviewers* see, not what
*installs* happen — do not treat a "review those commits" style push as a
release action.

To publish catalog changes to operators:

1. Land them on `master` (a human push, or the updater's refreshed push).
2. Cut a catalog release tag here (semver, e.g. `v2.5.0`) — release waves are
   maintainer-scheduled; the automation never tags.
3. Bump `OFFICIAL_PINNED_REF` in phlix-server to the new tag (or have operators
   set `PHLIX_PLUGINS_CATALOG_REF`).

The nightly validation run watches this ritual for drift (tag-currency leg of
the validate-catalog schema job): it names any local release tag missing from
origin's published set, and emits a `::warning::` annotation when `master`
leads the newest published `vX.Y.Z` tag by 20 or more commits. It is
disclosure-only — a lagging tag never reddens CI, because publishing stays a
human call — but a warning there means the catalog content reviewers see is
not what installs actually resolve: the v2.4.0 era carried 144+ commits beyond
the pinned tag with nothing saying so. When you see the warning, cut the next
release tag and bump the server pin.

## Validating locally

```bash
# ajv-cli needs ajv-formats for the "uri" format keyword — exact versions, the
# same pins the CI schema job uses (floating @5/@2 re-resolve to upstream-next):
npx --yes -p ajv-cli@5.0.0 -p ajv-formats@3.0.1 ajv validate \
  --spec=draft2020 -c ajv-formats -s plugins.schema.json -d plugins.json
# or with check-jsonschema:
#   python3 -m pip install check-jsonschema
#   check-jsonschema --schemafile plugins.schema.json plugins.json

# The canonical-order / (name,version) dedup / shape-mirror gate (single source
# of truth — the same script CI runs, and the updater runs before pushing):
jq -e -r -f scripts/catalog-gate.jq plugins.json
```

The same assertions (schema conformance, canonical order, `(name, version)`
uniqueness, `ref`/`artifactSha256` lockstep and format, `dev` entries never
`verified`) — plus tripwires pinning the CI workflows' own trust laws — are
covered by the pytest suite in [`tests/test_catalog.py`](tests/test_catalog.py)
(fixtures in [`tests/conftest.py`](tests/conftest.py), config in [`pytest.ini`](pytest.ini)):

```bash
# --require-hashes installs exactly the hash-locked closure CI installs
# (pytest + ruff + jsonschema — no coverage tooling: CI runs bare pytest,
# review phlix-plugins-026 / S-plugins-025):
python3 -m pip install --require-hashes -r requirements-test.txt
python3 -m pytest tests/ -v --tb=short
# The CI pytest job also lints the repo Python it executes; run the same leg:
python3 -m ruff check tests/
```

## Exercising the updater locally (simulation)

The updater is a single committed PHP script — `scripts/update-checksums.php`
(S-registry-03 extracted it verbatim from the old YAML heredoc so it is
lintable, diffable, and testable as a file; `update-checksums.yml` is now a
thin caller). It is fully runnable **off** GitHub Actions: live CI invokes it
with no arguments and env-only configuration, and the same environment seams
drive it against fixtures — plus a first-class `--sim` mode that bundles the
fixture staging (documented below). Six `PHLIX_*` simulation seams steer the
script, alongside `GITHUB_WORKSPACE` (not a sim seam — the Actions variable
naming where the rewrite and the `pending-admissions.json` queue artifact are
**written**; `GITHUB_OUTPUT` / `GITHUB_STEP_SUMMARY` are optional and
simply skipped when unset):

| Env var | Effect |
|---|---|
| `PHLIX_DISCOVERY_JSON` | JSON array of repo names — replaces the Phase A `gh api` topic search wholesale, so the org / topic / not-archived filter does not apply (each name must still pass the plugin-name guard). CI never sets it; unset or blank → discovery runs the live `gh api` search (needs an authenticated `gh`) |
| `PHLIX_SKIP_FETCH` | any non-empty value — Phase B reads fixture state files instead of `gh`/`curl` |
| `PHLIX_STATE_DIR` | where the Phase B state files AND the pristine `plugins.json` are read from (default `/tmp` — exactly what CI uses) |
| `PHLIX_PHASE_B_ONLY` | any non-empty value — stop after Phase B, so Phase C merges can be re-run against the same captured state |
| `PHLIX_ADMISSION_ALLOWLIST` | path to a fixture admission-allowlist JSON (`admit` / `pending` / `retired` arrays) — overrides the `scripts/admission-allowlist.json` a CI run loads from the checkout; names outside `.admit` are never merged, unlisted ones queue into the pending artifact instead. A missing file, unparseable JSON, or malformed list shape aborts the run fail-closed — the admission gate never silently opens |
| `PHLIX_SIM_LINEAGE_JSON` | JSON object mapping `'<name> <oldRef> <newRef>'` to a gh-compare status (`ahead` / `identical` / `diverged` / `behind` / `unknown`) — feeds the `releaseLineageOk` trust gate without a live `gh` call. An unlisted pair decodes to `unknown`, the fail-closed answer, exactly like a gh error in live mode. CI never sets it; `--sim` sets it only when the fixture carries a `lineage` map |
| `GITHUB_WORKSPACE` | not a sim seam: the directory the rewritten `plugins.json` is **written** to (unset or blank → `.`, the current directory). In sim always point it at the scratch dir — run from the repo root without it, a changed run rewrites the checkout's `plugins.json` |

```bash
scratch=$(mktemp -d /tmp/opencode/phlix-plugins-sim.XXXXXX)

# 1. the script is committed — lint it directly (no extraction step anymore)
php -l scripts/update-checksums.php

# 2. fixtures: one discovered plugin pinned at a syntactically valid HEAD
#    (state-file layout documented in the script's skip-fetch branch; digests
#    may be literal test values in sim — Phase B is skipped, nothing re-hashes
#    them)
cp plugins.json "$scratch/plugins.json"
#    the admission gate must be pointed at a fixture allowlist — the default
#    path is the checkout's scripts/admission-allowlist.json; CI reads that,
#    a sim usually wants a small one admitting just the simulated name
printf '{"admit":["phlix-plugin-anidb"],"pending":[],"retired":[]}\n' > "$scratch/allowlist.json"
printf '%s\n' "$(printf 'a%.0s' $(seq 1 40))" > "$scratch/ref_phlix-plugin-anidb.txt"
printf '%s\n' "$(printf '0%.0s' $(seq 1 64))" > "$scratch/sha256_phlix-plugin-anidb.txt"
printf '%s\n' '["anime","metadata"]' > "$scratch/topics_phlix-plugin-anidb.json"

# 3. run the merge with GITHUB_WORKSPACE pointed at the SCRATCH copy — never
#    the checkout (the pristine read comes from PHLIX_STATE_DIR, the write goes
#    to GITHUB_WORKSPACE; both are $scratch here) — and read the rewrite back
#    as a diff. The run also writes $scratch/pending-admissions.json: the
#    admission queue artifact (names discovered but unlisted — empty here,
#    since the fixture allowlist admits the one simulated repo)
PHLIX_STATE_DIR="$scratch" PHLIX_SKIP_FETCH=1 PHLIX_DISCOVERY_JSON='["phlix-plugin-anidb"]' \
  PHLIX_ADMISSION_ALLOWLIST="$scratch/allowlist.json" \
  GITHUB_WORKSPACE="$scratch" php scripts/update-checksums.php
diff "$scratch/plugins.json" plugins.json
```

### Fixture-driven `--sim` runs

`--sim` packages the staging above into one invocation so the security laws
(verified carry, trust reset, stale removal, dev-never-verified) are exercised
as behavior, not as strings:

```bash
php scripts/update-checksums.php --sim \
  --fixtures tests/fixtures/updater/carry_verified.json \
  --out /tmp/reg03.json --log /tmp/reg03.log
jq -f scripts/catalog-gate.jq /tmp/reg03.json   # the sim output is gate-canonical
```

A fixture document carries `plugins` (baseline catalog), `discovery`,
`allowlist` (`admit` / `pending` / `retired`), `state` (per-repo skip-fetch
inputs: `ref`, `sha256`, optional `manifest` / `topics` / `tagged`), and an
optional `lineage` map. The script materializes it into a scratch dir, points
the seams above at it (`PHLIX_SIM_LINEAGE_JSON` additionally feeds the
gh-compare trust gate — an unlisted pair fails closed to `unknown`, exactly
like a gh error in live mode), captures the log (`--log`, default
`--out`.log), and ALWAYS writes the final sorted catalog to `--out` (the live
write-back only fires on changes). Sim-usage failures exit **2**, never
status 1 — status 1 is reserved for the enumerated live robustness classes.

Committed fixtures live in `tests/fixtures/updater/`. Each maps to one law
and its attesting leg:

| Fixture | Law exercised (as behavior, not strings) | Attesting leg |
|---|---|---|
| `author_carry.json` | the manifest is the author authority; `detain` is only the fallback where it cannot speak; junk authors are dropped whole, never truncated; a stationary upsert converges onto the manifest value | pytest `test_updater_fixture_author_carry` **and** the script's own `--fixture-test author_carry` seam |
| `carry_cap.json` | the carry-age cap: an N+1-step roll-forward over `VERIFY_CARRY_MAX_STEPS` (3) resets `verified` despite fast-forward lineage; exactly-at-cap carries; a backwards move and a non-semver pin fail closed on unbounded age | the script's self-verifying seam `php scripts/update-checksums.php --fixture-test carry_cap` ONLY — pytest deliberately does NOT drive this fixture; the seam runs a child `--sim` and asserts every carry/reset outcome exactly (exit 2 on any divergence, mirroring the sim-usage class) |
| `carry_dev_launder.json` | a dev attestation can never launder trust onto a release row: the carry fallback excludes dev entries | pytest `test_updater_fixture_carry_dev_launder` |
| `carry_verified.json` | a clean semver roll-forward over mapped `ahead` lineage carries `verified` (and the hand-authored summary) with no TRUST line at all | pytest `test_updater_fixture_carry_verified` |
| `dev_churn.json` | the dev refresh re-pins to HEAD — whose manifest is the author authority — while the stationary release row stays put | pytest `test_updater_sim_output_scenario_shapes` |
| `dev_reset.json` | the dev channel never carries trust: a poisoned baseline `dev` row with `verified: true` is forced back to `false` | pytest `test_updater_fixture_dev_entry_never_verified` |
| `lifecycle_carry.json` | `deprecated` / `yanked` / `deprecationMessage` are author curation — carried through roll-forward and dev refresh, never re-decided by automation; fresh entries land unflagged | pytest `TestLifecycleCarry` |
| `new_name.json` | a fresh plugin mints as a release+dev pair at the new pins | pytest `test_updater_sim_output_scenario_shapes` |
| `reattested_verified.json` | recreated-tag status discrimination is exact-string: `identical` accepts, anything else — here `diverged` — resets with the full law sentence | pytest `test_updater_fixture_reattested_verified_identical_vs_diverged` |
| `release_lineage_ok.json` | the lineage gate fires on a moved roll-forward pin: a mapped `ahead` carries trust; an unlisted pair fails closed to `unknown` and resets | pytest `test_updater_fixture_release_lineage_ahead_and_missing` |
| `roll_forward.json` | roll-forward is a move, not an append: `version` / `ref` / `artifactSha256` follow the latest tag and curated fields ride along | pytest `test_updater_sim_output_scenario_shapes` |
| `same_version_non_lineage.json` | a non-descendant retag HOLDS the pin and the whole install contract (a refused manifest rewrites no byte); a descendant retag moves the pin; an empty old ref re-mints instead of being held blank | pytest `test_updater_fixture_same_version_non_lineage_holds_the_pin` |
| `same_version_trust_reset.json` | a recreated tag (same version, new commit) with the lineage seam unavailable is the plain semver-immutability trust event — reset, with no fabricated hold | pytest `test_updater_fixture_same_version_repin_resets_trust` |
| `stale_remove.json` | stale-version cleanup: every release row neither dev nor at the latest tag version is removed, each with its own REMOVE line | pytest `test_updater_fixture_stale_releases_are_removed` |

On top of those per-fixture legs, EVERY fixture rides the CI `updater-sim`
loop in `validate-catalog.yml` for the output contract — idempotent
double-run byte identity, schema conformance, the blocking jq gate, and
canonical entry key order — and `test_updater_sim_loop_is_zero_drop` pins
the loop list, the `SIM_CONTRACT_FIXTURES` mirror and the fixture directory
against each other, so no committed fixture can join the fleet unattested.

A `manifest_<name>.json` fixture (the plugin's `plugin.json` at the ref) makes
the run behave like production for the title/type/version/minServerVersion
paths; without one, the merge SKIPs the repo at the manifest gate, which is
itself a useful thing to see locally.

## Want your plugin listed?

Six lines, in order — the machinery behind each is documented above:

1. Publish the repo with the **`phlix-plugin` topic** — discovery is a topic search, so an untopiced repo is invisible to the catalog.
2. Tag a **semver release** (`v1.2.3`): the release entry's version, `ref` and pin all come from that tag, never from a branch.
3. Ship a `plugin.json` **at the tag** that satisfies the phlix-shared manifest contract — [`schemas/manifest.schema.json`](https://github.com/detain/phlix-shared/blob/master/schemas/manifest.schema.json) — the same schema the blocking CI manifest job and the server's installer check.
4. In that manifest, set `name` **equal to the repo name**, a `type` the catalog enum can represent, and a semver `phlix_min_server_version`; a tag whose manifest fails this contract is kept as a dev entry only.
5. Wait for the **admission PR**: discovery opens one per unlisted name (`admission-pending/<name>`, adding the name to the allowlist's `.pending` list), and a maintainer moves it into `.admit` — topic alone never puts bytes in `plugins.json`.
6. The next updater run mints your pins at **`verified: false`** (default-deny start state); a human catalog maintainer's review is what turns that column to `true`.

## Add your own

Fork this repo (or create your own), edit `plugins.json` (keeping it valid
against `plugins.schema.json` — pin `ref` + `artifactSha256` + `version` per
entry), and add its URL as a plugin source in the Phlix admin **Plugins**
section.

**On a fork, delete or disable `.github/workflows/update-checksums.yml` before
enabling Actions.** The updater is hardcoded to the `detain` org end to end
(org-scoped discovery, detain tarball fetches, `repo`-field construction): left
enabled it would rewrite your `plugins.json` into a copy of the official catalog
— it now aborts with an error step instead of doing that silently, but the
correct fork posture is removal. The rest of the toolchain is fork-safe with one
edit: relax the `^https://github\.com/detain/` repo pattern in
`plugins.schema.json` (and the same mirror in `scripts/catalog-gate.jq`) to your
own org.

## License

MIT — see [LICENSE](LICENSE).
