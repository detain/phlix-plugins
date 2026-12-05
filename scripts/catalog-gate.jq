# scripts/catalog-gate.jq — the canonical STRUCTURAL gate for plugins.json.
#
# Single source of truth shared by BOTH workflows:
#   - validate-catalog.yml runs it as the blocking sort/dedup/shape step, and
#   - update-checksums.yml re-runs it on the COMPUTED plugins.json immediately
#     before the bot push (GITHUB_TOKEN commits do not re-trigger CI, so the
#     push must carry its own gate — review phlix-plugins__devops M-01).
#
# Every refusal message on stderr carries the unified REFUSE: token — one
# refusal vocabulary across the validation surfaces (review phlix-plugins-038
# / S-registry-27): the gate, the updater's fail-closed arms and the workflow's
# own refusal echoes all speak REFUSE, so an operator grep finds every hard
# validation stop with one pattern.
# Fails loudly (halt_error 1 → jq exit 1) when:
#   * plugins.json is unparseable (jq itself exits non-zero on bad JSON),
#   * .plugins is missing/not an array/EMPTY — a zero-entry loop is never a
#     validation (vacuous-pass refusal, review phlix-plugins__devops M-03),
#   * an entry marks deprecated:true without a non-blank deprecationMessage —
#     the updater CARRIES lifecycle curation and never re-decides it, so this
#     arm is the last line against a bare flag shipping with no human "why"
#     (phlix-plugins-011 / S-registry-10),
#   * an entry violates the plugins.schema.json core shape: required fields
#     (minServerVersion included, M-PHLIX-PLUGINS-13),
#     name/ref/artifactSha256/repo/version patterns, type enum, the tags
#     charset/count bounds (M-PHLIX-PLUGINS-12), and the
#     dev-entries-are-never-verified law,
#   * an entry's `name` does not equal its repo basename — the updater always
#     derives repo as 'https://github.com/detain/' + name, so a mismatch is a
#     hand-edited entry CLAIMING one plugin while POINTING at another repo
#     (supply-chain mislabel); NAME_BASENAME_OVERRIDES below is the only
#     lawful exemption — law added by S-registry-07 (phlix-plugins-008),
#   * entries are out of canonical order (name asc, dev last within name,
#     version tie-break — byte-equivalent to the update-checksums PHP usort
#     comparator AND to the jq sort the old inline gate pinned),
#   * a (name, version) pair is duplicated, or
#   * MORE THAN TWO ENTRIES SHARE A NAME — the per-name cap the schema's
#     `version` description states ('A plugin appears at most twice: one
#     release entry (semver) plus one dev entry ("dev")'). Unique
#     (name, version) pairs alone cannot catch it: a third row with a fresh
#     semver carries a unique pair, so the cap needs its own refusal arm
#     (review phlix-plugins-018; the schema text only asserted the law before).
#   * an entry's optional `channel` marker disagrees with the channel IMPLIED
#     by its version (dev rows must mark "dev", release rows "release"; absent
#     is lawful — the implied form), or two rows under one name derive the SAME
#     channel: the (name, version) dedup plus the two-entry cap still accept a
#     name carrying TWO release rows with distinct semvers, and a per-channel
#     consumer (finding phlix-plugins-002: server pinFor takes the FIRST
#     verified row per name, so a shadowed dev twin never delivers) needs the
#     (name, channel) pair itself unique. Derived channel = explicit channel
#     where present, else version-literal (dev/else release). S-registry-02.
#   * two DIFFERENT names collide as NEAR-DUPLICATES — one is a PREFIX of the
#     other (the squatter shape: 'phlix-plugin-trakt2' beside 'phlix-plugin-trakt')
#     or the two become EQUAL once '-'/'_' are stripped (hyphen-fold:
#     'phlix-plugin-foo-bar' vs 'phlix-plugin-foobar') — unless the pair is
#     listed in NEAR_DUP_ALLOWLIST below. Each pair is compared once per
#     DISTINCT-NAME couple, so unrelated sibling suffixes (trakt2 vs trakt3)
#     never collide; the law makes every new neighborhood an owner decision
#     instead of a silently accepted catalog shape (review phlix-plugins-019;
#     owner-ruled exemptions live in NEAR_DUP_ALLOWLIST below and are mirrored
#     in scripts/admission-allowlist.json .near_duplicate — the ledger is empty
#     today because the phantom-mint retirement pruned its pair, S-registry-05).
#     S-registry-17.
#   * an entry carries the name of an OWNER-RETIRED identity (RETIRED_NAMES
#     below, mirroring scripts/admission-allowlist.json .retired) — retirement
#     is data, so a retired plugin must never occupy plugins.json: the updater
#     prunes its rows, and this arm refuses hand-re-adds that skip the
#     allowlist edit (S-registry-05 / phlix-plugins-007).
#   * the document or an entry violates a schema keyword the older mirror
#     arms did not reach (S-registry-15 / phlix-plugins-015, full schema
#     parity): the top level must carry schemaVersion as the number 2 (schema
#     const), a non-empty string name (required + minLength 1), string
#     description/homepage when present, and NO key outside TOP_KEYS
#     (additionalProperties false); an entry must carry maxServerVersion as a
#     SEMVER-matching string when present, booleans for verified/deprecated/
#     yanked/retired when present, strings for summary/description/
#     deprecationMessage/author when present, and NO key outside ENTRY_KEYS
#     (the entry-level additionalProperties law). TOP_KEYS/ENTRY_KEYS mirror
#     plugins.schema.json's property lists and the schema_parity family in
#     tests/test_catalog.py enumerates the schema↔gate keyword diff, so a
#     schema keyword can never gain a live ajv law without this mirror.
#
# The ajv JSON-Schema step remains the authoritative FULL-schema check; this
# mirror exists so the PHP-first updater can gate without pulling a Node
# toolchain into its job. Since S-registry-15 the mirror carries full
# STRUCTURAL parity with the schema (both levels closed, every type/pattern/
# const keyword enforced); the ajv leg additionally checks the format
# annotations, which this file deliberately does not re-implement. Keep both
# in sync when the schema contract moves (tests/test_catalog.py runs this file
# against the live catalog as a tripwire).
#
# SEMVER below is bound BYTE-FOR-BYTE to plugins.schema.json
# $defs.plugin.properties.minServerVersion.pattern (S-registry-08 /
# phlix-plugins-009: the old loose prerelease arm accepted a leading-
# zero numeric identifier, which the schema rejects). The parity family
# in tests/test_catalog.py asserts this byte-equality on all three
# readers; move the schema, move this with it.

