<?php
/**
 * update-checksums.php — phlix-plugins catalog updater (single canonical body).
 *
 * Extracted verbatim from the update-checksums.yml 'Compute updated
 * checksums' heredoc by step S-registry-03, so the decision machinery below is
 * lintable, diffable, and testable as a file instead of as YAML text. The
 * workflow is now a thin caller ("run: php scripts/update-checksums.php").
 *
 * Two invocation modes:
 *   1. live CI — no arguments. Environment only (GITHUB_* plus the documented
 *      PHLIX_* seams in the README's "Exercising the updater locally"); the
 *      behavior is identical to the heredoc it came from, phases A/B/C and the
 *      robustness contract below included.
 *   2. --sim — fixture-driven simulation for tests. See the CLI seam above
 *      Phase A for flags and semantics; committed fixtures live in
 *      tests/fixtures/updater/; the pytest harness that drives most of them
 *      lives in tests/test_catalog.py, and carry_cap.json is driven by the
 *      self-verifying --fixture-test seam below (not by pytest).
 *
 * The security laws below are load-bearing and pinned by tests: a verified
 * attestation is only ever carried through the lineage decision
 * (releaseLineageOk + reattestedVerified) — a recreated tag or a broken
 * lineage resets trust with a TRUST line; the same-version (recreated-tag)
 * branch consults lineage too (phlix-plugins-011 / S-plugins-009), and a
 * NON-descendant retag is HELD at its lineaged bytes — the install contract
 * the row carries (type/minServerVersion/author) rides the pinned bytes too,
 * never the refused manifest — and is surfaced as a
 * yanked-review ::warning:: rather than silently re-minted; the carry is further capped by
 * version distance (verifiedCarryAgeExceeded at VERIFY_CARRY_MAX_STEPS) so a
 * roll-forward spanning more than the cap resets trust the same way
 * (phlix-plugins-005); dev entries are never verified;
 * stale release rows are removed on roll-forward; and retired allowlist
 * names are the one lawful bot-side prune. Lifecycle flags (deprecated/
 * yanked) and deprecationMessage are author curation: roll-forward and dev
 * refresh carry them and never re-decide them (phlix-plugins-011).
 */
declare(strict_types=1);

// Phlix plugin catalog updater. Phases:
//   A. Discover candidate plugin repos (GitHub topic search, org:detain),
//      then gate them through the admission allowlist
//      (scripts/admission-allowlist.json): only .admit names (minus
//      .retired) are fetched and merged; unlisted discoveries are routed
//      to pending admission PRs, never into the catalog directly; .retired
//      names additionally have any existing catalog rows pruned (S-registry-05)
//   B. Per-repo fetch: default branch + topics -> head sha -> dev tarball +
//      manifest; git tags -> latest semver tag -> tagged tarball + manifest
//   C. Merge into the catalog. Each plugin repo contributes up to TWO entries
//      that share the plugin name and are distinguished by version:
//        - release entry: pinned to the latest semver git tag; version is the
//          semver read from plugin.json at the tag commit (fallback: cleaned
//          tag name for old tags whose manifests predate the version field)
//        - dev entry: pinned to default-branch HEAD; version literal "dev"
//      Tags sync: per-plugin tags = union(repo topics minus the family
//      denylist [dynamic majority + static floor], curated tags minus the
//      static floor), applied to both entries; bounded by the catalog tag
//      charset/count (schema-mirrored) — overflow dropped with a loud WARN.
//
// Robustness contract: one malformed repo must never kill the job — every
// per-repo failure prints "SKIP <name>: reason" and continues with the next
// repo. The script exits 1 only for: discovery failure, a state-file
// write failure, an unparseable catalog (invalid JSON or no 'plugins'
// array), a JSON encode failure, a catalog write failure, a missing or
// malformed admission allowlist, an admission-queue write failure, a missing
// or malformed semver authority (plugins.schema.json), an unsafe
// PHLIX_STATE_DIR (charset gate, plugins-027), a state-file path that
// pre-exists as a symlink or non-regular file, a state-file 0600 chmod
// failure (plugins-027), or a run where
// every discovered, admitted repo was skipped or failed and
// nothing was queued for admission. Entries are never removed except
// stale release entries (same name as a plugin with tags, version != "dev" &&
// != latest tag version); entries of plugins absent from discovery are never
// touched.

const PLUGIN_NAME_RE = '/^phlix-plugin-[a-z0-9][a-z0-9-]*$/';
// plugins-028: $branch is interpolated into a gh api URL PATH
// ('repos/detain/<repo>/commits/<branch>'), so besides shell metacharacters
// the guard must refuse path traversal: no '..' anywhere (mirroring git's own
// check-ref-format ban on consecutive dots, which subsumes '..' segments and
// nested dot-dot forms), no '//' empty segment, no leading '/' (already
// impossible under the leading class). Without this, a hostile default branch
// like 'evil/../secret' walks the API path out of the repo scope.
const SAFE_BRANCH_RE = '/^(?!.*\.\.)(?!.*\/\/)[A-Za-z0-9][A-Za-z0-9._\/-]*$/';
const SAFE_TAG_RE = '/^[A-Za-z0-9._\/-]+$/';
// plugins-027 (S-plugins-011): PHLIX_STATE_DIR scopes every Phase B state file,
// the private fetch file below and the pristine plugins.json read, and its
// value reaches shell command lines through the fetch legs (curl -o, gzip -t,
// sha256sum, tar -xzf, rm -rf). A sim value born with shell metacharacters
// would smuggle them into those commands, so the seam accepts NOTHING but a
// plain absolute path over this charset — anything else is a loud refusal.
const STATE_DIR_RE = '~^/[A-Za-z0-9._/-]+$~';
const SHA40_RE = '/^[0-9a-f]{40}$/';
const SHA64_RE = '/^[0-9a-f]{64}$/';
// Fetch-budget census inputs (review CAT-9): mirrors of the per-fetch
// curl --max-time literal in fetchTargetTarball() and the job's
// timeout-minutes (x60). Log-only — they never bound anything themselves.
const FETCH_MAX_TIME_S = 120;
const JOB_TIMEOUT_S = 1800;
// Catalog tag bounds (seceng M-PHLIX-PLUGINS-12) — kept byte-equivalent to
// plugins.schema.json's tags.items.pattern/maxItems and the catalog-gate.jq
// mirror, so the updater can never WRITE a catalog its own gate rejects.
const CATALOG_TAG_RE = '/^[a-z0-9](?:[a-z0-9._-]{0,48}[a-z0-9])?$/';
const CATALOG_TAG_MAX = 20;

// Carry cap (phlix-plugins-005): a verified attestation may only be carried
// through roll-forwards that move the pinned version by at most this many
// release steps (the changed major/minor/patch component's distance — see
// verifiedCarryAgeExceeded). Past the cap the attestation is too old to keep
// inheriting silently: it resets to false and demands re-attestation.
const VERIFY_CARRY_MAX_STEPS = 3;
// SEMVER_RE: sourced AT RUNTIME from plugins.schema.json (S-registry-08 /
// phlix-plugins-009): the old literal here re-implemented the grammar
// loosely and drifted. One grammar, one authority. The tilde delimiter
// is safe: the schema pattern carries neither tilde nor slash.
define('SEMVER_RE', semverReFromSchema());
const DEV_VERSION = 'dev';
const CATALOG_TYPES = [
    'metadata-provider',
    'scrobbler',
    'subtitle-provider',
    'notifier',
    'player',
    'integration',
    'ui-theme',
];
// Owner-curated static tag floor (2026-08-31, widened after review for all phlix-*
// family variants): topics that are never useful as descriptive plugin tags
// regardless of how rare they are (family noise, ecosystem-brand topics,
// build-tooling topics). Unlike the dynamic majority denylist, the static
// floor filters curated tags too.
const STATIC_TAG_DENY = [
    'phlix-plugins',
    'phlix-themes',
    'phlix-theme',
    'phlix-ui',
    'phlix-plugin-theme',
    'phlix-theming',
    'phlix-ui-theme',
    'emby',
    'example',
    'jellyfin',
    'plex',
    'media-server',
    'composer-package',
    'psr12',
    'php83',
    'php84',
    'phpstan',
    'phpunit',
    'codacy',
];

// The semver grammar authority: $defs.plugin.properties.minServerVersion
// .pattern from plugins.schema.json, read at runtime (S-registry-08). The
// updater must never carry its own re-implementation of the grammar - a
// second copy is what drifted. Fail-closed: a missing or malformed
// authority kills the job (exit 1), never a silent fallback. The tilde
// delimiter is safe: the pattern contains neither tilde nor slash.
function semverReFromSchema(): string
{
    $path = __DIR__ . '/../plugins.schema.json';
    $raw = is_file($path) ? file_get_contents($path) : false;
    $schema = $raw === false ? null : json_decode($raw, true);
    $pattern = is_array($schema)
        ? ($schema['$defs']['plugin']['properties']['minServerVersion']['pattern'] ?? null)
        : null;
    if (!is_string($pattern) || $pattern === '' || @preg_match('~' . $pattern . '~', '1.0.0') !== 1) {
        fwrite(STDERR, 'REFUSE: semver authority missing or malformed: plugins.schema.json' . chr(10));
        exit(1);
    }
    return '~' . $pattern . '~';
}

function envOr(string $key, string $default): string
{
    $value = getenv($key);
    return ($value === false || trim($value) === '') ? $default : trim($value);
}

// Log-sanitize untrusted strings (seceng M-PHLIX-PLUGINS-10): anything born
// outside our trust boundary — gh stderr bodies, branch/tag/ref names that
// FAILED the SAFE_*_RE guards, manifest-sourced name/type, curl's effective
// URL — still reaches the job log. Printable ASCII only (line-forging control
// characters and non-ASCII separators cannot survive), '::' workflow-command
// tokens defused, output capped at 80 chars.
function logSafe(string $value): string
{
    $value = preg_replace('/[^\x20-\x7E]/', '', $value) ?? '';
    $value = str_replace('::', ': :', $value);
    return strlen($value) > 80 ? substr($value, 0, 80) . '...' : $value;
}

function stateDir(): string
{
    // PHLIX_STATE_DIR exists only for local simulation; CI keeps /tmp.
    // It scopes BOTH the Phase B state files and the Phase C pristine
    // plugins.json read (M-PHLIX-PLUGINS-05: the sim seam is complete —
    // an untouched default reproduces CI byte-for-byte).
    // plugins-027: the seam is an ENVIRONMENT boundary, and its value is
    // interpolated into fetch/state paths — so it is gated on STATE_DIR_RE
    // and fails loud rather than sanitizing. The CI default (/tmp) passes.
    $dir = envOr('PHLIX_STATE_DIR', '/tmp');
    if (!preg_match(STATE_DIR_RE, $dir)) {
        fwrite(STDERR, 'REFUSE: PHLIX_STATE_DIR fails the safe-path charset: ' . logSafe($dir) . " (expected a plain absolute path over " . STATE_DIR_RE . ")\n");
        exit(1);
    }
    return $dir;
}

// Fetch census (review CAT-9): fetchTargetTarball() records every archive
// fetch's wall time and curl exit here; the job-end census line reads the
// totals back (call with no arguments). Observability only — no gate.
function fetchCensus(?float $seconds = null, string $curlExit = ''): array
{
    static $census = ['fetches' => 0, 'seconds' => 0.0, 'slowest' => 0.0, 'timeouts' => 0];
    if ($seconds !== null) {
        $census['fetches']++;
        $census['seconds'] += $seconds;
        if ($seconds > $census['slowest']) $census['slowest'] = $seconds;
        if ($curlExit === '28') $census['timeouts']++; // CURLE_OPERATION_TIMEDOUT
    }
    return $census;
}

// Fetch census emitter (review CAT-9, CAT-S6): prints the census line and
// appends the step-summary section. Shared by the job-end path AND the
// 'all discovered repos skipped/failed' red-exit path, so the red run where
// the census explains the most still prints it. Log-only by contract: this
// function never exits, never throws and never touches the write decision.
function emitFetchCensus(): void
{
    $census = fetchCensus();
    $censusLine = 'fetch census: ' . $census['fetches'] . ' archive fetch(es), '
        . sprintf('%.1f', $census['seconds']) . 's total wall, slowest '
        . sprintf('%.1f', $census['slowest']) . 's, ' . $census['timeouts']
        . ' curl timeout(s) (cap ' . FETCH_MAX_TIME_S . 's each); worst case '
        . $census['fetches'] . ' x ' . FETCH_MAX_TIME_S . 's = ' . ($census['fetches'] * FETCH_MAX_TIME_S)
        . 's vs ' . JOB_TIMEOUT_S . 's job budget'
        . (skipFetch() ? ' [sim: PHLIX_SKIP_FETCH, no fetches issued]' : '') . ' (CAT-9)';
    echo $censusLine . "\n";
    $summaryFile = getenv('GITHUB_STEP_SUMMARY');
    if (is_string($summaryFile) && $summaryFile !== '') {
        if (file_put_contents($summaryFile, "\n## Fetch census\n\n`" . $censusLine . "`\n", FILE_APPEND) === false) {
            echo "WARN: could not append the fetch census to GITHUB_STEP_SUMMARY (non-fatal)\n";
        }
    }
}

function skipFetch(): bool
{
    return envOr('PHLIX_SKIP_FETCH', '') !== '';
}

function phaseBOnly(): bool
{
    // Local verification aid: run Phase B, write state files, exit before
    // merging (lets Phase C be run repeatedly against the same state).
    return envOr('PHLIX_PHASE_B_ONLY', '') !== '';
}

function admissionAllowlistPath(): string
{
    // Local simulation override; CI uses the committed checkout copy.
    $override = getenv('PHLIX_ADMISSION_ALLOWLIST');
    if (is_string($override) && trim($override) !== '') {
        return trim($override);
    }
    return envOr('GITHUB_WORKSPACE', '.') . '/scripts/admission-allowlist.json';
}

/**
 * The admission gate (phlix-plugins-001): the topic makes a repo visible,
 * this allowlist makes it catalog-eligible. Three curated lists, one file:
 *   admit   — names the updater may fetch and merge into plugins.json
 *   pending — names already queued for admission review (PR open, no new
 *               proposal needed)
 * retired — explicitly declined names: never admitted, never re-queued,
 *           and their existing plugins.json rows are pruned at write-back
 * Fail closed: a missing file, unparseable JSON, or a malformed list
 * shape aborts the run — falling back to topic-only admission would
 * re-open the exact hole. An absent list key defaults to empty (an
 * empty admit queues everything; it never admits anything).
 *
 * @return array{admit: list<string>, pending: list<string>, retired: list<string>}
 */