def SEMVER: "^(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)(?:-(?:(?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\\.(?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?(?:\\+[0-9a-zA-Z-]+(?:\\.[0-9a-zA-Z-]+)*)?$";
def VERSION: "^(?:dev|" + (SEMVER[1:-1]) + ")$";
def TYPES: ["metadata-provider","scrobbler","subtitle-provider","notifier","player","integration","ui-theme"];
def NAME_RE: "^phlix-plugin-[a-z0-9][a-z0-9-]*$";
def REPO_RE: "^https://github\\.com/detain/phlix-plugin-[a-z0-9][a-z0-9-]*/?$";
def TAG_RE: "^[a-z0-9](?:[a-z0-9._-]{0,48}[a-z0-9])?$";
def TAG_MAX: 20;
def badstr($f; $re): (getpath([$f]) | (type == "string" and test($re)) | not);

# Entries named here are LAWFULLY exempt from the name/repo-basename law
# below (e.g. a time-boxed admission while a repo rename/redirect settles).
# The list is empty today. The updater can never emit a mismatch — it builds
# repo as 'https://github.com/detain/' . $name — so anything listed here is
# by definition a hand-curated override and must be justified in review.
def NAME_BASENAME_OVERRIDES: [];
# Owner-ruled NEAR-DUPLICATE exemptions (phlix-plugins-019 / S-registry-17).
# Every entry is a two-name couple in canonical order (the pair as produced by
# ascending sort of the distinct catalog names) that the owner has ACCEPTED as
# a known catalog neighborhood; the README carries the ruling prose. A new
# near-duplicate is therefore a decision, never an accident: admitting one
# requires an entry here AND the mirrored entry in scripts/admission-allowlist
# .near_duplicate (test_admission_near_duplicate_pairs_are_ruled pins the two
# views cannot drift). The list is EMPTY today: the one historical exemption —
# the bare 'phlix-plugin-phantom-mint' beside 'phlix-plugin-phantom-mint-theme'
# (owner ruling 2026-11-12) — expired when S-registry-05 retired the bare name
# and pruned its rows; the pair now convicts under BOTH the near-duplicate arm
# and the retired-name arm below. Re-admitting the bare identity would require
# a fresh owner ruling restoring this exemption AND dropping it from
# RETIRED_NAMES / .retired — retirement is the standing decision, not the pair.
def NEAR_DUP_ALLOWLIST: [];
# Owner-RETIRED plugin names (phlix-plugins-007 / S-registry-05): the catalog
# mirror of scripts/admission-allowlist.json .retired (the SSOT; a pin test
# refuses drift between the views). Membership is a string-array index over a
# BOUND name ($nm), never a bare index(.): inside `X | index(.)` the argument
# evaluates against X itself, so the self-match would convict every name (caught
# by the first live run of this arm). Do not list rows as objects either —
# jq's map-key sort of object values is the NEAR_DUP_ALLOWLIST trap this rule
# also dodges; retired entries are names, not pairs. The updater's retirement
# prune removes these rows every run; an entry reappearing here means a
# hand-edit bypassed both.
def RETIRED_NAMES: ["phlix-plugin-phantom-mint"];
# Schema-parity known-key sets (phlix-plugins-015 / S-registry-15): the mirror
# of plugins.schema.json's additionalProperties:false law at BOTH levels.
# These lists must equal the schema's property lists exactly — the
# schema_parity family in tests/test_catalog.py parses these defs and refuses
# any diff against the committed schema, so widening or narrowing the schema
# forces the gate mirror to move in the same wave.
def TOP_KEYS: ["schemaVersion", "name", "description", "homepage", "plugins"];
def ENTRY_KEYS: [
  "name", "title", "type", "summary", "description", "repo", "ref",
  "artifactSha256", "version", "channel", "minServerVersion",
  "maxServerVersion", "verified", "deprecated", "yanked",
  "deprecationMessage", "author", "tags", "retired"
];
# Optional-field type laws: enforced only where the key is PRESENT (absent
# optional fields are schema-legal); the required-field absence law is carried
# by the badstr arms, which reject a null read of a required key.
def strfield($k): (has($k) and ((getpath([$k]) | type) != "string"));
def boolfield($k): (has($k) and ((getpath([$k]) | type) != "boolean"));
# Repo basename; the optional trailing slash is stripped BEFORE capture so a
# "repo/" form (legal under REPO_RE) can never capture null and slip past.
def repo_basename: sub("/$"; "") | capture("/(?<b>[^/]+)$").b;

. as $doc
| ($doc.plugins) as $p
| if ($p | type) != "array" then
    "REFUSE: plugins.json has no .plugins array — refusing vacuous gate pass" | halt_error(1)
  elif ($p | length) == 0 then
    "REFUSE: plugins array is empty — refusing vacuous gate pass" | halt_error(1)
  else . end
# Top-level document arms (S-registry-15). The two vacuous-pass arms above
# stay FIRST on purpose: they are the named refusals the empty/non-array
# negative tests attribute to, and a payload whose .plugins is missing or
# empty must keep blaming the vacuity law, not a later parity arm.
| if ($doc | type) != "object" then
    "REFUSE: plugins.json top level is not an object — refusing vacuous gate pass" | halt_error(1)
  elif ($doc.schemaVersion) != 2 then
    "REFUSE: top-level schemaVersion must be the number 2 (plugins.schema.json const): "
    + ($doc.schemaVersion | tostring)
    | halt_error(1)
  elif ((($doc | has("name") | not)) or (($doc.name | type) != "string") or ($doc.name == "")) then
    "REFUSE: top-level name must be a non-empty string (plugins.schema.json required + minLength 1)"
    | halt_error(1)
  elif (((($doc | keys) - TOP_KEYS) | length) > 0) then
    "REFUSE: unexpected top-level key(s) — plugins.schema.json closes the catalog document (additionalProperties false; TOP_KEYS mirrors its property list): "
    + ((($doc | keys) - TOP_KEYS) | join(", "))
    | halt_error(1)
  elif (($doc | strfield("description")) or ($doc | strfield("homepage"))) then
    "REFUSE: top-level description/homepage must be strings when present (plugins.schema.json type)"
    | halt_error(1)
  else . end