function loadAdmissionLists(): array
{
    $path = admissionAllowlistPath();
    $raw = is_file($path) ? file_get_contents($path) : false;
    $doc = is_string($raw) ? json_decode($raw, true) : null;
    $lists = ['admit' => [], 'pending' => [], 'retired' => []];
    if (is_array($doc)) {
        foreach (array_keys($lists) as $key) {
            $value = $doc[$key] ?? [];
            if (!is_array($value)) {
                $doc = null;
                break;
            }
            foreach ($value as $entry) {
                if (!is_string($entry) || !preg_match(PLUGIN_NAME_RE, $entry)) {
                    $doc = null;
                    break 2;
                }
            }
            $lists[$key] = array_values($value);
        }
    }
    if ($doc === null) {
        fwrite(STDERR, 'REFUSE: admission allowlist missing, unreadable, or malformed at ' . logSafe($path) . " (fail closed: the catalog merge refuses to run without the admission gate)\n");
        exit(1);
    }
    return $lists;
}

function writeStateFile(string $path, string $contents): void
{
    // plugins-027: in CI these files land in world-writable /tmp, and Phase C
    // trusts exactly what they hold (ref, digest, manifest). A pre-existing
    // SYMLINK at the path — planted by a co-tenant, or a crashed run's
    // leftover — would silently redirect the write to whatever it points at;
    // a pre-existing NON-REGULAR file (fifo, socket, device) would hang or
    // corrupt it. Refuse both outright: the caller cannot tell a hostile path
    // from a stale one, and neither is ours to overwrite. A regular file from
    // this or a previous run is still fair game (the updater is idempotent).
    if (is_link($path) || (file_exists($path) && !is_file($path))) {
        fwrite(STDERR, 'REFUSE: state path is a symlink or non-regular file: ' . logSafe($path) . " (refusing to write through it)\n");
        exit(1);
    }
    if (file_put_contents($path, $contents) === false) {
        fwrite(STDERR, 'ERROR: could not write state file ' . $path . "\n");
        exit(1);
    }
    // 0600: fetch inputs the next phase trusts are never group/world-writable
    // or readable. A failed chmod is loud — the mode IS the law.
    if (!chmod($path, 0600)) {
        fwrite(STDERR, 'ERROR: could not chmod state file to 0600: ' . $path . "\n");
        exit(1);
    }
}

function readManifest(string $path): ?array
{
    if (!is_file($path)) {
        return null;
    }
    try {
        $manifest = json_decode((string) file_get_contents($path), true, 512, JSON_THROW_ON_ERROR);
        return is_array($manifest) ? $manifest : null;
    } catch (JsonException $e) {
        return null;
    }
}

function readTopicsFixture(string $path): array
{
    if (!is_file($path)) {
        return [];
    }
    try {
        $decoded = json_decode((string) file_get_contents($path), true, 512, JSON_THROW_ON_ERROR);
        return is_array($decoded) ? array_values(array_filter($decoded, 'is_string')) : [];
    } catch (JsonException $e) {
        return [];
    }
}

function isGzipFile(string $path): bool
{
    // Cheap magic-byte check: a real codeload tarball starts with the
    // gzip header (0x1f 0x8b). Error bodies never do, so this rejects
    // 404/401/rate-limit responses before hashing.
    $fh = fopen($path, 'rb');
    if ($fh === false) {
        return false;
    }
    $magic = fread($fh, 2);
    fclose($fh);
    return $magic === "\x1f\x8b";
}

// ---------------------------------------------------------------------------
// Semver helpers (pure functions; unit-tested via php -r)
// ---------------------------------------------------------------------------

function cleanTagName(string $tagName): string
{
    // Strip a single leading v/V (v1.2.3 -> 1.2.3); anything else is left as-is.
    return preg_replace('/^[vV]/', '', $tagName) ?? $tagName;
}

function semverParts(string $version): ?array
{
    // [major, minor, patch, prerelease identifiers|null]; build metadata is
    // ignored. Validation is SOLELY against SEMVER_RE (schema-sourced); the
    // parsing below is string arithmetic on an already-validated version
    // string - no second grammar lives in this file (S-registry-08).
    if (!preg_match(SEMVER_RE, $version)) {
        return null;
    }
    $core = $version;
    $plus = strpos($core, '+');
    if ($plus !== false) {
        $core = substr($core, 0, $plus);
    }
    $prerelease = null;
    $dash = strpos($core, '-');
    if ($dash !== false) {
        $prerelease = explode('.', substr($core, $dash + 1));
        $core = substr($core, 0, $dash);
    }
    $nums = explode('.', $core);
    return [(int) $nums[0], (int) $nums[1], (int) $nums[2], $prerelease];
}

function cmpPrereleaseIdentifiers(?array $a, ?array $b): int
{
    // Semver precedence for prerelease identifier lists; null = release (no
    // prerelease), which has HIGHER precedence than any prerelease.
    if ($a === null && $b === null) return 0;
    if ($a === null) return 1;
    if ($b === null) return -1;
    $count = max(count($a), count($b));
    for ($i = 0; $i < $count; $i++) {
        $ia = $a[$i] ?? null;
        $ib = $b[$i] ?? null;
        if ($ia === null) return -1; // fewer identifiers = lower precedence
        if ($ib === null) return 1;
        if (ctype_digit($ia) && ctype_digit($ib)) {
            $d = (int) $ia <=> (int) $ib;
        } elseif (ctype_digit($ia)) {
            $d = -1; // numeric identifiers have lower precedence than alphanumeric
        } elseif (ctype_digit($ib)) {
            $d = 1;
        } else {
            $d = strcmp($ia, $ib); // ASCII lexical order
        }
        if ($d !== 0) return $d;
    }
    return 0;
}

// cmpSemverPrecedence: ?int, and null means precedence UNKNOWN (a side
// failed the SEMVER_RE parse) — plugins-032 (S-plugins-021). The old arm
// returned 0 ("equal") for garbage, which a future caller would silently
// read as a same-version no-op: no downgrade refused, no genuine bump
// noticed. Unknown is a distinct answer and callers must handle it
// explicitly; the fail-loud/default-deny posture of this file has no room
// for equality-by-failure.
function cmpSemverPrecedence(string $a, string $b): ?int
{
    $pa = semverParts($a);
    $pb = semverParts($b);
    if ($pa === null || $pb === null) return null;
    for ($i = 0; $i < 3; $i++) {
        $d = $pa[$i] <=> $pb[$i];
        if ($d !== 0) return $d;
    }
    return cmpPrereleaseIdentifiers($pa[3], $pb[3]);
}

// Tags TSV output -> [['name','sha','version'], ...] sorted by semver DESC
// (highest version first; equal versions tie-broken by tag name desc for determinism).
// Non-semver tags (e.g. "stable") and malformed lines are ignored; every name
// and sha is gated before it can reach any URL.
function parseTagsSorted(string $tsvOutput): array
{
    $tags = [];
    foreach (explode("\n", trim($tsvOutput)) as $line) {
        if ($line === '') continue;
        $parts = explode("\t", $line);
        if (count($parts) !== 2) continue;
        $tname = trim($parts[0]);
        $tsha = trim($parts[1]);
        if (!preg_match(SAFE_TAG_RE, $tname) || !preg_match(SHA40_RE, $tsha)) continue;
        $tversion = cleanTagName($tname);
        if (semverParts($tversion) === null) continue;
        $tags[] = ['name' => $tname, 'sha' => $tsha, 'version' => $tversion];
    }
    usort($tags, static function (array $a, array $b): int {
        // plugins-032: the comparator answers null for incomparable versions.
        // Every row in $tags passed the semverParts pre-gate above, so null
        // cannot arise here; the explicit arm falls back to the tag-name
        // tie-break, keeping the sort deterministic whatever the comparator
        // says. Behavior for parseable inputs is byte-identical to before.
        $d = cmpSemverPrecedence($b['version'], $a['version']);
        return ($d !== null && $d !== 0) ? $d : strcmp($b['name'], $a['name']);
    });
    return $tags;
}

// ---------------------------------------------------------------------------
// Phase B target fetch (live mode): codeload archive at $sha — the SAME
// artifact form the server downloads (github.com/<owner>/<repo>/archive/<ref>.tar.gz,
// per the schema) and validate-catalog.yml hashes. The api.github.com tarball
// endpoint produces DIFFERENT bytes for the same commit. -f makes HTTP errors
// fail instead of saving an error body, and curl's transfer status is CAPTURED
// (%{exitcode}) and required to be zero — a body cut mid-stream after a 200
// header would otherwise hash clean through the size and magic-byte guards and
// become the pinned digest (review plugins-catalog__devops #3[m], PG-217); the
// gzip-magic check plus a full `gzip -t` stream-integrity pass below back that up.
// -L is REQUIRED (github.com answers an archive request with a
// redirect to codeload) but blind redirect-following is exactly how a
// TRANSFERRED/renamed repo silently swaps artifact provenance, so the
// effective URL is captured and must still be detain-owned before anything
// is hashed (review phlix-plugins__seceng M-04). Returns
// ['sha256' => string, 'manifest' => ?array] or null.
// ---------------------------------------------------------------------------
function fetchTargetTarball(string $name, string $sha, string $dir, string $suffix): ?array
{
    // plugins-013 (S-plugins-011): the fetch target used to be a PREDICTABLE
    // name (<stateDir>/phlix_plugin_<name><suffix>.tar.gz) created with
    // default perms — a co-tenant on the shared /tmp could pre-create that
    // path (as a symlink, or just read the bytes between fetch and unlink).
    // tempnam() is the O_EXCL primitive: it loops until it has CREATED the
    // file exclusively, so the name is unpredictable and the inode is ours
    // (0600) before a single byte is requested. The recognizable prefix is
    // kept for operator legibility; nothing downstream keys on the .tar.gz
    // suffix (isGzipFile reads magic bytes, tar -z sniffs).
    $tarball = tempnam($dir, 'phlix_plugin_' . $name . $suffix . '_');
    if (!is_string($tarball) || $tarball === '') {
        fwrite(STDERR, 'REFUSE: tarball for ' . $name . '@' . substr($sha, 0, 12) . ' could not create a private fetch file (tempnam in ' . logSafe($dir) . ") — refusing entry\n");
        echo 'SKIP ' . $name . ": fetch-file creation failed — not downloading\n";
        return null;
    }
    // --max-time (review seceng M-PHLIX-PLUGINS-09): a stalled CDN connection
    // must not sit until the job timeout; 120s bounds every archive fetch.
    // %{exitcode} (review plugins-catalog__devops #3[m], PG-217): a mid-stream
    // disconnect after an HTTP 200 header (exactly what unauthenticated codeload
    // throttling of shared runner IPs looks like) leaves a NON-EMPTY file that
    // starts with the gzip magic, so the size + magic-byte guards below pass and
    // the truncated bytes' sha256 would become the pinned digest. curl's transfer
    // status is the only thing that distinguishes a complete fetch from a partial
    // one; -w writes it as the last tab-delimited field so we can refuse the
    // partial body BEFORE it is trusted. PHP's single-quoted string keeps '\t' as
    // the two-character literal and curl renders that literal into a real tab;
    // the effective URL never contains a tab, so the strrpos split below is exact.
    $fetchStart = microtime(true);
    $rawFetch = trim((string) shell_exec('curl -fsSL --max-time 120 "https://github.com/detain/' . $name . '/archive/' . $sha . '.tar.gz" -o ' . escapeshellarg($tarball) . ' -w \'%{url_effective}\t%{exitcode}\' 2>/dev/null'));
    $tabPos = strrpos($rawFetch, "\t");
    $effective = $tabPos === false ? $rawFetch : substr($rawFetch, 0, $tabPos);
    $curlExit = $tabPos === false ? '' : substr($rawFetch, $tabPos + 1);
    fetchCensus(microtime(true) - $fetchStart, $curlExit);
    // Fail closed on ANY non-zero curl transfer status: a hard failure prints no
    // -w output at all ($curlExit === ''), a partial transfer reports its exit
    // code (e.g. 18). Both must never reach hashing. Only the literal '0' passes.
    if ($curlExit !== '0') {
        fwrite(STDERR, 'REFUSE: tarball for ' . $name . '@' . substr($sha, 0, 12) . " curl transfer status '" . $curlExit . "' (non-zero) — refusing partial bytes\n");
        echo 'SKIP ' . $name . ": fetch reported curl exit '" . $curlExit . "' — not a complete download\n";
        @unlink($tarball);
        return null;
    }
    if (!is_file($tarball) || filesize($tarball) <= 0) {
        @unlink($tarball);
        return null;
    }
    if (!preg_match('~^https://(github\.com|codeload\.github\.com)/detain/~', $effective)) {
        // The artifact left detain ownership (repo transferred/renamed and the
        // redirect chain followed) — refuse to hash or pin it. Names the WHY on
        // stderr; the caller's SKIP line names the fetch failure.
        fwrite(STDERR, 'REFUSE: tarball for ' . $name . '@' . substr($sha, 0, 12) . " redirected outside detain ownership (effective URL: '" . logSafe($effective) . "') — refusing\n");
        echo 'TRUST ' . $name . ": fetch left detain ownership — refusing artifact\n";
        @unlink($tarball);
        return null;
    }
    if (!isGzipFile($tarball)) {
        @unlink($tarball);
        return null;
    }
    // Stream integrity (review plugins-catalog__devops #3[m], PG-217): isGzipFile
    // only peeks the 2-byte magic, so a body truncated AFTER the header still
    // "looks like" gzip. `gzip -t` decompresses the WHOLE stream and validates the
    // CRC-32 + size trailer, so a short write fails loudly. Belt-and-braces with
    // the exit-status guard above (a truncated body can report exit 0 on some
    // chunked-transfer teardowns), and it runs BEFORE sha256sum so a bad digest is
    // never computed from partial bytes; the manifest extraction below relies on
    // this too (tar -xzf ignores its own exit status here).
    $gzStatus = trim((string) shell_exec('gzip -t ' . escapeshellarg($tarball) . ' 2>/dev/null; echo $?'));
    if ($gzStatus !== '0') {
        fwrite(STDERR, 'REFUSE: tarball for ' . $name . '@' . substr($sha, 0, 12) . " failed gzip stream-integrity test (gzip -t exit '" . $gzStatus . "') — refusing partial/corrupt bytes\n");
        echo 'SKIP ' . $name . ": tarball failed gzip -t integrity check\n";
        @unlink($tarball);
        return null;
    }
    $computed = trim((string) shell_exec('sha256sum ' . escapeshellarg($tarball) . ' | awk \'{print $1}\''));
    if (!preg_match(SHA64_RE, $computed)) {
        @unlink($tarball);
        return null;
    }
    // Extraction hardening (review phlix-plugins-012): the old leg ran tar into
    // a pre-cleaned fixed path and SWALLOWED its exit status ('2>&1' into a
    // discarded stdout), so a failed extraction — archive members escaping the
    // unpack directory, garbage payloads past a valid gzip trailer — continued
    // silently into readManifest while the digest was pinned anyway. Three
    // closures now: (1) a FRESH `mktemp -d` directory (0700, never a reused path
    // that could hold a crashed run's leftovers or a pre-seeded plugin.json);
    // (2) --no-same-owner --no-same-permissions so foreign uid/gid and setuid/
    // mode bits from a hostile archive can never be adopted on the runner;
    // (3) tar's exit status captured exactly like the gzip -t guard above — a
    // non-zero status aborts the entry the same way (file dropped, scratch
    // removed, null returned so the caller never writes state for it) instead
    // of continuing on a half-extracted tree.
    $extract = trim((string) shell_exec('mktemp -d'));
    if ($extract === '' || !is_dir($extract)) {
        fwrite(STDERR, 'REFUSE: tarball for ' . $name . '@' . substr($sha, 0, 12) . " could not create a fresh extraction directory (mktemp) — refusing entry\n");
        echo 'SKIP ' . $name . ": extraction directory creation failed — not unpacking\n";
        @unlink($tarball);
        return null;
    }
    $tarStatus = trim((string) shell_exec('tar -xzf ' . escapeshellarg($tarball) . ' -C ' . escapeshellarg($extract) . ' --strip-components=1 --no-same-owner --no-same-permissions 2>/dev/null; echo $?'));
    if ($tarStatus !== '0') {
        fwrite(STDERR, 'REFUSE: tarball for ' . $name . '@' . substr($sha, 0, 12) . " failed tar extraction integrity test (tar exit '" . $tarStatus . "') — refusing half-extracted entry\n");
        echo 'SKIP ' . $name . ": tarball failed tar extraction check\n";
        @unlink($tarball);
        shell_exec('rm -rf ' . escapeshellarg($extract));
        return null;
    }
    $manifest = readManifest($extract . '/plugin.json');
    // Scratch hygiene (review seceng M-PHLIX-PLUGINS-09): once the digest and
    // the manifest are captured neither the tarball nor the unpacked copy is
    // ever read again — drop both so ~80 fetch targets don't accumulate in
    // stateDir during a run.
    @unlink($tarball);
    shell_exec('rm -rf ' . escapeshellarg($extract));
    return ['sha256' => $computed, 'manifest' => $manifest];
}

// ---------------------------------------------------------------------------
// Phase C helpers
// ---------------------------------------------------------------------------

function deriveTitle(string $name): string
{
    return ucwords(str_replace('-', ' ', substr($name, strlen('phlix-plugin-'))));
}

function normalizeTags(array $tags): array
{
    // Deterministic order for stable diffs: case-insensitive sort, tie-break
    // case-sensitive; dedupe case-insensitively, keeping the first occurrence.
    $unique = [];
    foreach ($tags as $tag) {
        if (!is_string($tag) || $tag === '') continue;
        $unique[strtolower($tag)] = $tag;
    }
    $list = array_values($unique);
    usort($list, static function (string $a, string $b): int {
        $d = strcasecmp($a, $b);
        return $d !== 0 ? $d : strcmp($a, $b);
    });
    return $list;
}

function computeSyncedTags(array $topics, array $curatedTags, array $dynamicDenylist, array $staticDenylist): array
{
    $out = [];
    $dropped = 0;
    foreach ($topics as $topic) {
        if (!is_string($topic) || $topic === '') continue;
        $lower = strtolower($topic);
        // topic-derived: dropped by the static floor OR the dynamic majority rule
        if (isset($staticDenylist[$lower]) || isset($dynamicDenylist[$lower])) continue;
        // Defensive bound (M-PHLIX-PLUGINS-12): repo topics are attacker-
        // supplied — a topic becomes a published catalog tag, so anything
        // outside the schema's tag charset is dropped loudly, never written.
        if (!preg_match(CATALOG_TAG_RE, $topic)) {
            $dropped++;
            echo 'WARN: topic ' . logSafe($topic) . " outside catalog tag charset — dropped\n";
            continue;
        }
        $out[$topic] = true;
    }
    foreach (array_keys($curatedTags) as $tag) {
        // curated: dropped ONLY by the static floor — the dynamic majority rule
        // must never strip human curation (established curation-preservation).
        if (is_string($tag) && isset($staticDenylist[strtolower($tag)])) continue;
        if (is_string($tag) && !preg_match(CATALOG_TAG_RE, $tag)) {
            $dropped++;
            echo 'WARN: curated tag ' . logSafe($tag) . " outside catalog tag charset — dropped (M-PHLIX-PLUGINS-12)\n";
            continue;
        }
        $out[$tag] = true;
    }
    $list = normalizeTags(array_keys($out));
    if (count($list) > CATALOG_TAG_MAX) {
        // Farming bound (M-PHLIX-PLUGINS-12): the schema caps entries at
        // CATALOG_TAG_MAX tags; keep the first N in canonical (sorted) order
        // and say so — silently exceeding the bound would fail the gate.
        echo 'WARN: ' . count($list) . ' synced tags exceed the catalog maximum of ' . CATALOG_TAG_MAX . ' — keeping the first ' . CATALOG_TAG_MAX . " in sorted order\n";
        $list = array_slice($list, 0, CATALOG_TAG_MAX);
    }
    return $list;
}

function carryVerified(array $entriesWithName): bool
{
    // The OLD release entry (non-dev) verified flag is the ONLY source of
    // carried trust; dev rows are excluded from the fallback too
    // (phlix-plugins-033). A dev attestation is not evidence about a release
    // pin, and the dev refresh forces verified=false anyway — so a poisoned
    // (gate-illegal) dev row must never launder attestation onto a release
    // row. Auto-added/unknown plugins default to false (default-deny).
    foreach ($entriesWithName as $entry) {
        if (($entry['version'] ?? '') !== DEV_VERSION && ($entry['verified'] ?? false) === true) return true;
    }
    return false;
}

function carryField(array $entriesWithName, string $field): ?string
{
    // Curated text fields (summary/description) survive roll-forward the same
    // way curated trust does; their source of truth is the CATALOG — a tag
    // manifest's summary only seeds an entry with nothing curated to carry —
    // so without the carry a version bump would silently drop the curation.
    foreach ($entriesWithName as $entry) {
        if (($entry['version'] ?? '') !== DEV_VERSION && isset($entry[$field]) && is_string($entry[$field])) return $entry[$field];
    }
    foreach ($entriesWithName as $entry) {
        if (isset($entry[$field]) && is_string($entry[$field])) return $entry[$field];
    }
    return null;
}

function carryLifecycleBool(array $entriesWithName, string $field): bool
{
    // phlix-plugins-011 (S-registry-10): deprecated/yanked are author curation,
    // not automation decisions — the roll-forward carries the flag exactly like
    // carryField carries curated text: non-dev entries speak first, and the
    // flag is true only where an author actually set it (absence means false).
    foreach ($entriesWithName as $entry) {
        if (($entry['version'] ?? '') !== DEV_VERSION && isset($entry[$field]) && is_bool($entry[$field])) return $entry[$field];
    }
    foreach ($entriesWithName as $entry) {
        if (isset($entry[$field]) && is_bool($entry[$field])) return $entry[$field];
    }
    return false;
}

function carryLifecycleMessage(array $entriesWithName, string $field): ?string
{
    // phlix-plugins-011 (S-registry-10): the deprecationMessage rides the flag
    // it explains. Curated catalog text wins (non-dev first, like carryField);
    // a value that is not a sane single line — blank, over the schema's 240
    // chars, or multi-line — is dropped whole, never truncated, so the carry
    // can never mint a message the schema's ajv leg would then refuse.
    foreach ($entriesWithName as $entry) {
        if (($entry['version'] ?? '') !== DEV_VERSION && isset($entry[$field]) && is_string($entry[$field])
            && trim($entry[$field]) !== '' && strlen($entry[$field]) <= 240 && strpbrk($entry[$field], "\r\n") === false) return $entry[$field];
    }
    foreach ($entriesWithName as $entry) {
        if (isset($entry[$field]) && is_string($entry[$field])
            && trim($entry[$field]) !== '' && strlen($entry[$field]) <= 240 && strpbrk($entry[$field], "\r\n") === false) return $entry[$field];
    }
    return null;
}

function pickTitle(mixed $ownTitle, array $entriesForName, string $name): string
{
    // Automation must NEVER overwrite human curation: the target slot's existing
    // non-empty title always wins. Otherwise carry a curated title from a sibling
    // slot with the same name (so a curated release title flows into a plugin's
    // first dev entry, and a human-edited dev title is never re-squashed); only
    // genuinely fresh content derives its title from the repo name.
    if (is_string($ownTitle) && $ownTitle !== '') {
        return $ownTitle;
    }
    $carried = carryField($entriesForName, 'title');
    return $carried ?? deriveTitle($name);
}

function manifestAuthor(mixed $manifest): string
{
    // phlix-plugins-030 (S-registry-24): the plugin manifest is the authority
    // for WHO authored a plugin; 'detain' is the org fallback, used only where
    // the manifest cannot speak. Unlike summary/description/title — curated
    // catalog text that automation must never clobber — author has no curated
    // row source, so every write path consults the manifest (HEAD plugin.json
    // for the dev channel, the tag-commit plugin.json for releases). The
    // manifest is an untrusted boundary: a carried author must be a sane
    // single line <=240 chars — junk is dropped, never truncated (the
    // summary-mint policy, phlix-plugins-020).
    if (is_array($manifest) && isset($manifest['author']) && is_string($manifest['author'])) {
        $author = trim($manifest['author']);
        if ($author !== '' && strlen($author) <= 240 && strpbrk($author, "\r\n") === false) {
            return $author;
        }
    }
    return 'detain';
}

// ---------------------------------------------------------------------------
// Trust-boundary helpers (review phlix-plugins__seceng M-04)
// ---------------------------------------------------------------------------

// 'verified: true' is an ATTESTATION that the maintainer reviewed the artifact
// lineage behind an entry. GitHub tags can be deleted/recreated and history
// force-pushed, so a ref move is only a routine roll-forward when the new pin
// CONTAINS the old one. The compare API answers exactly that: with
// base=<old>...head=<new>, status 'ahead' (or 'identical') proves old is an
// ancestor of new — a legitimate advance; 'diverged'/'behind'/'unknown' (or a
// failed call) break the attested chain. Anything not provably fast-forward is
// treated as lineage-broken — fail closed on trust, never open.
function releaseLineageOk(string $name, string $oldRef, string $newRef): bool
{
    if (!preg_match(SHA40_RE, $oldRef) || !preg_match(SHA40_RE, $newRef)) {
        return false;
    }
    if ($oldRef === $newRef) {
        return true;
    }
    $simLineage = envOr('PHLIX_SIM_LINEAGE_JSON', '');
    if ($simLineage !== '') {
        // Simulation seam (fixture --sim runs only; live CI never sets this
        // env): compare statuses come from the fixture-provided map keyed
        // '<name> <oldRef> <newRef>'. An unlisted pair decodes to 'unknown' —
        // the fail-closed answer, exactly like a gh error in live mode.
        $simMap = json_decode($simLineage, true);
        $simKey = $name . ' ' . $oldRef . ' ' . $newRef;
        $status = (is_array($simMap) && isset($simMap[$simKey]) && is_string($simMap[$simKey]))
            ? $simMap[$simKey]
            : 'unknown';
    } else {
        $status = trim((string) shell_exec('gh api repos/detain/' . $name . '/compare/' . $oldRef . '...' . $newRef . " --jq '.status' 2>&1"));
    }
    return $status === 'ahead' || $status === 'identical';
}

// Pure trust decision, unit-testable in isolation: should a verified attestation
// survive a moved pin? Returns [keepVerified(bool), reason(?string)]; the first
// element is only consulted when a reason comes back non-null (reset), and the
// caller applies it only when the entry actually WAS verified and the pin moved.
//   * SAME (name, version) with a different commit = a RECREATED TAG. A published
//     semver version is supposed to be immutable; its artifact changed under the
//     audience, so this is always a trust event — reset. Lineage is consumed here
//     too (phlix-plugins-011 / S-plugins-009): a descendant retag is the plain
//     immutability breach, a NON-descendant one is the worse event — the tag was
//     rewritten onto bytes that never followed the pinned commit — and the caller
//     holds the pin instead of re-minting it (see the same-version branch);
//   * version roll-forward with broken/unknown lineage → reset (a rewrite or a
//     non-descendant tag carries no inherited trust);
//   * version roll-forward with fast-forward lineage → keeps (the standing
//     roll-forward law, curated text carry untouched).
function reattestedVerified(bool $wasVerified, bool $pinMoved, bool $sameVersionRepin, bool $lineageOk): array
{
    if (!$wasVerified || !$pinMoved) {
        return [true, null];
    }
    if ($sameVersionRepin) {
        if (!$lineageOk) {
            return [false, 'tag recreated — same version, different commit, and the new commit is not a descendant of the pinned one (force-push/rewrite?)'];
        }
        return [false, 'tag recreated — same version, different commit (semver immutability trust event)'];
    }
    if (!$lineageOk) {
        return [false, 'lineage broken — old ref is not an ancestor of the new pin (force-push/rewrite?)'];
    }
    return [true, null];
}