| ($p | map(select(
    badstr("name"; NAME_RE)
    or (((.title | type) != "string") or (.title == ""))
    or badstr("type"; ".")
    or ((.type as $t | (($t | type) == "string" and ((TYPES | index($t)) != null))) | not)
    or badstr("repo"; REPO_RE)
    or badstr("ref"; "^[0-9a-f]{40}$")
    or badstr("artifactSha256"; "^[0-9a-f]{64}$")
    or badstr("version"; VERSION)
    or badstr("minServerVersion"; SEMVER)
    or (.version == "dev" and .verified == true)
    or ((.channel != null) and (.channel != (if .version == "dev" then "dev" else "release" end)))
    or ((.tags != null) and (
          ((.tags | type) != "array")
          or ((.tags | length) > TAG_MAX)
          or (([.tags[] | (type == "string" and test(TAG_RE))] | all) | not)
        ))
    # S-registry-15 entry-parity arms (phlix-plugins-015): every remaining
    # schema keyword the historical shape clause did not reach. maxServer
    # Version reuses the SEMVER authority (byte-equal to minServerVersion per
    # the schema, pinned by the semver_parity family — S-registry-08 owns
    # that def; nothing here moves it). The boolean/string clauses enforce the
    # schema's type law ONLY where the key is present; the keys-minus-
    # ENTRY_KEYS clause is the entry-level additionalProperties:false law.
    or (has("maxServerVersion") and badstr("maxServerVersion"; SEMVER))
    or (boolfield("verified") or boolfield("deprecated") or boolfield("yanked") or boolfield("retired"))
    or (strfield("summary") or strfield("description") or strfield("deprecationMessage") or strfield("author"))
    or (((keys - ENTRY_KEYS) | length) > 0)
  ))) as $bad