// Age cap on trust inheritance (phlix-plugins-005). Lineage answers WHERE a
// pin came from; this answers HOW FAR the attestation has been asked to
// travel. Metric: release steps between the two pinned versions — the
// distance of the highest CHANGED semver component (a 1.x -> 2.x move is ONE
// step, a 1.0.x -> 1.0.y patch walk is |y-x| steps); prerelease/build
// suffixes are ignored and the comparison is on the core triple, parsed with
// the one canonical grammar (semverParts). Returns [exceeded(bool),
// reason(?string)]: over-cap, backwards moves, and unparseable versions all
// exceed — a version whose age cannot be bounded cannot silently keep its
// inherited attestation (fail-closed, same posture as unknown lineage).
function verifiedCarryAgeExceeded(?string $oldVersion, string $newVersion): array
{
    if ($oldVersion === null) {
        return [false, null]; // nothing carried — the caller handles no-old-release
    }
    $old = semverParts($oldVersion);
    $new = semverParts($newVersion);
    if ($old === null || $new === null) {
        return [true, 'attestation age unbounded — version not comparable semver (' . $oldVersion . ' -> ' . $newVersion . ')'];
    }
    if ($old[0] !== $new[0]) {
        $steps = $new[0] - $old[0];
    } elseif ($old[1] !== $new[1]) {
        $steps = $new[1] - $old[1];
    } elseif ($old[2] !== $new[2]) {
        $steps = $new[2] - $old[2];
    } else {
        $steps = 0;
    }
    if ($steps < 0) {
        return [true, 'attestation age unbounded — pin moved backwards (' . $oldVersion . ' -> ' . $newVersion . ')'];
    }
    if ($steps > VERIFY_CARRY_MAX_STEPS) {
        return [true, 'attestation older than the carry cap (' . $steps . ' release steps from ' . $oldVersion . ' to ' . $newVersion . ', cap ' . VERIFY_CARRY_MAX_STEPS . ')'];
    }
    return [false, null];
}

// ---------------------------------------------------------------------------
// CLI seam (S-registry-03): live CI invokes this script with no arguments and
// env-only configuration (GITHUB_* plus the documented PHLIX_* seams) — that
// path is the extracted heredoc verbatim, unchanged. --sim drives the SAME
// merge machinery from a committed fixture document so the trust-reset chain
// is tested as behavior, not as strings: the fixture is materialized into the
// documented skip-fetch state layout under a scratch dir, the existing seams
// are pointed at it, and the log is captured so callers can assert TRUST,
// REMOVE, and roll-forward lines. The final catalog document is always
// written to --out (the live write-back at the bottom only fires on changes).
// Sim-usage failures exit 2 — never status 1, which the robustness contract
// above reserves for the enumerated live failure classes.
// ---------------------------------------------------------------------------
$SIM = null;
$argvList = isset($argv) && is_array($argv) ? $argv : [];
// Parity seam (S-registry-08): tests/test_catalog.py asserts the three
// readers (schema, catalog-gate.jq mirror, this updater) share ONE semver
// constant - this prints the updater's runtime-resolved pattern
// without running the pipeline (exit 0).
if (in_array('--print-semver-re', $argvList, true)) {
    echo semverReFromSchema(), chr(10);
    exit(0);
}

// Safe-path seam (plugins-027 / S-plugins-011): exits 0 when PHLIX_STATE_DIR
// (or the /tmp default) passes the STATE_DIR_RE charset, exits 1 with the
// REFUSE line otherwise. stateDir() is the law and it is called exactly as
// the pipeline calls it — the seam adds no second gate, it only lets the
// table-driven tests pin the charset behavior without driving a whole run
// (the --print-semver-re precedent).
if (in_array('--check-state-dir', $argvList, true)) {
    stateDir();
    exit(0);
}

// Self-verifying fixture seam (S-registry-04): runs one committed updater
// fixture through --sim in a child process and asserts the outcome, so the
// carry-cap law is pinned by the shipped script itself and not only by the
// pytest harness. Usage failures exit 2 like every other sim-usage class.
if (in_array('--fixture-test', $argvList, true)) {
    $ftIdx = array_search('--fixture-test', $argvList, true);
    $ftName = isset($argvList[$ftIdx + 1]) ? (string) $argvList[$ftIdx + 1] : '';
    $ftFail = static function (string $message): never {
        fwrite(STDERR, 'FATAL(fixture-test): ' . $message . "\n");
        exit(2);
    };
    if ($ftName === '') {
        $ftFail('usage: php scripts/update-checksums.php --fixture-test <name>');
    }
    $ftFixtureFiles = [
        'carry_cap' => __DIR__ . '/../tests/fixtures/updater/carry_cap.json',
        // phlix-plugins-030 (S-registry-24): manifest-author carry law, self-pinned.
        'author_carry' => __DIR__ . '/../tests/fixtures/updater/author_carry.json',
    ];
    if (!isset($ftFixtureFiles[$ftName])) {
        $ftFail('unknown fixture-test: ' . $ftName);
    }
    $ftFixtures = $ftFixtureFiles[$ftName];
    if (!is_file($ftFixtures)) {
        $ftFail('fixture not found: ' . $ftFixtures);
    }
    $ftToken = 'phlix-updater-fixtest-' . getmypid() . '-' . bin2hex(random_bytes(4));
    $ftOut = (string) sys_get_temp_dir() . '/' . $ftToken . '.json';
    $ftLog = (string) sys_get_temp_dir() . '/' . $ftToken . '.log';
    $ftCleanup = static function () use ($ftOut, $ftLog): void {
        foreach ([$ftOut, $ftLog] as $ftFile) {
            if (is_file($ftFile)) {
                unlink($ftFile);
            }
        }
    };
    $ftCheck = static function (bool $ok, string $what) use ($ftCleanup, $ftFail, $ftName): void {
        if (!$ok) {
            $ftCleanup();
            $ftFail($ftName . ' — ' . $what);
        }
    };
    $ftCmd = escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg(__FILE__) . ' --sim'
        . ' --fixtures ' . escapeshellarg($ftFixtures)
        . ' --out ' . escapeshellarg($ftOut)
        . ' --log ' . escapeshellarg($ftLog) . ' 2>&1';
    $ftLines = [];
    $ftRc = 0;
    exec($ftCmd, $ftLines, $ftRc);
    $ftCheck($ftRc === 0, 'sim exited ' . $ftRc . ': ' . implode(' | ', array_slice($ftLines, -5)));
    $ftDoc = json_decode((string) file_get_contents($ftOut), true);
    $ftCheck(is_array($ftDoc) && isset($ftDoc['plugins']) && is_array($ftDoc['plugins']), 'sim catalog unreadable');
    $ftRow = static function (string $rowName, string $rowVersion) use ($ftDoc): ?array {
        foreach ($ftDoc['plugins'] as $row) {
            if (is_array($row) && ($row['name'] ?? '') === $rowName && ($row['version'] ?? '') === $rowVersion) {
                return $row;
            }
        }
        return null;
    };
    $ftLogTxt = (string) file_get_contents($ftLog);
    // phlix-plugins-030 (S-registry-24): the manifest-author carry law,
    // self-pinned with the same child-sim machinery as carry_cap.
    if ($ftName === 'author_carry') {
        $ftAuthor = static function (string $rowName, string $rowVersion, string $expected, string $why) use ($ftRow, $ftCheck): void {
            $row = $ftRow($rowName, $rowVersion);
            $ftCheck($row !== null, 'missing row ' . $rowName . '@' . $rowVersion . ' — ' . $why);
            $ftCheck(is_array($row) && ($row['author'] ?? null) === $expected,
                $rowName . '@' . $rowVersion . " author must be '" . $expected . "' (" . $why . '), got '
                . var_export(is_array($row) ? ($row['author'] ?? null) : null, true));
        };
        $ftAuthor('phlix-plugin-simauthcarry', '1.2.0', 'octocat', 'fresh release entry must carry the TAGGED manifest author');
        $ftAuthor('phlix-plugin-simauthcarry', 'dev', 'octocat', 'fresh dev entry must carry the HEAD manifest author');
        $ftAuthor('phlix-plugin-simauthmissing', '1.0.0', 'detain', 'silent manifest keeps the org fallback');
        $ftAuthor('phlix-plugin-simauthmissing', 'dev', 'detain', 'silent manifest keeps the org fallback');
        $ftAuthor('phlix-plugin-simauthjunk', '1.1.0', 'detain', 'multiline junk tagged author is dropped, never truncated');
        $ftAuthor('phlix-plugin-simauthjunk', 'dev', 'detain', 'whitespace-only HEAD author is dropped');
        $ftAuthor('phlix-plugin-simauthupsert', '1.1.0', 'alice', 'stationary release upsert converges to the tagged manifest author');
        $ftAuthor('phlix-plugin-simauthupsert', 'dev', 'alice', 'dev in-place refresh converges to the HEAD manifest author');
        $ftCheck(substr_count($ftLogTxt, 'TRUST ') === 0, 'author carry must not disturb attestations: expected zero TRUST lines, got ' . substr_count($ftLogTxt, 'TRUST '));
        $ftCheck(str_contains($ftLogTxt, 'ADD phlix-plugin-simauthcarry@'), 'fresh plugin must be added this run');
        $ftCleanup();
        echo 'OK fixture-test author_carry' . PHP_EOL;
        exit(0);
    }
    $ftFresh = $ftRow('phlix-plugin-simcapfresh', '1.2.0');
    $ftCheck($ftFresh !== null, 'missing carried release row phlix-plugin-simcapfresh@1.2.0');
    $ftCheck(($ftFresh['verified'] ?? null) === true, 'within-cap roll-forward (2 minor steps) must carry verified=true, got ' . var_export($ftFresh['verified'] ?? null, true));
    $ftOld = $ftRow('phlix-plugin-simcapold', '1.0.4');
    $ftCheck($ftOld !== null, 'missing capped release row phlix-plugin-simcapold@1.0.4');
    $ftCheck(($ftOld['verified'] ?? null) === false, 'over-cap roll-forward (4 patch steps, N+1) must reset verified=false, got ' . var_export($ftOld['verified'] ?? null, true));
    $ftMajor = $ftRow('phlix-plugin-simcapmajor', '2.0.0');
    $ftCheck($ftMajor !== null, 'missing major-step release row phlix-plugin-simcapmajor@2.0.0');
    $ftCheck(($ftMajor['verified'] ?? null) === true, 'major advance counts as ONE step and must carry, got ' . var_export($ftMajor['verified'] ?? null, true));
    $ftEdge = $ftRow('phlix-plugin-simcapedge', '1.0.3');
    $ftCheck($ftEdge !== null, 'missing exact-cap release row phlix-plugin-simcapedge@1.0.3');
    $ftCheck(($ftEdge['verified'] ?? null) === true, 'exactly-at-cap roll-forward (3 steps — the comparison is strictly-over) must carry verified=true, got ' . var_export($ftEdge['verified'] ?? null, true));
    $ftBack = $ftRow('phlix-plugin-simcapback', '1.0.1');
    $ftCheck($ftBack !== null, 'missing backwards-pin release row phlix-plugin-simcapback@1.0.1');
    $ftCheck(($ftBack['verified'] ?? null) === false, 'backwards pin move (1.0.4 -> 1.0.1) fails closed on unbounded age: must reset verified=false, got ' . var_export($ftBack['verified'] ?? null, true));
    $ftUnc = $ftRow('phlix-plugin-simcapuncarrivable', '1.1.0');
    $ftCheck($ftUnc !== null, 'missing ungrammatical-pin release row phlix-plugin-simcapuncarrivable@1.1.0');
    $ftCheck(($ftUnc['verified'] ?? null) === false, 'pin version outside the semver grammar (1.0-fixture -> 1.1.0) fails closed on unbounded age: must reset verified=false, got ' . var_export($ftUnc['verified'] ?? null, true));
    $ftCheck(str_contains($ftLogTxt, 'TRUST phlix-plugin-simcapold: 1.0.0 -> 1.0.4:'), 'capped plugin must emit a TRUST line');
    $ftCheck(str_contains($ftLogTxt, 'carry cap'), 'TRUST line must name the carry cap as the reason');
    $ftCheck(str_contains($ftLogTxt, 'TRUST phlix-plugin-simcapback: 1.0.4 -> 1.0.1:'), 'backwards pin move must emit a TRUST line');
    $ftCheck(str_contains($ftLogTxt, 'pin moved backwards'), 'backwards TRUST line must name the backwards pin as the reason');
    $ftCheck(str_contains($ftLogTxt, 'TRUST phlix-plugin-simcapuncarrivable: 1.0-fixture -> 1.1.0:'), 'ungrammatical pin version must emit a TRUST line');
    $ftCheck(str_contains($ftLogTxt, 'not comparable semver'), 'ungrammatical TRUST line must name the incomparable version as the reason');
    $ftCheck(!str_contains($ftLogTxt, 'TRUST phlix-plugin-simcapfresh'), 'within-cap plugin must stay silent');
    $ftCheck(!str_contains($ftLogTxt, 'TRUST phlix-plugin-simcapmajor'), 'major-step plugin must stay silent');
    $ftCheck(!str_contains($ftLogTxt, 'TRUST phlix-plugin-simcapedge'), 'exactly-at-cap plugin must stay silent');
    $ftCheck(substr_count($ftLogTxt, 'TRUST ') === 3, 'exactly three fail-closed TRUST lines expected (cap / backwards / ungrammatical), got ' . substr_count($ftLogTxt, 'TRUST '));
    $ftFreshLine = '';
    $ftOldLine = '';
    $ftEdgeLine = '';
    $ftBackLine = '';
    $ftUncLine = '';
    foreach (explode("\n", $ftLogTxt) as $ftLogLine) {
        if (str_contains($ftLogLine, 'simcapfresh') && str_contains($ftLogLine, 'release version 1.0.0 -> 1.2.0')) {
            $ftFreshLine = $ftLogLine;
        }
        if (str_contains($ftLogLine, 'simcapold') && str_contains($ftLogLine, 'release version 1.0.0 -> 1.0.4')) {
            $ftOldLine = $ftLogLine;
        }
        if (str_contains($ftLogLine, 'simcapedge') && str_contains($ftLogLine, 'release version 1.0.0 -> 1.0.3')) {
            $ftEdgeLine = $ftLogLine;
        }
        if (str_contains($ftLogLine, 'simcapback') && str_contains($ftLogLine, 'release version 1.0.4 -> 1.0.1')) {
            $ftBackLine = $ftLogLine;
        }
        if (str_contains($ftLogLine, 'simcapuncarrivable') && str_contains($ftLogLine, 'release version 1.0-fixture -> 1.1.0')) {
            $ftUncLine = $ftLogLine;
        }
    }
    $ftCheck(str_contains($ftFreshLine, 'verified carry=true'), 'within-cap roll-forward line must report carry=true (got: ' . $ftFreshLine . ')');
    $ftCheck(str_contains($ftOldLine, 'verified carry=false'), 'over-cap roll-forward line must report carry=false (got: ' . $ftOldLine . ')');
    $ftCheck(str_contains($ftEdgeLine, 'verified carry=true'), 'exactly-at-cap roll-forward line must report carry=true (got: ' . $ftEdgeLine . ')');
    $ftCheck(str_contains($ftBackLine, 'verified carry=false'), 'backwards roll-forward line must report carry=false (got: ' . $ftBackLine . ')');
    $ftCheck(str_contains($ftUncLine, 'verified carry=false'), 'ungrammatical roll-forward line must report carry=false (got: ' . $ftUncLine . ')');
    $ftCleanup();
    echo 'OK fixture-test carry_cap' . PHP_EOL;
    exit(0);
}