| if ($bad | length) > 0 then
    "REFUSE: " + (($bad | length) | tostring) + " malformed entry(ies): "
    + ([$bad[] | ((.name // "?") + "@" + (.version // "?"))] | join(", "))
    | halt_error(1)
  else . end
| ([$p[] | select(
    ((.name as $n | (NAME_BASENAME_OVERRIDES | index($n))) == null)
    and ((.repo | repo_basename) != .name)
  )]) as $mislabel
| if ($mislabel | length) > 0 then
    "REFUSE: name/repo-basename mismatch — entry `name` must equal its repo basename (NAME_BASENAME_OVERRIDES is the only exemption): "
    + ([$mislabel[] | (.name + " -> " + .repo)] | join(", "))
    | halt_error(1)
  else . end
| ([$p[] | select(.deprecated == true and ((.deprecationMessage // "") | test("^\\s*$")))]) as $flagless
| if ($flagless | length) > 0 then
    "REFUSE: deprecated entries with no deprecationMessage — a lifecycle flag must carry its human explanation (the updater carries the trio; the author sets it; phlix-plugins-011): "
    + ([$flagless[] | (.name + "@" + .version)] | join(", "))
    | halt_error(1)
  else . end
| ($p | map([.name, .version])) as $pairs
| ($p | sort_by([.name, (if .version == "dev" then 1 else 0 end), .version])) as $sorted
| ([$p | group_by(.name)[] | select(length > 2) | .[0].name]) as $overcap
| ([$p[] | [.name, (.channel // (if .version == "dev" then "dev" else "release" end))]]) as $twinKeys
| ([ ($p | map(.name) | unique) as $names
    | range(0; ($names | length) - 1) as $i
    | range($i + 1; $names | length) as $j
    | [$names[$i], $names[$j]]
    | select(
        (.[0] as $a | .[1] as $b
         | ($b | startswith($a))
         or ($a | startswith($b))
         or (($a | gsub("[-_]"; "")) == ($b | gsub("[-_]"; "")))))
  ]) as $nearPairs
| ($nearPairs | map(select(. as $pair
    | ((NEAR_DUP_ALLOWLIST | map(sort) | any(. == ($pair | sort))) | not)))) as $unlistedNear
| ([ ($p | map(.name) | unique)[] as $nm | select(RETIRED_NAMES | index($nm)) | $nm ]) as $retiredPresent
| if $p != $sorted then
    "REFUSE: plugins.json is not sorted canonically (name asc, dev last within name; version tie-break).\n  got:  \($pairs | tostring)\n  want: " + (($sorted | map([.name, .version])) | tostring)
    | halt_error(1)
  elif (($pairs | unique) | length) != ($pairs | length) then
    "REFUSE: duplicate (name, version) pair(s): "
    + ([$pairs[] | select(. as $kv | ([$pairs[] | select(. == $kv)] | length) > 1)] | unique | tostring)
    | halt_error(1)
  elif ($overcap | length) > 0 then
    "REFUSE: more than two entries share a name — the per-name cap admits ONE release entry plus ONE dev entry: "
    + ($overcap | join(", "))
    | halt_error(1)
  elif (($twinKeys | unique) | length) != ($twinKeys | length) then
    "REFUSE: duplicate (name, channel) pair(s) — every name must resolve to at most ONE row per channel (channel explicit or implied by version): "
    + ([$twinKeys[] | select(. as $tc | ([$twinKeys[] | select(. == $tc)] | length) > 1)] | unique | tostring)
    | halt_error(1)
  elif ($unlistedNear | length) > 0 then
    "REFUSE: near-duplicate name pair(s) — one name is a PREFIX of the other or the two collide after '-'/'_' hyphen-fold; every pair needs an owner-ruled NEAR_DUP_ALLOWLIST entry (mirrored in scripts/admission-allowlist.json .near_duplicate): "
    + ($unlistedNear | map(join(" <-> ")) | join(", "))
    | halt_error(1)
  elif ($retiredPresent | length) > 0 then
    "REFUSE: retired name(s) present in the catalog — an owner-retired identity must not occupy plugins.json (retirement lives in scripts/admission-allowlist.json .retired; the updater prunes its rows, this arm refuses hand-re-adds; RETIRED_NAMES mirrors that list): "
    + ($retiredPresent | join(", "))
    | halt_error(1)
  else
    "OK: \($pairs | length) entries — valid JSON, canonical order (name, dev-last within name, version tie-break), full schema-parity shape mirror clean at both levels (top-level schemaVersion/name/closed keys, entry types/patterns/known keys incl. maxServerVersion and the boolean flags, dev-never-verified, channel consistency), no duplicate (name, version) pairs, name matches repo basename (NAME_BASENAME_OVERRIDES consulted), no name exceeds the two-entry cap (one release + one dev), (name, channel) pairs are unique, no unallowlisted near-duplicate (prefix-containment or hyphen-fold) name pair, and no entry under an owner-retired name, and no deprecated entry without a non-blank deprecationMessage."
  end