if (in_array('--sim', $argvList, true)) {
    $simOpt = static function (string $flag) use ($argvList): ?string {
        $i = array_search($flag, $argvList, true);
        return $i !== false && isset($argvList[$i + 1]) ? (string) $argvList[$i + 1] : null;
    };
    $simFixtures = $simOpt('--fixtures');
    $simOut = $simOpt('--out');
    $simLogArg = $simOpt('--log');
    $simFail = static function (string $message): never {
        fwrite(STDERR, 'FATAL(sim): ' . $message . "\n");
        exit(2);
    };
    if ($simFixtures === null || $simOut === null) {
        $simFail('usage: php scripts/update-checksums.php --sim --fixtures <fixture.json> --out <catalog.json> [--log <log.txt>]');
    }
    if (!is_file($simFixtures)) {
        $simFail('fixtures file not found: ' . $simFixtures);
    }
    $simDoc = json_decode((string) file_get_contents($simFixtures), true);
    if (!is_array($simDoc)) {
        $simFail('fixtures file is not parseable JSON: ' . $simFixtures);
    }
    foreach (['plugins', 'discovery', 'allowlist', 'state'] as $simKey) {
        if (!isset($simDoc[$simKey]) || !is_array($simDoc[$simKey])) {
            $simFail('fixtures document is missing required key: ' . $simKey);
        }
    }
    $simRoot = (string) sys_get_temp_dir() . '/phlix-updater-sim-' . getmypid() . '-' . bin2hex(random_bytes(4));
    $simState = $simRoot . '/state';
    $simWorkspace = $simRoot . '/workspace';
    if (!is_dir($simState) && !mkdir($simState, 0777, true)) {
        $simFail('cannot create sim state dir ' . $simState);
    }
    if (!is_dir($simWorkspace) && !mkdir($simWorkspace, 0777, true)) {
        $simFail('cannot create sim workspace dir ' . $simWorkspace);
    }
    $simLogPath = $simLogArg !== null ? $simLogArg : $simOut . '.log';
    ob_start();
    register_shutdown_function(static function () use ($simRoot, $simLogPath): void {
        if (ob_get_level() > 0) {
            $captured = (string) ob_get_contents();
            ob_end_clean();
            file_put_contents($simLogPath, $captured);
        }
        // Sim scratch removal. The literal shape ('rm -rf -- ' with an
        // escapeshellarg path) is deliberate: it can never collide with the
        // count pins on the tarball-extract cleanup in the fetch helper.
        if (is_dir($simRoot)) {
            shell_exec('rm -rf -- ' . escapeshellarg($simRoot));
        }
    });
    $simEncode = static function ($value): string {
        $json = json_encode($value, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
        if ($json === false) {
            $json = json_encode($value);
        }
        return $json;
    };
    $simWriteText = static function (string $path, string $contents) use ($simFail): void {
        if (file_put_contents($path, $contents) === false) {
            $simFail('cannot write sim fixture file ' . $path);
        }
    };
    // Materialize the fixture into the documented skip-fetch layout.
    $simWriteText($simState . '/plugins.json', $simEncode($simDoc['plugins']) . "\n");
    $simWriteText($simWorkspace . '/admission-allowlist.json', $simEncode($simDoc['allowlist']) . "\n");
    foreach ($simDoc['state'] as $simName => $simRepo) {
        if (!is_string($simName) || !is_array($simRepo)) {
            $simFail('state entries must map repo names to objects');
        }
        if (isset($simRepo['ref']) && is_string($simRepo['ref'])) {
            $simWriteText($simState . '/ref_' . $simName . '.txt', $simRepo['ref'] . "\n");
        }
        if (isset($simRepo['sha256']) && is_string($simRepo['sha256'])) {
            $simWriteText($simState . '/sha256_' . $simName . '.txt', $simRepo['sha256'] . "\n");
        }
        if (isset($simRepo['manifest'])) {
            $simWriteText($simState . '/manifest_' . $simName . '.json', $simEncode($simRepo['manifest']));
        }
        if (isset($simRepo['topics']) && is_array($simRepo['topics'])) {
            $simWriteText($simState . '/topics_' . $simName . '.json', $simEncode(array_values($simRepo['topics'])));
        }
        if (isset($simRepo['tagged']) && is_array($simRepo['tagged'])) {
            $simTagged = $simRepo['tagged'];
            if (isset($simTagged['ref']) && is_string($simTagged['ref'])) {
                $simWriteText($simState . '/tagged_ref_' . $simName . '.txt', $simTagged['ref'] . "\n");
            }
            if (isset($simTagged['sha256']) && is_string($simTagged['sha256'])) {
                $simWriteText($simState . '/tagged_sha256_' . $simName . '.txt', $simTagged['sha256'] . "\n");
            }
            if (isset($simTagged['name']) && is_string($simTagged['name'])) {
                $simWriteText($simState . '/tagged_name_' . $simName . '.txt', $simTagged['name'] . "\n");
            }
            if (isset($simTagged['manifest'])) {
                $simWriteText($simState . '/tagged_manifest_' . $simName . '.json', $simEncode($simTagged['manifest']));
            }
        }
    }
    putenv('PHLIX_STATE_DIR=' . $simState);
    putenv('PHLIX_SKIP_FETCH=1');
    putenv('PHLIX_DISCOVERY_JSON=' . json_encode(array_values($simDoc['discovery'])));
    putenv('PHLIX_ADMISSION_ALLOWLIST=' . $simWorkspace . '/admission-allowlist.json');
    putenv('GITHUB_WORKSPACE=' . $simWorkspace);
    putenv('GITHUB_OUTPUT=' . $simRoot . '/github_output.txt');
    putenv('GITHUB_STEP_SUMMARY=' . $simRoot . '/github_step_summary.md');
    if (isset($simDoc['lineage']) && is_array($simDoc['lineage'])) {
        putenv('PHLIX_SIM_LINEAGE_JSON=' . $simEncode($simDoc['lineage']));
    }
    $SIM = ['out' => $simOut, 'log' => $simLogPath, 'root' => $simRoot];
}

// ---------------------------------------------------------------------------
// Phase A: discover candidate repos (topic search scoped to the detain org),
// then partition them through the admission allowlist (gate, not a hint)
// ---------------------------------------------------------------------------
$discoveryJson = getenv('PHLIX_DISCOVERY_JSON');
if ($discoveryJson === false || trim($discoveryJson) === '') {
    $cmd = 'gh api --paginate "search/repositories?q=topic:phlix-plugin+org:detain&per_page=100" --jq \'[.items[] | select(.archived == false) | .name]\' 2>&1';
    $discoveryJson = trim((string) shell_exec($cmd));
}
$repos = json_decode($discoveryJson, true);
if (!is_array($repos) || count($repos) === 0) {
    fwrite(STDERR, "ERROR: discovery returned no repos (broken search/token? raw output follows)\n" . logSafe($discoveryJson) . "\n");
    exit(1);
}
echo 'Discovered ' . count($repos) . " candidate repo(s)\n";

$state = [];
// Stale-pin accounting (review CAT-4): every per-repo SKIP is logged and the
// job carries on (robustness contract), so a repo that keeps failing leaves
// its catalog entries frozen at their last pin on run after GREEN run, with
// the only evidence buried mid-log. Record each skipped name here across
// Phase B and Phase C — 'all' = the whole repo was skipped (every entry kept
// at its last pin), 'release' = only the release leg was (dev refreshed) —
// and surface them at job end as a ::warning:: plus a step-summary section.
// A SIGNAL, never a gate: nothing here may change the exit status.
$skipped = [];
$noteSkip = static function (string $skipName, string $scope) use (&$skipped): void {
    if (($skipped[$skipName] ?? '') !== 'all') {
        $skipped[$skipName] = $scope;
    }
};

// ---------------------------------------------------------------------------
// Admission partition (phlix-plugins-001): the topic is discovery, the
// admission allowlist is the gate. Only .admit names (minus .retired) are
// fetched and merged; unlisted discoveries are collected into $queued and
// routed to pending admission PRs at job end — never into the catalog.
// Names already in .pending are queued proposals (no new PR). $repos stays
// the raw discovery list so the undiscovered/stale-pin accounting at job end
// still sees everything the topic search returned. .retired names are also
// PRUNED from plugins.json at write-back (see 'Retirement prune',
// S-registry-05) — a retired identity never ages in place as a row.
// ---------------------------------------------------------------------------
$allow = loadAdmissionLists();
$admitted = [];
$queued = [];
foreach ($repos as $name) {
    if (!is_string($name) || !preg_match(PLUGIN_NAME_RE, $name)) {
        echo 'SKIP ' . logSafe(is_string($name) ? $name : var_export($name, true)) . ": invalid repo name\n";
        $noteSkip(is_string($name) ? $name : var_export($name, true), 'all');
        continue;
    }
    if (in_array($name, $allow['retired'], true)) {
        echo 'SKIP ' . $name . ": retired by admission allowlist — not admitted, not queued\n";
        $noteSkip($name, 'all');
        continue;
    }
    if (in_array($name, $allow['admit'], true)) {
        $admitted[] = $name;
        continue;
    }
    if (in_array($name, $allow['pending'], true)) {
        echo 'PENDING ' . $name . ": already queued in the admission allowlist — no new proposal\n";
        continue;
    }
    $queued[] = $name;
}
if ($queued !== []) {
    echo 'PENDING-QUEUE ' . implode(', ', $queued) . " — unlisted discoveries routed to admission PRs (no catalog commit)\n";
}
echo 'Admitted ' . count($admitted) . ' repo(s) for catalog merge; ' . count($queued) . " new name(s) queued for admission review\n";

// ---------------------------------------------------------------------------
// Phase B: per-repo fetch -> dev trio (HEAD) + tagged trio (latest semver tag)
// + topics; state files written to stateDir() (fixture mode reads the same layout)
// ---------------------------------------------------------------------------
foreach ($admitted as $name) {
    if (!is_string($name) || !preg_match(PLUGIN_NAME_RE, $name)) {
        echo 'SKIP ' . logSafe(is_string($name) ? $name : var_export($name, true)) . ": invalid repo name\n";
        $noteSkip(is_string($name) ? $name : var_export($name, true), 'all');
        continue;
    }

    if (skipFetch()) {
        // Local simulation mode: read pre-made fixture files instead of
        // shelling out to gh/curl. Fixtures replicate Phase B output:
        //   <stateDir>/ref_<name>.txt            dev: 40-hex HEAD sha
        //   <stateDir>/sha256_<name>.txt         dev: 64-hex HEAD tarball digest
        //   <stateDir>/manifest_<name>.json      dev: optional plugin.json
        //   <stateDir>/tagged_ref_<name>.txt     release: 40-hex tag sha (absent = no tags)
        //   <stateDir>/tagged_sha256_<name>.txt  release: 64-hex tag tarball digest
        //   <stateDir>/tagged_name_<name>.txt    release: tag name (absent = 'unknown-tag')
        //   <stateDir>/tagged_manifest_<name>.json release: optional plugin.json at tag commit
        //   <stateDir>/topics_<name>.json        JSON array of repo topics
        $dir = stateDir();
        $refFile = $dir . '/ref_' . $name . '.txt';
        $shaFile = $dir . '/sha256_' . $name . '.txt';
        $ref = is_file($refFile) ? trim((string) file_get_contents($refFile)) : '';
        $sha256 = is_file($shaFile) ? trim((string) file_get_contents($shaFile)) : '';
        if (!preg_match(SHA40_RE, $ref) || !preg_match(SHA64_RE, $sha256)) {
            echo 'SKIP ' . $name . ': no fixture state files in ' . $dir . "\n";
            $noteSkip($name, 'all');
            continue;
        }
        $stateEntry = [
            'ref' => $ref,
            'sha256' => $sha256,
            'manifest' => readManifest($dir . '/manifest_' . $name . '.json'),
            'tagged' => null,
            'topics' => readTopicsFixture($dir . '/topics_' . $name . '.json'),
        ];
        $taggedRefFile = $dir . '/tagged_ref_' . $name . '.txt';
        $taggedRef = is_file($taggedRefFile) ? trim((string) file_get_contents($taggedRefFile)) : '';
        if (preg_match(SHA40_RE, $taggedRef)) {
            $taggedShaFile = $dir . '/tagged_sha256_' . $name . '.txt';
            $taggedSha256 = is_file($taggedShaFile) ? trim((string) file_get_contents($taggedShaFile)) : '';
            if (preg_match(SHA64_RE, $taggedSha256)) {
                $taggedNameFile = $dir . '/tagged_name_' . $name . '.txt';
                $stateEntry['tagged'] = [
                    'name' => is_file($taggedNameFile) ? trim((string) file_get_contents($taggedNameFile)) : 'unknown-tag',
                    'sha' => $taggedRef,
                    'version' => '0.0.0-fixture', // fallback version; Phase C prefers tagged manifest version
                    'sha256' => $taggedSha256,
                    'manifest' => readManifest($dir . '/tagged_manifest_' . $name . '.json'),
                ];
            }
        }
        $state[$name] = $stateEntry;
        continue;
    }

    // repo metadata (default branch + topics) — one gh call, parsed explicitly in
    // PHP (fail fast, never shell-mangle JSON); individual repo meta failures SKIP
    // the repo only (stale entries for it are left untouched).
    $metaJson = trim((string) shell_exec('gh api repos/detain/' . $name . ' --jq \'{default_branch: .default_branch, topics: .topics, owner: .owner.login, full_name: .full_name}\' 2>&1'));
    $meta = json_decode($metaJson, true);
    if (!is_array($meta) || !isset($meta['default_branch']) || !is_string($meta['default_branch'])) {
        echo 'SKIP ' . $name . ': repo metadata fetch failed: ' . logSafe(trim($metaJson)) . "\n";
        $noteSkip($name, 'all');
        continue;
    }
    // M-04 (review phlix-plugins__seceng): gh silently follows repo TRANSFERS —
    // the meta endpoint answers for the canonical post-rename repo. A plugin
    // repo that left detain (or was renamed out from under this discovery hit)
    // must never be (re)pinned into the official catalog by its old name.
    $metaOwner = isset($meta['owner']) && is_string($meta['owner']) ? $meta['owner'] : '';
    $metaFullName = isset($meta['full_name']) && is_string($meta['full_name']) ? $meta['full_name'] : '';
    if ($metaOwner !== 'detain' || $metaFullName !== 'detain/' . $name) {
        echo 'SKIP ' . $name . ": repo no longer detain-owned at this name (owner='" . logSafe($metaOwner) . "' full_name='" . logSafe($metaFullName) . "') — transfer/rename redirect detected\n";
        $noteSkip($name, 'all');
        continue;
    }
    $branch = $meta['default_branch'] === '' ? 'master' : $meta['default_branch'];
    // Branch names legally allow ; $ ` & | quotes and parens — a hostile default
    // branch must never reach a shell string, and never a gh api URL path
    // either: SAFE_BRANCH_RE also refuses '..' segments, '//' and leading '/'
    // (plugins-028). Gate before use.
    if (!preg_match(SAFE_BRANCH_RE, $branch)) {
        echo 'SKIP ' . $name . ": unsafe branch name '" . logSafe($branch) . "'\n";
        $noteSkip($name, 'all');
        continue;
    }
    $topics = [];
    if (isset($meta['topics']) && is_array($meta['topics'])) {
        $topics = array_values(array_filter($meta['topics'], 'is_string'));
    }

    $sha = trim((string) shell_exec('gh api repos/detain/' . $name . '/commits/' . $branch . ' --jq \'.sha\' 2>&1'));
    if (!preg_match(SHA40_RE, $sha)) {
        echo 'SKIP ' . $name . ": invalid ref '" . logSafe($sha) . "'\n";
        $noteSkip($name, 'all');
        continue;
    }

    $dir = stateDir();
    $dev = fetchTargetTarball($name, $sha, $dir, '');
    if ($dev === null) {
        echo 'SKIP ' . $name . ": dev tarball fetch failed at HEAD '" . substr($sha, 0, 12) . "'\n";
        $noteSkip($name, 'all');
        continue;
    }
    $stateEntry = [
        'ref' => $sha,
        'sha256' => $dev['sha256'],
        'manifest' => $dev['manifest'],
        'tagged' => null,
        'topics' => $topics,
    ];

    // tags (optional; a failed tags call degrades to dev-only — never fatal).
    // --paginate: a repo crossing the 30-tag page limit must not have its
    // "latest" tag computed from page 1 alone (that could pin a stale tag and
    // stale-REMOVE the correct release entry).
    $tagsJson = trim((string) shell_exec('gh api --paginate repos/detain/' . $name . '/tags --jq \'.[] | [.name, .commit.sha] | @tsv\' 2>&1'));
    $tags = parseTagsSorted($tagsJson);
    if (count($tags) === 0 && $tagsJson !== '') {
        // Non-empty response but nothing usable (e.g. a 403 rate-limit JSON body
        // captured via 2>&1) — degrade to "no tags" loudly, never silently.
        echo 'WARN ' . $name . ": tags response present but unparseable/zero-usable — treating as no tags\n";
    }
    if (count($tags) > 0) {
        $latest = $tags[0];
        $release = fetchTargetTarball($name, $latest['sha'], $dir, '_tagged');
        if ($release === null) {
            echo 'SKIP ' . $name . ": release tarball fetch failed at tag '" . logSafe($latest['name']) . "' — keeping dev entry only\n";
            $noteSkip($name, 'release');
        } else {
            $stateEntry['tagged'] = [
                'name' => $latest['name'],
                'sha' => $latest['sha'],
                'version' => $latest['version'],
                'sha256' => $release['sha256'],
                'manifest' => $release['manifest'],
            ];
        }
    }

    // write state files (same layout fixture mode reads; sim and live share Phase C)
    writeStateFile($dir . '/ref_' . $name . '.txt', $sha . "\n");
    writeStateFile($dir . '/sha256_' . $name . '.txt', $dev['sha256'] . "\n");
    writeStateFile($dir . '/manifest_' . $name . '.json', $dev['manifest'] !== null ? json_encode($dev['manifest'], JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . "\n" : '');
    writeStateFile($dir . '/topics_' . $name . '.json', json_encode($topics) . "\n");
    if ($stateEntry['tagged'] !== null) {
        $tagged = $stateEntry['tagged'];
        writeStateFile($dir . '/tagged_name_' . $name . '.txt', $tagged['name'] . "\n");
        writeStateFile($dir . '/tagged_ref_' . $name . '.txt', $tagged['sha'] . "\n");
        writeStateFile($dir . '/tagged_sha256_' . $name . '.txt', $tagged['sha256'] . "\n");
        writeStateFile($dir . '/tagged_manifest_' . $name . '.json', $tagged['manifest'] !== null ? json_encode($tagged['manifest'], JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . "\n" : '');
    }
    $state[$name] = $stateEntry;
}

if (count($state) === 0 && count($queued) === 0) {
    fwrite(STDERR, "ERROR: all discovered repos were skipped or failed — nothing to merge (auth/network problem?)\n");
    emitFetchCensus(); // CAT-S6: the red run is where the census explains the most
    exit(1);
}

if (phaseBOnly()) {
    echo 'PHASE B COMPLETE: state written for ' . count($state) . ' repo(s) to ' . stateDir() . "\n";
    exit(0);
}

// ---------------------------------------------------------------------------
// Phase C: merge fetched state into the catalog (pristine copy read from
// stateDir()/plugins.json — in CI stateDir() is /tmp, where the
// 'Get plugins.json' step fetched it; locally it is the PHLIX_STATE_DIR
// sim seam, so the whole updater runs off-CI without touching /tmp)
// ---------------------------------------------------------------------------
try {
    $plugins = json_decode((string) file_get_contents(stateDir() . '/plugins.json'), true, 512, JSON_THROW_ON_ERROR);
} catch (JsonException $e) {
    fwrite(STDERR, 'REFUSE: plugins.json is not valid JSON: ' . $e->getMessage() . "\n");
    exit(1);
}
if (!is_array($plugins) || !isset($plugins['plugins']) || !is_array($plugins['plugins'])) {
    fwrite(STDERR, "REFUSE: plugins.json has no 'plugins' array\n");
    exit(1);
}

// Stable index: entries are mutated in place or appended; the list is rebuilt
// only at the very end (removals), so indexes stay valid for the whole merge.
$byKey = [];
foreach ($plugins['plugins'] as $i => $entry) {
    if (is_array($entry) && isset($entry['name'], $entry['version']) && is_string($entry['name']) && is_string($entry['version'])) {
        $byKey[$entry['name'] . "\x00" . $entry['version']] = $i;
    }
}

// Family topic denylist: a topic shared by strictly more than half of the
// repos is a family convention (media-server, self-hosted, php, ...), not a
// per-plugin descriptor; it is filtered out of the per-plugin tags. Exactly
// 50% is NOT denylisted.
$topicCounts = [];
foreach ($state as $st) {
    foreach (($st['topics'] ?? []) as $topic) {
        $topicCounts[$topic] = ($topicCounts[$topic] ?? 0) + 1;
    }
}
$repoCount = count($state);
$denylist = [];
foreach ($topicCounts as $topic => $count) {
    if ($count * 2 > $repoCount) {
        $denylist[$topic] = true;
    }
}
// Static floor (owner-curated 2026-08-31): always dropped — from topics AND
// curated tags. Precomputed lowercase set; membership checks normalize.
$staticDeny = array_fill_keys(array_map('strtolower', STATIC_TAG_DENY), true);
echo 'denylist: dynamic(' . count($denylist) . ' family topics across ' . $repoCount . ' repos, ' . count($topicCounts) . ' distinct: ' . implode(', ', array_keys($denylist)) . ') + static(' . count($staticDeny) . ")\n";

$removeIndexes = [];
$changed = false;
$changedPlugins = [];
$updated = [];

foreach ($state as $name => $st) {
    $manifest = $st['manifest'];
    if (!is_array($manifest)) {
        echo 'SKIP ' . $name . ": not a plugin (no valid plugin.json manifest)\n";
        $noteSkip($name, 'all');
        continue;
    }
    $manifestName = isset($manifest['name']) && is_string($manifest['name']) ? $manifest['name'] : $name;
    if ($manifestName !== $name) {
        echo 'SKIP ' . $name . ": manifest name '" . logSafe($manifestName) . "' does not match repo name\n";
        $noteSkip($name, 'all');
        continue;
    }
    if (!preg_match(PLUGIN_NAME_RE, $manifestName)) {
        echo 'SKIP ' . $name . ": manifest name '" . logSafe($manifestName) . "' is not a valid plugin name\n";
        $noteSkip($name, 'all');
        continue;
    }
    $type = isset($manifest['type']) && is_string($manifest['type']) ? $manifest['type'] : '';
    if (!in_array($type, CATALOG_TYPES, true)) {
        echo 'SKIP ' . $name . ": manifest type '" . logSafe($type) . "' not representable in catalog enum\n";
        $noteSkip($name, 'all');
        continue;
    }

    $devMinServer = (isset($manifest['phlix_min_server_version']) && is_string($manifest['phlix_min_server_version']) && preg_match(SEMVER_RE, $manifest['phlix_min_server_version']))
        ? $manifest['phlix_min_server_version']
        : null;
    if ($devMinServer === null) {
        echo 'SKIP ' . $name . ": HEAD plugin.json has no valid phlix_min_server_version — not a contract-valid plugin (existing entries stay pinned to their last valid ref)\n";
        $noteSkip($name, 'all');
        continue;
    }

    // Snapshot of this plugin's catalog entries BEFORE any write this run — the
    // title-carry source for new or empty slots (see pickTitle).
    $entriesForName = [];
    foreach ($plugins['plugins'] as $entry) {
        if (($entry['name'] ?? '') === $name) $entriesForName[] = $entry;
    }

    // synced tags: repo topics minus the family denylist, union the curated
    // tags already present on any of this plugin's catalog entries.
    $curatedTags = [];
    foreach ($plugins['plugins'] as $entry) {
        if (($entry['name'] ?? '') === $name && isset($entry['tags']) && is_array($entry['tags'])) {
            foreach ($entry['tags'] as $tag) {
                if (is_string($tag) && $tag !== '') $curatedTags[$tag] = true;
            }
        }
    }
    $syncedTags = computeSyncedTags($st['topics'] ?? [], $curatedTags, $denylist, $staticDeny);

    $tagsChanged = false;
    $oldTagsCount = 0;
    foreach ($plugins['plugins'] as $i => $entry) {
        if (($entry['name'] ?? '') !== $name) continue;
        $oldTags = isset($entry['tags']) && is_array($entry['tags']) ? $entry['tags'] : [];
        if ($oldTagsCount === 0) $oldTagsCount = count(normalizeTags($oldTags));
        if (normalizeTags($oldTags) !== $syncedTags) {
            $tagsChanged = true;
            // Apply synced tags to EVERY existing entry of this plugin (a plugin
            // without tags has no release write-path this run, yet its entries must
            // still converge — otherwise the log would churn without a write and
            // run #2 would never reach "No checksums changed").
            $plugins['plugins'][$i]['tags'] = $syncedTags;
        }
    }
    if ($tagsChanged) {
        echo 'tags ' . $name . ': ' . $oldTagsCount . ' -> ' . count($syncedTags) . " (topics sync)\n";
        $changed = true;
        $changedPlugins[] = $name;
    }

    // ---- RELEASE entry (only when the repo has git tags this run) ----
    if ($st['tagged'] !== null) {
        $tagged = $st['tagged'];
        // Install-contract gate on the TAGGED manifest: validate-catalog.yml's
        // blocking job validates every pinned plugin.json against the phlix-shared
        // manifest schema, so a tag whose manifest predates that contract (missing
        // phlix_min_server_version, a mistyped manifest name, no plugin.json at all)
        // must never be pinned as a release entry — the repo degrades to dev-only.
        $tagManifest = $tagged['manifest'];
        $tagManifestName = (is_array($tagManifest) && isset($tagManifest['name']) && is_string($tagManifest['name'])) ? $tagManifest['name'] : '';
        $tagMinServer = (is_array($tagManifest) && isset($tagManifest['phlix_min_server_version']) && is_string($tagManifest['phlix_min_server_version']) && preg_match(SEMVER_RE, $tagManifest['phlix_min_server_version']))
            ? $tagManifest['phlix_min_server_version']
            : null;
        $releaseSkipReason = null;
        if (!is_array($tagManifest)) {
            $releaseSkipReason = "no valid plugin.json at tag '" . $tagged['name'] . "'";
        } elseif ($tagManifestName !== $name || !preg_match(PLUGIN_NAME_RE, $tagManifestName)) {
            $releaseSkipReason = "tag '" . $tagged['name'] . "' manifest name '" . $tagManifestName . "' does not match the repo name/pattern";
        } elseif ($tagMinServer === null) {
            $releaseSkipReason = "tag '" . $tagged['name'] . "' manifest has no valid phlix_min_server_version";
        } else {
            $tagVersion = null;
            if (isset($tagManifest['version']) && is_string($tagManifest['version']) && preg_match(SEMVER_RE, $tagManifest['version'])) {
                $tagVersion = $tagManifest['version']; // manifest version at the tag commit is authoritative
            } elseif (preg_match(SEMVER_RE, $tagged['version'])) {
                $tagVersion = $tagged['version']; // graceful fallback: cleaned tag name (old tags predate the version field)
            }
            if ($tagVersion === null) {
                $releaseSkipReason = "tag '" . $tagged['name'] . "' has no semver version (manifest version missing/invalid; cleaned tag name not semver)";
            }
        }
        if ($releaseSkipReason !== null) {
            echo 'SKIP ' . $name . ': release entry skipped — ' . logSafe($releaseSkipReason) . " (keeping dev entry only)\n";
            $noteSkip($name, 'release');
        } else {
            $releaseType = (isset($tagManifest['type']) && is_string($tagManifest['type']) && in_array($tagManifest['type'], CATALOG_TYPES, true))
                ? $tagManifest['type']
                : $type;
            $releaseKey = $name . "\x00" . $tagVersion;
            $existingIndex = $byKey[$releaseKey] ?? null;
            $oldVersion = null;

            if ($existingIndex !== null && is_array($plugins['plugins'][$existingIndex])) {
                // In-place upsert: (name, version) already in the catalog —
                // refresh the pin and metadata; summary/description/title
                // (curated TEXT) always stay untouched. 'verified' is not plain
                // curation, it is an attestation: when the pin MOVES under an
                // already-published version (recreated tag) it resets to false
                // for re-attestation (review phlix-plugins__seceng M-04); a
                // stationary refresh — the normal idempotent case — keeps it.
                // Log/change ONLY if the entry actually differs (idempotency: a
                // second run must be a no-op).
                $oldEntry = $plugins['plugins'][$existingIndex];
                $entry = $oldEntry;
                $upsertOldRef = isset($oldEntry['ref']) && is_string($oldEntry['ref']) ? $oldEntry['ref'] : '';
                $upsertOldSha = isset($oldEntry['artifactSha256']) && is_string($oldEntry['artifactSha256']) ? $oldEntry['artifactSha256'] : '';
                $entry['ref'] = $tagged['sha'];
                $entry['artifactSha256'] = $tagged['sha256'];
                $entry['type'] = $releaseType;
                $entry['title'] = pickTitle($entry['title'] ?? null, $entriesForName, $name);
                $entry['repo'] = 'https://github.com/detain/' . $name;
                $entry['minServerVersion'] = $tagMinServer;
                $entry['tags'] = $syncedTags;
                // phlix-plugins-030 (S-registry-24): author rides the manifest on
                // EVERY write path, the stationary upsert included — a silent
                // manifest recomputes to the 'detain' the row already carries
                // (idempotent no-diff), so only manifests that actually speak
                // move the field.
                $entry['author'] = manifestAuthor($tagManifest);
                // phlix-plugins-011 (S-plugins-009): the same-version (recreated-
                // tag) branch used to hardcode reattestedVerified(true,true,true,
                // true) — lineage never consulted — so a force-pushed retag
                // silently re-minted a published version's install target to
                // unlineaged bytes. Feed the compare-API verdict in through the
                // same seam roll-forward uses (fixture/skip runs call no gh, so
                // the probe fires only when the lineage map or a live fetch is
                // available). A NON-descendant retag is HELD: the pin keeps its
                // lineaged bytes and the event surfaces as a yanked-review
                // ::warning:: for a human, never a silent re-mint. A descendant
                // retag moves the pin and is only the plain immutability event.
                // The hold covers the WHOLE install contract, not just the pin:
                // type/minServerVersion/author were read off $tagManifest — the
                // manifest at the refused commit — so the hold arm restores them
                // from $oldEntry too (fix round 1, review r1 major 1). A held
                // row that kept publishing refused-bytes metadata would let a
                // force-pushed retag rewrite a published row's attribution,
                // category and server-floor without moving a byte, breaking the
                // schema's ref/artifactSha256 pairing ("minServerVersion ... at
                // the pinned ref") and the author law above ("author rides the
                // manifest" — not a manifest whose bytes were refused). The
                // probe is gated on a non-empty old ref, the same precondition
                // the roll-forward leg enforces: holding at '' would blank the
                // install target on a schema-illegal baseline instead of
                // re-minting it.
                $upsertPinMoved = $upsertOldRef !== $tagged['sha'];
                $sameVerLineageOk = true; // seam-unavailable default: immutability-only reset
                $upsertHeld = false;
                if ($upsertPinMoved && $upsertOldRef !== '' && (envOr('PHLIX_SIM_LINEAGE_JSON', '') !== '' || !skipFetch())) {
                    $sameVerLineageOk = releaseLineageOk($name, $upsertOldRef, $tagged['sha']);
                    if ($sameVerLineageOk === false) {
                        $upsertHeld = true;
                        $entry['ref'] = $upsertOldRef;
                        $entry['artifactSha256'] = $upsertOldSha;
                        $entry['type'] = isset($oldEntry['type']) && is_string($oldEntry['type']) ? $oldEntry['type'] : $releaseType;
                        $entry['minServerVersion'] = isset($oldEntry['minServerVersion']) && is_string($oldEntry['minServerVersion']) ? $oldEntry['minServerVersion'] : $tagMinServer;
                        $entry['author'] = isset($oldEntry['author']) && is_string($oldEntry['author']) ? $oldEntry['author'] : manifestAuthor($tagManifest);
                        echo 'yanked-review ::warning::' . $name . '@' . $tagVersion
                            . ': recreated tag is not a descendant of the pinned commit — pin HELD at '
                            . substr($upsertOldRef, 0, 12) . "... (unlineaged retag bytes refused; needs review)\n";
                    }
                }
                if (($entry['verified'] ?? false) === true && $upsertPinMoved) {
                    [$carryOk, $trustNote] = reattestedVerified(true, true, true, $sameVerLineageOk);
                    if ($carryOk === false) {
                        $entry['verified'] = false;
                        echo 'TRUST ' . $name . '@' . $tagVersion . ': ' . $trustNote . " — verified reset to false for re-attestation\n";
                    }
                }
                if ($entry !== $oldEntry) {
                    $oldSha = $upsertOldSha;
                    $oldRef = $upsertOldRef;
                    // Report the bytes the row ACTUALLY lands on ($entry), not the
                    // retagged bytes: a held non-descendant pin must never log as
                    // a move — not even as an arrow between two identical
                    // digests (fix round 1, review r1 minor 4). In the normal/
                    // descendant case $entry carries the tagged bytes and the
                    // digest really moved, so this is byte-identical to the old
                    // line.
                    if ($upsertHeld) {
                        echo 'Plugin ' . $name . ': pin HELD, no move (' . substr($entry['artifactSha256'], 0, 16) . "...)\n";
                    } else {
                        $line = 'Plugin ' . $name . ': ' . substr($oldSha, 0, 16) . '... -> ' . substr($entry['artifactSha256'], 0, 16) . '...';
                        if ($oldRef !== $entry['ref']) {
                            $line .= ' (ref ' . substr($oldRef, 0, 12) . '... -> ' . substr($entry['ref'], 0, 12) . '...)';
                        }
                        echo $line . "\n";
                    }
                    $plugins['plugins'][$existingIndex] = $entry;
                    $changed = true;
                    $changedPlugins[] = $name;
                    $updated[] = $name . ': ' . substr($entry['artifactSha256'], 0, 16);
                }
            } else {
                // New release entry (first tag, or roll-forward to a newer tag).
                // The OLD release entry (different version) is removed below.
                // Curated TEXT carries over so a version bump never loses
                // curation; curated TRUST carries over ONLY along provably
                // fast-forward lineage (review phlix-plugins__seceng M-04) —
                // a broken or unverifiable lineage resets verified to false
                // instead of inheriting the attestation.
                $oldEntries = [];
                foreach ($plugins['plugins'] as $entry) {
                    if (($entry['name'] ?? '') === $name) $oldEntries[] = $entry;
                }
                $oldReleaseRef = '';
                foreach ($oldEntries as $oldEntry) {
                    if (($oldEntry['version'] ?? '') !== DEV_VERSION) {
                        $oldVersion = $oldEntry['version'];
                        $oldReleaseRef = isset($oldEntry['ref']) && is_string($oldEntry['ref']) ? $oldEntry['ref'] : '';
                        break;
                    }
                }
                $carriedVerified = carryVerified($oldEntries);
                // Carry age cap (phlix-plugins-005): even provably fast-forward
                // lineage stops inheriting trust once the version has moved
                // further than VERIFY_CARRY_MAX_STEPS release steps from the
                // attested one. The cap decision stands alone — it fires
                // before (and instead of) the lineage note so a capped carry
                // never double-reports.
                if ($carriedVerified === true && is_string($oldVersion)) {
                    [$capHit, $capNote] = verifiedCarryAgeExceeded($oldVersion, $tagVersion);
                    if ($capHit === true) {
                        $carriedVerified = false;
                        echo 'TRUST ' . $name . ': ' . $oldVersion . ' -> ' . $tagVersion . ': ' . $capNote . " — verified reset to false for re-attestation\n";
                    }
                }
                // Fixture/skip runs call no gh, so the live lineage probe is
                // replaced by the fixture-provided compare-status map (sim
                // mode via PHLIX_SIM_LINEAGE_JSON). The absence of a map in a
                // skip run still means no lineage check — and a real check is
                // never silent: it announces a TRUST line when it fires.
                if ($carriedVerified === true && $oldReleaseRef !== '' && $oldReleaseRef !== $tagged['sha'] && (envOr('PHLIX_SIM_LINEAGE_JSON', '') !== '' || !skipFetch())) {
                    $lineageOk = releaseLineageOk($name, $oldReleaseRef, $tagged['sha']);
                    [$carryOk, $trustNote] = reattestedVerified(true, true, false, $lineageOk);
                    if ($carryOk === false) {
                        $carriedVerified = false;
                        echo 'TRUST ' . $name . ': ' . ($oldVersion ?? '?') . ' -> ' . $tagVersion . ': ' . $trustNote . " — verified reset to false for re-attestation\n";
                    }
                }
                $entry = [
                    'name' => $name,
                    'title' => pickTitle(null, $entriesForName, $name),
                    'type' => $releaseType,
                    'repo' => 'https://github.com/detain/' . $name,
                    'ref' => $tagged['sha'],
                    'artifactSha256' => $tagged['sha256'],
                    'version' => $tagVersion,
                ];
                $entry['minServerVersion'] = $tagMinServer; // guaranteed by the install-contract gate
                $entry['verified'] = $carriedVerified;
                // phlix-plugins-011 (S-registry-10): lifecycle is author curation
                // — the roll-forward carries deprecated/yanked/deprecationMessage
                // and never re-decides them; with nothing curated to carry a
                // fresh entry lands unflagged (default-deny).
                $entry['deprecated'] = carryLifecycleBool($oldEntries, 'deprecated');
                $entry['yanked'] = carryLifecycleBool($oldEntries, 'yanked');
                $carriedDeprecationMessage = carryLifecycleMessage($oldEntries, 'deprecationMessage');
                if ($carriedDeprecationMessage !== null) {
                    $entry['deprecationMessage'] = $carriedDeprecationMessage;
                }
                // phlix-plugins-030 (S-registry-24): a fresh release entry carries
                // the TAGGED manifest's author; 'detain' only when it is silent.
                $entry['author'] = manifestAuthor($tagManifest);
                $entry['tags'] = $syncedTags;
                $carriedSummary = carryField($oldEntries, 'summary');
                $carriedDescription = carryField($oldEntries, 'description');
                if ($carriedSummary === null) {
                    // Nothing curated to carry: a fresh release entry mints its
                    // one-liner from the TAGGED manifest when upstream carries a
                    // summary (phlix-plugins-020 — the shared manifest schema is
                    // the source). Curated catalog text always wins over upstream
                    // wording. The manifest is an untrusted boundary: the value
                    // must be a sane single line — junk is dropped, never truncated.
                    $manifestSummary = trim((string)($tagManifest['summary'] ?? ''));
                    if ($manifestSummary !== '' && strlen($manifestSummary) <= 240 && strpbrk($manifestSummary, "\r\n") === false) {
                        $carriedSummary = $manifestSummary;
                    }
                }
                if ($carriedSummary !== null) $entry['summary'] = $carriedSummary;
                if ($carriedDescription !== null) $entry['description'] = $carriedDescription;

                $plugins['plugins'][] = $entry;
                $byKey[$releaseKey] = count($plugins['plugins']) - 1;
                if ($oldVersion !== null && $oldVersion !== $tagVersion) {
                    echo 'Plugin ' . $name . ': release version ' . $oldVersion . ' -> ' . $tagVersion . " (tag '" . $tagged['name'] . "', verified carry=" . ($carriedVerified ? 'true' : 'false') . ")\n";
                    $updated[] = $name . ': ' . $oldVersion . ' -> ' . $tagVersion;
                } else {
                    echo 'ADD ' . $name . '@' . substr($tagged['sha'], 0, 12) . ' (' . $releaseType . ', v' . $tagVersion . ")\n";
                }
                $changed = true;
                $changedPlugins[] = $name;
            }

            // Stale release cleanup (only with tags data and a known latest tag
            // version): drop entries with this name whose version is neither the
            // dev literal nor the latest tag version — roll-forward keeps exactly
            // one release entry per plugin.
            foreach ($plugins['plugins'] as $i => $entry) {
                if (($entry['name'] ?? '') !== $name) continue;
                $v = isset($entry['version']) ? $entry['version'] : '';
                if ($v !== DEV_VERSION && $v !== $tagVersion) {
                    $removeIndexes[$i] = true;
                    echo 'REMOVE ' . $name . '@' . $v . ' (stale release; latest tag version ' . $tagVersion . ")\n";
                }
            }
        }
    }

    // ---- DEV entry (always; pinned to HEAD, version literal "dev",
    // verified=false ALWAYS — the dev channel is unstable by design) ----
    $devKey = $name . "\x00" . DEV_VERSION;
    $existingDevIndex = $byKey[$devKey] ?? null;
    if ($existingDevIndex !== null && is_array($plugins['plugins'][$existingDevIndex])) {
        $oldDevEntry = $plugins['plugins'][$existingDevIndex];
        $entry = $oldDevEntry;
        $entry['ref'] = $st['ref'];
        $entry['artifactSha256'] = $st['sha256'];
        $entry['version'] = DEV_VERSION;
        $entry['type'] = $type;
        $entry['title'] = pickTitle($entry['title'] ?? null, $entriesForName, $name);
        $entry['repo'] = 'https://github.com/detain/' . $name;
        $entry['minServerVersion'] = $devMinServer; // guaranteed by the contract gate
        $entry['verified'] = false;
        // phlix-plugins-011 (S-registry-10): the dev refresh re-decides TRUST
        // only — lifecycle curation (deprecated/yanked/deprecationMessage)
        // rides the copied entry untouched, exactly like the release carry.
        // phlix-plugins-030 (S-registry-24): the dev channel pins HEAD, so the
        // HEAD manifest speaks for it; silent/junk falls back to 'detain'.
        $entry['author'] = manifestAuthor($manifest);
        $entry['tags'] = $syncedTags;
        if ($entry !== $oldDevEntry) {
            $oldDevSha = isset($oldDevEntry['artifactSha256']) && is_string($oldDevEntry['artifactSha256']) ? $oldDevEntry['artifactSha256'] : '';
            $oldDevRef = isset($oldDevEntry['ref']) && is_string($oldDevEntry['ref']) ? $oldDevEntry['ref'] : '';
            $line = 'Plugin ' . $name . ' dev: ' . substr($oldDevSha, 0, 16) . '... -> ' . substr($st['sha256'], 0, 16) . '...';
            if ($oldDevRef !== $st['ref']) {
                $line .= ' (ref ' . substr($oldDevRef, 0, 12) . '... -> ' . substr($st['ref'], 0, 12) . '...)';
            }
            echo $line . "\n";
            $plugins['plugins'][$existingDevIndex] = $entry;
            $changed = true;
            $changedPlugins[] = $name;
            $updated[] = $name . ': ' . substr($st['sha256'], 0, 16);
        }
    } else {
        $entry = [
            'name' => $name,
            'title' => pickTitle(null, $entriesForName, $name),
            'type' => $type,
            'repo' => 'https://github.com/detain/' . $name,
            'ref' => $st['ref'],
            'artifactSha256' => $st['sha256'],
            'version' => DEV_VERSION,
        ];
        $entry['minServerVersion'] = $devMinServer; // guaranteed by the contract gate
        $entry['verified'] = false;
        // Fresh entry: nothing curated to carry, so the lifecycle trio lands
        // at its default-deny floor (phlix-plugins-011).
        $entry['deprecated'] = false;
        $entry['yanked'] = false;
        // phlix-plugins-030 (S-registry-24): fresh dev entry — HEAD manifest,
        // 'detain' fallback only.
        $entry['author'] = manifestAuthor($manifest);
        $entry['tags'] = $syncedTags;
        $plugins['plugins'][] = $entry;
        $byKey[$devKey] = count($plugins['plugins']) - 1;
        echo 'ADD ' . $name . '@' . substr($st['ref'], 0, 12) . ' (dev-channel ' . $type . ")\n";
        $changed = true;
        $changedPlugins[] = $name;
        $updated[] = $name . ': ' . substr($st['sha256'], 0, 16);
    }
}

// ---------------------------------------------------------------------------
// Write back: apply removals, sort canonically (name asc, dev last within name,
// version tie-break — matching validate-catalog.yml's jq gate EXACTLY), then
// persist into the CHECKOUT working copy — /tmp/plugins.json is only the pristine
// read source. Write the file FIRST, then emit changed=true (the push step must
// never be told "changed" for a catalog that failed to persist).
// ---------------------------------------------------------------------------
if (count($removeIndexes) > 0) {
    $kept = [];
    foreach ($plugins['plugins'] as $i => $entry) {
        if (!isset($removeIndexes[$i])) $kept[] = $entry;
    }
    $plugins['plugins'] = $kept;
}

// ---------------------------------------------------------------------------
// Retirement prune (S-registry-05 / phlix-plugins-007): .retired is the
// retirement ledger, so a retired identity must not AGE IN PLACE as an
// installable catalog row (the bare phlix-plugin-phantom-mint beside its
// canonical -theme twin is exactly the neighborhood shape the near-duplicate
// gate refuses for NEW pairs, and that gate's old phantom-mint exemption
// expired with this change). After merges/removals, every entry whose name
// is retired is dropped — discovered or not: the discovery SKIP alone cannot
// remove rows for a name that never re-enters the merge. This is the ONE
// lawful path by which the bot prunes plugins.json, and it fires ONLY for
// allowlisted-retired names. A hand-re-add without an allowlist edit is
// refused downstream by scripts/catalog-gate.jq (RETIRED_NAMES arm +
// expired NEAR_DUP_ALLOWLIST), which re-gates before every push.
// ---------------------------------------------------------------------------
$prunedRetired = [];
if ($allow['retired'] !== []) {
    $pruneKept = [];
    foreach ($plugins['plugins'] as $entry) {
        $entryName = is_array($entry) ? ($entry['name'] ?? null) : null;
        if (is_string($entryName) && in_array($entryName, $allow['retired'], true)) {
            $prunedRetired[$entryName] = true;
            continue;
        }
        $pruneKept[] = $entry;
    }
    if ($prunedRetired !== []) {
        $plugins['plugins'] = $pruneKept;
        $changed = true;
        foreach (array_keys($prunedRetired) as $prunedName) {
            echo 'PRUNE ' . $prunedName . ": retired by admission allowlist — catalog row(s) removed\n";
            $changedPlugins[] = (string) $prunedName;
        }
    }
}

// Loud retention accounting (seceng M-PHLIX-PLUGINS-11): entries of plugins
// absent from discovery are NEVER touched — the header contract stands — but
// keeping them silently let a vanished/renamed repo rot in the catalog
// unreviewed. Name every retained-undiscovered entry on EVERY run (changed
// or not); an automatic verified:false/yank is an owner policy call the
// updater must not make unasked.
$discovered = array_flip(array_values(array_filter($repos, 'is_string')));
$undiscovered = [];
foreach ($plugins['plugins'] as $entry) {
    $entryName = is_array($entry) ? ($entry['name'] ?? null) : null;
    if (is_string($entryName) && !isset($discovered[$entryName])) {
        $undiscovered[$entryName] = true;
    }
}
if ($undiscovered !== []) {
    echo 'WARN: ' . count($undiscovered) . " catalog entry name(s) absent from discovery — kept unchanged per contract; review each for yank/verified-reset (M-PHLIX-PLUGINS-11): "
        . implode(', ', array_map('logSafe', array_keys($undiscovered))) . "\n";
}

// Admission queue artifact (phlix-plugins-001): the names partitioned out
// of the catalog path, written for the 'Open admission-pending PRs' step
// that runs after this script. A run with nothing queued still writes the
// empty list (idempotent input for that step). These names never reach
// plugins.json: the catalog merge loop only iterates state built from
// $admitted. Warning-and-signal by placement — the write sits ahead of the
// stale-pin/census blocks, which stay gate-free by their own contract pins.
$queuePath = envOr('GITHUB_WORKSPACE', '.') . '/pending-admissions.json';
$queueJson = json_encode(['pending' => array_values($queued)], JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES);
if ($queueJson === false || file_put_contents($queuePath, $queueJson . "\n") === false) {
    fwrite(STDERR, 'ERROR: could not write the admission queue to ' . $queuePath . "\n");
    exit(1);
}
if ($queued !== []) {
    $admissionSummary = getenv('GITHUB_STEP_SUMMARY');
    if (is_string($admissionSummary) && $admissionSummary !== '') {
        $admissionMd = "## Admission queue\n\nDiscovered but not on the admission allowlist — one admission PR is proposed per name (merging it only queues the name; moving it into `.admit` admits it to the catalog at the default-deny verified:false state, moving it into `.retired` declines it permanently and prunes any catalog rows it still holds):\n\n";
        foreach ($queued as $queueName) {
            if (is_string($queueName) && preg_match(PLUGIN_NAME_RE, $queueName)) {
                $admissionMd .= '- `' . $queueName . "`\n";
            }
        }
        if (file_put_contents($admissionSummary, $admissionMd, FILE_APPEND) === false) {
            echo "WARN: could not append the admission queue to GITHUB_STEP_SUMMARY (non-fatal)\n";
        }
    }
}

// Stale-pin surfacing (review CAT-4): name every repo skipped this run whose
// catalog entries therefore stayed at their last pin — on GREEN runs too,
// where nobody reads the mid-log SKIP lines. A whole-repo skip stales every
// entry of that name; a release-only skip stales the release entry, if one
// exists. Skipped names with no affected catalog entry are listed in the
// summary only (nothing went stale). Warning-only by contract: this block
// never exits and never touches $changed — skips are a signal, not a gate.
$catalogNames = [];
$catalogReleaseNames = [];
foreach ($plugins['plugins'] as $entry) {
    $entryName = is_array($entry) ? ($entry['name'] ?? null) : null;
    if (!is_string($entryName)) continue;
    $catalogNames[$entryName] = true;
    if (($entry['version'] ?? DEV_VERSION) !== DEV_VERSION) $catalogReleaseNames[$entryName] = true;
}
$stalePins = [];
$skippedUncataloged = [];
foreach ($skipped as $skipName => $scope) {
    $skipName = (string) $skipName;
    if ($scope === 'all' && isset($catalogNames[$skipName])) {
        $stalePins[] = logSafe($skipName);
    } elseif ($scope === 'release' && isset($catalogReleaseNames[$skipName])) {
        $stalePins[] = logSafe($skipName) . ' (release entry)';
    } else {
        $skippedUncataloged[] = logSafe($skipName);
    }
}
if ($stalePins !== []) {
    echo '::warning::stale-pin repos: ' . implode(', ', $stalePins)
        . " — skipped this run; catalog entries kept at their last pin (see SKIP lines above; CAT-4)\n";
}
$summaryFile = getenv('GITHUB_STEP_SUMMARY');
if (is_string($summaryFile) && $summaryFile !== '') {
    $md = "## Stale pins\n\n";
    if ($stalePins !== []) {
        $md .= 'Skipped this run — catalog entries kept at their last pin (signal, not a gate; the job stays green). See the `SKIP` lines in the log for each reason:' . "\n\n";
        foreach ($stalePins as $line) $md .= '- `' . $line . "`\n";
    } else {
        $md .= "None — every discovered, cataloged repo was refreshed this run.\n";
    }
    if ($skippedUncataloged !== []) {
        $md .= "\nAlso skipped (no catalog entry affected): " . implode(', ', array_map(static fn (string $s): string => '`' . $s . '`', $skippedUncataloged)) . "\n";
    }
    if ($undiscovered !== []) {
        $md .= "\nRetained but absent from discovery (M-PHLIX-PLUGINS-11): " . implode(', ', array_map(static fn (string $s): string => '`' . logSafe($s) . '`', array_map('strval', array_keys($undiscovered)))) . "\n";
    }
    if (file_put_contents($summaryFile, $md, FILE_APPEND) === false) {
        echo "WARN: could not append the stale-pin section to GITHUB_STEP_SUMMARY (non-fatal)\n";
    }
}

// Fetch census (review CAT-9): the per-fetch cap (FETCH_MAX_TIME_S) and the
// job cap (JOB_TIMEOUT_S) deliberately do not nest — see the derivation at
// timeout-minutes. Log the real numbers every run so a sweep creeping toward
// the job budget is visible on green runs (emitFetchCensus(): log-only).
emitFetchCensus();

usort($plugins['plugins'], static function (array $a, array $b): int {
    $an = isset($a['name']) && is_string($a['name']) ? $a['name'] : '';
    $bn = isset($b['name']) && is_string($b['name']) ? $b['name'] : '';
    $cmp = strcmp($an, $bn);
    if ($cmp !== 0) return $cmp;
    $ad = (isset($a['version']) && $a['version'] === DEV_VERSION) ? 1 : 0;
    $bd = (isset($b['version']) && $b['version'] === DEV_VERSION) ? 1 : 0;
    if ($ad !== $bd) return $ad <=> $bd;
    return strcmp(isset($a['version']) ? $a['version'] : '', isset($b['version']) ? $b['version'] : '');
});

$outputFile = getenv('GITHUB_OUTPUT');
$appendOutput = static function (string $line) use ($outputFile): void {
    if ($outputFile !== false && $outputFile !== '') {
        file_put_contents($outputFile, $line, FILE_APPEND);
    }
};

if ($changed) {
    $pluginsPath = envOr('GITHUB_WORKSPACE', '.') . '/plugins.json';
    $json = json_encode($plugins, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    if ($json === false) {
        fwrite(STDERR, 'ERROR: could not encode catalog JSON: ' . json_last_error_msg() . "\n");
        exit(1);
    }
    // PHP's JSON_PRETTY_PRINT emits 4-space indent; the catalog is 2-space. Halve
    // every line's leading run so the first write is not a full-file diff.
    $json = preg_replace_callback(
        '/^( +)/m',
        static fn (array $m): string => str_repeat(' ', (int) (strlen($m[1]) / 2)),
        $json
    ) ?? $json;
    $written = file_put_contents($pluginsPath, $json . "\n");
    if ($written === false) {
        fwrite(STDERR, 'ERROR: could not write catalog to ' . $pluginsPath . "\n");
        exit(1);
    }
    echo 'wrote ' . $pluginsPath . "\n";

    $changedPlugins = array_values(array_unique($changedPlugins));
    echo "changed=true\n";
    echo 'CHANGED_PLUGINS=' . implode(',', $changedPlugins) . "\n";
    echo 'UPDATED=' . implode(',', $updated) . "\n";
    $appendOutput("changed=true\n");
    $appendOutput('CHANGED_PLUGINS=' . implode(',', $changedPlugins) . "\n");
    $appendOutput('UPDATED=' . implode(',', $updated) . "\n");
} else {
    echo "No checksums changed\n";
    $appendOutput("changed=false\n");
    $appendOutput("CHANGED_PLUGINS=\n");
    $appendOutput("UPDATED=\n");
}

if ($SIM !== null) {
    // --sim always writes the final sorted catalog document (the live
    // write-back above only fires when something changed — a no-op merge run
    // still needs a jq-gateable --out). The encode is byte-identical to the
    // live path: same flags, same indent-halving.
    //
    // S-registry-09 output finalization: emit every entry in the updater's
    // own fresh-mint key order (the merge site above: name..yanked,
    // [deprecationMessage], author, tags, [summary], [description]) so the
    // output bytes cannot depend on the key arrangement the fixture rows were
    // authored with — carry paths keep input order, which is stable per run
    // but not stable across fixture edits. Unknown keys append in sorted
    // order. The live write-back above is untouched: committed catalog bytes
    // never move because of this.
    $simCanonicalKeys = [
        'name', 'title', 'type', 'repo', 'ref', 'artifactSha256', 'version',
        'minServerVersion', 'verified', 'deprecated', 'yanked', 'deprecationMessage',
        'author', 'tags', 'summary', 'description',
    ];
    $plugins['plugins'] = array_map(
        static function (array $entry) use ($simCanonicalKeys): array {
            $ordered = [];
            foreach ($simCanonicalKeys as $simKey) {
                if (array_key_exists($simKey, $entry)) {
                    $ordered[$simKey] = $entry[$simKey];
                }
            }
            $rest = array_diff_key($entry, array_flip($simCanonicalKeys));
            ksort($rest);
            return $ordered + $rest;
        },
        $plugins['plugins']
    );
    $simJson = json_encode($plugins, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    if ($simJson === false) {
        fwrite(STDERR, "FATAL(sim): could not encode the final catalog\n");
        exit(2);
    }
    $simJson = preg_replace_callback('/^ +/m', static fn (array $m): string => str_repeat(' ', (int) (strlen($m[0]) / 2)), $simJson);
    $simOutDir = dirname($SIM['out']);
    if (!is_dir($simOutDir) && !mkdir($simOutDir, 0777, true)) {
        fwrite(STDERR, 'FATAL(sim): cannot create --out parent dir ' . $simOutDir . "\n");
        exit(2);
    }
    if (file_put_contents($SIM['out'], $simJson . "\n") === false) {
        fwrite(STDERR, 'FATAL(sim): cannot write --out ' . $SIM['out'] . "\n");
        exit(2);
    }
    echo 'sim wrote ' . $SIM['out'] . "\n";
}
