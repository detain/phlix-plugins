"""
Tests for phlix-plugins catalog validation.

This module tests the plugins.json catalog against the rules documented
in the README and enforced by CI:
1. JSON Schema conformance
2. Canonical order (name ascending, release-before-dev within a name, version
   tie-break) with unique (name, version) pairs — the dev channel intentionally
   reuses plugin names
3. Lockstep ref + artifactSha256
4. Plugin name format
5. Repo URL format
6. Ref (commit SHA) format
7. artifactSha256 format
8. Version format: "dev" (dev-channel) or semver (release)
9. Required fields present
10. Workflow-contract tripwires: laws that live inside the CI YAML (codeload
    URL idiom, updater regex constants, push-blocking pin-drift, trust-boundary
    guards, shared catalog gate) — see TestWorkflowContract
11. Operator-facing truth tripwires: the README entry-field table and the
    schema descriptions state what the server actually enforces (the
    ref + artifactSha256 pin) — attestation-only flags are never described
    as install controls (incl. the Verified-column legend under the Plugins
    table and the schema-re-derived `tags` bounds in the README row)
    — see TestOperatorFacingFieldTruth
12. README catalog mirror: the Plugins table, its entry-count line, and the
    `type`-row cohort claim are machine-derived from plugins.json and
    re-generated inside the suite, so a 6-hour bot pin move can never again
    leave the operator-facing table contradicting the catalog
    — see TestReadmeTableMirrorCatalog
13. Distributed-artifact prose: the files catalog consumers actually read
    (README.md, plugins.schema.json, plugins.json) never carry the estate's
    private review-ticket identifiers — see TestDistributedArtifactTicketBan
14. Manifest job contract: the manifest gate's download/extract step runs under
    pipefail with an INDEPENDENT curl-exit capture (fetch-to-temp, `|| rc=$?`,
    `tar -xz -f`) so a failed download is named as a download failure — never
    handed to tar's exit status and mis-reported as a missing plugin.json —
    and its input guards refuse vacuous/unparseable catalogs; the executable
    mirrors are TestWorkflowContract's test_manifest_contract_step_* tests
15. Catalog-gate negative suite: scripts/catalog-gate.jq is the canonical
    structural refusal invoked by BOTH workflows (schema job + updater
    pre-push/re-gate); every law it enforces — canonical order, unique
    (name, version) pairs, dev-never-verified, channel/version agreement and
    unique (name, channel) pairs, ref/sha/version shapes, the
    name/repo-basename cross-check, the at-most-twice-per-name cap, the
    unallowlisted near-duplicate name-pair tripwire and the retired-name-
    present tripwire (phlix-plugins-007 / S-registry-05) — is
    pinned to actually REJECT a one-law mutation of an otherwise-valid
    catalog, plain jq on the same command line CI pins. A silently dead arm
    ships poisoned bytes, and bot pushes never re-trigger CI, so the refusals
    need their own coverage — see TestCatalogGateNegative; the near-duplicate
    arm (prefix containment or '-'/'_' hyphen-fold, phlix-plugins-019) and its
    two-view exemption ledger (gate NEAR_DUP_ALLOWLIST + admission-allowlist
    .near_duplicate) are pinned by TestNearDuplicateGateLaw — the phantom-mint
    exemption in that ledger expired to EMPTY when S-registry-05 retired the
    bare identity (the S-registry-17 prescription: the row leaving must prune
    its exemption in the same wave); the retired-name law itself is pinned by
    TestRetiredCatalogLaw
"""
import ast
import base64
import copy
import json
import os
import re
import shutil
import subprocess
import pytest
import jsonschema

# The updater's digest statement, as a full line of PHP. Workflow tripwires anchor
# ORDER on this exact statement rather than on a bare phrase such as 'sha256sum':
# the phrase also occurs in explanatory comments and in the ERROR/SKIP messages, so
# a comment-sized string survives delete-the-command and reorder mutations (the
# lesson this repo already recorded for PG-118).
HASHING_STATEMENT = "$computed = trim((string) shell_exec('sha256sum "


class TestCatalogSchema:
    """Tests for JSON Schema conformance."""

    def test_plugins_json_is_valid_json(self, plugins_json):
        """plugins.json must be parseable as valid JSON — the conftest
        plugins_json fixture performs the load, so a JSONDecodeError fails
        the fixture resolution itself for every catalog consumer. Pin that
        the parse produced the catalog object."""
        assert isinstance(plugins_json, dict)

    def test_schema_version_is_2(self, catalog):
        """schemaVersion must be exactly 2."""
        assert catalog["schemaVersion"] == 2

    def test_catalog_has_required_fields(self, catalog):
        """Catalog must have required top-level fields."""
        assert "schemaVersion" in catalog
        assert "name" in catalog
        assert "plugins" in catalog

    def test_catalog_name_is_non_empty(self, catalog):
        """Catalog name must be a non-empty string."""
        assert isinstance(catalog["name"], str)
        assert len(catalog["name"]) > 0

    def test_plugins_array_is_non_empty(self, plugins):
        """Plugins array must contain at least one entry."""
        assert len(plugins) > 0

    def test_no_additional_properties_at_top_level(self, catalog, schema_json):
        """Top-level must not have unexpected properties — the allowed set is
        DERIVED from the committed schema (phlix-plugins-029: the old hand-
        copied five-key literal was a second copy of schema data and could
        only ever drift). Fail loud if the schema ever stops closing the top
        level, because then this test's law no longer exists."""
        assert schema_json["additionalProperties"] is False, (
            "schema no longer closes top-level properties — the extra-property law is gone"
        )
        allowed = set(schema_json["properties"])
        actual = set(catalog.keys())
        extra = actual - allowed
        assert not extra, f"Unexpected properties: {extra}"

    def test_plugins_json_validates_against_schema(self, plugins_json, schema_json):
        """plugins.json must validate against plugins.schema.json. Both sides
        come from the conftest fixtures (phlix-plugins-025: the old body
        re-read plugins.json inline instead of reusing plugins_json)."""
        # jsonschema.validate returns None on success, raises on failure
        jsonschema.validate(plugins_json, schema_json)


class TestSortOrder:
    """Tests for canonical order and (name, version) deduplication."""

    def test_plugins_sorted_canonically(self, plugins):
        """Plugins array must be sorted canonically: name ascending, dev-channel
        entries (version "dev") last within a name, version ascending as a
        deterministic tie-break — the same key validate-catalog.yml's jq gate
        enforces and the update-checksums workflow's usort comparator produces."""
        def key(p):
            return (p["name"], 1 if p["version"] == "dev" else 0, p["version"])
        actual = [key(p) for p in plugins]
        expected = sorted(actual)
        assert actual == expected, f"Plugins not in canonical order. Got: {actual}"

    def test_no_duplicate_name_version_pairs(self, plugins):
        """(name, version) pairs must be unique. The dev channel intentionally
        reuses a plugin's name (one release entry with a semver version plus one
        dev entry with version "dev"), so uniqueness is keyed on the pair, not the
        bare name."""
        pairs = [(p["name"], p["version"]) for p in plugins]
        unique_pairs = set(pairs)
        assert len(pairs) == len(unique_pairs), f"Duplicate (name, version) pairs: {[kv for kv in pairs if pairs.count(kv) > 1]}"


class TestPluginName:
    """Tests for plugin name format."""

    def test_all_plugin_names_match_pattern(self, plugins, plugin_patterns):
        """All plugin names must match the pattern the SCHEMA states (the old
        hand-copied regex was a second grammar and could only drift; phlix-
        plugins-029)."""
        for plugin in plugins:
            name = plugin["name"]
            assert plugin_patterns["name"].match(name), f"Invalid name format: {name}"

    def test_plugin_names_may_repeat_only_as_dev_channel(self, plugins):
        """A plugin name may appear more than once ONLY for the dev-channel entry
        (version "dev"); a name must never have two non-dev (release) entries."""
        from collections import Counter
        release_counts = Counter(p["name"] for p in plugins if p["version"] != "dev")
        assert all(c == 1 for c in release_counts.values()), f"Multiple release entries: {[n for n, c in release_counts.items() if c > 1]}"


class TestPluginRepo:
    """Tests for plugin repo URL format."""

    def test_all_plugin_repos_match_pattern(self, plugins, plugin_patterns):
        """All plugin repo URLs must match the GitHub pattern the SCHEMA
        states (derived, not hand-copied — phlix-plugins-029)."""
        for plugin in plugins:
            repo = plugin["repo"]
            assert plugin_patterns["repo"].match(repo), f"Invalid repo URL: {repo}"


class TestPluginRef:
    """Tests for plugin ref (commit SHA) format."""

    def test_all_refs_match_pattern(self, plugins, plugin_patterns):
        """All refs must match the ref pattern the SCHEMA states (40-hex;
        derived, not hand-copied — phlix-plugins-029)."""
        for plugin in plugins:
            ref = plugin["ref"]
            assert plugin_patterns["ref"].match(ref), f"Invalid ref format: {ref}"


class TestArtifactSha256:
    """Tests for artifact SHA256 format."""

    def test_all_artifact_shas_match_pattern(self, plugins, plugin_patterns):
        """All artifactSha256 must match the digest pattern the SCHEMA states
        (64-hex; derived, not hand-copied — phlix-plugins-029)."""
        for plugin in plugins:
            sha = plugin["artifactSha256"]
            assert plugin_patterns["artifactSha256"].match(sha), f"Invalid artifactSha256 format: {sha}"


class TestPluginVersion:
    """Tests for plugin version format: semver for release entries, literal "dev"
    for dev-channel entries. The semver grammar is the SCHEMA's — since
    S-registry-08 the strict pattern lives once, at
    $defs.plugin.properties.minServerVersion.pattern, and the `version` pattern
    is its dev-alternation splice (byte-equality pinned by the semver_parity
    family). No hand-copied grammar lives here anymore (phlix-plugins-029)."""

    def test_all_versions_are_dev_or_semver(self, plugins, plugin_patterns):
        """All versions must be either the literal "dev" or a valid semantic
        version, judged by the schema-sourced strict grammar."""
        for plugin in plugins:
            version = plugin["version"]
            assert version == "dev" or plugin_patterns["minServerVersion"].match(version), f"Invalid version: {version}"

    def test_release_entries_have_semver(self, plugins, plugin_patterns):
        """Every non-dev entry must carry a semver version (the tag-commit manifest
        version or the cleaned tag name fallback — never "dev")."""
        for plugin in plugins:
            if plugin["version"] != "dev":
                assert plugin_patterns["minServerVersion"].match(plugin["version"]), f"Release entry not semver: {plugin['name']}@{plugin['version']}"

    def test_dev_entries_are_never_verified(self, plugins):
        """Dev-channel entries are always verified=false: the flag is the catalog
        maintainer's attestation, and an unreleased default-branch HEAD earns none
        until a human reviews it — even for curated plugins whose release entry is
        verified=true. (Attestation, not install-gating: the server's default-deny
        gate is the entry's ref + artifactSha256 pin, which dev entries do carry —
        see TestOperatorFacingFieldTruth.)"""
        for plugin in plugins:
            if plugin["version"] == "dev":
                assert plugin.get("verified") is False, f"Dev entry must be verified=false: {plugin['name']}"


class TestPluginType:
    """Tests for plugin type enum."""

    VALID_TYPES = {
        "metadata-provider",
        "scrobbler",
        "subtitle-provider",
        "notifier",
        "player",
        "integration",
        "ui-theme",
    }

    def test_all_types_are_valid(self, plugins):
        """All plugin types must be from the allowed enum."""
        for plugin in plugins:
            plugin_type = plugin["type"]
            assert plugin_type in self.VALID_TYPES, f"Invalid type: {plugin_type}"


class TestServerVersion:
    """Tests for server version fields. Each pattern is the SCHEMA's own
    (phlix-plugins-029: the old hand-copied semver literal here was the
    duplicate-grammar defect S-registry-08 closed in the shipped readers)."""

    def test_min_server_version_is_valid_semver_if_present(self, plugins, plugin_patterns):
        """minServerVersion, if present, must satisfy the schema pattern stated
        for it."""
        for plugin in plugins:
            if "minServerVersion" in plugin:
                version = plugin["minServerVersion"]
                assert plugin_patterns["minServerVersion"].match(version), f"Invalid minServerVersion: {version}"

    def test_max_server_version_is_valid_semver_if_present(self, plugins, plugin_patterns):
        """maxServerVersion, if present, must satisfy the schema pattern stated
        for it."""
        for plugin in plugins:
            if "maxServerVersion" in plugin:
                version = plugin["maxServerVersion"]
                assert plugin_patterns["maxServerVersion"].match(version), f"Invalid maxServerVersion: {version}"


class TestRequiredFields:
    """Tests for required fields on each plugin."""

    def test_all_required_fields_present(self, plugins, plugin_required_names):
        """Every plugin must have all the fields the SCHEMA requires (the list
        is derived at runtime; a silent schema change is the semver_parity
        family's drift alarm, not a stale local set — phlix-plugins-029)."""
        for plugin in plugins:
            for field in plugin_required_names:
                assert field in plugin, f"Plugin missing required field '{field}': {plugin.get('name', 'unknown')}"


class TestBooleanFields:
    """Tests for boolean fields on plugins."""

    def test_verified_is_boolean_if_present(self, plugins):
        """verified field, if present, must be boolean."""
        for plugin in plugins:
            if "verified" in plugin:
                assert isinstance(plugin["verified"], bool), f"verified must be boolean: {plugin['name']}"

    def test_deprecated_is_boolean_if_present(self, plugins):
        """deprecated field, if present, must be boolean."""
        for plugin in plugins:
            if "deprecated" in plugin:
                assert isinstance(plugin["deprecated"], bool), f"deprecated must be boolean: {plugin['name']}"

    def test_yanked_is_boolean_if_present(self, plugins):
        """yanked field, if present, must be boolean."""
        for plugin in plugins:
            if "yanked" in plugin:
                assert isinstance(plugin["yanked"], bool), f"yanked must be boolean: {plugin['name']}"


class TestOptionalFields:
    """Tests for optional field formats."""

    def test_tags_is_array_if_present(self, plugins):
        """tags field, if present, must be an array of strings."""
        for plugin in plugins:
            if "tags" in plugin:
                tags = plugin["tags"]
                assert isinstance(tags, list), f"tags must be array: {plugin['name']}"
                for tag in tags:
                    assert isinstance(tag, str), f"tags must be strings: {plugin['name']}"

    def test_deprecation_message_is_string_if_present(self, plugins):
        """deprecationMessage, if present, must be a string."""
        for plugin in plugins:
            if "deprecationMessage" in plugin:
                msg = plugin["deprecationMessage"]
                assert isinstance(msg, str), f"deprecationMessage must be string: {plugin['name']}"

    def test_author_is_string_if_present(self, plugins):
        """author, if present, must be a string."""
        for plugin in plugins:
            if "author" in plugin:
                author = plugin["author"]
                assert isinstance(author, str), f"author must be string: {plugin['name']}"


class TestLockstepRefSha:
    """Tests for the ref + artifactSha256 lockstep rule."""

    def test_ref_and_sha256_are_jointly_required_by_the_schema(self, plugin_required_names):
        """(phlix-plugins-024) The retired data loop checked that ref and
        artifactSha256 are present-or-absent together over the LIVE catalog —
        vacuous: the schema requires both unconditionally, so no entry the
        schema admits could ever trip it. Pin the actual mechanism instead:
        `required` names ref AND artifactSha256 jointly. The one-sided
        absences this law exists to refuse carry real teeth as schema-driven
        rows in the TestEdgeCases table (ref-missing-artifact-present /
        artifact-missing-ref-present), judged by the committed schema itself."""
        assert "ref" in plugin_required_names, "schema no longer requires ref — lockstep law lost"
        assert "artifactSha256" in plugin_required_names, (
            "schema no longer requires artifactSha256 — lockstep law lost"
        )

    def test_no_additional_properties_on_plugins(self, plugins, plugin_property_names, plugin_additional_properties):
        """Plugins must not have unexpected properties beyond the schema. The
        allowed set and the closedness law are BOTH derived from the committed
        schema (phlix-plugins-029); if the schema ever stops closing entries,
        this test's premise is gone and it fails loud rather than quietly
        accepting anything."""
        assert plugin_additional_properties is False, (
            "schema no longer closes plugin entries — the extra-property law is gone"
        )

        for plugin in plugins:
            actual = set(plugin.keys())
            extra = actual - plugin_property_names
            assert not extra, f"Plugin {plugin.get('name', 'unknown')} has unexpected properties: {extra}"


class TestSpecificPlugins:
    """Tests for specific plugins in the catalog."""

    def test_unverified_plugins_are_auto_discovered(self, plugins):
        """Un-verified entries are expected: the update-checksums workflow auto-adds
        newly discovered plugins with verified=false — the catalog's attestation flag,
        which starts false by design until a maintainer reviews and verifies the entry.
        (Install-blocking is separate and pin-based: the server refuses entries without
        a complete ref + artifactSha256 pin, not entries a maintainer has not attested.)"""
        for plugin in plugins:
            assert plugin.get("verified") in (True, False), f"Plugin {plugin['name']} verified must be boolean"

    def test_all_official_plugins_are_not_deprecated(self, plugins):
        """All plugins in the official catalog should not be deprecated."""
        for plugin in plugins:
            assert plugin.get("deprecated") is not True, f"Plugin {plugin['name']} should not be deprecated"

    def test_all_official_plugins_are_not_yanked(self, plugins):
        """All plugins in the official catalog should not be yanked."""
        for plugin in plugins:
            assert plugin.get("yanked") is not True, f"Plugin {plugin['name']} should not be yanked"

    def test_plugins_have_min_server_version(self, plugins):
        """All plugins should specify minServerVersion."""
        for plugin in plugins:
            assert "minServerVersion" in plugin, f"Plugin {plugin['name']} missing minServerVersion"

    def test_plugins_have_author(self, plugins):
        """All plugins should have an author."""
        for plugin in plugins:
            assert "author" in plugin, f"Plugin {plugin['name']} missing author"

    def test_release_entries_have_summary(self, plugins):
        """(phlix-plugins-020 — S-registry-18) The catalog UI renders one card per
        release entry with its `summary` line, so a null summary is a permanently
        blank card. The old verified-only framing was the defect: auto-added
        release entries rendered blank forever because curation never had to
        happen. The law now covers EVERY release entry (the `version != "dev"`
        census the updater itself pins); dev rows stay exempt — they have no card
        surface. Fresh first-ever releases either mint the summary from the
        tagged manifest or land blank and block this gate until a human fills
        the card — blank cards are a decision, not drift."""
        for plugin in plugins:
            if plugin.get("version") == "dev":
                continue
            summary = plugin.get("summary")
            assert isinstance(summary, str) and summary.strip() != "", \
                f"release entry {plugin['name']}@{plugin['version']} has no summary (blank catalog card)"

    def test_verified_plugins_have_description(self, plugins):
        """Verified (curated) plugins should have a description. Auto-added
        un-verified entries have none until a maintainer curates them."""
        for plugin in plugins:
            if not plugin.get("verified"):
                continue
            assert "description" in plugin, f"Plugin {plugin['name']} missing description"

    def test_verified_plugins_have_tags(self, plugins):
        """Verified (curated) plugins should have non-empty tags. Auto-added
        un-verified entries have none until a maintainer curates them."""
        for plugin in plugins:
            if not plugin.get("verified"):
                continue
            assert "tags" in plugin, f"Plugin {plugin['name']} missing tags"
            assert len(plugin["tags"]) > 0, f"Plugin {plugin['name']} has empty tags"


# ---------------------------------------------------------------------------
# Schema-driven edge-case table (phlix-plugins-024 / S-registry-21).
#
# The retired TestEdgeCases asserted five hand-typed dicts against their own
# literals — pass counts with zero information: a mutant schema that dropped
# the semver pattern could not be caught by "is the string I just typed a
# string?". Every case now travels through the REAL committed
# plugins.schema.json via jsonschema, reusing the one-law-mutation harness
# style S-registry-06 established for TestCatalogGateNegative: one synthetic
# base entry, exactly ONE mutation per row, an expected verdict, and
# test_mutant_schema_caught proving each committed pattern is load-bearing
# for at least one rejection.
# ---------------------------------------------------------------------------

def _edge_plugin(**overrides):
    """A catalog entry satisfying every committed schema law. A kwarg set to
    None DELETES that field (field-absence mutations); any other value
    overrides it. Table rows apply exactly one override."""
    entry = {
        "name": "phlix-plugin-edge",
        "title": "Edge Case Plugin",
        "type": "metadata-provider",
        "repo": "https://github.com/detain/phlix-plugin-edge",
        "ref": "a" * 40,
        "artifactSha256": "b" * 64,
        "version": "1.0.0",
        "minServerVersion": "1.0.0",
        "author": "edge",
        "tags": ["edge"],
    }
    for key, value in overrides.items():
        if value is None:
            entry.pop(key, None)
        else:
            entry[key] = value
    return entry


def _edge_row(case_id, expect_valid, **overrides):
    """Table row: (id, catalog wrapping one mutated entry, expect-valid?)."""
    catalog = {
        "schemaVersion": 2,
        "name": "Edge Case Catalog",
        "plugins": [_edge_plugin(**overrides)],
    }
    return (case_id, catalog, expect_valid)


def _edge_validates(catalog, schema):
    """True when jsonschema accepts the catalog under the given schema."""
    try:
        jsonschema.validate(catalog, schema)
        return True
    except jsonschema.ValidationError:
        return False


# The committed schema's verdict on each one-law mutation. Expect-valid rows
# re-cover exactly the ground the retired literal tests claimed (they now
# pass through jsonschema, so a schema that loosens reddens them); the
# expect-invalid rows fill the genuine holes the finding named —
# maxServerVersion strictness and prerelease strictness had only ever been
# asserted against copied-regex literals — plus the one-sided ref/sha
# absences that made the old TestLockstepRefSha data loop vacuous.
_EDGE_ROWS = [
    _edge_row("optional-fields-absent", True, author=None, tags=None),
    _edge_row("deprecation-message-string", True,
              deprecationMessage="Use phlix-plugin-other instead"),
    _edge_row("deprecation-message-empty-string", True, deprecationMessage=""),
    _edge_row("max-server-version-semver", True, maxServerVersion="2.0.0"),
    _edge_row("tags-empty-array", True, tags=[]),
    _edge_row("semver-prerelease-and-build-accepted", True,
              version="1.0.0-alpha.1+build.5", minServerVersion="1.0.0-alpha"),
    _edge_row("prerelease-leading-zero", False, version="1.0.0-01"),
    _edge_row("prerelease-empty", False, version="1.0.0-"),
    _edge_row("prerelease-empty-identifier", False, version="1.0.0-alpha..1"),
    _edge_row("build-metadata-empty", False, version="1.0.0+"),
    _edge_row("version-two-component", False, version="1.0"),
    _edge_row("version-v-prefixed", False, version="v1.0.0"),
    _edge_row("min-server-version-leading-zero", False, minServerVersion="01.0.0"),
    _edge_row("max-server-version-two-component", False, maxServerVersion="2.0"),
    _edge_row("max-server-version-too-many-parts", False, maxServerVersion="1.0.0.0"),
    _edge_row("max-server-version-not-string", False, maxServerVersion=2),
    _edge_row("deprecation-message-not-string", False,
              deprecationMessage=["use phlix-plugin-other instead"]),
    _edge_row("tags-not-array", False, tags="edge"),
    _edge_row("tags-item-not-string", False, tags=[1]),
    _edge_row("tag-uppercase", False, tags=["UPPER"]),
    _edge_row("author-not-string", False, author=["edge"]),
    _edge_row("unknown-field", False, unknownField="should be rejected"),
    _edge_row("ref-uppercase", False, ref="A" * 40),
    _edge_row("artifact-sha-too-short", False, artifactSha256="0" * 63),
    _edge_row("ref-missing-artifact-present", False, ref=None),
    _edge_row("artifact-missing-ref-present", False, artifactSha256=None),
    _edge_row("min-server-version-missing", False, minServerVersion=None),
]

_EDGE_CASE_TABLE = [
    pytest.param(catalog, expect_valid, id=case_id)
    for case_id, catalog, expect_valid in _EDGE_ROWS
]


class TestEdgeCases:
    """Schema-driven edge cases: (mutation, expect-valid?) pairs judged by
    the committed plugins.schema.json through jsonschema — never by
    self-asserted literals and never by regexes copied into the test."""

    @pytest.mark.parametrize("catalog, expect_valid", _EDGE_CASE_TABLE)
    def test_entry_verdict_matches_committed_schema(self, schema_json, catalog, expect_valid):
        """One law mutated per row; the REAL schema renders the verdict:
        expect-valid rows pass jsonschema.validate, expect-invalid rows must
        raise ValidationError. test_mutant_schema_caught proves each refusal
        below is carried by the committed schema, not by the harness."""
        if expect_valid:
            jsonschema.validate(catalog, schema_json)
        else:
            with pytest.raises(jsonschema.ValidationError):
                jsonschema.validate(catalog, schema_json)

    @pytest.mark.parametrize("drop", [
        "version", "minServerVersion", "maxServerVersion", "ref",
        "artifactSha256", "tags",
    ])
    def test_mutant_schema_caught(self, schema_json, drop):
        """Teeth (S-registry-21 acceptance): delete the `pattern` law of one
        field from a deep copy of the committed schema and re-run every
        expect-invalid row through the mutant. The pattern-dropped copy MUST
        convict differently than the committed schema — at least one row the
        committed schema refuses must sail through the mutant, proving that
        row's rejection is carried by the schema artifact itself. A table
        that kept its verdicts under the mutant would be the theater this
        family was rewritten to end: schema loosening would ship unnoticed.
        (The tags charset law lives on items, not on the array, hence the
        branch.)"""
        mutant = copy.deepcopy(schema_json)
        prop = mutant["$defs"]["plugin"]["properties"][drop]
        if "pattern" in prop:
            del prop["pattern"]
        else:
            del prop["items"]["pattern"]
        acquitted = [
            case_id
            for case_id, catalog, expect_valid in _EDGE_ROWS
            if not expect_valid and _edge_validates(catalog, mutant)
        ]
        assert acquitted, (
            f"dropping the {drop!r} pattern convicted nothing differently — "
            "no edge-case row depends on that committed schema pattern "
            "(the table is not schema-driven for this field)"
        )


class TestSchemaValidation:
    """Tests for JSON Schema validation behavior."""

    def test_schema_rejects_unknown_plugin_properties(self, schema_json):
        """Schema should reject plugins with unexpected properties."""
        import jsonschema
        invalid_plugin = {
            "name": "phlix-plugin-invalid",
            "title": "Invalid Plugin",
            "type": "metadata-provider",
            "repo": "https://github.com/detain/phlix-plugin-invalid",
            "ref": "a" * 40,
            "artifactSha256": "b" * 64,
            "version": "1.0.0",
            "minServerVersion": "1.0.0",
            "unknownField": "should be rejected"
        }
        catalog = {
            "schemaVersion": 2,
            "name": "Test Catalog",
            "plugins": [invalid_plugin]
        }
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(catalog, schema_json)

    def test_schema_accepts_valid_minimal_plugin(self, schema_json):
        """Schema should accept a valid minimal plugin. The minimal set grew to
        include minServerVersion (seceng M-PHLIX-PLUGINS-13): declaring the
        minimum server version IS the install contract."""
        import jsonschema
        valid_plugin = {
            "name": "phlix-plugin-valid",
            "title": "Valid Plugin",
            "type": "metadata-provider",
            "repo": "https://github.com/detain/phlix-plugin-valid",
            "ref": "a" * 40,
            "artifactSha256": "b" * 64,
            "version": "1.0.0",
            "minServerVersion": "1.0.0"
        }
        catalog = {
            "schemaVersion": 2,
            "name": "Test Catalog",
            "plugins": [valid_plugin]
        }
        # Should not raise
        jsonschema.validate(catalog, schema_json)

    def test_schema_accepts_dev_version(self, schema_json):
        """Schema must accept the literal "dev" version (dev-channel entry)."""
        import jsonschema
        dev_plugin = {
            "name": "phlix-plugin-valid",
            "title": "Valid Plugin",
            "type": "metadata-provider",
            "repo": "https://github.com/detain/phlix-plugin-valid",
            "ref": "a" * 40,
            "artifactSha256": "b" * 64,
            "version": "dev",
            "minServerVersion": "1.0.0"
        }
        catalog = {"schemaVersion": 2, "name": "Test Catalog", "plugins": [dev_plugin]}
        jsonschema.validate(catalog, schema_json)

    def test_schema_rejects_dev_variants(self, schema_json):
        """Schema must reject dev variants ("Dev", "DEV", "dev-1.0") — "dev" is
        lowercase-exact only — and a missing version."""
        import jsonschema
        for bad_version in ["Dev", "DEV", "dev-1.0", "dev.1"]:
            plugin = {
                "name": "phlix-plugin-invalid",
                "title": "Invalid Plugin",
                "type": "metadata-provider",
                "repo": "https://github.com/detain/phlix-plugin-invalid",
                "ref": "a" * 40,
                "artifactSha256": "b" * 64,
                "version": bad_version,
                "minServerVersion": "1.0.0"
            }
            catalog = {"schemaVersion": 2, "name": "Test Catalog", "plugins": [plugin]}
            with pytest.raises(jsonschema.ValidationError):
                jsonschema.validate(catalog, schema_json)
        plugin = {
            "name": "phlix-plugin-invalid",
            "title": "Invalid Plugin",
            "type": "metadata-provider",
            "repo": "https://github.com/detain/phlix-plugin-invalid",
            "ref": "a" * 40,
            "artifactSha256": "b" * 64,
            "minServerVersion": "1.0.0"
        }
        catalog = {"schemaVersion": 2, "name": "Test Catalog", "plugins": [plugin]}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(catalog, schema_json)

    def test_schema_rejects_invalid_plugin_type(self, schema_json):
        """Schema should reject plugins with invalid type."""
        import jsonschema
        invalid_plugin = {
            "name": "phlix-plugin-bad-type",
            "title": "Bad Type Plugin",
            "type": "invalid-type",
            "repo": "https://github.com/detain/phlix-plugin-bad-type",
            "ref": "a" * 40,
            "artifactSha256": "b" * 64,
            "version": "1.0.0",
            "minServerVersion": "1.0.0"
        }
        catalog = {
            "schemaVersion": 2,
            "name": "Test Catalog",
            "plugins": [invalid_plugin]
        }
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(catalog, schema_json)


class TestPatternValidation:
    """Grammar-semantics tables for the schema-stated patterns. The tables
    exercise ACCEPT/REJECT behavior; the grammar itself is derived from the
    committed schema at runtime — these bodies carry NO local copy of any
    regex (phlix-plugins-029; the strict-semver semantics this replaced are
    independently re-pinned by test_semver_parity_grammar_semantics)."""

    def test_valid_plugin_name_patterns(self, plugin_patterns):
        """Valid plugin names should match the schema's name pattern."""
        valid_names = [
            "phlix-plugin-a",
            "phlix-plugin-ab",
            "phlix-plugin-a1",
            "phlix-plugin-a1b2c3",
            "phlix-plugin-anidb",
            "phlix-plugin-a",
            "phlix-plugin-0",
            "phlix-plugin-abc-def",
        ]
        for name in valid_names:
            assert plugin_patterns["name"].match(name), f"Expected {name} to be valid"

    def test_invalid_plugin_name_patterns(self, plugin_patterns):
        """Invalid plugin names should not match the schema's name pattern."""
        invalid_names = [
            "phlix-plugin-",  # empty after hyphen
            "Phlix-plugin-a",  # uppercase P
            "phlix_plugin_a",  # underscore
            "phlix-plugin-a_b",  # underscore in name
            "phlixplug-in-a",  # wrong prefix
            "phlix-plugin-A",  # uppercase letter
            "phlix--plugin-a",  # double hyphen
        ]
        for name in invalid_names:
            assert not plugin_patterns["name"].match(name), f"Expected {name} to be invalid"

    def test_valid_semver_patterns(self, plugin_patterns):
        """Valid semver versions should match the schema's strict semver
        pattern (minServerVersion — the single authority since S-registry-08)."""
        valid_versions = [
            "0.0.0",
            "1.0.0",
            "1.2.3",
            "10.20.30",
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0+build",
            "1.0.0-alpha+build",
        ]
        for version in valid_versions:
            assert plugin_patterns["minServerVersion"].match(version), f"Expected {version} to be valid"

    def test_invalid_semver_patterns(self, plugin_patterns):
        """Invalid semver versions should not match the schema's strict semver
        pattern."""
        invalid_versions = [
            "1.0",  # missing patch
            "1",  # missing minor and patch
            "1.0.0.0",  # too many parts
            "01.0.0",  # leading zero
            "1.00.0",  # leading zero
            "1.0.01",  # leading zero
        ]
        for version in invalid_versions:
            assert not plugin_patterns["minServerVersion"].match(version), f"Expected {version} to be invalid"

    def test_valid_ref_patterns(self, plugin_patterns):
        """Valid git commit SHAs should match the schema's ref pattern."""
        valid_refs = [
            "0" * 40,
            "a" * 40,
            "f" * 40,
            "a0" * 20,
            "4b80320afcaf876767717d027b5200f69f2ab5b8",
        ]
        for ref in valid_refs:
            assert plugin_patterns["ref"].match(ref), f"Expected {ref} to be valid"

    def test_invalid_ref_patterns(self, plugin_patterns):
        """Invalid git commit SHAs should not match the schema's ref pattern."""
        invalid_refs = [
            "0" * 39,  # too short
            "0" * 41,  # too long
            "G" * 40,  # invalid hex char
            "0" * 38 + "GG",  # invalid chars at end
            "ABCDEF0123456789ABCDEF0123456789ABCDEF01",  # uppercase
        ]
        for ref in invalid_refs:
            assert not plugin_patterns["ref"].match(ref), f"Expected {ref} to be invalid"

    def test_valid_artifact_sha256_patterns(self, plugin_patterns):
        """Valid SHA256 hashes should match the schema's digest pattern."""
        valid_hashes = [
            "0" * 64,
            "a" * 64,
            "f" * 64,
            "a0" * 32,
            "a9854f188ac0a4b8dc629ecc25411a142b3b155058b9a67ba78a60d77be2dd66",
        ]
        for sha in valid_hashes:
            assert plugin_patterns["artifactSha256"].match(sha), f"Expected {sha} to be valid"

    def test_invalid_artifact_sha256_patterns(self, plugin_patterns):
        """Invalid SHA256 hashes should not match the schema's digest pattern."""
        invalid_hashes = [
            "0" * 63,  # too short
            "0" * 65,  # too long
            "G" * 64,  # invalid hex char
            "0" * 62 + "GG",  # invalid chars at end
            "ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789AB",  # uppercase
        ]
        for sha in invalid_hashes:
            assert not plugin_patterns["artifactSha256"].match(sha), f"Expected {sha} to be invalid"


class TestCatalogOperations:
    """Tests for catalog-level operations and edge cases."""

    def test_catalog_with_single_plugin(self, schema_json):
        """Catalog with a single plugin should be valid."""
        import jsonschema
        catalog = {
            "schemaVersion": 2,
            "name": "Single Plugin Catalog",
            "plugins": [
                {
                    "name": "phlix-plugin-single",
                    "title": "Single Plugin",
                    "type": "metadata-provider",
                    "repo": "https://github.com/detain/phlix-plugin-single",
                    "ref": "a" * 40,
                    "artifactSha256": "b" * 64,
                    "version": "1.0.0",
                    "minServerVersion": "1.0.0"
                }
            ]
        }
        jsonschema.validate(catalog, schema_json)

    def test_catalog_with_max_fields(self, schema_json):
        """Catalog with all optional fields populated should be valid."""
        import jsonschema
        catalog = {
            "schemaVersion": 2,
            "name": "Full Catalog",
            "description": "A catalog with all fields",
            "homepage": "https://example.com",
            "plugins": [
                {
                    "name": "phlix-plugin-full",
                    "title": "Full Plugin",
                    "type": "metadata-provider",
                    "summary": "A summary",
                    "description": "A description",
                    "repo": "https://github.com/detain/phlix-plugin-full",
                    "ref": "a" * 40,
                    "artifactSha256": "b" * 64,
                    "version": "1.0.0",
                    "minServerVersion": "1.0.0",
                    "maxServerVersion": "2.0.0",
                    "verified": True,
                    "deprecated": False,
                    "yanked": False,
                    "deprecationMessage": "Use another plugin",
                    "author": "test author",
                    "tags": ["tag1", "tag2"]
                }
            ]
        }
        jsonschema.validate(catalog, schema_json)


    def test_schema_requires_min_server_version(self, schema_json):
        """(M-PHLIX-PLUGINS-13) minServerVersion is a REQUIRED entry field: an entry
        for a plugin that cannot declare a minimum server version predates the
        install contract. The forked-catalog escape hatch is editing the fork's
        own schema copy — never shipping official entries without the field."""
        import jsonschema
        plugin = {
            "name": "phlix-plugin-valid",
            "title": "Valid Plugin",
            "type": "metadata-provider",
            "repo": "https://github.com/detain/phlix-plugin-valid",
            "ref": "a" * 40,
            "artifactSha256": "b" * 64,
            "version": "1.0.0",
        }
        catalog = {"schemaVersion": 2, "name": "Test Catalog", "plugins": [plugin]}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(catalog, schema_json)

    def test_schema_bounds_tags(self, schema_json):
        """(M-PHLIX-PLUGINS-12) tags carry the topic-style charset (lowercase alnum
        start/end, interior [._-], max 50) and a per-entry count bound of 20, so
        repo-topic farming cannot mint unbounded published tag lists."""
        import jsonschema
        base = {
            "name": "phlix-plugin-valid",
            "title": "Valid Plugin",
            "type": "metadata-provider",
            "repo": "https://github.com/detain/phlix-plugin-valid",
            "ref": "a" * 40,
            "artifactSha256": "b" * 64,
            "version": "1.0.0",
            "minServerVersion": "1.0.0",
        }

        def build(tags):
            plugin = dict(base, tags=tags)
            return {"schemaVersion": 2, "name": "Test Catalog", "plugins": [plugin]}

        good = ["a", "media-server", "php8.4", "x" * 50]
        jsonschema.validate(build(good), schema_json)
        for bad in ["A-uppercase", "UPPER", "dot.", "-lead", "trail-", "a" * 51, "spaced out", ""]:
            with pytest.raises(jsonschema.ValidationError):
                jsonschema.validate(build([bad]), schema_json)
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(build([f"t{i}" for i in range(21)]), schema_json)


class TestOperatorFacingFieldTruth:
    """(PG-119/PG-120 — review plugins-catalog__docmaint #1[M]/#2[M]) The README
    entry-field table and the schema descriptions are operator-facing trust prose.
    They must describe what the server ACTUALLY enforces, never an aspirational
    control. Live-server truth (phlix-server a63dc0db): CatalogEntry never parses
    the JSON `verified` boolean — its wire verified() is recomputed from pin
    presence (ref + artifactSha256), the default-deny install gate is that pin
    (PluginLoader::assertVerifiedOrOverride), and grep across server src/ finds
    zero consumers of deprecated / yanked / deprecationMessage. These tripwires
    make the old false claims (flag-gated installs, server warn/hide behavior)
    structurally impossible to reintroduce."""

    @staticmethod
    def _readme_row(repo_root, field):
        readme = (repo_root / "README.md").read_text()
        rows = [line for line in readme.splitlines() if line.startswith(f"| `{field}` |")]
        assert rows, f"README lost the `| `{field}` |` entry-field row"
        return rows[0]

    def test_readme_verified_row_tells_pin_truth(self, repo_root):
        """The `verified` row must present the flag as a maintainer attestation
        and name the PIN as the install gate — never 'install-blocked by the
        server' as a consequence of the flag itself."""
        row = self._readme_row(repo_root, "verified")
        assert "install-blocked by the server" not in row, (
            "verified must not be described as the install control: the server "
            "never parses the boolean; the gate is the ref + artifactSha256 pin"
        )
        for truth in ("attestation", "artifactSha256", "does not read"):
            assert truth in row, f"README verified row missing pin truth: {truth!r}"

    def test_schema_verified_description_tells_pin_truth(self, schema_json):
        desc = schema_json["$defs"]["plugin"]["properties"]["verified"]["description"]
        assert "is install-blocked by the server" not in desc, (
            "schema verified description re-claims flag-gated installs"
        )
        for truth in ("attestation", "artifactSha256", "never parses"):
            assert truth in desc, f"schema verified description missing truth: {truth!r}"

    def test_readme_deprecation_rows_are_metadata_only(self, repo_root):
        """deprecated / yanked / deprecationMessage carry the honest
        metadata-only label (minServerVersion idiom); the invented server
        behaviors (warns operators, hides listings, shows messages) must not
        come back without a server change that makes them true."""
        for field, lie in (
            ("deprecated", "the server warns operators"),
            ("yanked", "hidden from the catalog listing"),
            ("deprecationMessage", "message shown for"),
        ):
            row = self._readme_row(repo_root, field)
            assert lie not in row, f"README {field} row asserts unparsed server behavior: {lie!r}"
            assert "Catalog metadata only" in row, f"README {field} row missing the metadata-only truth label"

    def test_schema_deprecation_descriptions_are_metadata_only(self, schema_json):
        props = schema_json["$defs"]["plugin"]["properties"]
        for field, lie in (
            ("deprecated", "the server will warn operators"),
            ("yanked", "hidden from the catalog listing"),
            ("deprecationMessage", "message shown when"),
        ):
            desc = props[field]["description"]
            assert lie not in desc, f"schema {field} description asserts unparsed server behavior: {lie!r}"
            assert "metadata only" in desc.lower(), f"schema {field} description missing the metadata-only truth"

    def test_readme_verified_column_has_a_legend(self, repo_root):
        """(phlix-plugins-022 / S-registry-28) The table's Verified column is
        publisher attestation, not an install gate — that reading must be LEGENDED
        under the Plugins table in the same pin vocabulary the `verified` field
        row uses, so a `false` in the trust column can never be misread as an
        install refusal."""
        readme = (repo_root / "README.md").read_text()
        segment = readme[readme.index("## Plugins"):readme.index("## Catalog format")]
        lines = segment.splitlines()
        header_at = next(
            (i for i, line in enumerate(lines)
             if line.startswith("| Plugin | Type | Release | Min Server | Verified | Repo |")),
            None,
        )
        assert header_at is not None, "README lost the Plugins table header"
        under_table = "\n".join(lines[header_at:])
        for truth in ("publisher-attested entry", "not an install gate", "complete pin"):
            assert truth in under_table, (
                f"Verified-column legend under the Plugins table missing {truth!r} "
                "(the column is maintainer attestation; the install gate is the pin)"
            )

    def test_readme_tags_row_states_the_schema_bounds(self, repo_root, schema_json):
        """(phlix-plugins-033 / S-registry-28) The README `tags` row must document
        the schema's tag bounds — and they are RE-DERIVED here (maxItems plus the
        charset pattern's 1 + {0,N} + 1 total length), so moving a bound in the
        schema reddens the suite until the doc line is re-synced: the same
        anti-rot doctrine as the Plugins table mirror, applied to the schema."""
        tags = schema_json["$defs"]["plugin"]["properties"]["tags"]
        count = tags["maxItems"]
        m = re.fullmatch(
            r"\^\[a-z0-9\]\(\?:\[a-z0-9\._-\]\{0,(\d+)\}\[a-z0-9\]\)\?\$",
            tags["items"]["pattern"],
        )
        assert m, (
            "tags charset pattern changed shape — re-derive the README bound from "
            f"the new pattern: {tags['items']['pattern']!r}"
        )
        total = 1 + int(m.group(1)) + 1
        row = self._readme_row(repo_root, "tags")
        assert f"at most {total} characters total" in row, (
            f"README tags row must state the schema's {total}-character per-tag bound"
        )
        assert f"max {count} per entry" in row, (
            f"README tags row must state the schema's max {count} tags per entry"
        )

    def test_tags_bounds_pin_is_schema_driven_not_hardcoded(self, schema_json):
        """Teeth proof (mirror idiom of the table projection): the expected bound
        is DERIVED from the schema, so a widened pattern in a throwaway schema
        copy must move the computed total — a hardcoded '50' snapshot could not
        catch the drift class phlix-plugins-033 names."""
        import copy
        def derive(schema):
            t = schema["$defs"]["plugin"]["properties"]["tags"]
            m = re.fullmatch(
                r"\^\[a-z0-9\]\(\?:\[a-z0-9\._-\]\{0,(\d+)\}\[a-z0-9\]\)\?\$",
                t["items"]["pattern"],
            )
            return t["maxItems"], 1 + int(m.group(1)) + 1
        base = derive(schema_json)
        widened = copy.deepcopy(schema_json)
        widened["$defs"]["plugin"]["properties"]["tags"]["items"]["pattern"] = (
            widened["$defs"]["plugin"]["properties"]["tags"]["items"]["pattern"]
            .replace("{0,48}", "{0,49}")
        )
        assert derive(widened) != base, (
            "derived bound stayed put under a schema mutation — the expectation "
            "is hardcoded and cannot catch README drift"
        )


class TestReadmeTableMirrorCatalog:
    """(PG-216 — review plugins-catalog__devops #1[M] / plugins-catalog__docmaint #3[M])
    The README '## Plugins' table self-declares it mirrors the release entries of
    plugins.json 'at this commit' — but update-checksums.yml rewrites plugins.json on
    a 6-hour bot cadence and NEVER touches README, so the table silently rots (twelve
    stale rows sat at the review commit, including a false `verified: true` in the
    operator-facing trust column). Nothing in the suite asserted the table against
    the live catalog. This class makes the mirror machine-derived: the header count
    line and every data row are REGENERATED from plugins.json inside the test and
    compared to the file byte-exactly, so every future catalog wave forces a human
    README re-sync (the estate-standard anti-rot idiom). It pins the current curated
    truth, never fights it: the projection consumes only the fields the updater
    itself writes (title/type/version/minServerVersion/verified/name) and handles the
    lawful dev-only degradation the README's own `version` row documents. The same
    rot class covers the prose counts: the header 'N plugin names / M entries' line
    AND the `type` row's 'largest category by name count, N of the M current names'
    claim (phlix-plugins-032) are recomputed from the catalog and compared — a
    retirement, a rename, or a cohort flip must force the human re-sync or redden
    the suite, never silently stale the operator-facing numbers."""

    DEV_ONLY_MARKER = "— (dev-only)"

    COHORT_PROSE_RE = re.compile(
        r"`([a-z][a-z0-9-]*)` —[^|]*?is the catalog's largest category by name count, "
        r"(\d+) of the (\d+) current names"
    )

    @staticmethod
    def _expected_projection(plugins):
        """Derive the README table from the catalog: one row per plugin NAME in
        canonical first-seen order; a name projects to its release entry, falling
        back to its dev entry (with the dev-only marker) when the release was
        lawfully skipped. Returns (table_rows, name_count, entry_count)."""
        order = []
        byname = {}
        for entry in plugins:
            name = entry["name"]
            if name not in byname:
                byname[name] = {"release": None, "dev": None}
                order.append(name)
            slot = "dev" if entry["version"] == "dev" else "release"
            byname[name][slot] = entry
        rows = []
        for name in order:
            release = byname[name]["release"]
            source = release if release is not None else byname[name]["dev"]
            assert source is not None, f"catalog name {name} has neither release nor dev entry"
            version = release["version"] if release is not None else TestReadmeTableMirrorCatalog.DEV_ONLY_MARKER
            repo_url = f"https://github.com/detain/{name}"
            rows.append(
                f"| {source['title']} | `{source['type']}` | {version} "
                f"| ≥ {source['minServerVersion']} | {str(bool(source.get('verified', False))).lower()} "
                f"| [{name}]({repo_url}) |"
            )
        return rows, len(order), len(plugins)

    @staticmethod
    def _readme_table_rows(readme):
        lines = readme.splitlines()
        try:
            start = next(
                i for i, line in enumerate(lines)
                if line.startswith("| Plugin | Type | Release | Min Server | Verified | Repo |")
            )
        except StopIteration:
            raise AssertionError("README lost the Plugins table header row")
        header = lines[start]
        data = []
        for line in lines[start + 2:]:
            if not line.startswith("| "):
                break
            data.append(line)
        return header, data

    def test_readme_release_table_matches_the_catalog(self, repo_root, plugins):
        """Every README table row must equal the catalog-derived projection —
        version, minServerVersion AND the verified trust column — so a bot pin
        move or an updater re-attestation reset can never again leave the
        operator-facing table asserting a state plugins.json contradicts."""
        readme = (repo_root / "README.md").read_text()
        _, actual = self._readme_table_rows(readme)
        expected, _, _ = self._expected_projection(plugins)
        assert actual, "README Plugins table carries zero data rows"
        assert len(actual) == len(expected), (
            f"README table has {len(actual)} rows, plugins.json projects {len(expected)} "
            "(a table row was dropped or a catalog name appeared without a row)"
        )
        drift = [
            f"  row {idx}: README  {a!r}\n  row {idx}: projected {e!r}"
            for idx, (a, e) in enumerate(zip(actual, expected), 1) if a != e
        ]
        assert not drift, "README Plugins table drifted from plugins.json — regenerate it " \
            "(machine-derived mirror; update-checksums moves pins on a 6h cadence " \
            "and never touches README):\n" + "\n".join(drift)

    def test_readme_entry_count_line_matches_the_catalog(self, repo_root, plugins):
        """The prose count above the table ('N plugin names / M entries') is part of
        the same rot class — pin it to the catalog too."""
        readme = (repo_root / "README.md").read_text()
        m = re.search(r"\*\*(\d+) plugin names / (\d+) entries\*\*", readme)
        assert m, "README lost the '**N plugin names / M entries**' count line"
        _, names, entries = self._expected_projection(plugins)
        assert (int(m.group(1)), int(m.group(2))) == (names, entries), (
            f"README count {m.group(1)} names / {m.group(2)} entries vs catalog {names} / {entries}"
        )

    @staticmethod
    def _name_types(plugins):
        """name -> type across all entries. The README cohort prose counts
        NAMES, so a name whose release and dev twins disagree on type would
        make the claim unprojectable — halt the suite, never silently pick a side."""
        name_types = {}
        for entry in plugins:
            previous = name_types.setdefault(entry["name"], entry["type"])
            assert previous == entry["type"], (
                f"catalog name {entry['name']} carries conflicting types "
                f"{previous!r} / {entry['type']!r} across its entries — the "
                "README cohort prose cannot project a split name"
            )
        return name_types

    def _expected_cohort_claim(self, plugins):
        """Derive the README `type`-row claim from the catalog: the largest
        `type` cohort by NAME count as (type, count, total_names). The prose is
        a superlative, so the maximum must be UNIQUE — a tie raises and sends a
        human to reword the README rather than let the sentence quietly assert a
        lie, per the same pin-it-then-force-the-re-sync doctrine as the table."""
        name_types = self._name_types(plugins)
        counts = {}
        for ptype in name_types.values():
            counts[ptype] = counts.get(ptype, 0) + 1
        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        (top_type, top_count), runner = ranked[0], (ranked[1] if len(ranked) > 1 else ("", 0))
        assert top_count > runner[1], (
            f"type cohorts {ranked[0]!r} and {ranked[1]!r} are tied for largest — "
            "the README 'largest category by name count' prose must be reworded "
            "before the numbers can be pinned again"
        )
        return top_type, top_count, len(name_types)

    def test_readme_cohort_claim_matches_the_catalog(self, repo_root, plugins):
        """(phlix-plugins-032) The `type` row's 'largest category by name count,
        N of the M current names' prose is the same rot class as the table and
        the count line — recompute it from plugins.json and demand an exact
        match, so a retirement, a rename or a cohort flip can never again leave
        the operator-facing sentence asserting stale numbers."""
        readme = (repo_root / "README.md").read_text()
        m = self.COHORT_PROSE_RE.search(readme)
        assert m, (
            "README lost the `type`-row cohort prose (or reworded it out of the "
            "tripwire's reach — keep the phrase 'is the catalog's largest "
            "category by name count, N of the M current names' so this pin can "
            "recompute it)"
        )
        category, count, total = self._expected_cohort_claim(plugins)
        assert (m.group(1), int(m.group(2)), int(m.group(3))) == (category, count, total), (
            f"README cohort claim {m.group(1)!r} {m.group(2)} of {m.group(3)} vs "
            f"catalog-projected {category!r} {count} of {total} — regenerate the "
            "prose straight from plugins.json"
        )

    def test_readme_cohort_projection_is_catalog_driven_not_hardcoded(self, plugins):
        """Teeth proof (mirrors test_the_projection_is_catalog_driven_not_hardcoded):
        the expectation is DERIVED, so a name added to a throwaway catalog copy
        must move exactly the projected total. A hardcoded 'N of the M' snapshot
        would stay put and let the drift class phlix-plugins-032 names pass
        unseen — the exact failure this pin exists to prevent."""
        base = self._expected_cohort_claim(plugins)
        grown = plugins + [
            {"name": "phlix-plugin-synthetic-cohort-probe", "type": "integration"}
        ]
        claim = self._expected_cohort_claim(grown)
        assert claim != base, (
            "projected cohort claim stayed put under a catalog mutation — the "
            "expectation is hardcoded and cannot catch README rot"
        )
        assert (claim[0], claim[1]) == (base[0], base[1]), (
            "one new minor-cohort name must not dethrone the largest cohort"
        )
        assert claim[2] == base[2] + 1, (
            "total name count must grow exactly with the added name"
        )

    def test_readme_cohort_claim_parser_flags_a_mutated_count(self, repo_root, plugins):
        """The README half of the teeth: the same bytes with the count bumped by
        one must NOT satisfy the catalog-projected claim — proof the comparison
        actually reads the numbers, not just the sentence's presence."""
        readme = (repo_root / "README.md").read_text()
        category, count, total = self._expected_cohort_claim(plugins)
        mutated = readme.replace(
            f"largest category by name count, {count} of the {total} current names",
            f"largest category by name count, {count + 1} of the {total} current names",
        )
        assert mutated != readme, (
            "cohort prose drifted out of the mutation probe's reach — "
            "re-anchor both the README wording and COHORT_PROSE_RE together"
        )
        m = self.COHORT_PROSE_RE.search(mutated)
        assert m, "COHORT_PROSE_RE lost the (mutated) cohort sentence"
        assert (m.group(1), int(m.group(2)), int(m.group(3))) != (category, count, total), (
            "a mutated count must not match the catalog-projected claim"
        )

    def test_the_projection_is_catalog_driven_not_hardcoded(self, plugins):
        """Teeth proof: the expectation is DERIVED, so a pin/version move in a
        throwaway catalog copy must move exactly the affected projected row. A
        hardcoded snapshot would stay put — and README rot would pass unseen,
        which is the exact defect class this mirror test exists to catch."""
        import copy
        base_rows, base_names, base_entries = self._expected_projection(plugins)
        mutated = copy.deepcopy(plugins)
        bumped = 0
        for entry in mutated:
            if entry["version"] != "dev":
                entry["version"] = "9.9.9"
                entry["verified"] = not bool(entry.get("verified", False))
                bumped += 1
        mut_rows, mut_names, mut_entries = self._expected_projection(mutated)
        assert bumped >= 1 and (mut_names, mut_entries) == (base_names, base_entries)
        moved = [idx for idx, (a, b) in enumerate(zip(base_rows, mut_rows)) if a != b]
        assert len(moved) == bumped, (
            f"projection must move exactly on the {bumped} mutated releases, moved: {moved}"
        )

    def test_projection_handles_the_dev_only_degradation(self):
        """A name whose release entry the updater lawfully skipped keeps only its
        dev twin; the projection must render the documented '— (dev-only)' row
        instead of asserting a version the catalog never carries."""
        dev_only = {
            "name": "phlix-plugin-synthetic-probe", "title": "Synthetic Probe",
            "type": "metadata-provider", "version": "dev", "minServerVersion": "1.2.0",
            "verified": False,
        }
        rows, names, entries = self._expected_projection([dev_only])
        assert (names, entries) == (1, 1)
        assert rows[0].startswith("| Synthetic Probe | `metadata-provider` | " + self.DEV_ONLY_MARKER + " |")

    def test_readme_mirror_claim_and_tripwire_are_documented_together(self, repo_root):
        """The :17 self-declaring claim must keep pointing at plugins.json AND the
        table must disclose that a pytest tripwire enforces it — an unenforced
        'mirrors at this commit' claim is what rotted in the first place."""
        readme = (repo_root / "README.md").read_text()
        normalized = " ".join(readme.split())
        assert "mirrors the release entries of" in normalized, \
            "README dropped its self-declared mirror claim (the tripwire enforces it)"
        segment = readme[readme.index("## Plugins"):readme.index("## Catalog format")]
        assert "tripwire" in segment.lower(), \
            "README table region must disclose the pytest anti-rot tripwire that enforces the mirror"


class TestWorkflowContract:
    """Executable tripwires for the laws that live INSIDE the workflow YAML.

    The codeload-hash law (this repo's own poisoning incident: api.github.com
    tarballs are DIFFERENT bytes for the same commit — review
    phlix-plugins__seceng M-05), the trust-boundary guards (M-04) and the
    shared catalog gate (M-01) all live in the updater script (formerly a YAML
    heredoc) or a shell step that no test otherwise imports. These tests pin the law text byte-exactly and
    re-derive its pure semantics in python, so a refactor cannot silently drop
    them. (review phlix-plugins__seceng M-05)
    """

    @pytest.fixture
    def update_wf(self, repo_root):
        return (repo_root / ".github" / "workflows" / "update-checksums.yml").read_text()

    @pytest.fixture
    def updater_php(self, repo_root):
        return (repo_root / "scripts" / "update-checksums.php").read_text()

    @pytest.fixture
    def validate_wf(self, repo_root):
        return (repo_root / ".github" / "workflows" / "validate-catalog.yml").read_text()

    @pytest.fixture
    def gate(self, repo_root):
        return (repo_root / "scripts" / "catalog-gate.jq").read_text()

    @staticmethod
    def _is_comment(line: str) -> bool:
        s = line.lstrip()
        return s.startswith("#") or s.startswith("//") or s.startswith("*")

    def test_every_tarball_fetch_line_uses_the_archive_idiom(self, repo_root):
        """Every non-comment line constructing a .tar.gz URL (http-bearing) must use
        github.com/.../archive/<ref>.tar.gz — the ONLY byte form the
        artifactSha256 contract is computed over. (The updater's local temp-file
        paths carry .tar.gz too — they are filenames, not fetch URLs.)"""
        targets = sorted((repo_root / ".github" / "workflows").iterdir()) + [
            repo_root / "scripts" / "update-checksums.php",
        ]
        for wf in targets:
            for i, line in enumerate(wf.read_text().splitlines(), 1):
                if ".tar.gz" in line and "http" in line and not self._is_comment(line):
                    assert "archive/" in line, f"{wf.name}:{i}: tarball URL not codeload archive idiom: {line.strip()}"

    def test_no_api_github_com_tarball_consumption(self, repo_root):
        """api.github.com may only appear in law-documenting comments — never on a
        line that fetches/consumes a tarball (those bytes hash differently and
        previously poisoned every pin)."""
        targets = sorted((repo_root / ".github" / "workflows").iterdir()) + [
            repo_root / "scripts" / "update-checksums.php",
        ]
        for wf in targets:
            for i, line in enumerate(wf.read_text().splitlines(), 1):
                if "api.github.com" in line:
                    assert self._is_comment(line), f"{wf.name}:{i}: api.github.com outside a comment: {line.strip()}"

    def test_codeload_law_text_is_carried(self, updater_php):
        """The heredoc must keep explaining WHY the codeload form is law."""
        assert "api.github.com tarball" in updater_php
        assert "DIFFERENT bytes" in updater_php

    def test_updater_fetch_line_is_byte_pinned(self, updater_php):
        """The single canonical fetch construction; move it and this test reddens
        — reviewers must see the URL-shape change deliberately."""
        assert ('''"https://github.com/detain/' . $name . '/archive/' . $sha . '.tar.gz"''') in updater_php

    def test_catalog_fetch_is_pinned_to_the_trigger_sha(self, update_wf):
        """(plugins-012 / S-plugins-008) The 'Get plugins.json' step must read
        the catalog at the commit that TRIGGERED the run, never at floating
        default-branch HEAD: a master push landing between the checkout and
        this call would otherwise make the pristine /tmp baseline a different
        plugins.json than the checked-out tree the Push step rebases onto.
        Byte-pin the ?ref=${GITHUB_SHA} form and refuse the old un-pinned
        call — sim paths (PHLIX_SKIP_FETCH / PHLIX_STATE_DIR) never traverse
        this step and are unaffected."""
        assert '''gh api "repos/detain/phlix-plugins/contents/plugins.json?ref=${GITHUB_SHA}" --jq '.content' ''' in update_wf, \
            "catalog fetch lost its ?ref=${GITHUB_SHA} pin (plugins-012)"
        assert "gh api repos/detain/phlix-plugins/contents/plugins.json --jq" not in update_wf, \
            "un-pinned catalog fetch form is back (plugins-012)"

    def test_schema_artifact_digest_describes_the_archive_form(self, schema_json):
        desc = schema_json["$defs"]["plugin"]["properties"]["artifactSha256"]["description"]
        assert "archive/<ref>.tar.gz" in desc

    def test_updater_regex_constants_are_pinned(self, updater_php):
        """The gates between hostile repo data and shell/URL interpolation, pinned
        byte-for-byte (devops m10: SAFE_BRANCH_RE once missed () and `; a widened
        charset here is a shell-injection surface, never an editorial tweak)."""
        for const_line in (
            r"const PLUGIN_NAME_RE = '/^phlix-plugin-[a-z0-9][a-z0-9-]*$/';",
            r"const SAFE_BRANCH_RE = '/^(?!.*\.\.)(?!.*\/\/)[A-Za-z0-9][A-Za-z0-9._\/-]*$/';",
            r"const SAFE_TAG_RE = '/^[A-Za-z0-9._\/-]+$/';",
            r"const SHA40_RE = '/^[0-9a-f]{40}$/';",
            r"const SHA64_RE = '/^[0-9a-f]{64}$/';",
        ):
            assert const_line in updater_php, f"missing/bent constant: {const_line}"

    def test_branch_name_rejects_shell_metacharacters(self):
        """Behavioural mirror of SAFE_BRANCH_RE: names that could break out of a
        shell string are refused."""
        branch_re = re.compile(r"^(?!.*\.\.)(?!.*//)[A-Za-z0-9][A-Za-z0-9._/-]*$")
        for ok in ("master", "main", "feature/x-1.2_3", "releases/1.2"):
            assert branch_re.match(ok), ok
        for bad in ("main;id", "feat`whoami`", "a$b", "a|b", "a'b", "a(b)", "a&&b", " lead"):
            assert not branch_re.match(bad), bad

    def test_branch_name_rejects_path_traversal(self):
        """(plugins-028) $branch is interpolated into a gh api URL PATH, so the
        guard must refuse traversal forms as well as shell metacharacters:
        '..' segments (and any consecutive-dot form, mirroring git's own
        check-ref-format ban), empty '//' segments, and a leading '/'.
        Real names — including dotted release branches — still pass."""
        branch_re = re.compile(r"^(?!.*\.\.)(?!.*//)[A-Za-z0-9][A-Za-z0-9._/-]*$")
        for ok in ("master", "main", "releases/1.2", "feature/x-1.2_3", "v1.0"):
            assert branch_re.match(ok), ok
        for evil in (
            "evil/../secret",
            "../escape",
            "..",
            "a/../../b",
            "a/..b/..c",
            "no..consecutive..dots",
            "a//b",
            "//root",
            "/escape",
            "/leading",
        ):
            assert not branch_re.match(evil), evil

    def _job_slice(self, validate_wf, job):
        """Slice one job's YAML text out of validate-catalog.yml (review
        plugins-002: whole-file substring laws were job-agnostic). The same
        marker-slicer idiom as _manifest_contract_step: anchor on the
        two-space-indented job key after `jobs:` and cut at the next job key;
        the last job runs to EOF. Returns None when the job is absent, so
        callers must refuse the vacuous pass explicitly."""
        jobs_block = validate_wf[validate_wf.index("\njobs:\n"):]
        m = re.search(r"\n {2}" + re.escape(job) + r":(?=\n)", jobs_block)
        if m is None:
            return None
        tail = jobs_block[m.end():]
        nxt = re.search(r"\n {2}\S", tail)
        return tail[: nxt.start() + 1] if nxt else tail

    def test_pin_drift_checker_blocks_pushes(self, validate_wf):
        """The re-hashing cross-check must never be blanket non-blocking again
        (M-05): blocking on push, and — since S-plugins-012 — blocking on
        same-repo PRs too, where the step script itself exits 1 on
        PR-attributable drift; the job-level advisory idiom therefore shrinks
        to FORK PRs only (M-05 preserved for external contributors, who never
        flake red on our pin state or CDN hiccups). The sanctioned
        PR-conditional idiom stays scoped to the pin-drift job ITSELF (review
        plugins-002: the old whole-file substring read "present anywhere" and
        stayed green when a PR copied the idiom onto a blocking job)."""
        drift = self._job_slice(validate_wf, "pin-drift")
        assert drift is not None, "pin-drift job vanished from validate-catalog.yml"
        code = "\n".join(ln for ln in drift.splitlines() if not self._is_comment(ln))
        assert ("continue-on-error: ${{ github.event_name == 'pull_request' && "
                "github.event.pull_request.head.repo.full_name != github.repository }}") in code, (
            "pin-drift lost the fork-PR-only advisory idiom (S-plugins-012: same-repo "
            "PRs must be blocked by the step script's own exit 1 on PR-attributable drift)"
        )
        assert code.count("continue-on-error") == 1, (
            "pin-drift carries more than the one sanctioned continue-on-error"
        )
        assert "continue-on-error: true" not in validate_wf

    def test_no_blocking_job_carries_continue_on_error(self, validate_wf):
        """(review plugins-002) schema/pytest/manifest/updater-sim gate the
        merge: a continue-on-error in ANY form on them — bare true, or the
        PR-conditional idiom sanctioned for pin-drift — downgrades their red
        to a warning exactly when a PR is in the dock. Slice per job and
        demand absence; the job-key inventory is asserted too, so a sixth job
        cannot join the file unclassified (zero-drop idiom, S-plugins-016)."""
        jobs_block = validate_wf[validate_wf.index("\njobs:\n"):]
        found = re.findall(r"\n {2}([A-Za-z0-9_-]+):(?=\n)", jobs_block)
        assert set(found) == {"schema", "pytest", "pin-drift", "manifest", "updater-sim"}, (
            f"workflow job inventory drifted: {found} — classify new jobs here before adding them"
        )
        for job in ("schema", "pytest", "manifest", "updater-sim"):
            s = self._job_slice(validate_wf, job)
            assert s is not None, f"{job} job vanished from validate-catalog.yml"
            code = "\n".join(ln for ln in s.splitlines() if not self._is_comment(ln))
            assert "continue-on-error" not in code, f"{job} job carries continue-on-error"

    def test_trust_boundary_guards_are_carried(self, updater_php):
        """M-04 guards: effective-URL ownership assertion, org assertion on repo
        metadata, and the compare-API lineage decision (fail-closed)."""
        for marker in (
            "%{url_effective}",
            "codeload\\.github\\.com)/detain/",
            ".owner.login",
            "full_name",
            "/compare/",
            "function releaseLineageOk",
            "function reattestedVerified",
        ):
            assert marker in updater_php, f"trust guard vanished from updater: {marker}"

    def test_updater_fetch_captures_curl_exit_status(self, updater_php):
        """(PG-217 — review plugins-catalog__devops #3[m]) A mid-stream disconnect
        after an HTTP 200 header (unauthenticated codeload throttling of shared
        runner IPs) leaves a non-empty file that starts with the gzip magic, so the
        size + magic-byte guards pass and the TRUNCATED bytes' sha256 would become
        the pinned digest. curl's transfer status is the only signal that separates a
        complete fetch from a partial one, so the fetch must WRITE it out
        (%{exitcode}) and REFUSE on anything but a literal '0' — including the empty
        string curl prints when the process dies before emitting -w output."""
        # Full-LINE pins only (the estate's PG-118 lesson): a bare phrase like
        # %{exitcode} also appears in the explanatory comments, so a comment-shaped
        # string survives delete-the-command mutations. Anchor on the real statements.
        fetch_line = next(
            (line for line in updater_php.splitlines()
             if line.strip().startswith("$rawFetch = trim(") and "curl " in line),
            None,
        )
        assert fetch_line is not None, "the updater's fetch assignment statement vanished"
        assert r"-w \'%{url_effective}\t%{exitcode}\'" in fetch_line, (
            "the fetch line no longer writes out curl's exit status alongside the URL"
        )
        guard = "if ($curlExit !== '0') {"
        assert guard in updater_php, "fetch no longer requires a zero curl exit status"
        assert "refusing partial bytes" in updater_php, "non-zero-exit refusal path vanished"
        # the refusal must return null (never reach hashing) and clean the scratch file
        i = updater_php.index(guard)
        j = updater_php.index(HASHING_STATEMENT)
        assert i < j, "the exit-status guard must run BEFORE sha256sum is computed"
        seg = updater_php[i:j]
        assert "return null" in seg and "@unlink($tarball)" in seg, (
            "non-zero-exit path must drop the file and return null, not fall through"
        )

    def test_updater_fetch_verifies_gzip_stream_integrity_before_hashing(self, updater_php):
        """(PG-217 — review plugins-catalog__devops #3[m]) isGzipFile only peeks the
        2-byte magic, so a body truncated AFTER the header still "looks like" gzip.
        A full `gzip -t` decompresses the whole stream and validates the CRC-32 +
        size trailer — belt-and-braces with the exit-status guard (a truncated body
        can still report exit 0 on some chunked-transfer teardowns) — and it must run
        BEFORE sha256sum so a bad digest is never computed from partial bytes."""
        # Full-LINE anchor (see HASHING_STATEMENT note): 'gzip -t ' also appears in
        # the refusal messages, so a phrase search survives moving/deleting the
        # command. Pin the statement itself and order against the digest statement.
        gzip_statement = (
            "$gzStatus = trim((string) shell_exec('gzip -t ' . escapeshellarg($tarball) . ' 2>/dev/null; echo $?'));"
        )
        assert gzip_statement in updater_php, \
            "gzip stream-integrity COMMAND vanished from the updater (a comment is not a check)"
        assert "if ($gzStatus !== '0') {" in updater_php, "gzip -t result is no longer enforced"
        assert "failed gzip stream-integrity" in updater_php, "gzip -t refusal path vanished"
        i = updater_php.index(gzip_statement)
        j = updater_php.index(HASHING_STATEMENT)
        assert i < j, "the gzip -t integrity pass must run BEFORE sha256sum"
        seg = updater_php[i:j]
        assert "return null" in seg and "@unlink($tarball)" in seg, (
            "gzip -t failure must drop the file and return null, not hash partial bytes"
        )

    def test_ci_installs_python_deps_from_the_hash_lock(self, validate_wf, repo_root):
        """M-07: the CI pytest job consumes requirements-test.txt with
        --require-hashes, and the lock itself is a full exact-pinned, hash-locked
        closure — no pin without at least one sha256."""
        assert "pip install -q --require-hashes -r requirements-test.txt" in validate_wf
        lock = (repo_root / "requirements-test.txt").read_text()
        lines = [ln.strip() for ln in lock.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        pins = [idx for idx, ln in enumerate(lines) if "==" in ln]
        assert len(pins) >= 12, "closure should pin the full transitive set"
        for idx in pins:
            following = lines[idx + 1] if idx + 1 < len(lines) else ""
            assert following.startswith("--hash=sha256:"), f"requirement without hash: {lines[idx]}"

    def test_all_action_uses_are_sha_pinned(self, repo_root):
        """Every `uses:` line in both workflows is pinned to a full 40-hex commit
        SHA (M-07 estate toolchain law): a floating major tag hands the runner to
        whatever upstream publishes next."""
        seen = 0
        for wf in sorted((repo_root / ".github" / "workflows").iterdir()):
            for i, line in enumerate(wf.read_text().splitlines(), 1):
                m = re.search(r"^\s*-?\s*uses:\s*(\S+)", line)
                if m is None:
                    continue
                seen += 1
                ref = m.group(1).rsplit("@", 1)[-1]
                assert re.fullmatch(r"[0-9a-f]{40}", ref), f"{wf.name}:{i}: unpinned action ref: {line.strip()}"
        assert seen >= 8, f"expected the whole action fleet, saw {seen}"

    def test_manifest_schema_fetch_is_pinned(self, repo_root, validate_wf):
        """M-08: the BLOCKING manifest gate's schema authority must be fetched at
        a pinned phlix-shared TAG and compared to a committed sha256 digest —
        floating master lets upstream silently redefine the install contract.
        (S-plugins-013, finding plugins-019) The two literals are externalized
        to scripts/manifest-contract.env, which the fetch step sources; the
        shape law now reads the authority file, and the companion test below
        pins its exact current values."""
        assert "phlix-shared/master/schemas" not in validate_wf
        env_text = (repo_root / "scripts" / "manifest-contract.env").read_text()
        assert re.search(r"PHLIX_SHARED_REF='v\d+\.\d+\.\d+'", env_text)
        assert re.search(r"MANIFEST_SCHEMA_SHA256='[0-9a-f]{64}'", env_text)
        assert "not the pinned digest" in validate_wf

    def test_manifest_contract_env_authority_is_pinned(self, repo_root, validate_wf):
        """(review plugins-019 / S-plugins-013) The manifest gate's schema
        authority is a NAMED FILE: scripts/manifest-contract.env carries the
        only PHLIX_SHARED_REF + MANIFEST_SCHEMA_SHA256 assignments, the fetch
        step sources it, and no in-workflow literal survives to be swapped in
        private. This inventory pin holds the EXACT current values —
        ROTATE-AT-RELEASE: when phlix-shared moves the install contract, bump
        the env file (ref + the sha256 of schemas/manifest.schema.json AT that
        tag) and the two literals here together in the same PR; a coordinated
        swap touching only the workflow, or only one of the pair, reddens
        here."""
        env_text = (repo_root / "scripts" / "manifest-contract.env").read_text()
        assert "PHLIX_SHARED_REF='v0.60.0'" in env_text
        assert (
            "MANIFEST_SCHEMA_SHA256="
            "'3dd7739c19a942564ee7553245695b1a8cdd07969f467dda5d513ed62a1d8430'"
        ) in env_text
        # the rotate-at-release note is part of the authority, not a comment
        # the suite could lose sight of.
        assert "ROTATE-AT-RELEASE" in env_text
        # the workflow SOURCES the named file (byte-pinned command line, not
        # a comment mention) and fails closed when the authority is absent.
        assert ". scripts/manifest-contract.env" in validate_wf
        assert "test -f scripts/manifest-contract.env" in validate_wf
        # Zero in-workflow assignments: a re-introduced literal is exactly the
        # mutation this step externalized the values to make visible (an
        # in-workflow swap must now touch the named authority file, and this
        # pin plus the inventory above turn any private copy red).
        for ln in validate_wf.splitlines():
            if self._is_comment(ln):
                continue
            assert not re.match(
                r"\s*(export\s+)?(PHLIX_SHARED_REF|MANIFEST_SCHEMA_SHA256)=", ln
            ), f"in-workflow authority literal reintroduced: {ln.strip()}"
        # the env file stays a well-formed shell fragment: exactly the two
        # assignments under its comment header, nothing executable beyond them.
        code = [ln for ln in env_text.splitlines()
                if ln.strip() and not ln.lstrip().startswith("#")]
        assert len(code) == 2, f"authority file drifted from the two-assignment shape: {code}"

    def test_catalog_gate_script_gates_both_paths(self, repo_root, update_wf, validate_wf):
        """scripts/catalog-gate.jq is the single structural source of truth: the
        blocking validate job AND the updater's pre-push step must both INVOKE it
        (byte-pinned command line, not a comment mention), and it must PASS on the
        live catalog (jq exit 0)."""
        invoke = "jq -e -r -f scripts/catalog-gate.jq plugins.json"
        assert invoke in update_wf, "updater pre-push no longer invokes the catalog gate"
        assert invoke in validate_wf, "validate job no longer invokes the catalog gate"
        script = repo_root / "scripts" / "catalog-gate.jq"
        assert script.is_file()
        jq = shutil.which("jq")
        if jq is None:  # pragma: no cover - ubuntu runners ship jq; the sibling job fails loudly without it
            pytest.skip("jq binary unavailable in this venue")
        r = subprocess.run(
            [jq, "-e", "-r", "-f", str(script), str(repo_root / "plugins.json")],
            capture_output=True, text=True, timeout=60,
        )
        assert r.returncode == 0, f"catalog gate reddens the live catalog: {r.stderr}"

    def _update_step_script(self, update_wf, step_name):
        """Slice one step's run script out of update-checksums.yml, dedented to
        shell level — the marker-slicer idiom this file already uses for the
        dispatch guard and the admission queue step. Anchoring on the step's own
        `- name:` line is what makes a per-step count say something a whole-file
        substring read cannot: WHICH step holds the invocation. The step name
        must be unique file-wide, so a duplicate-named decoy carrying the
        command cannot stand in for the real leg (same guard as the ajv pin
        below)."""
        marker = "      - name: " + step_name + "\n"
        found = update_wf.count(marker)
        assert found == 1, (
            f"update-checksums.yml step {step_name!r} appears {found} times; the "
            "per-step gate pin needs it present exactly once (plugins-022)")
        i = update_wf.index(marker) + len(marker)
        nxt = update_wf.find("\n      - name: ", i)
        end = nxt if nxt != -1 else len(update_wf)
        slice_ = update_wf[i:end]
        run = re.search(r"^ {8}run: [>|]\s*$", slice_, re.M)
        assert run is not None, f"step {step_name!r} has no block-scalar run script"
        body = slice_[run.end():]
        return "\n".join(ln[10:] if ln.startswith(" " * 10) else ln
                         for ln in body.splitlines()) + "\n"

    def test_updater_gate_invocations_are_counted_and_named(self, update_wf):
        """(plugins-022 / S-plugins-015) The catalog gate travels with the push
        TWICE: once in the "Validate catalog before push" step, attesting the
        COMPUTED file, and once as the post-rebase re-gate inside the "Push
        changes" loop, attesting the MERGED bytes that actually land (CAT-1 —
        bot pushes never re-trigger validate-catalog.yml). The substring pin
        above cannot see a deletion: drop either leg and the survivor still
        satisfies `invoke in update_wf`, so the failure mode changes silently —
        malformed output reaches git add/commit ungated, or a rebased catalog
        pushes ungated. Pin the COUNT per named step (exactly one each) and the
        file-wide total (exactly 2), counted on the step's own non-comment run
        script so a prose mention of the command cannot feed the count."""
        invoke = "jq -e -r -f scripts/catalog-gate.jq plugins.json"
        for step in ("Validate catalog before push", "Push changes"):
            script = self._update_step_script(update_wf, step)
            code = "\n".join(ln for ln in script.splitlines() if not self._is_comment(ln))
            assert code.count(invoke) == 1, (
                f"{step!r} invokes the catalog gate {code.count(invoke)} times; "
                "the law is exactly one per step — the pre-push validation and "
                "the push-loop re-gate (plugins-022)")
        total = sum(1 for ln in update_wf.splitlines()
                    if invoke in ln and not self._is_comment(ln))
        assert total == 2, (
            f"catalog-gate invocations in update-checksums.yml drifted to {total}; "
            "the updater is pinned at 2 — pre-push validation step plus the "
            "post-rebase re-gate in the push loop (plugins-022)")

    def test_fork_guard_refuse_leg_is_conditioned_not_mere_echo(self, update_wf):
        """(plugins-021 / S-plugins-015) The workflow-side M-13 fork stop is a
        CONDITIONAL, not a print: the REFUSE echoes and their `exit 1` must sit
        INSIDE the `if [ "${GITHUB_REPOSITORY_OWNER}" != "detain" ]; then` leg.
        TestRefusalVocabulary::test_workflow_refusal_echoes_speak_refuse greps
        those strings in the file, so deleting the guard and keeping the echoes
        (the plant plugins-021 names) passes it while the defense-in-depth layer
        is gone. Slice the step's own run script, walk it with if/fi nesting, and
        require every REFUSE-bearing line and the exit inside the owner leg —
        echoes hoisted above the guard, below its `fi`, or stranded by a deleted
        guard all redden here."""
        script = self._update_step_script(
            update_wf, "Refuse to run outside the official repo")
        code = [ln.strip() for ln in script.splitlines()
                if ln.strip() and not self._is_comment(ln)]
        guard = 'if [ "${GITHUB_REPOSITORY_OWNER}" != "detain" ]; then'
        assert code.count(guard) == 1, (
            "the fork guard's owner-conditional is missing, bent or duplicated — "
            "the REFUSE leg below it must be CONDITIONED on it (plugins-021)")
        # Walk the guard's own leg: depth 1 from its `then`, closed by the
        # matching `fi` (nested ifs would deepen it). Lines outside the leg are
        # never added, so an early `fi` or a hoisted echo falls out of `leg`.
        leg = []
        depth = 1
        for ln in code[code.index(guard) + 1:]:
            if re.match(r"if\b", ln):
                depth += 1
            elif re.match(r"fi\b", ln):
                depth -= 1
                if depth == 0:
                    break
            if depth >= 1:
                leg.append(ln)
        refusals = [ln for ln in code if "REFUSE" in ln]
        assert refusals, "the fork guard prints no REFUSE verdict at all"
        for ln in refusals:
            assert ln in leg, f"REFUSE echo outside the owner-conditional: {ln}"
        assert "exit 1" in leg, (
            "the fork guard's stop no longer exits inside the owner-conditional "
            "— echoes alone do not refuse (plugins-021)")

    def test_schema_job_ajv_leg_is_byte_pinned(self, validate_wf):
        """(plugins-001) The schema job's ajv leg is the Draft-2020 validator
        every catalog release passes through. Mirroring the jq byte-pin above,
        pin its FULL invocation — extracted from the step itself (not the raw
        file, so a comment mention cannot stand in for the command), with
        backslash continuations flattened and whole-line comments stripped —
        and require exact equality: a silent version float breaks the M-07
        toolchain law, a dropped --spec=draft2020 or -c ajv-formats breaks a
        documented landmine, and a deleted step silently drops the gate.
        Every one of those must redden the suite and force a lockstep edit.
        (r1 fix) The extraction is scoped to the schema job and the step name
        must be unique file-wide — a duplicate-named decoy carrying the exact
        invocation cannot stand in for the real leg (same guard idiom as the
        tag-currency contract below)."""
        marker = (
            "      - name: Validate plugins.json against plugins.schema.json\n"
            "        run: |\n"
        )
        # (r4 minor, fixed r5) Presence and uniqueness are separate claims:
        # one `== 1` assert made the step-removal plant fail with the
        # inverted "duplicate-named" diagnosis. Split them so a deleted
        # step reads "missing" and only a true duplicate reads "duplicate".
        assert validate_wf.count(marker) >= 1, \
            "ajv step missing from the workflow"
        assert validate_wf.count(marker) == 1, \
            "duplicate-named ajv step: the positional pin could be decoyed"
        schema_slice = validate_wf[validate_wf.index("\n  schema:\n"):
                                   validate_wf.index("\n  pytest:")]
        assert marker in schema_slice, "ajv step left the schema job"
        # (r2 hardening) Containment alone is slice-boundary loose: a job keyed
        # between `schema:` and `pytest:` widens the slice, so the step could
        # ride in that interposed job and still read as "in the schema job".
        # `schema:` must be the only two-space job key the slice holds.
        # (r3 hardening) A YAML-legal job key may be quoted or carry a trailing
        # comment — spellings the r2 pattern missed — so match those too: the
        # interposed job reddens whichever way its key is written.
        interposed = re.findall(r"""^  ["']?(\w[\w-]*)["']?\s*:(?:\s|#|$)""",
                                schema_slice, re.M)
        assert interposed == ["schema"], \
            f"job interposed between schema and pytest: {interposed}"
        i = schema_slice.index(marker) + len(marker)
        nxt = schema_slice.find("\n      - name: ", i)
        end = nxt if nxt != -1 else len(schema_slice)
        body = "\n".join(ln[10:] if ln.startswith(" " * 10) else ln
                         for ln in schema_slice[i:end].splitlines())
        cmds = [ln for ln in body.splitlines()
                if ln.strip() and not self._is_comment(ln)]
        flat = " ".join(" ".join(ln.rstrip().removesuffix("\\") for ln in cmds).split())
        assert flat == (
            "npx --yes --package ajv-cli@5.0.0 --package ajv-formats@3.0.1 -- "
            "ajv validate --spec=draft2020 -s plugins.schema.json "
            "-d plugins.json -c ajv-formats"
        ), f"schema job's ajv invocation drifted (or the step vanished): {flat!r}"

    def test_containment_guards_and_schema_needs_are_verbatim_pinned(self, validate_wf):
        """(plugins-003; schedule leg amended by plugins-006) The pytest and
        updater-sim jobs EXECUTE repo-authored code, so their fork-containment
        `if:` guards are pinned whole-line byte-exactly, and so are the two
        data-driven jobs' `needs: schema` edges (M-06: never fetch URLs minted
        from an unvalidated catalog): exactly one guard of each shape, each
        owned by its job. Deleting or bending either guard, or dropping
        either edge, reddens the suite. Whole-line equality is what makes the
        pin decoy-proof: the comment mentions of `needs: schema` can never
        EQUAL the bare key line, and 4-space indentation is YAML job level —
        a step-level copy could not stand in for either pin. The two guards
        are pinned as DISTINCT shapes because plugins-006 moved them apart:
        the pytest guard carries the schedule arm (a cron run checks out
        master's own bytes, so the suite re-attests bot-era content nightly),
        while updater-sim stays push/same-repo-PR only. Copying either guard
        into the other job reddens here — the wrong shape simply is not
        counted."""
        sim_guard = "    if: github.event_name == 'push' || github.event.pull_request.head.repo.full_name == github.repository"
        pytest_guard = "    if: github.event_name == 'push' || github.event_name == 'schedule' || github.event.pull_request.head.repo.full_name == github.repository"
        needs_line = "    needs: schema"
        lines = validate_wf.splitlines()
        assert "jobs:" in lines, "validate-catalog.yml lost its jobs: key"

        # Two-space, value-less key lines after `jobs:` are exactly the job
        # declarations (the same idiom as the ajv pin's interposed-job arm).
        jobs_at = [i for i, ln in enumerate(lines)
                   if i > lines.index("jobs:")
                   and re.fullmatch(r"  [a-z][a-z0-9-]*:", ln)]

        def owning_job(idx: int) -> str:
            owners = [lines[j][2:-1] for j in jobs_at if j < idx]
            assert owners, f"line {idx + 1} precedes every job key"
            return owners[-1]

        sim_guards = [i for i, ln in enumerate(lines) if ln == sim_guard]
        pytest_guards = [i for i, ln in enumerate(lines) if ln == pytest_guard]
        needs = [i for i, ln in enumerate(lines) if ln == needs_line]
        assert len(pytest_guards) == 1, (
            "expected exactly one schedule-bearing containment guard "
            f"(the pytest job's); found {len(pytest_guards)}"
        )
        assert len(sim_guards) == 1, (
            "expected exactly one push/same-repo-PR-only containment guard "
            "(the updater-sim job's — it does NOT ride the nightly schedule); "
            f"found {len(sim_guards)}"
        )
        assert len(needs) == 2, (
            "expected both `needs: schema` edges (pin-drift, manifest); "
            f"found {len(needs)}"
        )
        assert owning_job(pytest_guards[0]) == "pytest", \
            "the schedule-bearing guard left the pytest job (moved, or decoyed elsewhere)"
        assert owning_job(sim_guards[0]) == "updater-sim", \
            "the schedule-free guard left the updater-sim job (moved, or decoyed elsewhere)"
        assert [owning_job(i) for i in needs] == ["pin-drift", "manifest"], \
            "a needs: schema edge left its job (moved, or decoyed elsewhere)"

    def test_pytest_job_rides_the_nightly_schedule(self, validate_wf, repo_root):
        """(plugins-006) The suite encodes the whole catalog law set — the
        README mirror tripwire included — and the updater's GITHUB_TOKEN pushes
        never re-trigger CI, so between human pushes the suite went dark
        exactly while the trust root was being rewritten on the 6-hour
        cadence. The pytest job's guard must therefore admit schedule events:
        a schedule run checks out master's own bytes, so the repo Python it
        executes stays inside the M-06 fork boundary. Pin the wiring: exactly
        ONE schedule arm in the file, sitting at job level inside the pytest
        job's guard (no other job may grow one — the data-trust legs stay
        ungarded and updater-sim keeps its push/same-repo-PR guard), and the
        schedule trigger itself must still be declared, or there is nothing
        for the arm to match."""
        schedule_arm = "github.event_name == 'schedule'"
        lines = validate_wf.splitlines()
        armed = [ln for ln in lines if schedule_arm in ln]
        assert len(armed) == 1, (
            f"exactly one line may carry the schedule arm; found {len(armed)}"
        )
        guard_line, = armed
        assert guard_line.startswith("    if: "), \
            "the schedule arm must sit in a job-level `if:` guard " \
            "(4-space YAML job indent — a step-level copy could not stand in)"
        pytest_slice = validate_wf[validate_wf.index("\n  pytest:"):
                                   validate_wf.index("\n  pin-drift:")]
        assert guard_line in pytest_slice.splitlines(), \
            "the schedule-bearing guard is not the pytest job's"
        m = re.search(r"\n {2}schedule:\n(?:.*\n)*? {4}- cron: '([^']+)'", validate_wf)
        assert m, "the suite cannot attest on schedule: workflow lost its schedule trigger"
        # The README must state exactly which legs attest nightly — the same
        # claim this guard now implements (acceptance plugins-006).
        normalized = " ".join((repo_root / "README.md").read_text().split())
        assert "**and the pytest suite** run on every HUMAN push and PR **and on a daily schedule**" in normalized, \
            "README no longer states that the pytest suite attests on the nightly schedule"
        assert "Only the updater-sim leg" in normalized and "**not on schedule**" in normalized, \
            "README must name exactly the one leg that stays off the schedule"
        assert "the suite rides `validate-catalog.yml`'s daily schedule" in normalized, \
            "the tripwire bullet must disclose that README drift reaches a red gate nightly"

    def test_pytest_job_asserts_jq_and_git_binaries(self, validate_wf):
        """(plugins-005) Seventeen python legs self-skip when jq/git are absent
        from the venue, and the pytest job asserted no binaries — a runner image
        that lost jq or git would silently shrink whole law families on a GREEN
        run. Pin the job-level guard step as a step-slice: extracted from the
        pytest job itself (a comment mention cannot stand in), its two command
        lines byte-exact and in order, each an exact mirror of the updater-sim
        php guard idiom (`command -v php ...`, review M-07 lineage), and the
        step positioned BEFORE `Run pytest tests` — a guard that runs after the
        suite is decoration. The in-test skips stay as written: this step makes
        their absence red at job level, so they remain venue-portability
        conveniences for local runs, never silent CI coverage holes."""
        marker = (
            "      - name: Assert runner binaries (jq, git)\n"
            "        run: |\n"
        )
        assert validate_wf.count(marker) == 1, \
            "jq/git guard step missing from the workflow, or duplicated as a decoy"
        pytest_slice = validate_wf[validate_wf.index("\n  pytest:"):
                                   validate_wf.index("\n  pin-drift:")]
        assert marker in pytest_slice, "jq/git guard step left the pytest job"
        # The guard must PRECEDE the suite it protects, within the same job.
        assert pytest_slice.index(marker) < pytest_slice.index(
            "      - name: Run pytest tests\n"
        ), "jq/git guard step no longer runs before the pytest step"
        i = pytest_slice.index(marker) + len(marker)
        nxt = pytest_slice.find("\n      - name: ", i)
        end = nxt if nxt != -1 else len(pytest_slice)
        cmds = [ln[10:] for ln in pytest_slice[i:end].splitlines()
                if ln.strip() and not self._is_comment(ln)]
        php_guard = ("command -v php >/dev/null 2>&1 "
                     "|| { echo '::error::php missing from runner image'; exit 1; }")
        assert php_guard in validate_wf, \
            "the updater-sim php guard being mirrored has itself vanished"
        assert cmds == [
            php_guard.replace("php", "jq"),
            php_guard.replace("php", "git"),
        ], f"jq/git guard lines drifted (or the step vanished): {cmds!r}"

    def test_no_coverage_annotate_junk_is_tracked(self, repo_root, tmp_path):
        """(M-PHLIX-PLUGINS-04) `coverage --cov-report=annotate` drops
        '<file>,cover' siblings; two were committed once and stayed tracked.
        They must not come back: untracked AND gitignored. (phlix-plugins-028:
        this used to be a bare `sp.run` — no timeout, full ambient env; now it
        matches the sibling subprocess idiom: bounded, sanitized env.)"""
        git = shutil.which("git")
        if git is None:  # pragma: no cover - CI runners ship git
            pytest.skip("git unavailable in this venue")
        git_dir = str(git).rsplit("/", 1)[0]
        r = subprocess.run(
            [git, "ls-files"], cwd=repo_root,
            env={"PATH": f"{git_dir}:/usr/bin:/bin", "HOME": str(tmp_path)},
            capture_output=True, text=True, timeout=60,
        )
        junk = [line for line in r.stdout.splitlines() if line.endswith(",cover")]
        assert not junk, f"coverage-annotate artifacts tracked again: {junk}"
        ignore = (repo_root / ".gitignore").read_text()
        assert "*.cover" in ignore, ".gitignore no longer excludes annotate output"

    def test_readme_documents_the_updater_sim_seam(self, repo_root):
        """(M-PHLIX-PLUGINS-05/-23) the updater's local-simulation env vars are
        now live in scripts/update-checksums.php; the README is the one place
        an operator can actually learn them. Anti-rot pin."""
        readme = (repo_root / "README.md").read_text()
        assert "Exercising the updater locally" in readme
        for var in ("PHLIX_STATE_DIR", "PHLIX_SKIP_FETCH", "PHLIX_PHASE_B_ONLY", "PHLIX_DISCOVERY_JSON"):
            assert var in readme, f"README lost the sim-var doc for {var}"

    def test_readme_seam_table_matches_the_updater_env_sites(self, repo_root, updater_php):
        """(plugins-017/-036/-037 — S-plugins-027) The README's simulation seam
        table is a machine-derived view of the updater's own env READ sites:
        every PHLIX_* name the script pulls through envOr()/getenv() must have
        a table row, and every PHLIX_* table row must be read by the script —
        same pin-the-mirror doctrine as TestReadmeTableMirrorCatalog. A new
        seam (like PHLIX_SIM_LINEAGE_JSON) or a retired one reddens here
        instead of silently de-syncing the operator-facing doc; the prose
        count word ('Six `PHLIX_*` simulation seams') must track the rows."""
        readme = (repo_root / "README.md").read_text()
        read_sites = set(re.findall(r"(?:envOr|getenv)\('(PHLIX_[A-Z_]+)'", updater_php))
        table_rows = set(re.findall(r"^\| `(PHLIX_[A-Z_]+)` \|", readme, re.M))
        assert read_sites, (
            "the updater reads no PHLIX_* env sites — did the seams move off "
            "envOr()/getenv()? reconcile this mirror with the new call shape"
        )
        assert table_rows, "README lost the PHLIX_* simulation-seam table rows"
        undocumented = sorted(read_sites - table_rows)
        unbacked = sorted(table_rows - read_sites)
        assert not undocumented and not unbacked, (
            "README seam table drifted from the updater's env call sites — "
            f"seams read but undocumented: {undocumented}; "
            f"documented but never read: {unbacked}"
        )
        m = re.search(r"(\w+) `PHLIX_\*` simulation seams", readme)
        assert m, "README lost its '<N> `PHLIX_*` simulation seams' count sentence"
        words = {"Three": 3, "Four": 4, "Five": 5, "Six": 6, "Seven": 7, "Eight": 8}
        assert words.get(m.group(1)) == len(table_rows), (
            f"README prose says '{m.group(1)}' PHLIX_* simulation seams but "
            f"the seam table carries {len(table_rows)} rows — rotate the "
            "count word with the table"
        )

    def test_updater_pristine_read_honors_the_state_dir(self, updater_php):
        """(M-PHLIX-PLUGINS-05) the sim seam must be COMPLETE: Phase C read the
        pristine catalog from a hardcoded /tmp path, so PHLIX_STATE_DIR alone
        could not exercise the updater off-CI. It must read stateDir() — and CI
        behavior is byte-identical because stateDir() defaults to /tmp."""
        assert "file_get_contents(stateDir() . '/plugins.json')" in updater_php
        assert "file_get_contents('/tmp/plugins.json')" not in updater_php

    def test_every_job_declares_a_timeout(self, repo_root):
        """(M-PHLIX-PLUGINS-09) every job must bound its wall clock — a hung
        network fetch used to sit until GitHub's own 6h runner limit. One
        `timeout-minutes:` per `runs-on:` across both workflows."""
        total_runs_on = total_timeout = 0
        for wf in sorted((repo_root / ".github" / "workflows").iterdir()):
            text = wf.read_text()
            total_runs_on += len(re.findall(r"^\s*runs-on:", text, re.M))
            total_timeout += len(re.findall(r"^\s*timeout-minutes:\s*\d+", text, re.M))
        assert total_runs_on >= 5, "expected the full five-job fleet"
        assert total_timeout == total_runs_on, (
            f"{total_runs_on - total_timeout} job(s) run without timeout-minutes"
        )

    def test_every_tarball_fetch_is_time_bounded(self, repo_root):
        """(M-PHLIX-PLUGINS-09) every curl that pulls catalog/manifest bytes must
        carry --max-time — the one exception being the updater's byte-pinned
        fetch line, which carries it too (options precede the pinned URL
        literal, so the M-05 pin above still matches)."""
        targets = sorted((repo_root / ".github" / "workflows").iterdir()) + [
            repo_root / "scripts" / "update-checksums.php",
        ]
        for wf in targets:
            for i, line in enumerate(wf.read_text().splitlines(), 1):
                if "curl -f" in line and not self._is_comment(line):
                    assert "--max-time" in line, f"{wf.name}:{i}: unbounded fetch: {line.strip()}"

    def test_updater_scratch_is_cleaned_after_capture(self, updater_php):
        """(M-PHLIX-PLUGINS-09) fetchTargetTarball must drop the tarball and the
        unpacked copy once digest+manifest are captured (and on every early
        failure path) — 41 repos x 2 targets no longer accumulate in stateDir."""
        assert updater_php.count("@unlink($tarball)") >= 5, "tarball cleanup paths missing"
        assert updater_php.count("shell_exec('rm -rf ' . escapeshellarg($extract))") == 2, (
            "extract dir must be removed on the aborted entry AND after capture"
        )

    def test_updater_log_sanitizes_untrusted_strings(self, updater_php):
        """(M-PHLIX-PLUGINS-10) Every string born outside the trust boundary — gh
        stderr bodies, branch/tag/ref names that FAILED the SAFE_*_RE guards,
        manifest name/type, curl's effective URL — passes through logSafe() before
        reaching the job log: printable-ASCII only, '::' workflow-command tokens
        defused, capped at 80 chars. Behavior independently verified against the
        committed updater script on host php (W-min85 report)."""
        assert "function logSafe(string $value): string" in updater_php
        assert "preg_replace('/[^\\x20-\\x7E]/', '', $value)" in updater_php, (
            "logSafe must strip every byte outside printable ASCII (control-char "
            "line-forging + non-ASCII separators)"
        )
        assert "str_replace('::', ': :', $value)" in updater_php, (
            "logSafe must defuse GitHub Actions workflow-command tokens"
        )
        assert "strlen($value) > 80 ? substr($value, 0, 80)" in updater_php, (
            "logSafe must cap output at 80 chars"
        )
        # def + 21 call sites (W-min85: 13; W-min86 tag-charset WARNs: +2; CAT-4
        # stale-pin warning/summary names: +4; S-registry-01 admission partition
        # invalid-name guard: +1; S-registry-01 fail-closed allowlist abort: +1;
        # S-plugins-011 safe-path refusals (stateDir charset, state-path
        # symlink/non-regular, tempnam fetch file): +3);
        # growth must be deliberate (rotate this pin). The -11 undiscovered-summary
        # uses array_map('logSafe', ...) — callable-by-name, not counted here.
        assert updater_php.count("logSafe(") == 25, "logSafe definition/call-site count moved"
        for pin in (
            "(effective URL: '\" . logSafe($effective)",          # fork-guard refusal
            "raw output follows)\\n\" . logSafe($discoveryJson)",  # discovery dump
            "logSafe(is_string($name) ? $name : var_export($name, true))",  # pre-guard repo name
            ": repo metadata fetch failed: ' . logSafe(trim($metaJson))",   # gh error body
            "logSafe($metaOwner)", "logSafe($metaFullName)",                # transfer/rename echo
            ": unsafe branch name '\" . logSafe($branch)",                  # SAFE_BRANCH_RE reject
            ": invalid ref '\" . logSafe($sha)",                            # SHA40_RE reject
            "fetch failed at tag '\" . logSafe($latest['name'])",           # gh-provided tag name
            "logSafe($manifestName)",                                      # mismatch + invalid (2 sites)
            ": manifest type '\" . logSafe($type)",                        # enum reject
            "release entry skipped — ' . logSafe($releaseSkipReason)",     # carries tag+manifest names
        ):
            assert pin in updater_php, f"logSafe wrap site removed/renamed: {pin}"
        assert updater_php.count("logSafe($manifestName)") == 2
        assert updater_php.count("logSafe($type)") == 1

    def test_robustness_contract_exit_enumeration_is_exhaustive(self, updater_php):
        """(M-PHLIX-PLUGINS-24) The header contract must enumerate EVERY exit(1)
        cause. Pinned inventory: state-file write, discovery, all-skipped, JSON
        decode, shape-invalid, JSON encode, catalog write, admission-allowlist
        fail-closed, admission-queue write, semver authority, plus the three
        S-plugins-011 safe-path sites (unsafe PHLIX_STATE_DIR charset, state
        path that pre-exists as a symlink/non-regular file, state-file 0600
        chmod failure) = 13 sites ->
        the prose set (discovery / state-file write / unparseable (invalid
        JSON or no 'plugins' array) / encode / catalog write / admission
        allowlist / admission queue / semver authority / unsafe state dir /
        symlinked state path / state chmod / all-skipped)."""
        assert updater_php.count("exit(1)") == 13, "exit(1) inventory moved; reconcile the header"
        for pin in (
            "discovery failure, a state-file",
            "write failure, an unparseable catalog (invalid JSON",
            "array), a JSON encode failure, a catalog write",
            "admission allowlist",
            "admission-queue write failure",
            "malformed semver authority (plugins.schema.json)",
            "PHLIX_STATE_DIR (charset gate, plugins-027)",
            "pre-exists as a symlink or non-regular file, a state-file 0600 chmod",
        ):
            assert pin in updater_php, f"Robustness contract lost cause clause: {pin}"

    def test_readme_uses_one_actor_noun(self, repo_root):
        """(M-PHLIX-PLUGINS-20) The automation is 'the updater' wherever it acts.
        'the sync job'/'a scheduled job'/'the refresh' as actors are register drift."""
        readme = (repo_root / "README.md").read_text()
        assert "the updater unions" in readme
        for alias in ("the sync job", "a scheduled job", "A scheduled job", "the refresh"):
            assert alias not in readme, f"actor-noun alias back in README: {alias!r}"

    def test_readme_states_the_codeload_versus_api_digest_law(self, repo_root):
        """(M-PHLIX-PLUGINS-21) The README pin recipe must carry the law that
        api.github.com tarballs are DIFFERENT bytes from the codeload archive form
        — previously it lived only in a workflow comment, and the mix-up poisoned
        every pin once."""
        readme = (repo_root / "README.md").read_text()
        assert "api.github.com/repos/<owner>/<repo>/tarball" in readme
        assert "**different bytes**" in readme

    def test_readme_repin_recipe_is_ci_faithful(self, repo_root):
        """(plugins-017 — S-plugins-027) The manual re-pin recipe's step 2 is
        the CI-faithful fetch idiom: download to a temp file with curl's own
        exit deciding (`-fL --retry 3`), prove the bytes are an intact gzip
        stream (`gzip -t`), and only then hash the FILE. The bare
        `curl … | sha256sum` pipeline that reports the hasher's exit — so a
        failed or truncated download mints a confident-but-fake digest
        (review CAT-3, the incident that poisoned every pin once) — must
        never come back: no `| sha256sum` remains anywhere in the README."""
        readme = (repo_root / "README.md").read_text()
        assert "curl -fL --retry 3" in readme, "re-pin step 2 lost the retrying -f fetch"
        assert '-o "$t"' in readme, "re-pin step 2 lost the fetch-to-temp-file form"
        assert 'gzip -t "$t"' in readme, "re-pin step 2 lost the gzip stream-integrity leg"
        assert 'sha256sum "$t"' in readme, "re-pin step 2 lost the hash-the-file leg"
        assert "| sha256sum" not in readme, (
            "a bare curl|sha256sum pipeline is back — a failed download would "
            "hash the empty stream and re-mint poisoned pins (review CAT-3)"
        )

    def test_readme_format_example_uses_synthetic_pins(self, repo_root, plugins):
        """(PG-123 — review plugins-catalog__docmaint #7[i]) The illustrative entry
        used a REAL plugin name with real-shaped stale pins (`phlix-plugin-anidb`,
        a plausible 40-hex ref, a plausible 64-hex digest), which invites copy-
        pasting a wrong pin into a real entry. The example must carry unmistakably
        synthetic values — the same a×40 / 0×64 placeholder idiom the simulation
        section teaches — and its name must not exist in the live catalog."""
        readme = (repo_root / "README.md").read_text()
        m = re.search(r"```json\n(.*?)\n```", readme, re.DOTALL)
        assert m, "README lost its fenced format example"
        example = json.loads(m.group(1))
        (entry,) = example["plugins"]
        assert entry["name"] not in {p["name"] for p in plugins}, \
            "format example names a real plugin again — real names invite real-pin copy-paste"
        assert entry["ref"] == "a" * 40, \
            f"example ref must be the synthetic a×40 placeholder, got {entry['ref']!r}"
        assert entry["artifactSha256"] == "0" * 64, \
            "example artifactSha256 must be the synthetic 0×64 placeholder"

    def test_push_triggers_are_master_only(self, repo_root):
        """(M-PHLIX-PLUGINS-02) Both workflows trigger on pushes to `master` ONLY —
        the repo has no `main` branch, and the updater reads default branches of
        DETAIN repos, so a mixed-branch trigger implied semantics that never
        existed. (M-PHLIX-PLUGINS-15 shares this law: the validate job's push
        trigger must stay filtered too.)"""
        for wf in ("update-checksums.yml", "validate-catalog.yml"):
            text = (repo_root / ".github" / "workflows" / wf).read_text()
            assert "branches: [master]" in text, f"{wf}: push trigger not master-only"
            assert "main, master" not in text and "master, main" not in text, f"{wf}: dead main lingers"
        readme = (repo_root / "README.md").read_text()
        assert "`master`/`main`" not in readme

    def test_updater_and_schema_and_gate_agree_on_the_tag_contract(self, repo_root, updater_php, schema_json):
        """(M-PHLIX-PLUGINS-12) Three-way byte-consistency for the tag bounds:
        schema (ajv, authoritative), catalog-gate.jq (PHP-first mirror) and the
        updater's computeSyncedTags defensive filter must state the SAME pattern
        and the SAME count bound — drift would let the updater write a catalog
        its own gate rejects."""
        assert schema_json["properties"]["plugins"]["items"] == {"$ref": "#/$defs/plugin"}
        tags = schema_json["$defs"]["plugin"]["properties"]["tags"]
        gate = (repo_root / "scripts" / "catalog-gate.jq").read_text()
        php_re = "^[a-z0-9](?:[a-z0-9._-]{0,48}[a-z0-9])?$"
        assert tags["items"]["pattern"] == php_re
        assert tags["maxItems"] == 20
        assert f'def TAG_RE: "{php_re}";' in gate
        assert "def TAG_MAX: 20;" in gate
        assert ".tags | length) > TAG_MAX" in gate and "test(TAG_RE)" in gate
        assert "const CATALOG_TAG_RE = '/^[a-z0-9](?:[a-z0-9._-]{0,48}[a-z0-9])?$/';" in updater_php
        assert "const CATALOG_TAG_MAX = 20;" in updater_php
        assert "preg_match(CATALOG_TAG_RE, $topic)" in updater_php and "preg_match(CATALOG_TAG_RE, $tag)" in updater_php
        assert "array_slice($list, 0, CATALOG_TAG_MAX)" in updater_php
    def test_semver_parity_three_readers_see_same_pattern(self, repo_root, schema_json):
        """ (S-registry-08 / phlix-plugins-009) One semver grammar, one
        authority: plugins.schema.json is the SSOT and BOTH mirrors state it
        byte-equal - the jq gate def and the updater constant (resolved at
        runtime via --print-semver-re). This pins the historical drift the
        finding named: schema strict, mirrors carrying loose copies."""
        props = schema_json["$defs"]["plugin"]["properties"]
        strict = props["minServerVersion"]["pattern"]
        assert strict == props["maxServerVersion"]["pattern"], "schema core drift"
        assert props["version"]["pattern"] == "^(?:dev|" + strict[1:-1] + ")$", "schema version drift"
        gate = (repo_root / "scripts" / "catalog-gate.jq").read_text()
        semver_lines = [ln for ln in gate.splitlines() if ln.startswith("def SEMVER: ")]
        assert len(semver_lines) == 1
        quoted = semver_lines[0][len("def SEMVER: "):].rstrip(";")
        assert json.loads(quoted) == strict, "catalog-gate.jq drifted from the schema"
        splice = 'def VERSION: "^(?:dev|" + (SEMVER[1:-1]) + ")$";'
        assert splice in gate, "VERSION def must stay the SEMVER splice, not a third copy"
        php = shutil.which("php")
        if php is None:
            pytest.skip("php binary unavailable in this venue")
        r = subprocess.run(
            [php, str(repo_root / "scripts" / "update-checksums.php"), "--print-semver-re"],
            capture_output=True, text=True, cwd=str(repo_root), timeout=60,
        )
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == "~" + strict + "~", "updater SEMVER_RE drifted from the schema"

    def test_semver_parity_grammar_semantics(self, plugin_patterns):
        """ (S-registry-08) The bound grammar enforces the strict behavior:
        leading-zero numeric identifiers are rejected; zero itself and alnum-
        led identifiers stay accepted. The grammar is derived from the
        committed schema via the conftest helper (phlix-plugins-025: this body
        used to re-read and re-parse plugins.schema.json inline)."""
        pat = plugin_patterns["minServerVersion"]
        for ok in ("1.0.0", "0.0.0", "10.20.30", "1.0.0-1", "1.0.0-0", "1.0.0-0a",
                   "1.0.0-alpha.1+build.5", "1.0.0-x.7.z.92"):
            assert pat.fullmatch(ok), "strict grammar wrongly rejects " + ok
        for bad in ("1.0.0-01", "1.0.0-007", "1.0.0-", "1.0.0-alpha..1", "1.0.0+",
                    "1.0", "v1.0.0", "1.0.0-1.", "1.0.0-a."):
            assert not pat.fullmatch(bad), "strict grammar wrongly accepts " + bad

    def test_semver_parity_updater_refuses_leading_zero_release(self, update_wf, tmp_path):
        """ (S-registry-08, executed) The updater's tagVersion gate uses the
        SAME strict grammar: a v1.0.0-01 tag must NOT mint a 1.0.0-01 release
        row (both the manifest version and the cleaned tag name reject),
        while the control tag 1.0.1 still writes its release row - the grammar
        tightens what is refused, never what is accepted. Sim seam."""
        name = "phlix-plugin-simsemver"
        catalog = {"schemaVersion": 2, "name": "Sim Catalog",
                   "plugins": [self._summary_sim_entry(name, "0.9.0")]}
        neg = (tmp_path / "neg")
        neg.mkdir()
        out = self._run_summary_sim(
            update_wf, neg,
            [{"name": name, "tagged_manifest": {"name": name, "type": "metadata-provider",
                                              "version": "1.0.0-01",
                                              "phlix_min_server_version": "1.0.0"},
              "tagged_name": "v1.0.0-01"}],
            catalog,
        )
        assert all(p.get("version") != "1.0.0-01" for p in out), "strict gate bypassed: leading-zero release written"
        assert all(p.get("version") != "0.9.0" for p in out), "with no valid tag version the roll-forward law prunes the stale release row (pre-existing behavior this pin records)"
        assert any(p.get("version") == "dev" for p in out), "the dev entry must survive the release skip"
        # the sim seam hard-codes the tagged fallback version (0.0.0-fixture), so
        # the live skip reason cannot surface here; what this run DOES prove is
        # the phlix-plugins-009 invariant: a leading-zero manifest version is
        # never minted as a catalog release row (the loose grammar let it).
        pos = (tmp_path / "pos")
        pos.mkdir()
        out2 = self._run_summary_sim(
            update_wf, pos,
            [{"name": name, "tagged_manifest": {"name": name, "type": "metadata-provider",
                                              "version": "1.0.1",
                                              "phlix_min_server_version": "1.0.0"},
              "tagged_name": "v1.0.1"}],
            catalog,
        )
        assert sum(1 for p in out2 if p.get("version") == "1.0.1") == 1, "strict grammar broke ordinary rolls"
        assert all(p.get("version") != "0.9.0" for p in out2), "stale row must roll away when the tag is valid"

    def test_semver_parity_gate_accepts_valid_prerelease(self, repo_root, tmp_path):
        """ (S-registry-08 control) The strict mirror still ACCEPTS schema-
        legal prereleases - only the leading-zero form became refused."""
        doc = _gate_neg_set_field(0, version="1.0.0-1")(_gate_neg_catalog())
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(doc, indent=2))
        r = TestCatalogGateNegative._run_gate(repo_root, path)
        assert r.returncode == 0, r.stderr

    # (plugins-032 / S-plugins-021) The 12-row precedence table: every row
    # pins the value cmpSemverPrecedence returned for parseable inputs BEFORE
    # the null change, so behavior there cannot drift.
    _CMP_SEMVER_LEGACY_TABLE = [
        ("1.0.0", "1.0.0", 0),                    # equal cores
        ("1.0.1", "1.0.0", 1),                    # patch ahead
        ("1.0.0", "1.0.1", -1),                   # patch behind
        ("1.1.0", "1.0.9", 1),                    # minor outranks patch
        ("2.0.0", "1.9.9", 1),                    # major outranks minor
        ("1.0.0", "1.0.0-alpha", 1),              # release > any prerelease
        ("1.0.0-alpha", "1.0.0", -1),             # prerelease < release
        ("1.0.0-alpha.1", "1.0.0-alpha", 1),      # more identifiers = higher
        ("1.0.0-alpha.beta", "1.0.0-beta", -1),   # ASCII lexical order
        ("1.0.0-beta.11", "1.0.0-beta.2", 1),     # numeric ids compare numerically
        ("1.0.0+build.2", "1.0.0+build.1", 0),    # build metadata is ignored
        ("1.0.0-1", "1.0.0-alpha", -1),           # numeric < alphanumeric ids
    ]
    # The fail-open arm: these pairs used to answer 0 ("equal"), which a
    # caller could silently read as a same-version no-op. They must answer
    # null — precedence UNKNOWN.
    _CMP_SEMVER_NULL_ROWS = [
        ("garbage", "1.0.0"),   # not semver at all
        ("1.0.0", "garbage"),   # ...on either side
        ("dev", "1.0.0"),       # the dev literal is not semver
        ("1.0", "2.0.0"),       # incomplete core
        ("v1.0.0", "1.0.0"),    # a leading v is cleanTagName's job, not this one's
        ("1.0.0-01", "1.0.0"),  # strict grammar refuses a leading-zero prerelease
        ("", "1.0.0"),          # empty string
    ]

    def test_cmp_semver_precedence_null_signals_unknown(self, repo_root, updater_php, tmp_path):
        """(plugins-032 / S-plugins-021) cmpSemverPrecedence returns null when
        either side fails the SEMVER_RE parse — unknown is a DISTINCT answer
        from 0 ("equal"), so the next caller can never silently get equality
        semantics for garbage. Static half: nullable signature in the
        strict_types file, null parse-failure arm, and the sole caller (the
        parseTagsSorted usort) handles null explicitly. Executed half: the
        three pure semver functions are extracted from the shipped script and
        driven DIRECT with the runtime-resolved grammar (the same
        --print-semver-re authority the parity tests pin); the 12-row table
        re-pins every legacy value for parseable inputs and the garbage rows
        pin null."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover
            pytest.skip("php binary unavailable in this venue")
        assert "function cmpSemverPrecedence(string $a, string $b): ?int" in updater_php, \
            "comparator lost its nullable return (plugins-032)"
        assert "if ($pa === null || $pb === null) return null;" in updater_php, \
            "parse-failure arm must return null, never 0 (plugins-032)"
        i = updater_php.index("function parseTagsSorted(")
        j = updater_php.index("return $tags;", i)
        caller = "\n".join(ln for ln in updater_php[i:j].splitlines() if not self._is_comment(ln))
        assert "$d !== null" in caller, \
            "the sole roll-forward caller must handle null explicitly (plugins-032)"
        r = subprocess.run(
            [php, str(repo_root / "scripts" / "update-checksums.php"), "--print-semver-re"],
            capture_output=True, text=True, cwd=str(repo_root),
        )
        assert r.returncode == 0, r.stderr
        src = self._extract_updater_php()
        i = src.index("function semverParts(")
        j = src.index("// Tags TSV output", i)
        funcs = src[i:j]
        rows = [[a, b] for a, b, _ in self._CMP_SEMVER_LEGACY_TABLE] \
            + [[a, b] for a, b in self._CMP_SEMVER_NULL_ROWS]
        rows_path = tmp_path / "rows.json"
        rows_path.write_text(json.dumps(rows))
        harness = tmp_path / "cmpsemver.php"
        harness.write_text(
            "<?php\n"
            "declare(strict_types=1);\n"
            "define('SEMVER_RE', " + json.dumps(r.stdout.strip()) + ");\n"
            + funcs + "\n"
            "$rows = json_decode(file_get_contents($argv[1]), true);\n"
            "$out = [];\n"
            "foreach ($rows as $pair) { $out[] = cmpSemverPrecedence($pair[0], $pair[1]); }\n"
            "echo json_encode($out), \"\\n\";\n"
        )
        run = subprocess.run([php, str(harness), str(rows_path)], capture_output=True, text=True, timeout=60)
        assert run.returncode == 0, run.stderr
        got = json.loads(run.stdout.strip())
        expected = [e for _, _, e in self._CMP_SEMVER_LEGACY_TABLE] \
            + [None] * len(self._CMP_SEMVER_NULL_ROWS)
        assert got == expected, (
            "cmpSemverPrecedence drifted: got " + json.dumps(got) + ", want " + json.dumps(expected))

    def test_schema_requires_min_server_version_everywhere(self, repo_root, plugin_required_names, gate):
        """(M-PHLIX-PLUGINS-13) required list + gate mirror + README admission agree."""
        assert "minServerVersion" in plugin_required_names
        assert 'badstr("minServerVersion"; SEMVER)' in gate
        readme = (repo_root / "README.md").read_text()
        row = [line for line in readme.splitlines() if line.startswith("| `minServerVersion`")][0]
        assert "| yes |" in row

    def test_updater_announces_undiscovered_entries(self, updater_php):
        """(M-PHLIX-PLUGINS-11) Entries of plugins absent from discovery are kept
        (contract unchanged) but must be NAMED loudly on every run — silence let
        vanished repos rot unreviewed. Auto verified:false/yank stays an owner
        policy call, so the updater must NOT mutate anything here."""
        i = updater_php.index("catalog entry name(s) absent from discovery")
        j = updater_php.index("usort($plugins['plugins']")
        assert i < j, "the undiscovered WARN must run before the final sort/write"
        assert "array_filter($repos, 'is_string')" in updater_php, "discovery keys must be string-guarded"
        assert "array_map('logSafe', array_keys($undiscovered))" in updater_php

    def test_validate_catalog_reruns_on_a_daily_schedule(self, validate_wf):
        """(PG-116 — review plugins-catalog__devops #2[m]) Bot pushes never
        re-trigger this workflow, so between human pushes the ajv/pytest/
        pin-drift/manifest fleet would never run against the bytes release tags
        are cut from. A DAILY schedule on validate-catalog.yml re-attests master
        continuously; the cron must stay a real every-day expression."""
        m = re.search(r"\n {2}schedule:\n(?:.*\n)*? {4}- cron: '([^']+)'", validate_wf)
        assert m, "validate-catalog.yml lost its schedule trigger (daily re-attestation)"
        fields = m.group(1).split()
        assert len(fields) == 5 and fields[3] == "*" and fields[4] == "*", (
            f"validate-catalog schedule must fire daily, got cron {m.group(1)!r}"
        )

    def test_daily_attestation_clears_the_updater_cron_window(self, validate_wf, update_wf):
        """(CAT-8) The daily attestation must not fire inside an updater cron run:
        the updater fires at minute 0 of every 6th hour and may run for its whole
        timeout-minutes, so an attestation in that window would check out master
        mid-sweep. Moving either cron or the cap reddens here."""
        v = re.search(r"\n {2}schedule:\n(?:.*\n)*? {4}- cron: '([^']+)'", validate_wf)
        u = re.search(r"\n {2}schedule:\n(?:.*\n)*? {4}- cron: '([^']+)'", update_wf)
        assert v and u
        assert u.group(1) == "0 */6 * * *", "updater cadence changed — re-derive the attestation window"
        cap = int(re.findall(r"\n {4}timeout-minutes: (\d+)", update_wf)[0])
        minute, hour = (int(f) for f in v.group(1).split()[:2])
        if hour % 6 == 0:
            assert minute > cap, (
                f"validate-catalog cron {v.group(1)!r} lands inside the updater's "
                f"{hour:02d}:00 run window (timeout-minutes: {cap})"
            )
        assert "attests master AS OF ITS CHECKOUT" in validate_wf

    def test_push_step_deepens_history_before_the_rebase_loop(self, update_wf):
        """(PG-117 — review plugins-catalog__devops #4[i]) The checkout is
        fetch-depth: 1; a shallow clone cannot rebase over a master that advanced
        by two or more commits mid-run (no merge base — three loud reds and the
        update defers a cadence). The push step must deepen history BEFORE the
        pull-rebase loop."""
        assert "git fetch --deepen=" in update_wf, "shallow-history rebase guard vanished"
        i_deepen = update_wf.index("git fetch --deepen=")
        i_rebase = update_wf.index("git pull --rebase --autostash")
        assert i_deepen < i_rebase, "deepen must precede the rebase retry loop"

    def test_push_loop_regates_the_catalog_after_rebase_before_push(self, update_wf):
        """(CAT-1 — review plugins-catalog) The pre-push validate step attests
        the COMPUTED file, but the retry loop then `git pull --rebase`s it onto
        whatever master became mid-run and pushes the MERGED bytes unattested:
        a concurrent catalog commit can combine with ours into an out-of-order
        or duplicate-(name, version) catalog that no gate ever saw (bot pushes
        never re-trigger validate-catalog.yml). The canonical gate must re-run
        INSIDE the loop, after the rebase and before the push, and a red there
        must exit non-zero before any push. Symmetric to the deepen pin above;
        matched on non-comment command lines only so explanatory comments can
        never satisfy it."""
        start = update_wf.index("      - name: Push changes\n")
        nxt = update_wf.find("\n      - name:", start + 1)
        push_step = update_wf[start:] if nxt == -1 else update_wf[start:nxt]
        loop_open = "\n          for i in 1 2 3; do\n"
        assert loop_open in push_step, "push retry loop vanished or changed shape"
        loop_body = push_step[push_step.index(loop_open) + len(loop_open):]
        loop_body = loop_body[: loop_body.index("\n          done\n")]
        # Code only: drop whole-line comments AND trailing ` # ...` comments, so
        # `if false; then # jq ... catalog-gate.jq` cannot pass as a gate.
        cmds = [ln.split(" #", 1)[0] for ln in loop_body.splitlines()
                if ln.strip() and not self._is_comment(ln)]

        def first(pred, what):
            for idx, ln in enumerate(cmds):
                if pred(ln):
                    return idx
            raise AssertionError(f"push retry loop has no {what} command line")

        i_rebase = first(lambda ln: "git pull --rebase --autostash" in ln, "pull-rebase")
        i_gate = first(lambda ln: "jq -e -r -f scripts/catalog-gate.jq plugins.json" in ln,
                       "catalog re-gate (CAT-1: rebased bytes pushed unattested)")
        i_push = first(lambda ln: re.search(r"(^|[\s;&|(])git push\b", ln) is not None, "git push")
        assert i_rebase < i_gate < i_push, (
            "the catalog re-gate must run AFTER the rebase and BEFORE the push "
            f"(rebase@{i_rebase}, gate@{i_gate}, push@{i_push})"
        )
        assert any(re.search(r"\bexit [1-9]", ln) for ln in cmds[i_gate:i_push]), (
            "a red re-gate must exit non-zero before the push line is reachable"
        )

    def test_push_step_stats_the_change_before_committing(self, update_wf):
        """(PG-118 — review plugins-catalog__devops #5[i]; teeth repair
        2026-11-06) `git diff --cached --stat` AFTER `git commit` always prints
        nothing (the index is clean by then) — the run log showed an empty stat
        where it plainly intended to show what landed. Keep the stat while the
        change is still staged. The original pin searched the bare phrase with
        .index(), which anchored on the explanatory COMMENT above the command
        and survived both swap-to-post-commit and delete-the-command mutation
        probes; the pin now matches the full command LINE (indent and
        surrounding newlines included), so comment text can never satisfy it."""
        stat_line = "\n          git diff --cached --stat\n"
        assert stat_line in update_wf, (
            "the push step lost its staged `git diff --cached --stat` command "
            "line (the explanatory comment does not count — that was the "
            "original toothless-pin bug)"
        )
        i_stat = update_wf.index(stat_line)
        i_commit = update_wf.index("git commit -m 'chore(ci): update plugin catalog checksums'")
        assert i_stat < i_commit, "post-commit --cached stat prints nothing — move it before the commit"

    @staticmethod
    def _extract_updater_php(update_wf: str = "") -> str:
        """The updater's canonical PHP body — committed as
        scripts/update-checksums.php (S-registry-03 extracted it from the
        former YAML heredoc). The argument is vestigial and ignored; callers
        that stage the text and run it under the env seams exercise exactly
        what CI executes."""
        from pathlib import Path as _P
        return (_P(__file__).resolve().parents[1] / "scripts" / "update-checksums.php").read_text()

    @classmethod
    def _stage_updater_copy(cls, update_wf: str, tmp_path):
        """Stage the extracted updater as scripts/updater.php WITH the schema
        authority one level up: since S-registry-08 the updater reads
        plugins.schema.json at runtime (semverReFromSchema resolves it via
        __DIR__/..), so a copy staged directly in tmp_path would fail
        closed by design."""
        from pathlib import Path as _P
        script_dir = tmp_path / "scripts"
        script_dir.mkdir(exist_ok=True)
        script = script_dir / "updater.php"
        script.write_text(cls._extract_updater_php(update_wf))
        root = _P(__file__).resolve().parents[1]
        shutil.copyfile(root / "plugins.schema.json", tmp_path / "plugins.schema.json")
        return script

    def test_stale_pins_surface_as_warning_only_on_a_green_run(self, update_wf, plugins, tmp_path):
        """(CAT-4 — review plugins-catalog) Every per-repo SKIP is logged and the
        job carries on, so a repo that keeps failing stays frozen at its last pin
        on run after GREEN run with only a mid-log SKIP line as evidence. The
        updater must name those repos at job end — a `::warning::stale-pin repos:`
        annotation plus a `## Stale pins` section on $GITHUB_STEP_SUMMARY — and it
        must stay a SIGNAL, never a gate: exit status 0. Driven end-to-end
        through the sim seam: one cataloged repo with no Phase B state (whole-repo
        skip), one whose tag manifest is missing (release-only skip), one
        skipped name that is not in the catalog (summary only, no warning)."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover - ubuntu runners ship php; the updater itself requires it
            pytest.skip("php binary unavailable in this venue")
        names = {p["name"] for p in plugins}
        fresh, frozen = "phlix-plugin-anidb", "phlix-plugin-lastfm"
        uncataloged = "phlix-plugin-zz-not-in-catalog"
        assert fresh in names and frozen in names and uncataloged not in names, \
            f"fixture names drifted from the live catalog: {sorted(names)}"
        script = self._stage_updater_copy(update_wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": plugins}))
        (state / f"ref_{fresh}.txt").write_text("a" * 40 + "\n")
        (state / f"sha256_{fresh}.txt").write_text("0" * 64 + "\n")
        (state / f"topics_{fresh}.json").write_text('["anime"]\n')
        (state / f"manifest_{fresh}.json").write_text(json.dumps({
            "name": fresh, "type": "metadata-provider", "version": "9.9.9",
            "phlix_min_server_version": "1.0.0",
        }))
        # a tag whose manifest is absent -> release entry skipped, dev refreshed
        (state / f"tagged_ref_{fresh}.txt").write_text("b" * 40 + "\n")
        (state / f"tagged_sha256_{fresh}.txt").write_text("1" * 64 + "\n")
        (state / f"tagged_name_{fresh}.txt").write_text("v9.9.9\n")
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps({"admit": [fresh, frozen, uncataloged], "pending": [], "retired": []}))
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = {
            "PATH": "/usr/bin:/bin",
            "PHLIX_STATE_DIR": str(state),
            "PHLIX_SKIP_FETCH": "1",
            "PHLIX_DISCOVERY_JSON": json.dumps([fresh, frozen, uncataloged]),
            # S-registry-01: every discovered name is admitted so the skips under
            # test stay Phase B fixture-skip semantics (nothing is partitioned out).
            "PHLIX_ADMISSION_ALLOWLIST": str(allow),
            "GITHUB_WORKSPACE": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "gh_output"),
            "GITHUB_STEP_SUMMARY": str(summary),
        }
        r = subprocess.run([php, str(script)], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, (
            f"stale pins must WARN, never fail the job (exit {r.returncode}): {r.stderr}\n{r.stdout}"
        )
        warn = [ln for ln in r.stdout.splitlines() if ln.startswith("::warning::stale-pin repos: ")]
        assert len(warn) == 1, f"expected one ::warning::stale-pin annotation, got: {r.stdout}"
        assert frozen in warn[0], f"whole-repo skip {frozen} missing from the warning: {warn[0]}"
        assert f"{fresh} (release entry)" in warn[0], f"release-only skip {fresh} missing: {warn[0]}"
        assert uncataloged not in warn[0], "a skipped name with no catalog entry is not a stale pin"
        assert "::error::" not in r.stdout
        md = summary.read_text()
        assert md.startswith("## Stale pins\n"), f"step summary lacks the Stale pins section: {md!r}"
        assert f"`{frozen}`" in md and f"`{fresh} (release entry)`" in md
        assert uncataloged in md, "uncataloged skips should still be listed in the summary"

    def _run_summary_sim(self, update_wf, tmp_path, repos, catalog, return_log=False):
        """Run the extracted updater in sim mode over a synthetic catalog plus full
        per-repo state (HEAD trio + optional tagged release state) and return the
        written catalog's plugin list. Asserts rc 0; callers filter by version."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover - ubuntu runners ship php; the updater itself requires it
            pytest.skip("php binary unavailable in this venue")
        script = self._stage_updater_copy(update_wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps(catalog))
        names = []
        for repo in repos:
            name = repo["name"]
            names.append(name)
            (state / f"ref_{name}.txt").write_text("a" * 40 + "\n")
            (state / f"sha256_{name}.txt").write_text("0" * 64 + "\n")
            (state / f"topics_{name}.json").write_text('["sim"]\n')
            (state / f"manifest_{name}.json").write_text(json.dumps({
                "name": name, "type": "metadata-provider", "version": "9.9.9",
                "phlix_min_server_version": "1.0.0",
            }))
            if repo.get("tagged_manifest") is not None:
                (state / f"tagged_ref_{name}.txt").write_text("e" * 40 + "\n")
                (state / f"tagged_sha256_{name}.txt").write_text("f" * 64 + "\n")
                (state / f"tagged_name_{name}.txt").write_text(repo.get("tagged_name", "v0.0.0") + "\n")
                (state / f"tagged_manifest_{name}.json").write_text(json.dumps(repo["tagged_manifest"]))
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps({"admit": names, "pending": [], "retired": []}))
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = {
            "PATH": "/usr/bin:/bin",
            "PHLIX_STATE_DIR": str(state),
            "PHLIX_SKIP_FETCH": "1",
            "PHLIX_DISCOVERY_JSON": json.dumps(names),
            "PHLIX_ADMISSION_ALLOWLIST": str(allow),
            "GITHUB_WORKSPACE": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "gh_output"),
            "GITHUB_STEP_SUMMARY": str(summary),
        }
        r = subprocess.run([php, str(script)], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f"updater sim failed (exit {r.returncode}): {r.stderr}\n{r.stdout}"
        entries = json.loads((tmp_path / "plugins.json").read_text())["plugins"]
        return (entries, r.stdout) if return_log else entries

    @staticmethod
    def _summary_sim_entry(name, version, extra=None, dev=False):
        entry = {
            "name": name, "title": "Sim Plugin", "type": "metadata-provider",
            "repo": f"https://github.com/detain/{name}",
            "ref": "a" * 40 if dev else "c" * 40,
            "artifactSha256": "0" * 64 if dev else "d" * 64,
            "version": version, "minServerVersion": "1.0.0",
            "verified": False, "deprecated": False, "yanked": False,
            "author": "detain", "tags": ["sim"],
        }
        if dev:
            entry["channel"] = "dev"
        if extra:
            entry.update(extra)
        return entry

    def test_roll_forward_preserves_handauthored_summary(self, update_wf, tmp_path):
        """(phlix-plugins-020 — S-registry-18) The carry whitelist is the only thing
        standing between a routine version bump and a silently blanked catalog card:
        a hand-authored release summary must survive the roll-forward 1.0.0 ->
        1.1.0, and it must WIN over a different summary the new tag's manifest
        carries (curated catalog text beats upstream wording — same law as title).
        Strip the carryField('summary') call from the mint branch and the rolled
        entry loses the key, reddening this test."""
        name = "phlix-plugin-rollsim"
        catalog = {"schemaVersion": 2, "name": "Sim Catalog", "plugins": [
            self._summary_sim_entry(name, "1.0.0", extra={"summary": "HAND-AUTHORED one-liner."}),
        ]}
        tagged = {
            "name": name, "type": "metadata-provider", "version": "1.1.0",
            "phlix_min_server_version": "1.0.0",
            "summary": "UPSTREAM WORDING THAT MUST LOSE.",
        }
        out = self._run_summary_sim(update_wf, tmp_path,
                                    [{"name": name, "tagged_manifest": tagged, "tagged_name": "v1.1.0"}],
                                    catalog)
        releases = [p for p in out if p["name"] == name and p["version"] != "dev"]
        assert len(releases) == 1, f"roll-forward must leave exactly one release entry: {releases}"
        entry = releases[0]
        assert entry["version"] == "1.1.0", f"entry did not roll forward: {entry}"
        assert entry.get("summary") == "HAND-AUTHORED one-liner.", \
            f"hand-authored summary lost or clobbered on roll-forward: {entry}"
        assert "UPSTREAM WORDING" not in json.dumps(out), \
            "upstream manifest summary must never override a curated catalog summary"

    def test_first_release_mints_summary_from_manifest(self, update_wf, tmp_path):
        """(phlix-plugins-020 — S-registry-18) Mint path: a plugin whose FIRST-ever
        release entry appears has no curated text to carry, so the one-liner falls
        out of the tagged manifest when upstream carries a sane one. A manifest
        summary that is not a single reasonable line is DROPPED, never truncated —
        the untrusted-boundary posture the logSafe family encodes for prose."""
        good, junk = "phlix-plugin-mintgood", "phlix-plugin-mintjunk"
        catalog = {"schemaVersion": 2, "name": "Sim Catalog", "plugins": [
            self._summary_sim_entry(good, "dev", dev=True),
            self._summary_sim_entry(junk, "dev", dev=True),
        ]}
        good_manifest = {
            "name": good, "type": "metadata-provider", "version": "1.2.3",
            "phlix_min_server_version": "1.0.0", "summary": "Minted from upstream.",
        }
        junk_manifest = {
            "name": junk, "type": "metadata-provider", "version": "1.2.3",
            "phlix_min_server_version": "1.0.0",
            "summary": ("x" * 300 + "\nmulti-line junk must never reach a card"),
        }
        out = self._run_summary_sim(
            update_wf, tmp_path,
            [
                {"name": good, "tagged_manifest": good_manifest, "tagged_name": "v1.2.3"},
                {"name": junk, "tagged_manifest": junk_manifest, "tagged_name": "v1.2.3"},
            ],
            catalog,
        )
        for name in (good, junk):
            releases = [p for p in out if p["name"] == name and p["version"] != "dev"]
            assert len(releases) == 1, f"{name}: expected one minted release entry: {releases}"
            assert releases[0]["version"] == "1.2.3", f"{name}: {releases[0]}"
        minted = [p for p in out if p["name"] == good and p["version"] != "dev"][0]
        assert minted.get("summary") == "Minted from upstream.", \
            f"manifest summary did not mint into the release entry: {minted}"
        # Append order = curated-entry key order: a future bot rewrite carrying the
        # value lands it in the same slot (byte stability, idempotency law).
        keys = list(minted.keys())
        assert keys.index("summary") > keys.index("tags"), f"summary must land after tags: {keys}"
        blanked = [p for p in out if p["name"] == junk and p["version"] != "dev"][0]
        assert "summary" not in blanked, \
            f"junk manifest summary must be dropped, not minted or truncated: {blanked}"

    def test_stale_pin_block_never_gates(self, updater_php):
        """(CAT-4) Static half of the warning-only law: the surfacing block between
        its header comment and the final sort contains no exit and never flips
        $changed — a future edit turning the signal into a gate reddens here
        even where php is unavailable."""
        i = updater_php.index("// Stale-pin surfacing (review CAT-4)")
        j = updater_php.index("usort($plugins['plugins']", i)
        # Code only: comment prose may (and does) name $changed / exit.
        block = "\n".join(ln for ln in updater_php[i:j].splitlines() if not self._is_comment(ln))
        assert "::warning::stale-pin repos: " in block
        assert "## Stale pins" in block and "GITHUB_STEP_SUMMARY" in block
        assert "exit(" not in block and "exit 1" not in block and "die(" not in block and "throw " not in block, "stale-pin surfacing must never exit"
        assert "$changed" not in block, "stale-pin surfacing must not touch the write decision"

    def test_fetch_census_constants_track_the_live_caps(self, update_wf, updater_php):
        """(CAT-9) The census reports against FETCH_MAX_TIME_S / JOB_TIMEOUT_S;
        they must mirror the pinned curl --max-time literal (the updater
        script) and the job's timeout-minutes (YAML), and the derivation
        comment must sit at the cap. Neither cap is changed here — a drift on
        either side reddens."""
        max_time = re.search(r"shell_exec\('curl -fsSL --max-time (\d+) ", updater_php)
        assert max_time, "fetchTargetTarball curl line lost its --max-time literal"
        timeout = re.findall(r"^    timeout-minutes:\s*(\d+)\s*$", update_wf, re.M)
        assert len(timeout) == 1, f"expected one job timeout-minutes, got {timeout}"
        assert f"const FETCH_MAX_TIME_S = {max_time.group(1)};" in updater_php
        assert f"const JOB_TIMEOUT_S = {int(timeout[0]) * 60};" in updater_php
        # the derivation comment is the YAML job-header prose beside the cap
        assert "Fetch-budget derivation (review CAT-9)" in update_wf
        i = update_wf.index("Fetch-budget derivation (review CAT-9)")
        assert update_wf.index("timeout-minutes:", i) - i < 2000, "derivation must sit at the job cap"

    def test_fetch_census_block_never_gates(self, updater_php):
        """(CAT-9) The job-end census is log-only: it records every archive fetch
        (fetchCensus() call right after the curl line) and the surfacing block
        between its header and the final sort neither exits nor flips $changed."""
        i_curl = updater_php.index("shell_exec('curl -fsSL --max-time ")
        i_note = updater_php.index("fetchCensus(microtime(true) - $fetchStart, $curlExit);", i_curl)
        assert i_note < updater_php.index("if ($curlExit !== '0')", i_curl), \
            "census must count the fetch BEFORE the fail-closed early returns"
        i = updater_php.index("function emitFetchCensus(): void")
        j = updater_php.index("function skipFetch(): bool", i)
        block = "\n".join(ln for ln in updater_php[i:j].splitlines() if not self._is_comment(ln))
        assert "'fetch census: '" in block and "## Fetch census" in block
        assert "exit(" not in block and "exit 1" not in block and "die(" not in block and "throw " not in block
        assert "$changed" not in block
        # job-end call site: its surrounding block (up to the final sort) is gate-free too
        k = updater_php.index("emitFetchCensus();\n", updater_php.index("// Fetch census (review CAT-9): the per-fetch cap"))
        tail = "\n".join(ln for ln in updater_php[k:updater_php.index("usort($plugins['plugins']", k)].splitlines()
                         if not self._is_comment(ln))
        assert "exit(" not in tail and "$changed" not in tail
        # CAT-S6: the all-skipped red path must emit the census BEFORE its exit(1)
        # (S-registry-01 deliberate rotation: the guard is now queued-aware — it
        # reddens only when nothing reached state AND nothing new was queued)
        guard = updater_php.index("if (count($state) === 0 && count($queued) === 0) {")
        e = updater_php.index("exit(1);", guard)
        assert "emitFetchCensus();" in updater_php[guard:e], "all-skipped exit(1) path lost its census"

    def test_fetch_census_counts_samples_and_exit_28_timeouts(self, update_wf, tmp_path):
        """(CAT-S6) Drive the real fetchCensus() with (seconds, curl exit) samples:
        count, total, slowest, and ONLY exit '28' counted as a timeout. Deleting the
        timeout counter (or the slowest tracking) reddens here."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover
            pytest.skip("php binary unavailable in this venue")
        src = self._extract_updater_php(update_wf)
        i = src.index("function fetchCensus(")
        j = src.index("function emitFetchCensus(", i)
        func = src[i:j]
        func = func[:func.rindex("}") + 1]  # drop the emitter's leading comment
        harness = tmp_path / "census.php"
        harness.write_text(
            "<?php\n" + func + "\n"
            "echo json_encode(fetchCensus()), \"\\n\";\n"
            "foreach ([[1.5, '0'], [30.25, '28'], [7.0, '22'], [120.0, '28'], [0.5, '']] as [$s, $x]) { fetchCensus($s, $x); }\n"
            "echo json_encode(fetchCensus()), \"\\n\";\n"
        )
        r = subprocess.run([php, str(harness)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        before, after = (json.loads(x) for x in r.stdout.strip().splitlines())
        assert before == {"fetches": 0, "seconds": 0, "slowest": 0, "timeouts": 0}
        assert after["fetches"] == 5
        assert after["timeouts"] == 2, "exactly the two exit-28 samples are timeouts"
        assert after["slowest"] == 120.0
        assert abs(after["seconds"] - 159.25) < 1e-9

    def test_all_skipped_red_run_still_prints_the_census(self, update_wf, tmp_path):
        """(CAT-S6) The 'all discovered repos skipped/failed' path exits 1, yet must
        print the census line and summary section first."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover
            pytest.skip("php binary unavailable in this venue")
        script = self._stage_updater_copy(update_wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": []}))
        allow = tmp_path / "allowlist.json"
        # S-registry-01: the lone discovered name is admitted, so the red path is
        # the all-skipped one under test, not the admission partition.
        allow.write_text(json.dumps({"admit": ["phlix-plugin-no-fixture"], "pending": [], "retired": []}))
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = {
            "PATH": "/usr/bin:/bin",
            "PHLIX_STATE_DIR": str(state),
            "PHLIX_SKIP_FETCH": "1",
            "PHLIX_DISCOVERY_JSON": json.dumps(["phlix-plugin-no-fixture"]),
            "PHLIX_ADMISSION_ALLOWLIST": str(allow),
            "GITHUB_WORKSPACE": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "gh_output"),
            "GITHUB_STEP_SUMMARY": str(summary),
        }
        r = subprocess.run([php, str(script)], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 1, f"all-skipped must stay a red run: {r.stderr}\n{r.stdout}"
        assert "all discovered repos were skipped or failed" in r.stderr
        assert any(ln.startswith("fetch census: ") for ln in r.stdout.splitlines()), r.stdout
        assert "\n## Fetch census\n" in summary.read_text()

    def test_pin_drift_step_keeps_the_cat3_fix(self, validate_wf, tmp_path):
        """(CAT-S3) Pin the CAT-3 fix: the pin-drift run body has `set -u -o pipefail`,
        no curl-fed `| sha256sum` pipeline, and keeps the fetchfail exit-1 branch.
        Then run the extracted step with a fake curl: a failing curl must be reported
        as FETCH-FAIL (never as DRIFT) and exit 1."""
        marker = "      - name: Verify each entry's artifactSha256 matches its pinned tarball\n        run: |\n"
        i = validate_wf.index(marker) + len(marker)
        end = validate_wf.index("\n\n  manifest:", i)
        body = "\n".join(ln[10:] if ln.startswith(" " * 10) else ln for ln in validate_wf[i:end].splitlines()) + "\n"
        code = "\n".join(ln for ln in body.splitlines() if not self._is_comment(ln))
        assert "set -u -o pipefail" in code
        for ln in code.splitlines():
            assert not ("curl" in ln and "sha256sum" in ln), f"curl-fed sha256sum pipeline: {ln}"
            assert not (ln.lstrip().startswith("|") and "sha256sum" in ln), ln
        assert "curl -fsSL" in code and "|| rc=$?" in code
        assert 'if [ "${fetchfail}" -ne 0 ]; then' in code
        assert 'if [ "${drift}" -ne 0 ] || [ "${fetchfail}" -ne 0 ]; then\n  exit 1\n' in code
        if shutil.which("bash") is None or shutil.which("jq") is None:  # pragma: no cover
            pytest.skip("bash/jq unavailable in this venue")
        bindir = tmp_path / "bin"
        bindir.mkdir()
        fake = bindir / "curl"
        fake.write_text("#!/bin/sh\nexit 28\n")
        fake.chmod(0o755)
        work = tmp_path / "work"
        work.mkdir()
        (work / "plugins.json").write_text(json.dumps({"plugins": [
            {"name": "p", "repo": "https://github.com/detain/phlix-plugin-x", "ref": "a" * 40, "artifactSha256": "0" * 64}
        ]}))
        (tmp_path / "step.sh").write_text(body)
        env = {"PATH": f"{bindir}:/usr/bin:/bin", "HOME": str(tmp_path)}
        r = subprocess.run(["bash", str(tmp_path / "step.sh")], cwd=work, env=env,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 1, f"{r.stderr}\n{r.stdout}"
        assert "FETCH-FAIL (TRANSIENT, not drift): curl exit 28" in r.stdout
        assert "DRIFT:" not in r.stdout and "e3b0c442" not in r.stdout
        assert "Transient fetch failure(s)" in r.stdout

    def _pin_drift_step_body(self, validate_wf):
        """Extract the pin-drift job's re-hash step body, dedented — the same
        marker-slicer idiom as test_pin_drift_step_keeps_the_cat3_fix (S-012
        verdict-class tests run it under a synthetic PR event)."""
        marker = "      - name: Verify each entry's artifactSha256 matches its pinned tarball\n        run: |\n"
        i = validate_wf.index(marker) + len(marker)
        end = validate_wf.index("\n\n  manifest:", i)
        return "\n".join(ln[10:] if ln.startswith(" " * 10) else ln for ln in validate_wf[i:end].splitlines()) + "\n"

    @staticmethod
    def _drift_entry(name, version, ref, sha):
        return {"name": name, "version": version,
                "repo": f"https://github.com/detain/phlix-plugin-{name}",
                "ref": ref, "artifactSha256": sha}

    def _run_pin_drift_step(self, validate_wf, tmp_path, *, head, base,
                            curl_rc=0, event="pull_request",
                            base_sha="b" * 40, git_fetch_rc=0, sub="run"):
        """Execute the extracted pin-drift step (S-plugins-012 verdict classes)
        in a sandbox. `head`/`base` are the plugin lists of the PR-head and
        PR-base plugins.json; curl_rc=0 serves a REAL intact-gzip tarball whose
        digest matches no pin (DRIFT), non-zero simulates the fetch failure.
        Fake git stands in for the attribution fetch/show so base-vs-head runs
        without a repo; base_sha=None withholds the event-JSON field (the
        fail-loud arm). Returns the CompletedProcess."""
        if (shutil.which("bash") is None or shutil.which("jq") is None
                or shutil.which("comm") is None):  # pragma: no cover
            pytest.skip("bash/jq/comm unavailable in this venue")
        root = tmp_path / sub
        root.mkdir()
        body = self._pin_drift_step_body(validate_wf)
        bindir = root / "bin"
        bindir.mkdir()
        import gzip as _gz
        payload = root / "payload.tar.gz"
        payload.write_bytes(_gz.compress(b"not the pinned bytes\n"))
        curl = bindir / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            'if [ "${FAKE_CURL_RC:-0}" -ne 0 ]; then exit "$FAKE_CURL_RC"; fi\n'
            'out=""\nprev=""\n'
            'for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done\n'
            '[ -n "$out" ] && cp "$FAKE_TARBALL" "$out"\n'
        )
        curl.chmod(0o755)
        git = bindir / "git"
        git.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "fetch" ]; then exit "${FAKE_GIT_FETCH_RC:-0}"; fi\n'
            'if [ "$1" = "show" ]; then cat "${FAKE_BASE_PLUGINS:-/dev/null}"; exit 0; fi\n'
            'exit 0\n'
        )
        git.chmod(0o755)
        work = root / "work"
        work.mkdir()
        (work / "plugins.json").write_text(json.dumps({"plugins": head}))
        base_file = root / "base-plugins.json"
        base_file.write_text(json.dumps({"plugins": base}))
        event_file = root / "event.json"
        pr = {} if base_sha is None else {"base": {"sha": base_sha}}
        event_file.write_text(json.dumps({"pull_request": pr}))
        (root / "step.sh").write_text(body)
        env = {"PATH": f"{bindir}:/usr/bin:/bin", "HOME": str(root),
               "FAKE_TARBALL": str(payload), "FAKE_CURL_RC": str(curl_rc),
               "FAKE_GIT_FETCH_RC": str(git_fetch_rc),
               "FAKE_BASE_PLUGINS": str(base_file),
               "GITHUB_EVENT_NAME": event,
               "GITHUB_EVENT_PATH": str(event_file)}
        return subprocess.run(["bash", str(root / "step.sh")], cwd=work, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_pin_drift_step_pr_attributable_drift_blocks(self, validate_wf, tmp_path):
        """(S-plugins-012, finding plugins-018) DRIFT on a row the PR itself
        changed (base-vs-head) forces exit 1 from the STEP SCRIPT — the
        blocking verdict no longer waits for the push. A second row that
        drifted without being touched by the PR is NOT attributable (its
        DRIFT line prints, but never the PR-ATTRIBUTABLE marker)."""
        drifted = self._drift_entry("p", "1.0.0", "a" * 40, "0" * 64)
        untouched = self._drift_entry("q", "2.0.0", "c" * 40, "1" * 64)
        base_untouched = dict(untouched)
        r = self._run_pin_drift_step(
            validate_wf, tmp_path,
            head=[drifted, untouched],
            base=[self._drift_entry("p", "1.0.0", "d" * 40, "0" * 64), base_untouched],
            sub="attrib")
        assert r.returncode == 1, f"PR-attributable drift must exit 1 from the script:\n{r.stdout}"
        assert "PR-ATTRIBUTABLE: p (1.0.0)" in r.stdout
        assert "PR-attributable pin drift" in r.stdout
        assert "DRIFT: expected" in r.stdout  # both rows were still visited
        assert "PR-ATTRIBUTABLE: q" not in r.stdout

    def test_pin_drift_step_fetch_fail_advisory_on_pr_push_blocking(self, validate_wf, tmp_path):
        """(S-plugins-012 + M-05 preserved) FETCH-FAIL — a tag the PR cannot
        fix — stays ADVISORY on pull_request events (exit 0, ::warning::) while
        the identical venue on push stays BLOCKING (exit 1)."""
        entry = self._drift_entry("p", "1.0.0", "a" * 40, "0" * 64)
        r = self._run_pin_drift_step(validate_wf, tmp_path, head=[entry],
                                     base=[entry], curl_rc=28, sub="prfail")
        assert r.returncode == 0, f"FETCH-FAIL must stay advisory on PRs:\n{r.stdout}\n{r.stderr}"
        assert "FETCH-FAIL (TRANSIENT, not drift): curl exit 28" in r.stdout
        assert "::warning::Transient fetch failure(s)" in r.stdout
        assert "PR verdict: no PR-attributable drift" in r.stdout
        r2 = self._run_pin_drift_step(validate_wf, tmp_path, head=[entry],
                                      base=[entry], curl_rc=28, event="push", sub="pushfail")
        assert r2.returncode == 1, "FETCH-FAIL must stay blocking on push (M-05)"
        assert "Transient fetch failure(s)" in r2.stdout

    def test_pin_drift_step_unattributed_drift_advisory_on_pr(self, validate_wf, tmp_path):
        """(S-plugins-012) DRIFT on rows the PR never touched (head == base) is
        advisory on PR events: exit 0 with the named warning — the PR is not
        blamed for the trunk's pin state; the push gate still blocks it."""
        entry = self._drift_entry("p", "1.0.0", "a" * 40, "0" * 64)
        r = self._run_pin_drift_step(validate_wf, tmp_path, head=[entry],
                                     base=[entry], sub="unattr")
        assert r.returncode == 0, f"unattributed drift must stay advisory on PRs:\n{r.stdout}"
        assert "DRIFT: expected" in r.stdout
        assert "PR-ATTRIBUTABLE" not in r.stdout
        assert "::warning::Pin drift on row(s) this PR did not change" in r.stdout

    def test_pin_drift_step_attribution_failure_is_loud(self, validate_wf, tmp_path):
        """(S-plugins-012, M-03 lineage) An unattributable PR never launders
        into an advisory pass: a missing base sha in the event JSON, and a
        failed attribution fetch, both exit 1 with a named error."""
        entry = self._drift_entry("p", "1.0.0", "a" * 40, "0" * 64)
        r = self._run_pin_drift_step(validate_wf, tmp_path, head=[entry],
                                     base=[entry], base_sha=None, sub="nosha")
        assert r.returncode == 1, f"missing base sha must fail loud:\n{r.stdout}"
        assert "cannot read the PR base sha" in r.stderr
        r2 = self._run_pin_drift_step(validate_wf, tmp_path, head=[entry],
                                      base=[entry], git_fetch_rc=128, sub="nofetch")
        assert r2.returncode == 1, f"failed attribution fetch must fail loud:\n{r2.stdout}"
        assert "cannot fetch PR base" in r2.stderr

    def test_pin_drift_step_verdict_class_contract(self, validate_wf):
        """(S-plugins-012) Static mirror of the verdict-class idiom in the
        extracted step code (a comment mention cannot stand in): the event
        defaults to push, PR attribution runs off the event JSON's base sha,
        the row match is an exact fixed-string grep on (name, version), the
        pr_drift exit-1 arm precedes the advisory warnings, and the push
        block's combined drift||fetchfail exit stays intact (CAT-3 lineage)."""
        body = self._pin_drift_step_body(validate_wf)
        code = "\n".join(ln for ln in body.splitlines() if not self._is_comment(ln))
        assert 'event="${GITHUB_EVENT_NAME:-push}"' in code
        assert "GITHUB_EVENT_PATH" in code
        assert 'grep -Fxq "${name}"$\'\\t\'"${version}"' in code
        assert ('  if [ "${pr_drift}" -ne 0 ]; then\n'
                '    echo "PR-attributable pin drift — rows this PR changed do not hash '
                'to their recorded digests. Blocking."\n'
                '    exit 1\n'
                '  fi\n') in code, (
            "the pr_drift blocking arm lost its message-then-exit shape"
        )
        assert code.index('if [ "${pr_drift}" -ne 0 ]; then') < code.index("::warning::Transient fetch failure(s)")
        assert "::warning::Pin drift on row(s) this PR did not change" in code
        assert 'if [ "${drift}" -ne 0 ] || [ "${fetchfail}" -ne 0 ]; then\n  exit 1\n' in code

    def _manifest_contract_step(self, validate_wf):
        """Extract the manifest job's download/extract step body, dedented. The
        manifest job is the file's last job, so the step runs to EOF; cut at a
        following job key (two-space indent after a blank line) if one is ever
        added after it."""
        marker = "      - name: Validate every pinned plugin's plugin.json against the manifest schema\n        run: |\n"
        i = validate_wf.index(marker) + len(marker)
        tail = validate_wf[i:]
        m = re.search(r"\n\n {2}\S", tail)
        src = tail[:m.start() + 1] if m else tail
        return "\n".join(ln[10:] if ln.startswith(" " * 10) else ln for ln in src.splitlines()) + "\n"

    def _run_manifest_contract_step(self, validate_wf, tmp_path, curl_rc=0):
        """Execute the extracted step in a sandbox: fake curl serves a REAL gz
        tarball (top-level dir, so --strip-components=1 yields work/plugin.json)
        or exits curl_rc without writing; fake npx stands in for ajv. jq/tar/mktemp
        are the real binaries."""
        if shutil.which("bash") is None or shutil.which("jq") is None or shutil.which("tar") is None:  # pragma: no cover
            pytest.skip("bash/jq/tar unavailable in this venue")
        body = self._manifest_contract_step(validate_wf)
        bindir = tmp_path / "bin"
        bindir.mkdir()
        curl = bindir / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            'if [ "${FAKE_CURL_RC:-0}" -ne 0 ]; then exit "$FAKE_CURL_RC"; fi\n'
            'out=""\nprev=""\n'
            'for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done\n'
            '[ -n "$out" ] && cp "$FAKE_TARBALL" "$out"\n'
        )
        curl.chmod(0o755)
        npx = bindir / "npx"
        npx.write_text("#!/bin/sh\necho 'fake ajv: manifest contract satisfied'\nexit 0\n")
        npx.chmod(0o755)
        staging = tmp_path / "staging" / "phlix-plugin-x"
        staging.mkdir(parents=True)
        (staging / "plugin.json").write_text(json.dumps({"name": "phlix-plugin-x"}))
        archive = tmp_path / "payload.tar.gz"
        subprocess.run(["tar", "-czf", str(archive), "-C", str(tmp_path / "staging"), "phlix-plugin-x"],
                       check=True, timeout=60)
        work = tmp_path / "work"
        work.mkdir()
        (work / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": [
            {"name": "p", "repo": "https://github.com/detain/phlix-plugin-x", "ref": "v1.0.0"}
        ]}))
        (tmp_path / "step.sh").write_text(body)
        env = {"PATH": f"{bindir}:/usr/bin:/bin", "HOME": str(tmp_path),
               "FAKE_TARBALL": str(archive), "FAKE_CURL_RC": str(curl_rc)}
        return subprocess.run(["bash", str(tmp_path / "step.sh")], cwd=work, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_manifest_contract_step_pins_the_rc_capture_idiom(self, validate_wf):
        """(review phlix-plugins-016) Static contract for the manifest gate's
        download/extract step: the step runs under pipefail, fetches to a temp
        file with an INDEPENDENT curl-exit capture, extracts via `tar -xz -f` —
        and never pipes curl into tar (there the pipeline status is tar's, so a
        dead download could pass silently or misreport as a missing plugin.json)."""
        body = self._manifest_contract_step(validate_wf)
        code = "\n".join(ln for ln in body.splitlines() if not self._is_comment(ln))
        assert "set -u -o pipefail" in code
        for ln in code.splitlines():
            if "set -u" in ln:
                assert "pipefail" in ln, f"manifest step shell without pipefail: {ln.strip()}"
            assert not ("curl" in ln and "tar " in ln), f"curl-fed tar pipeline: {ln.strip()}"
            assert not (ln.lstrip().startswith("|") and "tar" in ln), f"tar pipeline continuation line: {ln.strip()}"
        assert "curl -fsSL" in code and "|| rc=$?" in code
        assert 'tarball="$(mktemp)"' in code and "trap 'rm -f \"${tarball}\"' EXIT" in code
        assert 'tar -xz -f "${tarball}"' in code
        assert 'if [ "${rc}" -ne 0 ]; then' in code
        assert "could not download" in code

    def test_manifest_contract_step_validates_a_pinned_entry(self, validate_wf, tmp_path):
        """Executable mirror, green leg: curl hands over the real tarball and the
        npx/ajv stub accepts — the step must visit the single pinned entry and
        exit 0 with the full-coverage summary (guards included)."""
        r = self._run_manifest_contract_step(validate_wf, tmp_path)
        assert r.returncode == 0, f"{r.stderr}\n{r.stdout}"
        assert "fake ajv: manifest contract satisfied" in r.stdout
        assert "OK: p manifest is valid" in r.stdout
        assert "All 1 pinned plugin manifests satisfy the manifest schema." in r.stdout

    def test_manifest_contract_step_names_the_curl_failure_not_a_missing_manifest(self, validate_wf, tmp_path):
        """Executable mirror, the phlix-plugins-016 tooth: curl exits 28 and writes
        nothing. The step must blame the download with curl's own exit code and
        red the run — the old curl|tar form fed that case to tar's status and
        mis-reported a missing plugin.json instead."""
        r = self._run_manifest_contract_step(validate_wf, tmp_path, curl_rc=28)
        assert r.returncode == 1, f"{r.stderr}\n{r.stdout}"
        assert "could not download" in r.stdout and "curl exit 28" in r.stdout
        assert "has no plugin.json" not in r.stdout
        assert "OK:" not in r.stdout and "INVALID:" not in r.stdout
        assert "Refusing to pin." in r.stdout

    def test_manifest_contract_step_refuses_vacuous_or_unparseable_input(self, validate_wf, tmp_path):
        """Executable mirror of the input guards the blocking promise rests on:
        a zero-entry catalog refuses the vacuous pass, and unparseable
        plugins.json exits 1 with the 'cannot assert anything' error."""
        if shutil.which("bash") is None or shutil.which("jq") is None:  # pragma: no cover
            pytest.skip("bash/jq unavailable in this venue")
        (tmp_path / "step.sh").write_text(self._manifest_contract_step(validate_wf))
        work = tmp_path / "work"
        work.mkdir()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
        (work / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": []}))
        r = subprocess.run(["bash", str(tmp_path / "step.sh")], cwd=work, env=env,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 1, f"{r.stderr}\n{r.stdout}"
        assert "refusing vacuous manifest pass" in r.stderr
        (work / "plugins.json").write_text("{ not json")
        r = subprocess.run(["bash", str(tmp_path / "step.sh")], cwd=work, env=env,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 1, f"{r.stderr}\n{r.stdout}"
        assert "missing or unparseable" in r.stderr

    def test_fetch_census_line_on_a_sim_run(self, update_wf, plugins, tmp_path):
        """(CAT-9) End-to-end through the sim seam: the census line and its step
        summary section are emitted on a green run (zero fetches in sim mode)."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover - ubuntu runners ship php; the updater itself requires it
            pytest.skip("php binary unavailable in this venue")
        name = "phlix-plugin-anidb"
        assert name in {p["name"] for p in plugins}, f"fixture name {name} drifted from the live catalog"
        script = self._stage_updater_copy(update_wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": plugins}))
        (state / f"ref_{name}.txt").write_text("a" * 40 + "\n")
        (state / f"sha256_{name}.txt").write_text("0" * 64 + "\n")
        (state / f"topics_{name}.json").write_text('["anime"]\n')
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps({"admit": [name], "pending": [], "retired": []}))
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = {
            "PATH": "/usr/bin:/bin",
            "PHLIX_STATE_DIR": str(state),
            "PHLIX_SKIP_FETCH": "1",
            "PHLIX_DISCOVERY_JSON": json.dumps([name]),
            "PHLIX_ADMISSION_ALLOWLIST": str(allow),
            "GITHUB_WORKSPACE": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "gh_output"),
            "GITHUB_STEP_SUMMARY": str(summary),
        }
        r = subprocess.run([php, str(script)], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f"census must never fail the job (exit {r.returncode}): {r.stderr}\n{r.stdout}"
        census = [ln for ln in r.stdout.splitlines() if ln.startswith("fetch census: ")]
        assert len(census) == 1, f"expected one census line, got: {r.stdout}"
        assert census[0].startswith("fetch census: 0 archive fetch(es), 0.0s total wall"), census[0]
        assert "0 x 120s = 0s vs 1800s job budget" in census[0], census[0]
        assert "[sim: PHLIX_SKIP_FETCH" in census[0] and census[0].endswith("(CAT-9)"), census[0]
        assert "\n## Fetch census\n" in summary.read_text()

    _TAG_CURRENCY_MARKER = (
        "      - name: Tag currency \u2014 master vs latest published release tag\n"
        "        run: |\n"
    )

    def _tag_currency_step(self, validate_wf):
        """Extract the schema job's tag-currency step body, dedented (review
        phlix-plugins-023, leg 5). The step is the schema job's last step, so it
        runs to the pytest job header; same slice idiom as the pin-drift test."""
        i = validate_wf.index(self._TAG_CURRENCY_MARKER) + len(self._TAG_CURRENCY_MARKER)
        end = validate_wf.index("\n\n  pytest:", i)
        return "\n".join(ln[10:] if ln.startswith(" " * 10) else ln
                         for ln in validate_wf[i:end].splitlines()) + "\n"

    def test_tag_currency_leg_is_disclosure_only_static_contract(self, validate_wf):
        """(review phlix-plugins-023) Contract for the tag-currency step: it rides
        the schema job (no `if:` — schedule events run it, which is the point:
        bot pushes never re-trigger CI), the schema-job checkout carries
        fetch-depth: 0 (load-bearing: the default shallow clone lacks the tag and
        the ancestry), the body holds the ls-remote -> triplet-filter -> sort -V ->
        rev-list arms with the 20-commit threshold, and the leg is DISCLOSURE-ONLY
        — no `exit 1` anywhere — and executes no Python (estate PHP-first CI law;
        the pytest mirror runs it locally, never the checksum/update fleet)."""
        assert validate_wf.count(self._TAG_CURRENCY_MARKER) == 1
        schema_slice = validate_wf[validate_wf.index("\n  schema:\n"):
                                   validate_wf.index("\n  pytest:")]
        assert self._TAG_CURRENCY_MARKER in schema_slice, "tag-currency step left the schema job"
        assert validate_wf.count("\n          fetch-depth: 0\n") == 1, \
            "fetch-depth: 0 must be schema-job-only (pin-drift/manifest keep cheap clones)"
        assert "fetch-depth: 0" in schema_slice
        body = self._tag_currency_step(validate_wf)
        code = "\n".join(ln for ln in body.splitlines() if not self._is_comment(ln))
        for arm in (
            "git ls-remote --tags origin",
            "sed 's#^refs/tags/##; s#\\^{}$##'",
            "grep -E '^v[0-9]+\\.[0-9]+\\.[0-9]+$'",
            "sort -V | tail -n 1",
            "git rev-parse -q --verify",
            "git rev-list --count",
            "DISCLOSE_AT=20",
            '"${ahead}" -ge "${DISCLOSE_AT}"',
            "::warning::Tag currency: master leads the latest published release tag",
            "is not published on origin",
            "TAG_CURRENCY_DISCLOSE=1",
        ):
            assert arm in code, f"tag-currency contract arm lost: {arm!r}"
        assert "exit 1" not in code, "tag currency is disclosure-only — a red arm is a regression"
        assert code.rstrip().endswith("exit 0"), "leg must terminate on an explicit exit 0"
        for ln in code.splitlines():
            assert "python" not in ln.lower(), f"Python executes in the CI leg: {ln.strip()}"

    def _run_tag_currency_fixture(self, validate_wf, tmp_path, ahead_total,
                                  local_only_tags=()):
        """Build a throwaway repo pair (bare origin + work clone) whose published
        tag set and ancestry match the scenario, run the extracted step body
        against it, and return the completed process."""
        git = shutil.which("git")
        if git is None or shutil.which("bash") is None:  # pragma: no cover
            pytest.skip("git/bash unavailable in this venue")
        git_dir = str(git).rsplit("/", 1)[0]
        origin = tmp_path / "origin.git"
        work = tmp_path / "work"

        # GitHub runners carry no usable git identity — pin the fixture identity
        # explicitly (same values the step-script env below already carries) or
        # the seed commit dies 128 "empty ident name" on a runner. Reviewers:
        # this widens no assertion; it makes the fixture hermetic like the step
        # it tests.
        identity = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        # plugins-030: the setup git calls run under the SAME hermetic env as
        # the step they seed (HOME=tmp, PATH=git+core utils, global gitconfig
        # off) — a developer's ambient commit.gpgsign / core.hooksPath must
        # neither fail setup here nor mint commits the step's stubs don't model.
        setup_env = {"PATH": f"{git_dir}:/usr/bin:/bin", "HOME": str(tmp_path),
                     "GIT_CONFIG_GLOBAL": "/dev/null", **identity}
        subprocess.run([git, "init", "--bare", str(origin)], check=True,
                       capture_output=True, env=setup_env)
        subprocess.run([git, "-c", "init.defaultBranch=master", "init", str(work)],
                       check=True, capture_output=True, env=setup_env)

        def git_work(*args):
            subprocess.run([git, "-C", str(work), *args], check=True,
                           capture_output=True, env=setup_env)

        (work / "plugins.json").write_text("{}")
        git_work("add", "plugins.json")
        git_work("commit", "-q", "-m", "seed")
        git_work("tag", "v2.4.0")
        for k in range(ahead_total):
            git_work("commit", "-q", "--allow-empty", "-m", f"c{k}")
        git_work("remote", "add", "origin", str(origin))
        git_work("push", "-q", "origin", "master")
        git_work("push", "-q", "origin", "v2.4.0")
        for tag in local_only_tags:
            git_work("tag", tag)
        script = tmp_path / "tag_currency_step.sh"
        script.write_text(self._tag_currency_step(validate_wf))
        env = {"PATH": f"{git_dir}:/usr/bin:/bin", "HOME": str(tmp_path), **identity}
        return subprocess.run(["bash", str(script)], cwd=work, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_tag_currency_discloses_when_master_leads_beyond_threshold(self, validate_wf, tmp_path):
        """Executable leg (scenario 1): 21 commits atop the published v2.4.0 must
        emit the ::warning:: naming the tag and the exact count, set the DISCLOSE
        marker, and STILL exit 0 — the leg observes, it never gates."""
        r = self._run_tag_currency_fixture(validate_wf, tmp_path, ahead_total=21)
        assert r.returncode == 0, f"disclosure leg turned red: {r.stderr}\n{r.stdout}"
        assert "::warning::Tag currency: master leads the latest published release tag " \
               "v2.4.0 by 21 commits" in r.stdout, r.stdout
        assert "TAG_CURRENCY_DISCLOSE=1" in r.stdout
        assert "OK:" not in r.stdout

    def test_tag_currency_names_local_tags_missing_from_origin(self, validate_wf, tmp_path):
        """Executable leg (scenario 2, the step's ls-remote-coverage arm): a tag
        cut locally but never pushed (v2.5.0 over an older published v2.4.0) is
        named in a warning, the below-threshold OK line still reports against the
        PUBLISHED set, and the leg exits 0."""
        r = self._run_tag_currency_fixture(validate_wf, tmp_path, ahead_total=2,
                                           local_only_tags=("v2.5.0",))
        assert r.returncode == 0, f"disclosure leg turned red: {r.stderr}\n{r.stdout}"
        assert "::warning::Tag currency: local tag v2.5.0 is not published on origin" in r.stdout
        assert "DISCLOSE: 1 local release tag(s) missing from origin's published set." in r.stdout
        assert "TAG_CURRENCY_DISCLOSE=1" in r.stdout
        assert "master leads the latest published release tag" not in r.stdout
        assert "OK: master leads the latest published tag v2.4.0 by 2 commit(s)" in r.stdout

    def test_release_tags_trigger_the_attestation_leg_set(self, validate_wf):
        """(review plugins-009 / S-plugins-007) The catalog release is a TAG and
        servers resolve the official catalog at that immutable ref — but the
        fleet never fired on tag pushes, so a tag cut atop bot-era master could
        ship bytes whose last schema/manifest attestation predated the
        intervening bot commits. Pin the landed shape structurally: exactly one
        real `tags: ['v*']` key under `on: push:` (anchored on the whole key
        line so comment vocabulary cannot stand in — the dispatch-trigger
        idiom), `branches: [master]` standing beside it, and the attestation
        leg set a tag push must run: the schema job's ajv + jq-gate legs and
        the blocking manifest job behind `needs: schema`, none of which may
        carry a job-level `if:` guard (a tag push IS a `push` event, but a
        guard could still exclude it — the leg set must be guard-free to
        attest at the cut). The tag-currency disclosure step stays riding the
        schema job unchanged: this leg added a trigger, not a blocking arm to
        the disclosure-only step plugins-023 pinned."""
        on_block = validate_wf[: validate_wf.index("\njobs:")]
        assert re.search(r"^ {2}push:\n(?:.*\n)*? {4}branches: \[master\]\n",
                         on_block, re.M), "the push trigger lost its master branch filter"
        tags_lines = [ln for ln in on_block.splitlines()
                      if re.match(r"^ {4}tags: \['v\*'\]$", ln)]
        assert len(tags_lines) == 1, (
            f"expected exactly one real tags: ['v*'] key under on: push:, found "
            f"{len(tags_lines)} — the v* release-tag attestation trigger is "
            "gone or duplicated (plugins-009)")
        schema_slice = self._job_slice(validate_wf, "schema")
        manifest_slice = self._job_slice(validate_wf, "manifest")
        assert schema_slice is not None, "schema job vanished from validate-catalog.yml"
        assert manifest_slice is not None, "manifest job vanished from validate-catalog.yml"
        for job, s in (("schema", schema_slice), ("manifest", manifest_slice)):
            assert "\n    if:" not in s, (
                f"the {job} job grew a job-level if: guard — a tag push could "
                "silently skip the release attestation leg (plugins-009)")
        schema_code = "\n".join(ln for ln in schema_slice.splitlines()
                                if not self._is_comment(ln))
        assert "ajv validate" in schema_code and "-s plugins.schema.json" in schema_code, \
            "the schema job's ajv leg left the tag-attested set"
        assert "jq -e -r -f scripts/catalog-gate.jq plugins.json" in schema_code, \
            "the schema job's jq-gate leg left the tag-attested set"
        manifest_code = "\n".join(ln for ln in manifest_slice.splitlines()
                                  if not self._is_comment(ln))
        assert "\n    needs: schema\n" in manifest_code, \
            "the manifest leg no longer runs behind schema validation"
        assert "-s manifest.schema.json" in manifest_code, \
            "the manifest leg's ajv invocation moved — the tag-attested set changed"
        assert self._TAG_CURRENCY_MARKER in schema_slice, \
            "the tag-currency disclosure step left the schema job"


class TestDispatchInitiatorGuard:
    """(plugins-020 — phlix-plugins::S-plugins-014) repository_dispatch type
    plugin-push is fireable by EVERY principal holding write access, and the
    run it starts rewrites the catalog trust root. The acceptance offered two
    arms: the dispatch leg names its caller (a guard step checks
    github.event.client_payload.initiator against a committed allowlist and
    refuses before any network step), or the trigger is dropped and the
    6-hourly cron stands alone. The landed arm is the DROP: review r1 proved
    none of the eight estate sender workflows posts client_payload.initiator,
    so the allowlist arm refused every live dispatch and silently killed the
    operator's re-pin channel. Exactly one of the two shapes may hold, and a
    live dispatch trigger WITHOUT the guard reddens here; the dropped arm must
    also leave no dead guard step and no orphan allowlist artifact behind. The
    cron and push triggers are pinned byte-unchanged beside it."""

    GUARD_MARKER = (
        "      - name: Gate dispatch initiator\n"
        "        if: github.event_name == 'repository_dispatch'\n"
        "        env:\n"
        "          DISPATCH_INITIATOR: ${{ github.event.client_payload.initiator }}\n"
        "        run: |\n"
    )
    ALLOWLIST_REL = "scripts/dispatch-initiators.json"

    @pytest.fixture
    def update_wf(self, repo_root):
        return (repo_root / ".github" / "workflows" / "update-checksums.yml").read_text()

    @staticmethod
    def _has_dispatch_trigger(update_wf):
        """The dispatch trigger is live iff `repository_dispatch:` is a real
        two-space key of the `on:` block — a comment mention cannot equal the
        bare key line."""
        on_block = update_wf[: update_wf.index("\njobs:")]
        return re.search(r"^ {2}repository_dispatch:", on_block, re.M) is not None

    def _guard_run_body(self, update_wf):
        """The guard step's shell body, dedented — the same idiom the admission
        family uses: extracted from the step itself, so a comment-sized
        substring elsewhere in the file cannot satisfy a byte-exact pin."""
        i = update_wf.index(self.GUARD_MARKER) + len(self.GUARD_MARKER)
        nxt = update_wf.find("\n      - name: ", i)
        end = nxt if nxt != -1 else len(update_wf)
        return "\n".join(ln[10:] if ln.startswith(" " * 10) else ln
                         for ln in update_wf[i:end].splitlines()) + "\n"

    def _stage_guard(self, repo_root, tmp_path, with_allowlist=True):
        """Stage the guard body as a script in a workspace mirror; the
        allowlist travels only when requested (the fail-closed leg needs its
        absence)."""
        if with_allowlist:
            dst = tmp_path / self.ALLOWLIST_REL
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo_root / self.ALLOWLIST_REL, dst)
        script = tmp_path / "guard_dispatch.sh"
        script.write_text(self._guard_run_body(
            (repo_root / ".github" / "workflows" / "update-checksums.yml").read_text()))
        return script

    def _run_guard(self, script, tmp_path, initiator):
        return subprocess.run(
            ["bash", str(script)], cwd=tmp_path,
            env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
                 "DISPATCH_INITIATOR": initiator},
            capture_output=True, text=True, timeout=60,
        )

    def test_dispatch_trigger_is_gated_or_dropped(self, update_wf):
        """The acceptance fork: a live dispatch trigger implies the initiator
        guard step, exactly once, byte-exact (its `if:` condition and its env
        expression read the client_payload initiator — those lines are part of
        the marker). No dispatch trigger at all implies no guard either — the
        cron-stands-alone path must not leave a dead step behind."""
        if self._has_dispatch_trigger(update_wf):
            assert update_wf.count(self.GUARD_MARKER) == 1, (
                "the plugin-push dispatch trigger is live but the initiator "
                "guard step is missing, bent, or duplicated (plugins-020)")
            assert self.ALLOWLIST_REL in update_wf, \
                "the guard must check against the committed allowlist path"
        else:
            assert self.GUARD_MARKER not in update_wf, \
                "dispatch trigger was dropped but its guard step survived"

    def test_dispatch_guard_sits_between_checkout_and_network(self, update_wf):
        """Ordering: the guard reads the allowlist FROM THE CHECKOUT, so it
        must run after `Checkout`, and it must refuse BEFORE every step that
        touches the network — a guard that runs after the sweep is decoration.
        Slice by step name so a reordering reddens with the real neighbours."""
        if not self._has_dispatch_trigger(update_wf):
            pytest.skip("dispatch trigger dropped — nothing to order")
        names = re.findall(r"^      - name: (.+)$", update_wf, re.M)
        i_guard = names.index("Gate dispatch initiator")
        assert names.index("Checkout") < i_guard, \
            "guard runs before the checkout — the allowlist file would not exist yet"
        for network in ("Verify php available", "Get plugins.json",
                        "Compute updated checksums"):
            assert i_guard < names.index(network), \
                f"guard no longer precedes the network step {network!r}"

    def test_dispatch_initiator_allowlist_shape(self, repo_root, update_wf):
        """The allowlist artifact travels WITH the guard arm and nowhere else.
        Live trigger: the committed allowlist parses as {initiators: [...]} —
        a non-empty, sorted, unique list of GitHub-login-shaped names, and it
        admits the repo owner — the same `detain` the fork-owner guard pins, so
        the operator's own manual dispatches keep working. Dropped trigger: no
        orphan artifact may survive — an allowlist that gates nothing is dead
        vocabulary a future reader would trust (the r1 fork-pin law, extended
        from the guard step to its data)."""
        path = repo_root / self.ALLOWLIST_REL
        if not self._has_dispatch_trigger(update_wf):
            assert not path.exists(), (
                "dispatch trigger was dropped but its allowlist artifact "
                "survived — nothing reads scripts/dispatch-initiators.json "
                "anymore (plugins-020 drop arm)")
            return
        data = json.loads(path.read_text())
        assert set(data) == {"initiators"}, f"allowlist keys drifted: {sorted(data)}"
        names = data["initiators"]
        assert isinstance(names, list) and names, ".initiators must be a non-empty list"
        login = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
        for n in names:
            assert isinstance(n, str) and login.fullmatch(n), f"malformed GitHub login: {n!r}"
        assert names == sorted(names), ".initiators must be sorted (review-diffable)"
        assert len(set(names)) == len(names), ".initiators carries duplicate entries"
        assert "detain" in names, "the owner login must stay on its own dispatch allowlist"

    @pytest.mark.parametrize(("initiator", "expect_refuse"), [
        ("detain", False),
        ("mallory", True),
        ("", True),
        ("detain; echo pwned", True),
    ])
    def test_guard_verdicts_executably(self, repo_root, tmp_path, update_wf,
                                       initiator, expect_refuse):
        """Teeth: run the REAL guard body under bash with the committed
        allowlist staged. The listed login passes quietly; an unlisted login,
        an absent (empty) initiator and a workflow-command-forging string all
        refuse with rc 1 and a ::error:: annotation carrying the REFUSE token
        — the fail-closed law is runtime behavior, not a string literal.
        Skipped on the drop arm: there is no guard body to execute (the fork
        pin above owns that shape)."""
        if not self._has_dispatch_trigger(update_wf):
            pytest.skip("dispatch trigger dropped — no guard body to execute")
        bash, jq = shutil.which("bash"), shutil.which("jq")
        if bash is None or jq is None:  # pragma: no cover - ubuntu runners ship both
            pytest.skip("bash/jq unavailable in this venue")
        r = self._run_guard(self._stage_guard(repo_root, tmp_path), tmp_path, initiator)
        if expect_refuse:
            assert r.returncode == 1, f"guard accepted {initiator!r}: {r.stdout!r}"
            assert "::error::REFUSE:" in r.stdout, r.stdout
        else:
            assert r.returncode == 0, f"guard refused its own allowlist: {r.stdout!r}"
            assert "is on the committed allowlist" in r.stdout, r.stdout

    def test_guard_is_blind_without_the_allowlist(self, repo_root, tmp_path, update_wf):
        """Fail-closed on the gate's own tooling: with scripts/dispatch-
        initiators.json absent from the workspace, the guard must refuse rather
        than wave the dispatch through — a missing allowlist is never read as
        'anyone may dispatch'. Skipped on the drop arm (no guard body)."""
        if not self._has_dispatch_trigger(update_wf):
            pytest.skip("dispatch trigger dropped — no guard body to execute")
        bash, jq = shutil.which("bash"), shutil.which("jq")
        if bash is None or jq is None:  # pragma: no cover - ubuntu runners ship both
            pytest.skip("bash/jq unavailable in this venue")
        script = self._stage_guard(repo_root, tmp_path, with_allowlist=False)
        r = self._run_guard(script, tmp_path, "detain")
        assert r.returncode == 1, f"guard sailed past a missing allowlist: {r.stdout!r}"
        assert "::error::REFUSE:" in r.stdout, r.stdout

    def test_cron_and_push_triggers_byte_unchanged(self, update_wf):
        """The acceptance clause that only the dispatch leg moved: the 6-hourly
        cron and the master-only push trigger keep their exact original bytes,
        and — while the trigger stands — so does the dispatch key's `types`
        list. Regexes anchor on whole key lines so a comment mention cannot
        stand in for a real trigger."""
        assert update_wf.count("- cron: '0 */6 * * *'") == 1, \
            "the updater's 6-hourly cron literal moved"
        assert re.search(r"^ {2}push:\n(?:.*\n)*? {4}branches: \[master\]\n",
                         update_wf, re.M), "the master-only push trigger moved"
        if self._has_dispatch_trigger(update_wf):
            assert re.search(r"^ {2}repository_dispatch:\n {4}types: \[plugin-push\]\n",
                             update_wf, re.M), \
                "the dispatch trigger's types list moved"


class TestDistributedArtifactTicketBan:
    """(phlix-plugins-021 — review plugins-catalog) The distributed artifacts —
    README.md, plugins.schema.json and plugins.json are what every catalog
    consumer (and mirror/search engine) actually fetches — must never carry the
    estate's private review-ticket identifiers (the 'M-PHLIX-PLUGINS-NN' and
    'LW-NNN' families from internal review ledgers). They name an audit process
    consumers never see, read as noise in operator-facing prose, and leak the
    review programme's shape. The historical citations were purged in
    S-registry-19; this pin makes reintroduction structurally impossible.

    Enforcement-site choice (executor's choice per the plan): the pytest pin,
    run by the pytest job of validate-catalog.yml, over a grep leg written into
    the workflow YAML. Scope is deliberate: repo-internal prose — workflow
    comments and the verbatim-history CHANGELOG.md — legitimately cites the
    ticket families as its own provenance trail and is out of the ban."""

    BANNED_TICKET_ID = re.compile(r"M-PHLIX-|LW-0")
    DISTRIBUTED_ARTIFACTS = ("README.md", "plugins.schema.json", "plugins.json")

    @pytest.mark.parametrize("artifact", DISTRIBUTED_ARTIFACTS)
    def test_ticket_ban_on_distributed_artifacts(self, repo_root, artifact):
        """No line of a distributed artifact may cite a private review-ticket id."""
        lines = (repo_root / artifact).read_text().splitlines()
        hits = [ln.strip()[:100] for ln in lines if self.BANNED_TICKET_ID.search(ln)]
        assert not hits, (
            f"{artifact} carries private review-ticket identifier(s) "
            f"(banned families: M-PHLIX-PLUGINS-NN / LW-NNN, see phlix-plugins-021):\n"
            + "\n".join(f"  {h!r}" for h in hits[:5])
        )


class TestAdmissionAllowlist:
    """(phlix-plugins-001 / S-registry-01) The admission gate: topic discovery is
    intersected with scripts/admission-allowlist.json, unlisted names are routed
    to a pending-PR queue instead of direct plugins.json master commits, and the
    PR step is a proposal emitter that never gates the checksum refresh."""

    STEP_MARKER = (
        "      - name: Open admission-pending PRs for unlisted discoveries\n"
        "        env:\n"
        "          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}\n"
        "        run: |\n"
    )
    NAME_RE = re.compile(r"^phlix-plugin-[a-z0-9][a-z0-9-]*$")

    @pytest.fixture()
    def wf(self, repo_root):
        return (repo_root / ".github/workflows/update-checksums.yml").read_text()

    @classmethod
    def _step_body(cls, wf):
        i = wf.index(cls.STEP_MARKER) + len(cls.STEP_MARKER)
        end = wf.index("      - name: Validate catalog before push", i)
        return "\n".join(ln[10:] if ln.startswith(" " * 10) else ln
                         for ln in wf[i:end].splitlines()) + "\n"

    @staticmethod
    def _code_lines(body):
        return "\n".join(ln for ln in body.splitlines()
                         if ln.strip() and not ln.strip().startswith("#"))

    def _sim_env(self, tmp_path, state, allow_path, discovery):
        return {
            "PATH": "/usr/bin:/bin",
            "PHLIX_STATE_DIR": str(state),
            "PHLIX_SKIP_FETCH": "1",
            "PHLIX_DISCOVERY_JSON": json.dumps(discovery),
            "PHLIX_ADMISSION_ALLOWLIST": str(allow_path),
            "GITHUB_WORKSPACE": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "gh_output"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "step_summary.md"),
        }

    def _full_state_files(self, state, name):
        """Fresh-name fixture set: dev entry refreshes; the tagged release row
        lacks a tag manifest (deliberate release-only skip, still a green run)."""
        (state / f"ref_{name}.txt").write_text("a" * 40 + "\n")
        (state / f"sha256_{name}.txt").write_text("0" * 64 + "\n")
        (state / f"topics_{name}.json").write_text('["anime"]\n')
        (state / f"manifest_{name}.json").write_text(json.dumps({
            "name": name, "type": "metadata-provider", "version": "9.9.9",
            "phlix_min_server_version": "1.0.0",
        }))
        (state / f"tagged_ref_{name}.txt").write_text("b" * 40 + "\n")
        (state / f"tagged_sha256_{name}.txt").write_text("1" * 64 + "\n")
        (state / f"tagged_name_{name}.txt").write_text("v9.9.9\n")

    def test_admission_allowlist_artifact_shape(self, repo_root, plugins):
        """The committed allowlist parses as {admit, pending, retired,
        near_duplicate}; the first three are arrays of regex-valid names, admit
        is sorted, pending is disjoint from admit and retired; every cataloged
        name is admitted (the catalog may never carry a name the gate would
        partition out — that is the fail-closed mirror). .near_duplicate is the
        owner-ruled exemption ledger (phlix-plugins-019 / S-registry-17): a list
        of {"pair": [a, b], "ruling": text} objects with NAME_RE-valid names in
        ascending order, a non-empty ruling, the list itself sorted by pair and
        pair-unique — the data mirror of NEAR_DUP_ALLOWLIST in the gate, kept in
        lockstep by test_admission_near_duplicate_views_cannot_drift."""
        data = json.loads((repo_root / "scripts/admission-allowlist.json").read_text())
        assert set(data) == {"admit", "pending", "retired", "near_duplicate"}
        for key in ("admit", "pending", "retired"):
            entries = data[key]
            assert isinstance(entries, list), f".{key} must be an array"
            for entry in entries:
                assert isinstance(entry, str) and self.NAME_RE.fullmatch(entry), \
                    f".{key} carries invalid repo name {entry!r}"
        assert data["admit"] == sorted(data["admit"]), ".admit must be sorted (review-diffable)"
        assert not set(data["pending"]) & set(data["admit"]), \
            "a name cannot be admitted and pending-queued at once"
        assert not set(data["retired"]) & set(data["pending"]), \
            "a retired name must not sit in the pending queue"
        assert data["retired"] == sorted(data["retired"]), \
            ".retired must be sorted (review-diffable retirement ledger)"
        assert not set(data["retired"]) & set(data["admit"]), \
            "a retired name must never sit in .admit — retirement and admission " \
            "are mutually exclusive stances (S-registry-05)"
        names = {entry["name"] for entry in plugins}
        assert names <= set(data["admit"]), \
            f"cataloged names missing from .admit: {sorted(names - set(data['admit']))}"
        # .near_duplicate: each row is a ruled, canonically ordered name couple.
        rows = data["near_duplicate"]
        assert isinstance(rows, list), ".near_duplicate must be an array"
        seen_pairs = []
        for row in rows:
            assert isinstance(row, dict) and set(row) == {"pair", "ruling"}, \
                f".near_duplicate row must be {{pair, ruling}}: {row!r}"
            pair = row["pair"]
            assert isinstance(pair, list) and len(pair) == 2, \
                f".near_duplicate pair must be two names: {row!r}"
            for entry in pair:
                assert isinstance(entry, str) and self.NAME_RE.fullmatch(entry), \
                    f".near_duplicate pair carries invalid repo name {entry!r}"
            assert pair[0] != pair[1], f"self-pair is not a couple: {row!r}"
            assert pair == sorted(pair), \
                f".near_duplicate pair must be in ascending order: {pair!r}"
            assert isinstance(row["ruling"], str) and row["ruling"].strip(), \
                f"every exemption needs a non-empty ruling: {row!r}"
            seen_pairs.append(pair)
        assert seen_pairs == sorted(seen_pairs), \
            ".near_duplicate must be sorted by pair (review-diffable)"
        assert len({tuple(p) for p in seen_pairs}) == len(seen_pairs), \
            ".near_duplicate pairs must be unique"

    def test_admission_unlisted_repo_never_enters_plugins_json(self, wf, plugins, tmp_path):
        """THE core law (phlix-plugins-001): a repo carrying the topic but not on
        the allowlist is never merged into plugins.json — it is partitioned out,
        named on stdout, and lands in the pending-admissions.json queue artifact
        the PR step consumes. The admitted sibling still refreshes normally."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover
            pytest.skip("php binary unavailable in this venue")
        admitted, probe = "phlix-plugin-anidb", "phlix-plugin-unlisted-probe"
        assert admitted in {p["name"] for p in plugins}
        script = TestWorkflowContract._stage_updater_copy(wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": plugins}))
        self._full_state_files(state, admitted)
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps({"admit": [admitted], "pending": [], "retired": []}))
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = self._sim_env(tmp_path, state, allow, [admitted, probe])
        r = subprocess.run([php, str(script)], env=env, capture_output=True,
                           text=True, timeout=60)
        assert r.returncode == 0, (
            f"a queued name must never fail the refresh (exit {r.returncode}): {r.stderr}\n{r.stdout}"
        )
        assert f"PENDING-QUEUE {probe}" in r.stdout, r.stdout
        assert "Admitted 1 repo(s) for catalog merge; 1 new name(s) queued" in r.stdout, r.stdout
        queue = json.loads((tmp_path / "pending-admissions.json").read_text())
        assert queue == {"pending": [probe]}, queue
        out = json.loads((tmp_path / "plugins.json").read_text())
        out_names = {entry["name"] for entry in out["plugins"]}
        assert probe not in out_names, "unlisted discovery leaked into the catalog"
        assert admitted in out_names, "the admitted sibling must still refresh"

    def test_admission_retired_name_is_excluded_by_the_gate(self, wf, plugins, tmp_path):
        """(S-registry-05 / phlix-plugins-007) A retired name is excluded by the
        SAME admission path — and exclusion now means PRUNED: its catalog rows
        leave plugins.json at write-back (retirement is a ledger, never an aging
        pin). The discovery SKIP stays, the queue stays empty, and the stale-pin
        surface must no longer name it — a pruned row cannot go stale; only the
        release-skip warn for the kept sibling remains (CAT-4 semantics)."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover
            pytest.skip("php binary unavailable in this venue")
        keep, gone = "phlix-plugin-anidb", "phlix-plugin-lastfm"
        names = {p["name"] for p in plugins}
        assert keep in names and gone in names
        script = TestWorkflowContract._stage_updater_copy(wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        seed = json.dumps({"schemaVersion": 2, "plugins": plugins})
        (state / "plugins.json").write_text(seed)
        self._full_state_files(state, keep)
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps({"admit": [keep, gone], "pending": [], "retired": [gone]}))
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = self._sim_env(tmp_path, state, allow, [keep, gone])
        r = subprocess.run([php, str(script)], env=env, capture_output=True,
                           text=True, timeout=60)
        assert r.returncode == 0, f"{r.stderr}\n{r.stdout}"
        assert f"SKIP {gone}: retired by admission allowlist" in r.stdout, r.stdout
        assert f"PRUNE {gone}: retired by admission allowlist" in r.stdout, \
            "a retired name's catalog rows must be pruned at write-back"
        assert f"PENDING-QUEUE {gone}" not in r.stdout, "a retired name must never re-queue"
        queue = json.loads((tmp_path / "pending-admissions.json").read_text())
        assert queue == {"pending": []}, queue
        warn = [ln for ln in r.stdout.splitlines() if ln.startswith("::warning::stale-pin repos: ")]
        assert len(warn) == 1 and keep in warn[0] and gone not in warn[0], \
            f"only the kept sibling may stale-pin; the pruned name cannot: {warn}"
        out = json.loads((tmp_path / "plugins.json").read_text())
        assert [e for e in out["plugins"] if e["name"] == gone] == [], \
            "retired rows must be pruned, never aged in place"
        assert len(out["plugins"]) == len(plugins) - 2
        assert {e["name"] for e in out["plugins"]} == names - {gone}
        kept_dev = [e for e in out["plugins"]
                    if e["name"] == keep and e["version"] == "dev"]
        assert kept_dev and kept_dev[0]["ref"] == "a" * 40 \
            and kept_dev[0]["artifactSha256"] == "0" * 64, \
            "the admitted sibling must still refresh while retirement prunes"
        kept_rel = [e for e in out["plugins"]
                    if e["name"] == keep and e["version"] != "dev"]
        assert kept_rel == [e for e in plugins
                            if e["name"] == keep and e["version"] != "dev"], \
            "the release-only skip must leave the kept release entry untouched"
        changed = [ln for ln in r.stdout.splitlines() if ln.startswith("CHANGED_PLUGINS=")]
        assert changed and gone in changed[0], \
            f"the prune must count toward the change census: {changed}"

    def test_admission_gate_fails_closed_without_allowlist(self, wf, plugins, tmp_path):
        """A missing/unreadable allowlist aborts the run red — the admission gate
        never silently opens and merges the whole topic list."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover
            pytest.skip("php binary unavailable in this venue")
        script = TestWorkflowContract._stage_updater_copy(wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": plugins}))
        missing = tmp_path / "definitely-not-here.json"
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = self._sim_env(tmp_path, state, missing, ["phlix-plugin-anidb"])
        r = subprocess.run([php, str(script)], env=env, capture_output=True,
                           text=True, timeout=60)
        assert r.returncode == 1, f"missing allowlist must fail closed: {r.stdout}"
        assert "admission allowlist" in r.stderr and "fail closed" in r.stderr, r.stderr

    @pytest.mark.parametrize("doc", [
        {"admit": "not-an-array", "pending": [], "retired": []},
        {"admit": [], "pending": [], "retired": "not-a-list"},
    ], ids=["admit-not-array", "retired-not-array"])
    def test_admission_gate_fails_closed_on_malformed_list_shape(self, wf, plugins, tmp_path, doc):
        """(r2 MINOR-2) The fail-closed law is shape-wide: a present list that is
        not an array aborts exactly like a missing file — the gate never opens on
        half-parsed input. (An ABSENT key still defaults to empty — the loader
        documents that split; this pins only the malformed arms.)"""
        php = shutil.which("php")
        if php is None:  # pragma: no cover
            pytest.skip("php binary unavailable in this venue")
        script = TestWorkflowContract._stage_updater_copy(wf, tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": plugins}))
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps(doc))
        summary = tmp_path / "step_summary.md"
        summary.write_text("")
        env = self._sim_env(tmp_path, state, allow, ["phlix-plugin-anidb"])
        r = subprocess.run([php, str(script)], env=env, capture_output=True,
                           text=True, timeout=60)
        assert r.returncode == 1, f"malformed list shape must fail closed: {r.stdout}"
        assert "admission allowlist" in r.stderr and "fail closed" in r.stderr, r.stderr

    def test_admission_pending_pr_step_has_pr_permission(self, wf):
        """(r2 MAJOR-1) gh pr create needs pull-requests: write on GITHUB_TOKEN;
        without it every proposal 403s and the run degrades to orphan branches
        with duplicate appends each 6 hours. The static queue-only pins cannot see
        this — the grant lives in the workflow's permissions block, which must
        carry BOTH contents: write (the catalog push) and pull-requests: write."""
        i = wf.index("permissions:\n")
        block = wf[i:wf.index("\njobs:", i)]
        assert "contents: write" in block, f"catalog push lost its scope: {block!r}"
        assert "pull-requests: write" in block, \
            "the admission PR step needs pull-requests: write — gh pr create would 403 without it"

    def test_admission_pending_pr_step_is_queue_only(self, wf):
        """Static contract of the PR step: it exists exactly once between the
        compute script and the catalog gate, it edits ONLY the allowlist (never
        plugins.json, never git add/commit against the checkout), and it is a
        proposal emitter — no exit 1 anywhere in its body."""
        assert wf.count(self.STEP_MARKER) == 1, "admission PR step must exist exactly once"
        body = self._step_body(wf)
        code = self._code_lines(body)
        for needle in ("admission-pending/", "gh pr create",
                       "scripts/admission-allowlist.json", "pending-admissions.json"):
            assert needle in body, f"PR step lost {needle!r}"
        assert "git add" not in code and "git commit" not in code, \
            "the queue step must not commit into the checkout"
        assert "plugins.json" not in code, \
            "the queue step touches only the allowlist — plugins.json must not appear in code"
        assert "exit 1" not in code, "the proposal emitter must never gate the refresh"

    def test_admission_pending_pr_step_queues_proposal(self, wf, tmp_path):
        """Executable half: with a fake gh on PATH, one queued name yields a
        branch off master + a contents-API PUT adding it to .pending + a PR — and
        the allowlist written to master is NEVER touched (queue semantics).
        Second scenario: an already-open PR means skip, no second proposal."""
        if shutil.which("bash") is None or shutil.which("jq") is None:  # pragma: no cover
            pytest.skip("bash/jq unavailable in this venue")
        body = self._step_body(wf)
        (tmp_path / "step.sh").write_text(body)
        bindir = tmp_path / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(
            "#!/bin/bash\n"
            'printf \'gh %s\\n\' "$*" >> "$GH_LOG"\n'
            'case "$*" in\n'
            '  "pr list"*) if [ -n "${GH_OPEN_PRS:-}" ]; then printf \'%s\\n\' $GH_OPEN_PRS; fi ;;\n'
            '  "api repos/detain/phlix-plugins/commits/master"*) printf \'a%.0s\' {1..40}; printf \'\\n\' ;;\n'
            '  "api -X PUT"*) i=1; while [ $i -le $# ]; do'
            ' if [ "${!i}" = "-f" ]; then j=$((i+1)); v=${@:$j:1};'
            ' case "$v" in content=*) printf \'%s\' "${v#content=}" > "$GH_PUT_FILE" ;; esac; fi;'
            ' i=$((i+1)); done; printf \'{}\\n\' ;;\n'
            '  "api -X POST"*) printf \'{}\\n\' ;;\n'
            '  "api "*git/refs/heads*) exit 1 ;;\n'
            '  "api "*admission-allowlist.json*) c=$(printf \'%s\' "$GH_ALLOWDOC" | base64 | tr -d \'\\n\');'
            ' printf \'{"sha":"BLOB1","content":"%s"}\\n\' "$c" ;;\n'
            '  "pr create"*) printf \'https://github.invalid/detain/phlix-plugins/pull/1\\n\' ;;\n'
            '  *) printf \'{}\\n\' ;;\n'
            'esac\n'
        )
        gh.chmod(0o755)
        work = tmp_path / "ws"
        work.mkdir()
        (work / "pending-admissions.json").write_text(json.dumps({"pending": ["phlix-plugin-fresh-new"]}))
        allowdoc = json.dumps({"admit": ["phlix-plugin-anidb"], "pending": [], "retired": []})
        base_env = {
            "PATH": f"{bindir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "GITHUB_WORKSPACE": str(work),
            "GH_ALLOWDOC": allowdoc,
        }

        log, put = tmp_path / "gh.log", tmp_path / "put.b64"
        env = dict(base_env, GH_LOG=str(log), GH_PUT_FILE=str(put), GH_OPEN_PRS="")
        r = subprocess.run(["bash", str(tmp_path / "step.sh")], env=env, cwd=work,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f"{r.stderr}\n{r.stdout}"
        assert "OPENED admission proposal for phlix-plugin-fresh-new" in r.stdout, r.stdout
        calls = log.read_text().splitlines()
        assert any("-X POST" in ln and "git/refs" in ln for ln in calls), calls
        assert any("-X PUT" in ln and "admission-allowlist.json" in ln for ln in calls), calls
        assert any("pr create" in ln and "admission-pending/phlix-plugin-fresh-new" in ln for ln in calls), calls
        assert not any("plugins.json" in ln for ln in calls), \
            f"the queue step must never call the API about plugins.json: {calls}"
        queued = json.loads(base64.b64decode(put.read_text()).decode())
        assert "phlix-plugin-fresh-new" in queued["pending"], queued
        assert queued["admit"] == ["phlix-plugin-anidb"], "admit must be carried untouched"

        log2, put2 = tmp_path / "gh2.log", tmp_path / "put2.b64"
        env2 = dict(base_env, GH_LOG=str(log2), GH_PUT_FILE=str(put2),
                    GH_OPEN_PRS="admission-pending/phlix-plugin-fresh-new")
        r2 = subprocess.run(["bash", str(tmp_path / "step.sh")], env=env2, cwd=work,
                            capture_output=True, text=True, timeout=60)
        assert r2.returncode == 0, f"{r2.stderr}\n{r2.stdout}"
        assert "SKIP phlix-plugin-fresh-new: admission PR already open" in r2.stdout, r2.stdout
        calls2 = log2.read_text().splitlines()
        assert not any("-X PUT" in ln for ln in calls2), f"already-open PR must not re-propose: {calls2}"

        # (r2 MINOR-1) A queued name the served allowlist document ALREADY lists
        # in .pending (stale queue artifact vs a merged-but-unadmitted proposal)
        # must be written exactly once — the queue edit dedupes (jq unique), it
        # does not merely sort. With the old `| sort` this assert reddens (two
        # copies), which is the falsification tooth.
        log3, put3 = tmp_path / "gh3.log", tmp_path / "put3.b64"
        env3 = dict(base_env, GH_LOG=str(log3), GH_PUT_FILE=str(put3), GH_OPEN_PRS="",
                    GH_ALLOWDOC=json.dumps({"admit": ["phlix-plugin-anidb"],
                                           "pending": ["phlix-plugin-fresh-new"],
                                           "retired": []}))
        r3 = subprocess.run(["bash", str(tmp_path / "step.sh")], env=env3, cwd=work,
                            capture_output=True, text=True, timeout=60)
        assert r3.returncode == 0, f"{r3.stderr}\n{r3.stdout}"
        assert "OPENED admission proposal for phlix-plugin-fresh-new" in r3.stdout, r3.stdout
        assert any("-X PUT" in ln for ln in log3.read_text().splitlines()), \
            "the dedupe scenario must still PUT the queued allowlist"
        assert put3.exists(), "the dedupe scenario must still PUT the queued allowlist"
        queued3 = json.loads(base64.b64decode(put3.read_text()).decode())
        assert queued3["pending"].count("phlix-plugin-fresh-new") == 1, \
            f"duplicate queue entry survived (unique, not sort): {queued3}"
        assert queued3["admit"] == ["phlix-plugin-anidb"], f"admit must ride untouched: {queued3}"


# --- helpers for the catalog-gate negative suite (phlix-plugins-003 /
# S-registry-06). Module scope because pytest.mark.parametrize evaluates its
# argument list DURING class-body execution, where methods bound on the class
# below are still descriptors and not callable by name.

def _gate_neg_entry(name, version, **overrides):
    """A catalog entry that satisfies every shape arm of the gate."""
    entry = {
        "name": name,
        "title": name[len("phlix-plugin-"):].capitalize() + " Plugin",
        "type": "metadata-provider",
        "repo": f"https://github.com/detain/{name}",
        "ref": "a" * 40,
        "artifactSha256": "0" * 64,
        "version": version,
        "minServerVersion": "1.0.0",
    }
    entry.update(overrides)
    return entry


def _gate_neg_plugins():
    """Canonical order per the gate's own sort law: name ascending, dev last
    within a name. Every mutation below breaks exactly ONE law from here."""
    return [
        _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
        _gate_neg_entry("phlix-plugin-alpha", "dev", verified=False),
        _gate_neg_entry("phlix-plugin-beta", "1.0.0"),
    ]


def _gate_neg_catalog():
    return {
        "schemaVersion": 2,
        "name": "Phlix Plugin Catalog (gate negative-probe base)",
        "plugins": _gate_neg_plugins(),
    }


def _gate_neg_transform(fn):
    """Wrap an entries-list transform into a whole-catalog mutation closure."""
    def mutate(doc):
        plugins = [dict(e) for e in doc["plugins"]]
        return {**doc, "plugins": fn(plugins)}
    return mutate


def _gate_neg_reorder(*order):
    return _gate_neg_transform(lambda ps: [ps[i] for i in order])


def _gate_neg_duplicate(index):
    return _gate_neg_transform(lambda ps: ps + [dict(ps[index])])


def _gate_neg_set_field(index, **overrides):
    def fn(ps):
        ps[index] = {**ps[index], **overrides}
        return ps
    return _gate_neg_transform(fn)


def _gate_neg_third_row():
    """Insert a THIRD 'phlix-plugin-alpha' release (fresh semver 2.0.0) at its
    canonical position — 1.0.0 < 2.0.0 < dev — so shape, basename, ORDER and
    (name, version) DEDUP arms all still pass and only the per-name cap can
    refuse (phlix-plugins-018 / S-registry-16). A duplicated version instead
    would be attributed to the dedup arm, not the cap."""
    def fn(ps):
        return [ps[0], _gate_neg_entry("phlix-plugin-alpha", "2.0.0"), ps[1], ps[2]]
    return _gate_neg_transform(fn)


class TestCatalogGateNegative:
    """(phlix-plugins-003 / S-registry-06) Negative suite for
    scripts/catalog-gate.jq — the canonical structural refusal invoked
    IDENTICALLY by validate-catalog.yml's schema job and update-checksums.yml's
    pre-push + in-loop re-gate (`jq -e -r -f scripts/catalog-gate.jq
    plugins.json`).

    Before this family the gate had zero negative coverage: its only test
    (TestWorkflowContract.test_catalog_gate_script_gates_both_paths) runs it
    once on the GREEN live catalog — a pass-leg. Bot pushes never re-trigger
    CI, so the gate itself is the last line between a silently broken jq
    mirror and poisoned catalog bytes reaching every consumer; nothing yet
    proved it REFUSES anything. Each case mutates exactly ONE law of an
    otherwise-passing synthetic catalog and asserts plain jq (the exact
    command line both workflows pin — no npm/ajv in the loop) exits non-zero
    AND refuses at the RIGHT arm: stderr must name the violated law, so a
    dead arm cannot hide behind a different arm's error and a rewired check
    order cannot mis-attribute. The control proves the live plugins.json and
    the synthetic base both pass, so a red mutation is never a harness
    false-accusation.

    The name/repo-basename family (S-registry-07) additionally proves the
    exemption path in BOTH directions: divergence refused by default, admitted
    only through the in-gate NAME_BASENAME_OVERRIDES list.

    The per-name cap family (phlix-plugins-018 / S-registry-16) proves the
    gate REFUSES a third entry under one name at its OWN arm — from a fixture
    crafted so every earlier arm (shape, basename, order, dedup) still passes.
    """

    GATE = "scripts/catalog-gate.jq"

    @classmethod
    def _run_gate(cls, repo_root, catalog_path):
        """Invoke the gate exactly as both workflows do — plain jq, no node
        toolchain in the loop (the ajv schema leg has its own family)."""
        jq = shutil.which("jq")
        if jq is None:  # pragma: no cover - ubuntu runners ship jq
            pytest.skip("jq binary unavailable in this venue")
        return subprocess.run(
            [jq, "-e", "-r", "-f", str(repo_root / cls.GATE), str(catalog_path)],
            capture_output=True, text=True, timeout=60,
        )

    def test_gate_negative_control_passes_clean(self, repo_root, tmp_path):
        """Unmutated controls in both shapes the acceptance names: the LIVE
        plugins.json passes the gate, and so does the synthetic base every
        mutation below starts from — proving the refusals below are the
        mutations' doing, not a broken harness or a red baseline."""
        live = self._run_gate(repo_root, repo_root / "plugins.json")
        assert live.returncode == 0, \
            f"gate reddens the live catalog CI ships green: stderr={live.stderr!r}"
        base_path = tmp_path / "plugins.json"
        base_path.write_text(json.dumps(_gate_neg_catalog()))
        base = self._run_gate(repo_root, base_path)
        assert base.returncode == 0, \
            f"synthetic control catalog rejected: stderr={base.stderr!r}"
        assert "OK: 3 entries" in base.stdout, base.stdout

    @pytest.mark.parametrize("mutate, expect", [
        # Canonical order (name asc, dev last within a name, version
        # tie-break): both visible faces of the sort law — the within-name
        # tie-break and the name column itself.
        pytest.param(_gate_neg_reorder(1, 0, 2), "not sorted canonically",
                     id="order-dev-before-release"),
        pytest.param(_gate_neg_reorder(2, 0, 1), "not sorted canonically",
                     id="order-name-swap"),
        # Duplicate (name, version): the copy is APPENDED at beta's canonical
        # position so the stable sort still passes the ORDER arm — the gate
        # checks order before duplicates, and a duplicated twin that shifted
        # places would be attributed to the wrong law. This pins the DUP arm.
        pytest.param(_gate_neg_duplicate(2), "duplicate (name, version)",
                     id="dup-name-version"),
        # The updater writes every dev row verified:false by law; a verified
        # dev row is the shape violation the gate's dev/verified arm exists to
        # refuse.
        pytest.param(_gate_neg_set_field(1, verified=True), "malformed entry",
                     id="dev-row-verified-true"),
        # artifactSha256: exactly 64 lowercase hex characters.
        pytest.param(_gate_neg_set_field(0, artifactSha256="g" * 64),
                     "malformed entry", id="bad-sha-non-hex"),
        pytest.param(_gate_neg_set_field(0, artifactSha256="0" * 63),
                     "malformed entry", id="bad-sha-too-short"),
        pytest.param(_gate_neg_set_field(0, artifactSha256="0" * 65),
                     "malformed entry", id="bad-sha-too-long"),
        pytest.param(_gate_neg_set_field(0, artifactSha256="A" * 64),
                     "malformed entry", id="bad-sha-uppercase"),
        # ref: exactly 40 lowercase hex characters.
        pytest.param(_gate_neg_set_field(0, ref="z" * 40),
                     "malformed entry", id="bad-ref-non-hex"),
        pytest.param(_gate_neg_set_field(0, ref="a" * 39),
                     "malformed entry", id="bad-ref-too-short"),
        pytest.param(_gate_neg_set_field(0, ref="a" * 41),
                     "malformed entry", id="bad-ref-too-long"),
        pytest.param(_gate_neg_set_field(0, ref="A" * 40),
                     "malformed entry", id="bad-ref-uppercase"),
        # version: "dev" or full semver — nothing else.
        pytest.param(_gate_neg_set_field(0, version="Dev"),
                     "malformed entry", id="bad-version-capital-dev"),
        pytest.param(_gate_neg_set_field(0, version="1.0"),
                     "malformed entry", id="bad-version-two-component"),
        pytest.param(_gate_neg_set_field(0, version="v1.0.0"),
                     "malformed entry", id="bad-version-v-prefixed"),
        # S-registry-08 / phlix-plugins-009: the schema rejects leading-zero
        # numeric prerelease identifiers; the jq mirror must reject them too
        # (the old loose arm accepted them - the exact drift this step kills).
        pytest.param(_gate_neg_set_field(0, version="1.0.0-01"),
                     "malformed entry", id="semver_parity_prerelease_leading_zero"),
    ])
    def test_gate_negative_mutation_refused(self, repo_root, tmp_path, mutate, expect):
        """Each enumerated one-law mutation is refused: rc != 0 from plain jq
        under the CI-pinned flags AND the stderr names the violated law, so a
        gate arm that dies silently — or reorders its checks — reddens here."""
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(mutate(_gate_neg_catalog())))
        result = self._run_gate(repo_root, path)
        assert result.returncode != 0, (
            "gate ACCEPTED a catalog mutation it exists to refuse "
            f"(expected stderr fragment {expect!r}); "
            f"stdout={result.stdout!r} stderr={result.stderr!r}")
        assert expect in result.stderr, (
            f"refused at the WRONG arm (expected {expect!r}): "
            f"stderr={result.stderr!r}")

    def test_gate_negative_empty_plugins_array_refused(self, repo_root, tmp_path):
        """(S-registry-06 r1, finding phlix-plugins-003) The EMPTY arm is a
        named refusal law ("a zero-entry loop is never a validation" — the
        gate's own header) and was the one silently-poisoning shape an updater
        bug actually computes. A dead empty arm accepted {"plugins": []} with
        rc 0 ("OK: 0 entries") and every downstream consumer woke to an
        emptied catalog. Run the UNMUTATED gate against that payload: rc != 0
        AND the empty law owns the refusal."""
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps({"plugins": []}))
        result = self._run_gate(repo_root, path)
        assert result.returncode != 0, (
            "gate ACCEPTED an empty-plugins catalog — the vacuous-pass arm is "
            f"dead: stdout={result.stdout!r} stderr={result.stderr!r}")
        assert "plugins array is empty" in result.stderr, (
            "refused at the WRONG arm (expected the empty-array law): "
            f"stderr={result.stderr!r}")

    def test_gate_negative_non_array_plugins_refused(self, repo_root, tmp_path):
        """(S-registry-06 r1, finding phlix-plugins-003) The TYPE arm refuses
        non-array .plugins at the NAMED law. Without this pin a {"plugins":
        {}}-shaped payload is rejected only by accident (a downstream jq
        runtime error exiting 5), and a dead type arm could attribute a dict
        to the wrong law entirely — the suite's own standard is "refuses at
        the RIGHT arm". rc != 0 AND stderr names "no .plugins array"."""
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps({"plugins": {}}))
        result = self._run_gate(repo_root, path)
        assert result.returncode != 0, (
            "gate ACCEPTED a non-array .plugins — the type arm is dead: "
            f"stdout={result.stdout!r} stderr={result.stderr!r}")
        assert "no .plugins array" in result.stderr, (
            "refused by runtime accident, not by the named law (expected "
            f"'no .plugins array'): stderr={result.stderr!r}")

    # --- name/repo-basename cross-check law (phlix-plugins-008 /
    # S-registry-07). The updater can only ever write repo =
    # 'https://github.com/detain/' + name, so a committed divergence is a
    # HAND edit pointing an entry at a different repo than it claims — a
    # mislabel every consumer would then install under a false name. The gate
    # refuses it at a NAMED law, and the only exemption is the in-gate
    # NAME_BASENAME_OVERRIDES list (human curation; empty today).

    @pytest.mark.parametrize("mutate", [
        # Keep the entry name, swap the repo onto ANOTHER plugin's basename:
        # REPO_RE shape, canonical order and (name, version) uniqueness all
        # still pass — only the basename law can catch this face.
        pytest.param(_gate_neg_set_field(2, repo="https://github.com/detain/phlix-plugin-alpha"),
                     id="repo-basename-swap"),
        # Keep the repo, rename the entry away from its basename: 'betz'
        # still sorts last and stays unique — again only the basename law
        # refuses.
        pytest.param(_gate_neg_set_field(2, name="phlix-plugin-betz"),
                     id="name-renamed-away"),
    ])
    def test_gate_negative_name_basename_mislabel_refused(self, repo_root, tmp_path, mutate):
        """A name/repo-basename divergence is refused rc != 0 AND at the
        NAMED law, so a dead basename arm cannot hide behind the shape/order
        arms it follows in the pipeline."""
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(mutate(_gate_neg_catalog())))
        result = self._run_gate(repo_root, path)
        assert result.returncode != 0, (
            "gate ACCEPTED a name/repo-basename mislabel it exists to refuse: "
            f"stdout={result.stdout!r} stderr={result.stderr!r}")
        assert "name/repo-basename mismatch" in result.stderr, (
            "refused at the WRONG arm (expected 'name/repo-basename mismatch'): "
            f"stderr={result.stderr!r}")

    def test_gate_negative_name_basename_override_admits_divergence(self, repo_root, tmp_path):
        """The exemption is TEETH-BEARING in both directions: the shipped
        gate refuses the mislabeled catalog (control, so the arm stays proven
        live), while the SAME catalog passes once the offending entry name is
        listed in NAME_BASENAME_OVERRIDES — proving the override def is wired
        into the refusal, not a decorative comment."""
        cat = _gate_neg_set_field(
            2, repo="https://github.com/detain/phlix-plugin-alpha")(_gate_neg_catalog())
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(cat))
        shipped = self._run_gate(repo_root, path)
        assert shipped.returncode != 0, (
            "control lost: the shipped gate no longer refuses the mislabel the "
            f"override test starts from: stdout={shipped.stdout!r}")
        gate_text = (repo_root / self.GATE).read_text()
        needle = "def NAME_BASENAME_OVERRIDES: [];"
        assert needle in gate_text, "gate lost the exact empty-override def this test rewrites"
        variant = tmp_path / "gate-override.jq"
        variant.write_text(gate_text.replace(
            needle, 'def NAME_BASENAME_OVERRIDES: ["phlix-plugin-beta"];'))
        jq = shutil.which("jq")
        if jq is None:  # pragma: no cover - ubuntu runners ship jq
            pytest.skip("jq binary unavailable in this venue")
        admitted = subprocess.run(
            [jq, "-e", "-r", "-f", str(variant), str(path)],
            capture_output=True, text=True, timeout=60,
        )
        assert admitted.returncode == 0, (
            "NAME_BASENAME_OVERRIDES exemption is DEAD — the override gate "
            f"still refused the admitted divergence: stderr={admitted.stderr!r}")
        assert "OK: 3 entries" in admitted.stdout, admitted.stdout

    def test_gate_name_basename_live_catalog_passes(self, repo_root):
        """The acceptance half: the LIVE plugins.json passes the gate rc 0,
        AND a python mirror over the entries confirms every entry's name
        equals its repo basename, honoring exactly the exemptions the gate
        itself declares (parsed from the gate text, so the two views can
        never drift)."""
        live = self._run_gate(repo_root, repo_root / "plugins.json")
        assert live.returncode == 0, \
            f"basename law reddens the live catalog CI ships green: stderr={live.stderr!r}"
        gate_text = (repo_root / self.GATE).read_text()
        m = re.search(r"def NAME_BASENAME_OVERRIDES: \[(.*?)\];", gate_text, re.DOTALL)
        assert m, "gate no longer declares NAME_BASENAME_OVERRIDES in the parsed form"
        overrides = json.loads("[" + m.group(1) + "]")
        plugins = json.loads((repo_root / "plugins.json").read_text())["plugins"]
        for entry in plugins:
            basename = entry["repo"].rstrip("/").rsplit("/", 1)[-1]
            assert basename == entry["name"] or entry["name"] in overrides, (
                "live catalog carries an un-declared name/repo divergence: "
                f"{entry['name']!r} vs repo {entry['repo']!r}")

    def test_gate_negative_per_name_cap_refused(self, repo_root, tmp_path):
        """(phlix-plugins-018 / S-registry-16) The schema states 'a plugin
        appears at most twice: one release entry plus one dev entry', but
        until the gate grew its own cap arm the law was merely ASSERTED: a
        THIRD row under one name with a fresh semver carries a unique
        (name, version) pair and canonically-legal position, so every earlier
        arm accepts it. This fixture inserts alpha@2.0.0 between alpha's
        release and dev rows — shape, basename, ORDER and DEDUP all still
        pass — and the cap must own the refusal: rc != 0 AND stderr names the
        per-name law. The base catalog's alpha twice / beta once pair already
        proves two-per-name PASSES (control test above), so the arm's
        threshold is pinned at both boundaries."""
        path = tmp_path / "plugins.json"
        mutated = _gate_neg_third_row()(_gate_neg_catalog())
        assert sum(1 for e in mutated["plugins"] if e["name"] == "phlix-plugin-alpha") == 3, \
            "fixture lost its third row — the cap arm would go untested"
        assert len({(e["name"], e["version"]) for e in mutated["plugins"]}) == len(mutated["plugins"]), \
            "fixture's (name, version) pairs must stay unique, else the dedup arm (not the cap) owns the refusal"
        path.write_text(json.dumps(mutated))
        result = self._run_gate(repo_root, path)
        assert result.returncode != 0, (
            "gate ACCEPTED a third entry under one name — the per-name cap arm "
            f"is dead: stdout={result.stdout!r} stderr={result.stderr!r}")
        assert "more than two entries share a name" in result.stderr, (
            "refused at the WRONG arm (expected the per-name cap law): "
            f"stderr={result.stderr!r}")
        assert "phlix-plugin-alpha" in result.stderr, (
            f"cap refusal must NAME the offending entry: stderr={result.stderr!r}")


class TestChannelSeparation:
    """(finding phlix-plugins-002 / S-registry-02) Channel law — the dev twin
    is reachable BY CHANNEL.

    A name's release and dev rows sit adjacent in canonical order (release
    first), so a consumer that resolves by name alone — the server's pinFor
    takes the FIRST entry whose recomputed verified() is true, with no channel
    parameter — lands on the release twin permanently: the dev row never
    delivers. The registry-side half of the cure separates the channels: an
    OPTIONAL `channel` marker ("dev"/"release") that must agree with the
    channel IMPLIED by `version` (schema if/then/else + gate mirror), and a
    gate law that (name, derived-channel) pairs are unique — derived channel
    being the explicit marker where present, else the version literal's
    implication. The pair-law is strictly stronger than dedup-plus-cap: two
    release rows with distinct semvers pass (name, version) uniqueness and the
    two-entry cap, yet collide on (name, channel). Optionality is load-bearing:
    the updater cannot emit the key on FRESH rows yet, so implied-form entries
    must stay valid, and the migrated carried dev rows keep the unchanged
    server's parser readable (unknown keys are not parsed there — catalog
    metadata only).
    """

    @staticmethod
    def _derived_channel(entry):
        """Python mirror of the gate's derivation: explicit channel wins,
        absent channel falls back to the version literal's implication."""
        channel = entry.get("channel")
        if channel is not None:
            return channel
        return "dev" if entry["version"] == "dev" else "release"

    def test_live_channel_marks_agree_with_implied_version(self, catalog):
        """Wherever the live catalog carries an explicit channel, it agrees
        with the channel version implies — no drift between the two faces."""
        for entry in catalog["plugins"]:
            if "channel" in entry:
                assert entry["channel"] == self._derived_channel(entry), (
                    f"{entry['name']}@{entry['version']} carries channel "
                    f"{entry['channel']!r} against its implied channel"
                )

    def test_live_dev_rows_carry_channel_marks(self, catalog):
        """Migration sentinel: the shipped catalog's dev rows carry the
        explicit mark (non-vacuously), so the bot-carried shape the server
        shadowing fix will resolve by is actually in the file."""
        devs = [e for e in catalog["plugins"] if e["version"] == "dev"]
        assert devs, "live catalog has no dev rows at all"
        marked = [e for e in devs if e.get("channel") == "dev"]
        assert marked, "no dev row carries an explicit channel mark"
        assert len(marked) == len(devs), (
            "every CURRENT dev row must carry channel=dev after the "
            "S-registry-02 migration; unmarked rows here are a lost "
            f"migration: {sorted(e['name'] for e in devs if e not in marked)}"
        )

    def test_live_name_channel_pairs_unique(self, catalog):
        """The reachability precondition itself: every name resolves to at
        most ONE row per derived channel."""
        keys = [(e["name"], self._derived_channel(e)) for e in catalog["plugins"]]
        dupes = {k for k in keys if keys.count(k) > 1}
        assert not dupes, f"(name, channel) collision — a twin is unreachable: {dupes}"

    def test_dev_twin_reachable_for_every_twin_name(self, catalog):
        """For every name with a dev channel row, channel resolution finds
        EXACTLY that row — independent of sort position — while the legacy
        first-match-by-name rule still lands on the release twin (the shadow
        this registry-side separation exists to end)."""
        by_name = {}
        for entry in catalog["plugins"]:
            by_name.setdefault(entry["name"], []).append(entry)
        twin_names = 0
        for name, rows in sorted(by_name.items()):
            dev_rows = [e for e in rows if self._derived_channel(e) == "dev"]
            if not dev_rows:
                continue
            twin_names += 1
            assert len(dev_rows) == 1, f"{name}: dev channel resolves to {len(dev_rows)} rows"
            assert dev_rows[0]["version"] == "dev"
            release_rows = [e for e in rows if self._derived_channel(e) == "release"]
            if release_rows:
                # canonical order keeps the release twin FIRST, so naive
                # name-only lookup shadows the dev row — the finding's defect
                assert rows[0] is release_rows[0] or rows[0]["version"] != "dev", (
                    f"{name}: order law no longer puts the release row first"
                )
        assert twin_names, "synthetic expectation: the live catalog has twin names"

    def test_schema_accepts_implied_and_agreeing_channels(self, schema_json):
        """Backward-compat matrix on the schema: both implied forms (no
        channel key) and both explicit agreeing forms validate."""
        for version, channel in (
            ("1.2.3", None), ("1.2.3", "release"),
            ("dev", None), ("dev", "dev"),
        ):
            entry = _gate_neg_entry("phlix-plugin-alpha", version)
            if channel is not None:
                entry["channel"] = channel
            jsonschema.validate(
                {"schemaVersion": 2, "name": "t", "plugins": [entry]}, schema_json)

    @pytest.mark.parametrize("version, channel", [
        pytest.param("dev", "release", id="dev-row-marked-release"),
        pytest.param("1.2.3", "dev", id="release-row-marked-dev"),
        pytest.param("1.2.3", "beta", id="unknown-channel-value"),
    ])
    def test_schema_refuses_disagreeing_channel(self, schema_json, version, channel):
        """The consistency arm has teeth: a channel that contradicts version
        (or is not one of the two enum values) is refused."""
        entry = _gate_neg_entry("phlix-plugin-alpha", version)
        entry["channel"] = channel
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(
                {"schemaVersion": 2, "name": "t", "plugins": [entry]}, schema_json)

    def test_gate_positive_channel_marked_catalog(self, repo_root, tmp_path):
        """The gate ACCEPTS the migrated shape — explicit marks where present
        — on the synthetic twin pair (control for the refusals below)."""
        doc = _gate_neg_catalog()
        doc["plugins"][1]["channel"] = "dev"
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(doc))
        result = TestCatalogGateNegative._run_gate(repo_root, path)
        assert result.returncode == 0, f"gate reddened the lawful marked shape: {result.stderr!r}"
        assert "OK: 3 entries" in result.stdout

    @pytest.mark.parametrize("mutate, expect", [
        # channel/version disagreement is a shape-law violation (same arm as
        # dev-never-verified, which shares the map clause).
        pytest.param(_gate_neg_set_field(1, channel="release"), "malformed entry",
                     id="channel-mismatch-dev-row-marked-release"),
        pytest.param(_gate_neg_set_field(0, channel="dev"), "malformed entry",
                     id="channel-mismatch-release-row-marked-dev"),
        pytest.param(_gate_neg_set_field(0, channel="beta"), "malformed entry",
                     id="channel-value-unknown"),
        # The strictly-stronger uniqueness law: swap alpha's DEV row for a
        # SECOND release row (distinct semver at its canonical position) —
        # shape, basename, ORDER, (name, version) dedup and the two-entry cap
        # ALL still pass; only the (name, channel) arm can refuse.
        pytest.param(
            _gate_neg_transform(
                lambda ps: [ps[0], _gate_neg_entry("phlix-plugin-alpha", "2.0.0"), ps[2]]),
            "duplicate (name, channel)", id="second-release-row-twin-collision"),
    ])
    def test_gate_channel_mutations_refused(self, repo_root, tmp_path, mutate, expect):
        """One-law mutations of the channel family are refused at their OWN
        arm (plain jq, CI's exact command line), so a dead channel arm cannot
        hide behind a different error."""
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(mutate(_gate_neg_catalog())))
        result = TestCatalogGateNegative._run_gate(repo_root, path)
        assert result.returncode != 0, (
            f"gate ACCEPTED a catalog mutation it exists to refuse "
            f"(expected stderr fragment {expect!r}); stderr={result.stderr!r}")
        assert expect in result.stderr, (
            f"refused at the WRONG arm (expected {expect!r}): stderr={result.stderr!r}")

    def test_gate_two_release_rows_pass_every_older_arm(self, repo_root, tmp_path):
        """Discrimination proof: the second-release-row catalog above was
        crafted so the three older structural laws it brushes against all
        still hold — computed here in Python, independent of the gate — so
        its refusal demonstrably belongs to the NEW (name, channel) arm and
        the old gate (dedup + cap) provably passed this shape."""
        plugins = [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            _gate_neg_entry("phlix-plugin-alpha", "2.0.0"),
            _gate_neg_entry("phlix-plugin-beta", "1.0.0"),
        ]
        pairs = [(e["name"], e["version"]) for e in plugins]
        assert len(pairs) == len(set(pairs)), "dedup arm would fire — fixture not discriminating"
        assert max(sum(1 for e in plugins if e["name"] == n) for n in {p[0] for p in pairs}) <= 2, \
            "cap arm would fire — fixture not discriminating"
        canonical = sorted(plugins, key=lambda e: (e["name"], e["version"] == "dev", e["version"]))
        assert plugins == canonical, "order arm would fire — fixture not discriminating"
        doc = {"schemaVersion": 2, "name": "t", "plugins": plugins}
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(doc))
        result = TestCatalogGateNegative._run_gate(repo_root, path)
        assert result.returncode != 0 and "duplicate (name, channel)" in result.stderr, (
            f"two release rows must fall to the (name, channel) arm: stderr={result.stderr!r}")


class TestNearDuplicateGateLaw:
    """(phlix-plugins-019 / S-registry-17) The near-duplicate tripwire: two
    DISTINCT catalog names collide when one is a PREFIX of the other (the
    squatter shape — 'phlix-plugin-trakt2' beside 'phlix-plugin-trakt') or when
    they become equal after stripping '-'/'_' (the hyphen-fold shape —
    'phlix-plugin-foo-bar' vs 'phlix-plugin-foobar'). An unallowlisted couple
    must RED the shipped gate, each name listed in the refusal, and every
    exemption must be a ruled pair carried in lockstep by BOTH views:
    NEAR_DUP_ALLOWLIST in scripts/catalog-gate.jq (the executable law) and
    .near_duplicate in scripts/admission-allowlist.json (the owner ledger the
    README rulings feed). Pair counting runs over distinct-NAME couples, so
    unrelated siblings (trakt2 vs trakt3) never collide on someone else's
    prefix."""

    GATE_DEF_NEEDLE = 'def NEAR_DUP_ALLOWLIST: ['
    NEAR_DUP_DEF_RE = re.compile(r"def NEAR_DUP_ALLOWLIST: (\[.*?\]);", re.DOTALL)
    MINT_PAIR = ["phlix-plugin-phantom-mint", "phlix-plugin-phantom-mint-theme"]

    @staticmethod
    def _catalog(plugins):
        """Canonical order per the gate's own sort law (name ascending, dev last
        within a name); every fixture here is release-only, so plain name
        order is already canonical — the ordering arm must never pre-empt the
        near-duplicate arm under test."""
        return {"schemaVersion": 2,
                "name": "Phlix Plugin Catalog (near-duplicate law probes)",
                "plugins": plugins}

    @classmethod
    def _write(cls, tmp_path, plugins):
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(cls._catalog(plugins)))
        return path

    def _run_gate_on(self, repo_root, tmp_path, plugins):
        return TestCatalogGateNegative._run_gate(repo_root, self._write(tmp_path, plugins))

    @staticmethod
    def _hyphen_fold(name):
        return re.sub("[-_]", "", name)

    def _near_pairs(self, names):
        """Independent re-implementation of the law's SCAN half, over
        DISTINCT names in ascending order: prefix containment either way, or
        hyphen-fold equality."""
        ordered = sorted(set(names))
        found = []
        for i in range(len(ordered) - 1):
            for j in range(i + 1, len(ordered)):
                a, b = ordered[i], ordered[j]
                if b.startswith(a) or a.startswith(b) \
                        or self._hyphen_fold(a) == self._hyphen_fold(b):
                    found.append([a, b])
        return found

    def test_near_dup_squatter_prefix_pair_is_refused(self, repo_root, tmp_path):
        """A fresh 'phlix-plugin-trakt2' squatting on the shipped
        'phlix-plugin-trakt' is refused outright — nothing about the catalog
        otherwise moved."""
        plugins = [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            _gate_neg_entry("phlix-plugin-trakt", "1.0.0"),
            _gate_neg_entry("phlix-plugin-trakt2", "1.0.0"),
        ]
        result = self._run_gate_on(repo_root, tmp_path, plugins)
        assert result.returncode != 0, (
            f"prefix-containment pair must be refused: stdout={result.stdout!r}")
        assert "near-duplicate" in result.stderr, result.stderr
        assert "phlix-plugin-trakt <-> phlix-plugin-trakt2" in result.stderr, result.stderr
        assert "phlix-plugin-alpha" not in result.stderr.split("near-duplicate")[-1], \
            "the refusal names only the colliding couple"

    def test_near_dup_hyphen_fold_pair_is_refused(self, repo_root, tmp_path):
        """'phlix-plugin-foo-bar' vs 'phlix-plugin-foobar' is not a prefix
        containment in either direction — the '-'/'_' fold arm owns it, and it
        must refuse with both names named."""
        plugins = [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            _gate_neg_entry("phlix-plugin-foo-bar", "1.0.0"),
            _gate_neg_entry("phlix-plugin-foobar", "1.0.0"),
        ]
        # Ordering fixture: neither name prefixes the other; '-' sorts before
        # letters, so the fixture is already canonically ordered and only the
        # fold law can fire here.
        assert not "phlix-plugin-foobar".startswith("phlix-plugin-foo-bar")
        result = self._run_gate_on(repo_root, tmp_path, plugins)
        assert result.returncode != 0, (
            f"hyphen-fold pair must be refused: stdout={result.stdout!r}")
        assert "near-duplicate" in result.stderr, result.stderr
        assert "phlix-plugin-foo-bar <-> phlix-plugin-foobar" in result.stderr, result.stderr

    def test_near_dup_triple_lists_exactly_the_prefix_couples(self, repo_root, tmp_path):
        """trakt / trakt2 / trakt3: each SUFFIXED name collides with the shared
        PREFIX only — trakt2 vs trakt3 are unrelated siblings and must never be
        reported as a couple."""
        plugins = [
            _gate_neg_entry("phlix-plugin-trakt", "1.0.0"),
            _gate_neg_entry("phlix-plugin-trakt2", "1.0.0"),
            _gate_neg_entry("phlix-plugin-trakt3", "1.0.0"),
        ]
        result = self._run_gate_on(repo_root, tmp_path, plugins)
        assert result.returncode != 0, (
            f"two unallowlisted couples must be refused: stdout={result.stdout!r}")
        assert "phlix-plugin-trakt <-> phlix-plugin-trakt2" in result.stderr, result.stderr
        assert "phlix-plugin-trakt <-> phlix-plugin-trakt3" in result.stderr, result.stderr
        assert "phlix-plugin-trakt2 <-> phlix-plugin-trakt3" not in result.stderr, \
            f"sibling suffixes are not a couple: {result.stderr!r}"

    def test_near_dup_expired_mint_pair_is_refused_by_the_shipped_gate(self, repo_root, tmp_path):
        """S-registry-05 flipped this law: the phantom-mint exemption was a
        ledger entry, not a licence. The retired bare rows left plugins.json
        and NEAR_DUP_ALLOWLIST expired to [] — and the retired-name arm behind
        it refuses the bare name outright — so the same couple now REDS
        exactly like an unlisted pair (re-admission needs a fresh owner ruling
        in BOTH views: pinned by TestRetiredCatalogLaw)."""
        plugins = [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            _gate_neg_entry("phlix-plugin-phantom-mint", "1.0.0"),
            _gate_neg_entry("phlix-plugin-phantom-mint-theme", "1.0.0"),
        ]
        result = self._run_gate_on(repo_root, tmp_path, plugins)
        assert result.returncode != 0, (
            f"the expired mint exemption must refuse the couple: stdout={result.stdout!r}")
        assert "near-duplicate" in result.stderr, result.stderr
        assert "phlix-plugin-phantom-mint <-> phlix-plugin-phantom-mint-theme" \
            in result.stderr, result.stderr

    def test_near_dup_teeth_empty_allowlist_reeves_the_mint_pair(self, repo_root, tmp_path):
        """Both teeth directions against a tmp copy of the shipped gate: with
        NEAR_DUP_ALLOWLIST emptied, the mint fixture goes RED — since
        S-registry-05 the def IS shipped empty (the retirement expired the
        exemption), so this variant reproduces the committed refusal as an
        explicit lockstep tooth: the arm still convicts the couple when both
        rows sit in the catalog."""
        gate_text = (repo_root / "scripts/catalog-gate.jq").read_text()
        assert self.GATE_DEF_NEEDLE in gate_text, "gate def needle drifted"
        variant = re.sub(
            r"def NEAR_DUP_ALLOWLIST: \[.*?\];",
            "def NEAR_DUP_ALLOWLIST: [];",
            gate_text, count=1, flags=re.DOTALL)
        assert "def NEAR_DUP_ALLOWLIST: [];" in variant, "def rewrite did not take"
        gate = tmp_path / "scripts" / "catalog-gate.jq"
        gate.parent.mkdir()
        gate.write_text(variant)
        path = self._write(tmp_path, [
            _gate_neg_entry("phlix-plugin-phantom-mint", "1.0.0"),
            _gate_neg_entry("phlix-plugin-phantom-mint-theme", "1.0.0"),
        ])
        result = TestCatalogGateNegative._run_gate(tmp_path, path)
        assert result.returncode != 0 and "near-duplicate" in result.stderr, (
            f"emptying the allowlist must reeve the ruled couple: "
            f"rc={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}")

    def test_near_dup_teeth_trakt_couple_passes_when_listed(self, repo_root, tmp_path):
        """The other tooth: LISTING the trakt squatter couple in the def makes
        the same fixture GREEN — the allowlist is load-bearing input to the
        arm, and a future owner ruling can admit a couple exactly this way."""
        gate_text = (repo_root / "scripts/catalog-gate.jq").read_text()
        assert self.GATE_DEF_NEEDLE in gate_text, "gate def needle drifted"
        variant = re.sub(
            r"def NEAR_DUP_ALLOWLIST: \[.*?\];",
            'def NEAR_DUP_ALLOWLIST: [\n  ["phlix-plugin-trakt", "phlix-plugin-trakt2"]\n];',
            gate_text, count=1, flags=re.DOTALL)
        assert '"phlix-plugin-trakt"' in variant, "def rewrite did not take"
        gate = tmp_path / "scripts" / "catalog-gate.jq"
        gate.parent.mkdir()
        gate.write_text(variant)
        path = self._write(tmp_path, [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            _gate_neg_entry("phlix-plugin-trakt", "1.0.0"),
            _gate_neg_entry("phlix-plugin-trakt2", "1.0.0"),
        ])
        result = TestCatalogGateNegative._run_gate(tmp_path, path)
        assert result.returncode == 0, (
            f"listing the couple must admit it (exit {result.returncode}): {result.stderr}")
        assert "OK: 3 entries" in result.stdout, result.stdout

    def test_admission_near_duplicate_views_cannot_drift(self, repo_root):
        """Lockstep law: the executable def and the owner ledger are the SAME
        set of couples, parsed from the shipped artifacts — a ruling written
        into one view but not the other is caught here (the PHP updater reads
        only admit/pending/retired, so drift would otherwise be invisible to
        CI until a human noticed which file lies). Today the locked set is
        EMPTY: the phantom-mint retirement expired the couple from BOTH views
        in the same wave — the guard now refuses any partial re-add drift."""
        gate_text = (repo_root / "scripts/catalog-gate.jq").read_text()
        match = self.NEAR_DUP_DEF_RE.search(gate_text)
        assert match is not None, "NEAR_DUP_ALLOWLIST def not found in the shipped gate"
        gate_pairs = {tuple(sorted(pair)) for pair in json.loads(match.group(1))}
        admission = json.loads(
            (repo_root / "scripts/admission-allowlist.json").read_text())
        ledger_pairs = {tuple(sorted(row["pair"])) for row in admission["near_duplicate"]}
        assert gate_pairs == ledger_pairs, (
            f"gate view {sorted(gate_pairs)} drifted from the owner ledger "
            f"{sorted(ledger_pairs)}")
        # Non-vacuity, post-S-registry-05: the ledger is EMPTY on purpose —
        # the retirement pruned the rows and expired the exemption in one
        # wave. The scan half stays load-bearing: the couple STILL satisfies
        # the predicate, so conviction is the law, not an accident of
        # membership, and the retired name lives in the gate's retired view.
        assert not gate_pairs and not ledger_pairs, (
            f"the exemption ledger must be empty since the retirement: "
            f"gate {sorted(gate_pairs)} ledger {sorted(ledger_pairs)}")
        assert self.MINT_PAIR[0] in json.loads(
            re.search(r"def RETIRED_NAMES: (\[.*?\]);", gate_text, re.DOTALL).group(1)), \
            "the retired bare name must live in the gate's retired view instead"
        assert self._near_pairs(self.MINT_PAIR) == [self.MINT_PAIR], \
            "the retired couple still satisfies the law's own scan predicate"

    def test_near_dup_live_catalog_frontier_is_the_allowlist(self, repo_root):
        """The shipped catalog must sit precisely on the ruled exemption
        frontier: scanning the live names with the law's predicate reproduces
        exactly NEAR_DUP_ALLOWLIST — no unallowlisted near-duplicate ships in
        plugins.json, and no allowlist entry outlives a real collision (the
        bare phantom-mint row disappearing later must prune its exemption
        in the same wave — S-registry-05 executed exactly this prescription:
        the rows left and the exemption was pruned in the same wave; the
        ruling now lives as .retired data)."""
        plugins = json.loads((repo_root / "plugins.json").read_text())["plugins"]
        live_pairs = self._near_pairs([entry["name"] for entry in plugins])
        gate_text = (repo_root / "scripts/catalog-gate.jq").read_text()
        match = self.NEAR_DUP_DEF_RE.search(gate_text)
        assert match is not None, "NEAR_DUP_ALLOWLIST def not found in the shipped gate"
        allowed = {tuple(sorted(pair)) for pair in json.loads(match.group(1))}
        assert {tuple(pair) for pair in live_pairs} == allowed, (
            f"live collisions {live_pairs} drifted from the allowlist "
            f"{sorted(allowed)} — every new near-duplicate is an owner decision")
        assert not live_pairs, (
            f"the retirement pruned the mint rows; the live catalog must carry "
            f"ZERO near-duplicate collisions now: {live_pairs}")


class TestRetiredCatalogLaw:
    """(phlix-plugins-007 / S-registry-05) Retirement as data: the owner's
    phantom-mint ruling ships in scripts/admission-allowlist.json .retired
    (the SSOT) and mirrors into the shipped gate (RETIRED_NAMES arm) and the
    updater's prune leg. The live catalog carries NO bare rows even though the
    bare repo still carries the discovery topic (live-verified 2026-12-04 —
    README 'Phantom Mint duplicate' records the raw list); convergence no
    longer waits on topic loss. plugins.schema.json's optional `retired`
    boolean is a vocabulary marker for forked/transitional catalogs only.
    Together with the expired near-duplicate exemption, a hand-re-add is
    refused in CI and the next bot run prunes it back."""

    BARE = "phlix-plugin-phantom-mint"
    THEME = "phlix-plugin-phantom-mint-theme"
    RE_RETIRED_DEF = re.compile(r"def RETIRED_NAMES: (\[.*?\]);", re.DOTALL)
    # The REAL pruned rows (release/dev ref equality is honest on a
    # single-commit repo) — mutants re-add these exact bytes.
    BARE_RELEASE = {
        "name": "phlix-plugin-phantom-mint", "title": "Phantom Mint",
        "type": "ui-theme",
        "repo": "https://github.com/detain/phlix-plugin-phantom-mint",
        "ref": "69994d797883972fba360705ac875a0b28829e85",
        "artifactSha256": "bea38f30733105b6eddac4a8ccab6d76a0bbcbef713d0dc589b635630deb5f91",
        "version": "1.0.0", "minServerVersion": "0.44.0",
        "verified": False, "deprecated": False, "yanked": False,
        "author": "detain",
        "tags": ["midnight", "mint-theme", "mit-license", "phantom-mint", "php8"],
    }
    BARE_DEV = {
        "name": "phlix-plugin-phantom-mint", "title": "Phantom Mint",
        "type": "ui-theme",
        "repo": "https://github.com/detain/phlix-plugin-phantom-mint",
        "ref": "69994d797883972fba360705ac875a0b28829e85",
        "artifactSha256": "bea38f30733105b6eddac4a8ccab6d76a0bbcbef713d0dc589b635630deb5f91",
        "version": "dev", "channel": "dev", "minServerVersion": "0.44.0",
        "verified": False, "deprecated": False, "yanked": False,
        "author": "detain",
        "tags": ["midnight", "mint-theme", "mit-license", "phantom-mint", "php8"],
    }

    @staticmethod
    def _catalog(plugins):
        """Canonical order per the gate's sort law (name asc, dev last within
        name, version tie-break) so the ordering arm never pre-empts the
        retired arm under test."""
        return {"schemaVersion": 2,
                "name": "Phlix Plugin Catalog (retired-name law probes)",
                "plugins": sorted(
                    plugins,
                    key=lambda e: (e["name"], e["version"] == "dev", e["version"]))}

    @classmethod
    def _write(cls, tmp_path, plugins):
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(cls._catalog(plugins)))
        return path

    def _gate_variant(self, repo_root, tmp_path, *, near_dup=None, retired=None):
        """Copy of the shipped gate with the named view(s) rewritten (the
        reeve/listed teeth pattern of TestNearDuplicateGateLaw)."""
        gate_text = (repo_root / "scripts/catalog-gate.jq").read_text()
        if near_dup is not None:
            gate_text = re.sub(
                r"def NEAR_DUP_ALLOWLIST: \[.*?\];",
                "def NEAR_DUP_ALLOWLIST: " + json.dumps(near_dup) + ";",
                gate_text, count=1, flags=re.DOTALL)
        if retired is not None:
            gate_text = self.RE_RETIRED_DEF.sub(
                "def RETIRED_NAMES: " + json.dumps(retired) + ";",
                gate_text, count=1)
        gate = tmp_path / "scripts" / "catalog-gate.jq"
        gate.parent.mkdir(parents=True, exist_ok=True)
        gate.write_text(gate_text)
        return gate

    def test_retired_rows_absent_from_live_catalog(self, repo_root):
        plugins = json.loads((repo_root / "plugins.json").read_text())["plugins"]
        assert [e for e in plugins if e["name"] == self.BARE] == []
        admission = json.loads(
            (repo_root / "scripts/admission-allowlist.json").read_text())
        assert admission["retired"] == [self.BARE]
        assert self.BARE not in admission["admit"]
        assert self.THEME in admission["admit"]
        assert admission["admit"] == sorted(admission["admit"])
        assert len(admission["admit"]) == 20

    def test_retired_name_views_cannot_drift(self, repo_root):
        """The shipped gate view and the owner ledger are the SAME retired set
        (mirror law of the near-duplicate lockstep) — non-vacuous: it really
        carries the phantom-mint identity."""
        gate_text = (repo_root / "scripts/catalog-gate.jq").read_text()
        match = self.RE_RETIRED_DEF.search(gate_text)
        assert match is not None, "RETIRED_NAMES def not found in the shipped gate"
        gate_names = json.loads(match.group(1))
        admission = json.loads(
            (repo_root / "scripts/admission-allowlist.json").read_text())
        assert set(gate_names) == set(admission["retired"]), (
            f"gate retired view {gate_names} drifted from the ledger "
            f"{admission['retired']}")
        assert self.BARE in gate_names, \
            "non-vacuity: the retired mint identity is in the gate view"

    def test_gate_retired_bare_reinsertion_alone_is_refused(self, repo_root, tmp_path):
        """The retired arm convicts on its OWN: a shape-valid bare row (the
        real pruned bytes) with no -theme twin present — no near-duplicate
        couple exists, so only the retired law can speak."""
        path = self._write(tmp_path, [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"), self.BARE_RELEASE])
        result = TestCatalogGateNegative._run_gate(repo_root, path)
        assert result.returncode != 0, (
            f"a retired identity must never occupy plugins.json: stdout={result.stdout!r}")
        assert "retired name(s) present" in result.stderr, result.stderr
        assert self.BARE in result.stderr, result.stderr
        assert "phlix-plugin-alpha" not in result.stderr.split("RETIRED_NAMES")[-1], \
            "the refusal must name only the retired identity"

    def test_gate_retired_pair_reinsertion_refused_by_the_expired_couple(self, repo_root, tmp_path):
        """Full bot-shape re-add (bare release+dev + theme twin, canonically
        ordered): refused — the expired near-duplicate ledger convicts at the
        earlier arm, and the retired arm stands behind it (assertion tolerant
        to WHICH law speaks first; the couple must be named)."""
        path = self._write(tmp_path, [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            self.BARE_RELEASE, self.BARE_DEV,
            _gate_neg_entry(self.THEME, "1.0.0"),
        ])
        result = TestCatalogGateNegative._run_gate(repo_root, path)
        assert result.returncode != 0, (
            f"the re-added mint neighborhood must be refused: {result.stdout!r}")
        assert "near-duplicate" in result.stderr \
            or "retired name(s) present" in result.stderr, result.stderr
        assert self.BARE in result.stderr, result.stderr

    def test_gate_retired_survivor_control_is_green(self, repo_root, tmp_path):
        """The canonical-order control: the SURVIVOR identity ships — the
        retired law must convict the dead name only, never its twin."""
        path = self._write(tmp_path, [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            _gate_neg_entry(self.THEME, "1.0.0"),
        ])
        result = TestCatalogGateNegative._run_gate(repo_root, path)
        assert result.returncode == 0, (
            f"survivor control (exit {result.returncode}): {result.stderr}")
        assert "OK: 2 entries" in result.stdout, result.stdout

    def test_retired_teeth_view_membership_is_the_convicting_input(self, repo_root, tmp_path):
        """Both directions against tmp gate copies: an EMPTYED retired view
        lets the bare row through (the def, not ordering, is what refuses it);
        an unrelated name in the view convicts THAT name instead — the arm
        reads the list, it is not keyed to phantom-mint."""
        self._gate_variant(repo_root, tmp_path, retired=[])
        path = self._write(tmp_path, [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"), self.BARE_RELEASE])
        result = TestCatalogGateNegative._run_gate(tmp_path, path)
        assert result.returncode == 0, (
            f"emptying the retired view must admit the row back (the list is "
            f"the law): {result.stderr}")
        reeve = self._gate_variant(
            repo_root, tmp_path / "b", retired=["phlix-plugin-alpha"])
        assert 'def RETIRED_NAMES: ["phlix-plugin-alpha"];' in reeve.read_text(), \
            "def rewrite did not take"
        path2 = self._write(tmp_path / "b", [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            _gate_neg_entry(self.THEME, "1.0.0"),
        ])
        result2 = TestCatalogGateNegative._run_gate(tmp_path / "b", path2)
        assert result2.returncode != 0 and "phlix-plugin-alpha" in result2.stderr \
            and self.BARE not in result2.stderr, (
            f"the arm must convict exactly the listed name: {result2.stderr!r}")

    def test_retired_mint_pair_ships_only_when_ruled_in_both_views(self, repo_root, tmp_path):
        """The re-admission path documented as teeth: the couple was only ever
        shippable while NEAR_DUP_ALLOWLIST LISTED it and the retired view did
        NOT; restoring both views greens the same fixture. A future owner
        ruling must edit both files (and .admit) — a one-sided restore still
        convicts (pinned by the shipped-gate refusal above)."""
        variant_dir = tmp_path / "v"
        self._gate_variant(repo_root, variant_dir,
                           near_dup=[[self.BARE, self.THEME]], retired=[])
        path = self._write(variant_dir, [
            _gate_neg_entry("phlix-plugin-alpha", "1.0.0"),
            self.BARE_RELEASE,
            _gate_neg_entry(self.THEME, "1.0.0"),
        ])
        result = TestCatalogGateNegative._run_gate(variant_dir, path)
        assert result.returncode == 0, (
            f"both-views-restored must ship the historical exemption: {result.stderr}")
        assert "OK: 3 entries" in result.stdout, result.stdout

    def test_schema_retired_keyword_accepted(self, repo_root, schema_json):
        """Vocabulary shipped: the per-entry optional `retired` boolean
        validates (forked/transitional catalogs); a non-boolean retires RED —
        the marker is typed, not free text. The OFFICIAL catalog still carries
        zero retired entries (live rows above; the gate arm refuses presence)."""
        schema = schema_json  # conftest parses the schema file
        def doc(e):
            return {"schemaVersion": 2, "name": "retired-keyword probe",
                    "plugins": [e]}
        entry = dict(self.BARE_RELEASE)
        entry["retired"] = True
        jsonschema.validate(doc(entry), schema)  # marker accepted
        bad = dict(self.BARE_RELEASE)
        bad["retired"] = "yes"
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(doc(bad), schema)
        live = json.loads((repo_root / "plugins.json").read_text())["plugins"]
        assert all("retired" not in e for e in live), \
            "the official catalog carries no retired entries — tombstoning is " \
            "not a substitute for removal"


class TestUpdaterSimFixtures:
    """(S-registry-03) The trust-reset chain as BEHAVIOR, not strings: each
    committed fixture in tests/fixtures/updater/ drives the real
    scripts/update-checksums.php under --sim — the fixture is materialized
    into the documented skip-fetch state layout, the same Phase A/B/C
    machinery CI runs executes, and the assertions inspect the resulting
    catalog entries plus the captured log (TRUST / REMOVE / roll-forward
    lines). Concrete outcomes only: a file that merely mentions the laws
    passes the old text greps, none of these."""

    @staticmethod
    def _run_sim(repo_root, fixture, tmp_path):
        script = repo_root / "scripts" / "update-checksums.php"
        out = tmp_path / "out.json"
        log = tmp_path / "out.log"
        r = subprocess.run(
            ["php", str(script), "--sim",
             "--fixtures", str(repo_root / "tests" / "fixtures" / "updater" / f"{fixture}.json"),
             "--out", str(out), "--log", str(log)],
            cwd=str(repo_root), capture_output=True, text=True, timeout=120,
        )
        assert r.returncode == 0, (
            f"sim run {fixture} rc={r.returncode}\n"
            f"STDERR:\n{r.stderr}\nSTDOUT:\n{r.stdout}"
        )
        return json.loads(out.read_text()), log.read_text()

    @staticmethod
    def _entries(catalog, name):
        return [e for e in catalog["plugins"] if e["name"] == name]

    @staticmethod
    def _releases(entries):
        return [e for e in entries if e["version"] != "dev"]

    def test_updater_php_file_passes_lint(self, repo_root):
        r = subprocess.run(
            ["php", "-l", str(repo_root / "scripts" / "update-checksums.php")],
            cwd=str(repo_root), capture_output=True, text=True, timeout=60,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        assert "No syntax errors" in r.stdout

    def test_updater_workflow_is_a_thin_caller(self, repo_root):
        """The heredoc is retired: the compute step invokes the committed
        script, and no workflow file carries a PHP heredoc anymore."""
        wf = repo_root / ".github" / "workflows" / "update-checksums.yml"
        text = wf.read_text()
        assert "run: php scripts/update-checksums.php" in text
        assert "php << 'PHPEOF'" not in text
        for f in sorted((repo_root / ".github" / "workflows").iterdir()):
            assert "PHPEOF" not in f.read_text(), f"{f.name} still carries a heredoc"

    def test_updater_fixture_carry_verified(self, repo_root, tmp_path):
        """Carry path: a clean semver roll-forward whose lineage map says
        'ahead' KEEPS verified=true — with no TRUST line at all — and the
        hand-authored summary rides the new entry."""
        catalog, log = self._run_sim(repo_root, "carry_verified", tmp_path)
        rows = self._entries(catalog, "phlix-plugin-simcarry")
        releases = self._releases(rows)
        assert [e["version"] for e in releases] == ["1.1.0"], releases
        entry = releases[0]
        assert entry["verified"] is True
        assert entry["ref"] == "e" * 40
        assert entry["artifactSha256"] == "f" * 64
        assert entry.get("summary") == "HAND-AUTHORED carry one-liner."
        dev = [e for e in rows if e["version"] == "dev"][0]
        assert dev["verified"] is False
        assert dev["ref"] == "a" * 40
        assert "release version 1.0.0 -> 1.1.0 (tag 'v1.1.0', verified carry=true)" in log
        assert "TRUST" not in log

    def test_updater_fixture_carry_dev_launder(self, repo_root, tmp_path):
        """phlix-plugins-033 (S-plugins-022): the carryVerified fallback
        excludes dev rows. A baseline whose ONLY verified=true row is the dev
        entry (gate-illegal poison, the shape dev_reset seeds) beside an
        unverified release must roll forward to verified=false — a dev
        attestation can never launder trust onto a release row. The lineage
        probe never even runs (nothing to carry), so there is no TRUST line;
        the dev refresh scrubs the poison. Red at the parent: the old
        any-entry fallback returned the dev row's true."""
        catalog, log = self._run_sim(repo_root, "carry_dev_launder", tmp_path)
        rows = self._entries(catalog, "phlix-plugin-simlaunder")
        releases = self._releases(rows)
        assert [e["version"] for e in releases] == ["1.1.0"], releases
        entry = releases[0]
        assert entry["verified"] is False
        assert entry["ref"] == "e" * 40
        assert entry["artifactSha256"] == "f" * 64
        dev = [e for e in rows if e["version"] == "dev"][0]
        assert dev["verified"] is False
        assert "release version 1.0.0 -> 1.1.0 (tag 'v1.1.0', verified carry=false)" in log
        assert "TRUST" not in log

    def test_updater_fixture_release_lineage_ahead_and_missing(self, repo_root, tmp_path):
        """The lineage gate FIRES on a moved roll-forward pin: a mapped
        'ahead' keeps trust; an UNLISTED pair fails closed to 'unknown' —
        broken lineage — and resets verified with a TRUST line. One run, two
        repos, proves both arms are behavior and not text."""
        catalog, log = self._run_sim(repo_root, "release_lineage_ok", tmp_path)
        fine = self._releases(self._entries(catalog, "phlix-plugin-simlinfine"))
        missing = self._releases(self._entries(catalog, "phlix-plugin-simlinmissing"))
        assert [e["version"] for e in fine] == ["1.1.0"] and fine[0]["verified"] is True
        assert [e["version"] for e in missing] == ["1.1.0"]
        assert missing[0]["verified"] is False
        assert "TRUST phlix-plugin-simlinmissing: 1.0.0 -> 1.1.0: lineage broken" in log
        assert "TRUST phlix-plugin-simlinfine" not in log
        assert log.count("TRUST ") == 1
        assert "verified carry=false" in log

    def test_updater_fixture_reattested_verified_identical_vs_diverged(self, repo_root, tmp_path):
        """reattestedVerified()'s status discrimination is exact-string:
        'identical' ACCEPTS (a squashed-but-equivalent pin keeps trust),
        anything else — here 'diverged' — resets with the full law sentence."""
        catalog, log = self._run_sim(repo_root, "reattested_verified", tmp_path)
        same = self._releases(self._entries(catalog, "phlix-plugin-simlinidentical"))
        back = self._releases(self._entries(catalog, "phlix-plugin-simlinbehind"))
        assert same[0]["verified"] is True
        assert back[0]["verified"] is False
        assert ("TRUST phlix-plugin-simlinbehind: 1.0.0 -> 1.1.0: lineage broken — "
                "old ref is not an ancestor of the new pin (force-push/rewrite?)") in log
        assert "TRUST phlix-plugin-simlinidentical" not in log

    def test_updater_fixture_same_version_repin_resets_trust(self, repo_root, tmp_path):
        """The UPSERT arm, descendant/no-seam case: a recreated tag whose version
        is unchanged (the catalog entry for 1.0.0 already exists, the tag ref
        moved) resets verified and MOVES the pin. This fixture carries no
        lineage map and runs in skip-fetch mode, so the lineage seam is
        unavailable and the reset is the plain semver-immutability event —
        the row is NOT duplicated or removed. (When lineage IS available and
        answers non-descendant, the sibling same_version_non_lineage test pins
        that the pin is HELD instead of re-minted — phlix-plugins-011.)"""
        catalog, log = self._run_sim(repo_root, "same_version_trust_reset", tmp_path)
        rows = self._entries(catalog, "phlix-plugin-simrepin")
        releases = self._releases(rows)
        assert [e["version"] for e in releases] == ["1.0.0"], releases
        entry = releases[0]
        assert entry["verified"] is False
        assert entry["ref"] == "e" * 40
        assert entry["artifactSha256"] == "f" * 64
        assert ("TRUST phlix-plugin-simrepin@1.0.0: tag recreated — same version, "
                "different commit (semver immutability trust event) — "
                "verified reset to false for re-attestation") in log
        # The seam-unavailable case must NOT fabricate a hold: no yanked-review
        # line, no non-descendant sentence.
        assert "yanked-review" not in log
        assert "not a descendant" not in log

    def test_updater_fixture_same_version_non_lineage_holds_the_pin(self, repo_root, tmp_path):
        """phlix-plugins-011 (S-plugins-009): the same-version branch now
        consumes releaseLineageOk through the same compare-API seam roll-forward
        uses. One fixture run, three repos, three arms — behavior, not text:
        (1) map 'diverged' (a force-pushed retag): the pin is HELD at its
        lineaged ref/sha AND the whole install contract rides the pinned bytes —
        the divergent tagged manifest (ui-theme/2.0.0/squatter) must not rewrite
        a held row's type/minServerVersion/author (fix round 1, review r1
        major 1) — verified resets with the non-descendant TRUST sentence, the
        event surfaces as a yanked-review ::warning::, and the row logs no
        sha-arrow 'move' between two identical digests (r1 minor 4);
        (2) map 'ahead' with the seam live: the descendant arm MOVES the pin to
        e/f and the metadata rides the new manifest — the contrast that tells
        'diverged' apart from the fail-closed 'unknown' an unmapped pair decodes
        to, so a drifted lineage key reddens here instead of silently holding
        everything (r1 minor 1);
        (3) an empty baseline ref: the probe is gated on a non-empty old ref —
        the precondition the roll-forward leg enforces — so the pin re-mints
        instead of being 'held' at '' and blanking the install target
        (r1 minor 2). Red at the parent: the old branch hardcoded
        reattestedVerified(true, true,true,true) with no lineage check, so arm
        1 moved the pin to e/f carrying the refused manifest's metadata and
        emitted neither the hold nor the warning."""
        catalog, log = self._run_sim(repo_root, "same_version_non_lineage", tmp_path)
        rows = self._entries(catalog, "phlix-plugin-simnonlin")
        releases = self._releases(rows)
        assert [e["version"] for e in releases] == ["1.0.0"], releases
        entry = releases[0]
        # The pin is HELD at the pre-retag bytes, not re-minted to the retag.
        assert entry["ref"] == "c" * 40, "non-descendant retag must not move the pin"
        assert entry["artifactSha256"] == "d" * 64, "non-descendant retag must not re-mint the digest"
        assert entry["verified"] is False
        # The hold covers the WHOLE install contract: a refused manifest may not
        # rewrite attribution, category or server-floor without moving a byte.
        assert entry["type"] == "metadata-provider", "held row must not adopt the refused manifest's type"
        assert entry["minServerVersion"] == "1.0.0", "held row must not adopt the refused manifest's server-floor"
        assert entry["author"] == "detain", "held row must not adopt the refused manifest's author"
        # A human hears about it: the yanked-review warning names the hold.
        assert ("yanked-review ::warning::phlix-plugin-simnonlin@1.0.0: recreated "
                "tag is not a descendant of the pinned commit") in log
        assert "pin HELD at cccccccccccc..." in log
        # The TRUST line carries the non-descendant sentence, not the plain
        # immutability one, and the immutability-only phrasing is absent for
        # this repo (the sibling arms in the same run legitimately print it).
        assert ("TRUST phlix-plugin-simnonlin@1.0.0: tag recreated — same version, "
                "different commit, and the new commit is not a descendant of the "
                "pinned one (force-push/rewrite?) — verified reset to false for "
                "re-attestation") in log
        assert ("TRUST phlix-plugin-simnonlin@1.0.0: tag recreated — same version, "
                "different commit (semver immutability trust event)") not in log
        # A held pin never logs a sha-arrow 'move' between two identical digests.
        assert "Plugin phlix-plugin-simnonlin: pin HELD, no move (dddddddddddddddd...)" in log
        assert "Plugin phlix-plugin-simnonlin: dddddddddddddddd... ->" not in log

        # (2) Descendant arm, seam live: the pin moves and the metadata rides
        # the new manifest — the plain immutability event, no hold, no warning.
        head = self._releases(self._entries(catalog, "phlix-plugin-simahead"))[0]
        assert head["ref"] == "e" * 40 and head["artifactSha256"] == "f" * 64
        assert head["type"] == "ui-theme" and head["minServerVersion"] == "2.0.0"
        assert head["author"] == "ahead-author"
        assert head["verified"] is False
        assert "yanked-review ::warning::phlix-plugin-simahead" not in log
        assert ("TRUST phlix-plugin-simahead@1.0.0: tag recreated — same version, "
                "different commit (semver immutability trust event) — "
                "verified reset to false for re-attestation") in log

        # (3) Empty-ref baseline: no probe, no hold — the pin re-mints rather
        # than being 'held' at a blanked install target.
        blank = self._releases(self._entries(catalog, "phlix-plugin-simblankref"))[0]
        assert blank["ref"] == "e" * 40, "empty old ref must not be 'held' at ''"
        assert blank["artifactSha256"] == "f" * 64
        assert "yanked-review ::warning::phlix-plugin-simblankref" not in log

    def test_updater_fixture_stale_releases_are_removed(self, repo_root, tmp_path):
        """Roll-forward is a MOVE, not an append: every release row whose
        version is neither dev nor the new tag version is removed, each with
        its own REMOVE line."""
        catalog, log = self._run_sim(repo_root, "stale_remove", tmp_path)
        rows = self._entries(catalog, "phlix-plugin-simstale")
        releases = self._releases(rows)
        assert [e["version"] for e in releases] == ["2.0.0"], releases
        assert releases[0]["verified"] is True
        assert "REMOVE phlix-plugin-simstale@1.0.0 (stale release; latest tag version 2.0.0)" in log
        assert "REMOVE phlix-plugin-simstale@1.2.0 (stale release; latest tag version 2.0.0)" in log

    def test_updater_fixture_dev_entry_never_verified(self, repo_root, tmp_path):
        """The dev-channel floor: a POISONED baseline (dev row verified=true)
        coming through a dev-only refresh (no tagged fixture) is FORCED back
        to verified=false — the dev entry can never carry trust."""
        catalog, log = self._run_sim(repo_root, "dev_reset", tmp_path)
        rows = self._entries(catalog, "phlix-plugin-simdev")
        assert [e["version"] for e in rows] == ["dev"], rows
        assert rows[0]["verified"] is False
        assert rows[0]["ref"] == "a" * 40
        assert rows[0]["artifactSha256"] == "0" * 64
        assert "Plugin phlix-plugin-simdev dev:" in log

    def test_updater_fixture_author_carry(self, repo_root, tmp_path):
        """phlix-plugins-030 (S-registry-24): the manifest is the author
        authority and 'detain' is the fallback only where the manifest cannot
        speak. Fresh rows mint from the manifest (tagged
        for release, HEAD for dev); a silent or junk author (multiline,
        whitespace-only) is dropped whole, never truncated; a stationary
        upsert/dev refresh converges the existing row onto the manifest value;
        and none of this touches an attestation — zero TRUST lines."""
        catalog, log = self._run_sim(repo_root, "author_carry", tmp_path)
        carry = self._entries(catalog, "phlix-plugin-simauthcarry")
        assert self._releases(carry)[0]["author"] == "octocat"
        assert [e for e in carry if e["version"] == "dev"][0]["author"] == "octocat"
        assert self._releases(carry)[0]["ref"] == "e" * 40
        missing = self._entries(catalog, "phlix-plugin-simauthmissing")
        assert all(e["author"] == "detain" for e in missing), missing
        junk = self._entries(catalog, "phlix-plugin-simauthjunk")
        assert self._releases(junk)[0]["author"] == "detain"
        assert [e for e in junk if e["version"] == "dev"][0]["author"] == "detain"
        upsert = self._entries(catalog, "phlix-plugin-simauthupsert")
        release = self._releases(upsert)[0]
        assert release["author"] == "alice"
        assert release["verified"] is True
        assert release["ref"] == "e" * 40
        assert release.get("summary") == "HAND-AUTHORED stationary-upsert one-liner."
        assert [e for e in upsert if e["version"] == "dev"][0]["author"] == "alice"
        assert "TRUST" not in log
        assert "ADD phlix-plugin-simauthcarry@" in log

    def test_updater_self_test_author_carry_seam(self, repo_root):
        """The shipped script self-pins the carry law: --fixture-test
        author_carry drives the same fixture through --sim in a child and
        exits 0 with its OK line (usage failures still exit 2)."""
        r = subprocess.run(
            ["php", str(repo_root / "scripts" / "update-checksums.php"),
             "--fixture-test", "author_carry"],
            cwd=str(repo_root), capture_output=True, text=True, timeout=120,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        assert "OK fixture-test author_carry" in r.stdout

    def test_updater_sim_output_passes_catalog_gate(self, repo_root, tmp_path):
        """The sim output is the same canonical document CI writes: the
        blocking catalog gate (jq) must pass it verbatim."""
        jq = shutil.which("jq")
        if jq is None:
            pytest.skip("jq binary unavailable in this venue")
        catalog_out = tmp_path / "out.json"
        _, _ = self._run_sim(repo_root, "carry_verified", tmp_path)
        # _run_sim wrote its own out.json under tmp_path; re-run against the
        # gate-consumed path deterministically:
        r = subprocess.run(
            [jq, "-e", "-r", "-f", str(repo_root / "scripts" / "catalog-gate.jq"), str(catalog_out)],
            cwd=str(repo_root), capture_output=True, text=True, timeout=60,
        )
        assert r.returncode == 0, f"sim output fails the catalog gate: {r.stderr}"

    def test_updater_sim_usage_failures_exit_two(self, repo_root, tmp_path):
        """Sim-usage errors exit 2, never status 1 — status 1 is reserved by
        the robustness contract for the enumerated live failure classes."""
        r = subprocess.run(
            ["php", str(repo_root / "scripts" / "update-checksums.php"),
             "--sim", "--out", str(tmp_path / "never.json")],
            cwd=str(repo_root), capture_output=True, text=True, timeout=60,
        )
        assert r.returncode == 2, r.stdout + r.stderr
        assert "FATAL(sim)" in r.stderr

    # --- S-registry-09 (phlix-plugins-010/-014), extended by S-plugins-016 ---
    # OUTPUT validation: EVERY committed fixture in tests/fixtures/updater/
    # carries the sim-output contract — idempotent double-run byte identity,
    # both catalog validators on every output, and canonical entry key order.
    # The updater-sim job in .github/workflows/validate-catalog.yml runs
    # exactly these laws over the same list in CI; the zero-drop inventory
    # test below reddens if the loop list ever diverges from the directory or
    # from this constant, so the contract stays visible locally and in CI.
    SIM_CONTRACT_FIXTURES = (
        "author_carry", "carry_cap", "carry_dev_launder", "carry_verified",
        "dev_churn", "dev_reset", "lifecycle_carry", "new_name",
        "reattested_verified", "release_lineage_ok", "roll_forward",
        "same_version_non_lineage", "same_version_trust_reset", "stale_remove",
    )
    SIM_CANONICAL_KEY_ORDER = (
        "name", "title", "type", "repo", "ref", "artifactSha256", "version",
        "minServerVersion", "verified", "deprecated", "yanked", "deprecationMessage",
        "author", "tags", "summary", "description",
    )

    def test_updater_sim_loop_is_zero_drop(self, repo_root):
        """(S-plugins-016) Zero-drop inventory: the CI updater-sim loop must
        run EVERY committed fixture in tests/fixtures/updater/. Enumerate the
        directory and assert the workflow's `for fixture in ...` list equals
        it exactly — a fixture committed without joining the loop reddens here
        (and the loop's own on-disk guard reddens in CI). The loop's explicit
        `-eq N` vacuous-pass count must also track the directory, so the
        hand-maintained list can never silently drift from the fleet it
        guards. SIM_CONTRACT_FIXTURES is the local mirror of the same list."""
        wf = (repo_root / ".github" / "workflows" / "validate-catalog.yml").read_text()
        m = re.search(r"for fixture in ([^;]*); do", wf)
        assert m, "the updater-sim fixture loop vanished from validate-catalog.yml"
        loop = tuple(m.group(1).replace("\\", " ").split())
        on_disk = tuple(sorted(
            p.stem for p in (repo_root / "tests" / "fixtures" / "updater").glob("*.json")
        ))
        assert loop == on_disk, (
            "updater-sim loop diverged from tests/fixtures/updater/: "
            f"loop-only={sorted(set(loop) - set(on_disk))} "
            f"dir-only={sorted(set(on_disk) - set(loop))}"
        )
        n = re.search(r'\[ "\$\{ran\}" -eq (\d+) \]', wf)
        assert n, "the updater-sim vacuous-pass count guard vanished"
        assert int(n.group(1)) == len(on_disk), (
            f"sim contract count guard says {n.group(1)} but the fixture "
            f"directory holds {len(on_disk)} — reconcile the -eq arm"
        )
        assert tuple(sorted(self.SIM_CONTRACT_FIXTURES)) == on_disk, (
            "SIM_CONTRACT_FIXTURES (the local mirror) diverged from the "
            "committed fixture directory"
        )

    @staticmethod
    def _run_sim_bytes(repo_root, fixture, out_path):
        """Run --sim exactly once and return the RAW bytes of the output document."""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(
            ["php", str(repo_root / "scripts" / "update-checksums.php"), "--sim",
             "--fixtures", str(repo_root / "tests" / "fixtures" / "updater" / f"{fixture}.json"),
             "--out", str(out_path), "--log", str(out_path.with_suffix(".log"))],
            cwd=str(repo_root), capture_output=True, text=True, timeout=120,
        )
        assert r.returncode == 0, r.stderr[-500:]
        return out_path.read_bytes()

    def test_updater_sim_output_double_run_is_byte_identical(self, repo_root, tmp_path):
        """Idempotency double-run: the same sim over the same fixture twice must
        emit the same bytes — a clock, a pid, a scratch path or state leaking
        between runs all redden here (phlix-plugins-014)."""
        for fixture in self.SIM_CONTRACT_FIXTURES:
            first = self._run_sim_bytes(repo_root, fixture, tmp_path / fixture / "run-a.json")
            second = self._run_sim_bytes(repo_root, fixture, tmp_path / fixture / "run-b.json")
            assert first == second, f"{fixture}: --sim output changed between identical runs"

    def test_updater_sim_output_passes_schema(self, repo_root, tmp_path, schema_json):
        """Every scenario output is a catalog the human-lane validator accepts:
        jsonschema against plugins.schema.json, no venue tooling needed."""
        for fixture in self.SIM_CONTRACT_FIXTURES:
            raw = self._run_sim_bytes(repo_root, fixture, tmp_path / fixture / "out.json")
            jsonschema.validate(json.loads(raw), schema_json)

    def test_updater_sim_output_all_pass_catalog_gate(self, repo_root, tmp_path):
        """Same law, blocking machine lane: the jq gate every catalog push runs
        must accept each sim output verbatim."""
        jq = shutil.which("jq")
        if jq is None:
            pytest.skip("jq binary unavailable in this venue")
        for fixture in self.SIM_CONTRACT_FIXTURES:
            out_path = tmp_path / fixture / "out.json"
            self._run_sim_bytes(repo_root, fixture, out_path)
            r = subprocess.run(
                [jq, "-e", "-r", "-f", str(repo_root / "scripts" / "catalog-gate.jq"), str(out_path)],
                cwd=str(repo_root), capture_output=True, text=True, timeout=60,
            )
            assert r.returncode == 0, f"{fixture}: sim output fails the catalog gate: {r.stderr}"

    def test_updater_sim_output_entries_are_in_canonical_key_order(self, repo_root, tmp_path):
        """Output finalization: the sim emits every entry in the updater's fresh-
        mint key order. dev_churn.json's baseline dev row is authored with
        SCRAMBLED keys, so if the emitted rows never reorder, nothing pins the
        normalizer."""
        for fixture in self.SIM_CONTRACT_FIXTURES:
            raw = self._run_sim_bytes(repo_root, fixture, tmp_path / fixture / "out.json")
            for entry in json.loads(raw)["plugins"]:
                present = [key for key in self.SIM_CANONICAL_KEY_ORDER if key in entry]
                assert list(entry) == present, (
                    f"{fixture}: key order drifted for {entry['name']}@{entry['version']}"
                )

    def test_updater_sim_output_scenario_shapes(self, repo_root, tmp_path):
        """The four fixtures exercise four DISTINCT output shapes — the contract
        must not silently degrade into one path run four times."""
        new = json.loads(self._run_sim_bytes(repo_root, "new_name", tmp_path / "new_name" / "out.json"))
        rows = self._entries(new, "phlix-plugin-simnew")
        assert [e["version"] for e in rows] == ["1.0.0", "dev"]
        assert rows[0]["ref"] == "e" * 40 and rows[0]["artifactSha256"] == "f" * 64
        assert rows[1]["ref"] == "a" * 40 and rows[1]["artifactSha256"] == "0" * 64

        rolled = json.loads(self._run_sim_bytes(repo_root, "roll_forward", tmp_path / "roll_forward" / "out.json"))
        releases = self._releases(self._entries(rolled, "phlix-plugin-simroll"))
        assert [e["version"] for e in releases] == ["1.3.0"]
        assert releases[0]["ref"] == "e" * 40 and releases[0]["artifactSha256"] == "f" * 64
        assert releases[0]["author"] == "sim-roll-author"
        assert releases[0]["summary"] == "Roll-forward carried description"
        assert releases[0]["verified"] is False

        stale = json.loads(self._run_sim_bytes(repo_root, "stale_remove", tmp_path / "stale_remove" / "out.json"))
        stale_rows = self._releases(self._entries(stale, "phlix-plugin-simstale"))
        assert [e["version"] for e in stale_rows] == ["2.0.0"]
        assert stale_rows[0]["verified"] is True

        churned = json.loads(self._run_sim_bytes(repo_root, "dev_churn", tmp_path / "dev_churn" / "out.json"))
        entries = self._entries(churned, "phlix-plugin-simchurn")
        assert [e["version"] for e in entries] == ["2.1.0", "dev"]
        assert entries[0]["ref"] == "e" * 40  # stationary release stays put
        assert entries[1]["ref"] == "a" * 40 and entries[1]["artifactSha256"] == "9" * 64
        assert entries[1]["author"] == "detain"  # the HEAD manifest speaks, not the stale row


class TestRefusalVocabulary:
    """S-registry-27 / phlix-plugins-038: one refusal vocabulary across the
    validation surfaces.

    Every HARD VALIDATION stop in the gate family — scripts/catalog-gate.jq,
    the updater's fail-closed arms in scripts/update-checksums.php, and the
    workflow's own refusal echoes in .github/workflows/update-checksums.yml —
    speaks the unified `REFUSE:` token. Operational exits (a state-file write
    that failed, a push that was rejected, a missing php binary) keep `ERROR:`:
    they report plumbing health, not a validation verdict. The law is pinned
    structurally (one token per halt site, no synonym on any emitted failure
    path) and with an executable teeth case, so a future arm cannot mint a
    second vocabulary ('rejects'-style) without reddening this family. The
    S-06/07/10/15/16/17 negative suites attribute refusals by the LAW NAME
    each message carries after the token — those substrings survive verbatim.
    """

    GATE = "scripts/catalog-gate.jq"

    @pytest.fixture
    def gate(self, repo_root):
        return (repo_root / self.GATE).read_text()

    @pytest.fixture
    def updater_php(self, repo_root):
        return (repo_root / "scripts" / "update-checksums.php").read_text()

    @pytest.fixture
    def update_wf(self, repo_root):
        return (repo_root / ".github" / "workflows" / "update-checksums.yml").read_text()

    def test_gate_every_halt_arm_speaks_refuse(self, gate):
        """Structural: exactly one REFUSE-typed message literal per
        halt_error(1) site, and zero ERROR-typed leftovers — a new arm cannot
        emit a verdict without the token."""
        assert gate.count('"REFUSE: ') == gate.count("halt_error(1)") >= 10
        assert '"ERROR:' not in gate

    def test_gate_negative_law_names_survive_the_token(self, gate):
        """The per-arm attribution substrings the negative suites split on are
        law names AFTER the token, not part of it; each must still be present
        so every refusal keeps convicting at its OWN arm."""
        for name in (
            "plugins.json has no .plugins array",
            "plugins array is empty",
            "malformed entry(ies)",
            "name/repo-basename mismatch",
            "not sorted canonically",
            "duplicate (name, version) pair(s)",
            "more than two entries share a name",
            "duplicate (name, channel) pair(s)",
            "near-duplicate name pair(s)",
            "retired name(s) present in the catalog",
        ):
            assert name in gate, f"gate law name vanished: {name!r}"

    def test_updater_validation_surfaces_speak_refuse(self, updater_php):
        """Every fail-closed VALIDATION/TRUST arm carries the token (admission
        allowlist, catalog parse/shape, semver authority, and the six
        tarball trust refusals); the operational exits keep ERROR — the
        documented split. Bare quoted `'FATAL: ` is the fourth-token class
        that once slipped through: zero occurrences on a validation stop are
        censused. The carve-out is deliberate and total — the simulation
        harness's `FATAL(sim)`/`FATAL(fixture-test)` arms speak a separate
        plumbing vocabulary (paren after FATAL, exit(2) kills, no quoted
        `'FATAL: ` literal) pinned by TestUpdaterSimFixtures, so they are
        catalog-harness usage errors, not validation verdicts."""
        for frag in (
            "REFUSE: admission allowlist missing",
            "REFUSE: plugins.json is not valid JSON",
            "REFUSE: plugins.json has no 'plugins' array",
            "REFUSE: semver authority missing or malformed",
        ):
            assert frag in updater_php, f"updater refusal surface lost token: {frag!r}"
        assert updater_php.count("REFUSE: tarball for") == 6, (
            "curl partial-bytes / redirect-ownership / gzip-integrity / "
            "mktemp-fresh-dir / tar-integrity / tempnam-fetch-file trust "
            "refusals must all speak REFUSE")
        assert updater_php.count("'FATAL: ") == 0, (
            "a bare FATAL:-prefixed validation stop reappeared — every "
            "job-killing validation verdict must speak REFUSE; sim/"
            "fixture-test harness kills carry FATAL( and stay exempt")
        for operational in (
            "ERROR: could not write state file",
            "ERROR: discovery returned no repos",
            "ERROR: all discovered repos were skipped or failed",
            "ERROR: could not write the admission queue",
            "ERROR: could not encode catalog JSON",
            "ERROR: could not write catalog to",
        ):
            assert operational in updater_php, operational

    def test_no_rejection_synonym_on_emitted_failure_paths(self, gate, updater_php, update_wf):
        """'rejects'-style synonyms may live in prose comments but NEVER on a
        line that emits a failure verdict — the acceptance law that keeps this
        one vocabulary instead of two."""
        emitted = [ln for ln in gate.splitlines() if "halt_error" in ln]
        for text in (updater_php, update_wf):
            emitted += [ln for ln in text.splitlines()
                        if "fwrite(STDERR" in ln or ("echo" in ln and ">&2" in ln)]
        assert emitted, "emission-site census is empty — the harness rotted"
        for line in emitted:
            assert "reject" not in line.lower(), (
                f"second refusal synonym on a failure path: {line!r}")

    def test_workflow_refusal_echoes_speak_refuse(self, update_wf):
        """The three hard stops the workflow itself prints (fork guard, the
        checkout JSON check, the in-loop re-gate refusal before the push) all
        carry the token; the two operational exits keep ERROR."""
        for frag in (
            "REFUSE: update-checksums only makes sense",
            "REFUSE: plugins.json is not valid JSON",
            "REFUSE: rebased catalog fails scripts/catalog-gate.jq",
        ):
            assert frag in update_wf, frag
        assert "ERROR: php CLI not available" in update_wf
        assert "ERROR: could not push catalog update" in update_wf

    def test_acceptance_grep_finds_the_token_on_two_plus_surfaces(self, repo_root):
        """The acceptance command itself: `grep -rl REFUSE scripts/
        .github/workflows/` must name at least two files."""
        hits = []
        for sub in ("scripts", ".github/workflows"):
            for path in sorted((repo_root / sub).rglob("*")):
                if not path.is_file():
                    continue
                try:
                    if "REFUSE" in path.read_text():
                        hits.append(str(path.relative_to(repo_root)))
                except (UnicodeDecodeError, OSError):
                    pass
        assert len(hits) >= 2, hits

    def test_refusal_token_is_emitted_live(self, repo_root, tmp_path):
        """Teeth: a catalog actually refused prints REFUSE as the FIRST WORD
        on stderr — the vocabulary is runtime behavior, not string literals
        sitting in sources."""
        jq = shutil.which("jq")
        if jq is None:  # pragma: no cover - ubuntu runners ship jq
            pytest.skip("jq binary unavailable in this venue")
        catalog = tmp_path / "plugins.json"
        catalog.write_text(json.dumps({"plugins": []}))
        r = subprocess.run(
            [jq, "-e", "-r", "-f", str(repo_root / self.GATE), str(catalog)],
            capture_output=True, text=True, timeout=60,
        )
        assert r.returncode != 0
        assert r.stderr.startswith("REFUSE: "), r.stderr
        assert "plugins array is empty" in r.stderr


# ---------------------------------------------------------------------------
# S-registry-15 / phlix-plugins-015: full schema-parity mirror.
#
# scripts/catalog-gate.jq must now refuse everything plugins.schema.json
# refuses, at BOTH levels of the catalog document — not just the entry shapes
# the original gate covered. Two faces of that law:
#
#   1. An INVENTORY PIN: the gate's TOP_KEYS/ENTRY_KEYS mirror lists and its
#      enforced-field literals are diffed against the committed schema itself.
#      If either side ever moves alone the test names the drift — a keyword
#      the schema gained and the gate forgot is exactly how this mirror went
#      stale before (maxServerVersion, the boolean flags, top-level closedness).
#   2. MUTATION PROBES run through BOTH authorities from one shared base:
#      jsonschema proves the mutation is actually illegal under the committed
#      schema, and plain jq (the exact workflow-pinned command line) proves
#      the gate refuses it AT THE RIGHT ARM. A schema-leg-only pass would be
#      ajv theater; a gate-leg-only pass would be strictness the authority
#      never asked for.
#
# The SEMVER def and the semver_parity family belong to S-registry-08 — this
# family reads that arm's output but never restates its grammar.
# ---------------------------------------------------------------------------


def _parity_set_top(**overrides):
    """Whole-catalog mutation: set top-level keys on the synthetic base."""
    def mutate(doc):
        return {**doc, **overrides}
    return mutate


def _parity_drop_top(*keys):
    """Whole-catalog mutation: drop top-level keys from the synthetic base."""
    def mutate(doc):
        return {k: v for k, v in doc.items() if k not in keys}
    return mutate


def _parity_plugins_empty():
    """Whole-catalog mutation: empty the plugins array (the minItems mirror)."""
    def mutate(doc):
        return {**doc, "plugins": []}
    return mutate


class TestSchemaGateParity:
    """(S-registry-15) schema<->gate keyword parity: inventory diff pin,
    double-authority mutation refusals, and a control proving both the live
    plugins.json and the synthetic base satisfy BOTH authorities — so every
    red below is the mutation's doing, never a broken harness."""

    GATE = "scripts/catalog-gate.jq"

    @staticmethod
    def _gate_def_list(gate_text, def_name):
        """Parse a `def NAME: [ ... ];` literal out of the gate script itself.
        Reads what CI executes — never a hand-copied second mirror."""
        m = re.search(rf"def {def_name}:\s*(\[.*?\]);", gate_text, re.DOTALL)
        assert m, (
            f"catalog-gate.jq no longer defines {def_name} — the schema-parity "
            "inventory pin must be re-anchored to the new literal, not dropped")
        return json.loads(m.group(1))

    def test_schema_parity_keyword_inventory_pins_the_diff(self, repo_root, schema_json):
        """Enumerate the schema<->gate keyword diff in BOTH directions at both
        levels, assert the gate enforces every schema-declared boolean field,
        every pattern-bearing field by name, and the const/minItems/closedness
        laws it mirrors. This is the drift alarm: schema moves, gate follows —
        or this test says exactly which keyword fell behind."""
        gate_text = (repo_root / self.GATE).read_text()
        top_props = set(schema_json["properties"])
        entry_props = set(schema_json["$defs"]["plugin"]["properties"])
        gate_top = set(self._gate_def_list(gate_text, "TOP_KEYS"))
        gate_entry = set(self._gate_def_list(gate_text, "ENTRY_KEYS"))

        assert top_props - gate_top == set(), (
            "gate TOP_KEYS is missing top-level schema properties "
            f"(drift): {sorted(top_props - gate_top)}")
        assert gate_top - top_props == set(), (
            f"gate TOP_KEYS carries keys the schema does not admit: {sorted(gate_top - top_props)}")
        assert entry_props - gate_entry == set(), (
            "gate ENTRY_KEYS is missing entry schema properties "
            f"(drift): {sorted(entry_props - gate_entry)}")
        assert gate_entry - entry_props == set(), (
            f"gate ENTRY_KEYS carries keys the schema does not admit: {sorted(gate_entry - entry_props)}")

        # The mirror lists must at least COVER what the schema requires — a
        # required key missing from a known-keys list makes the closedness
        # arm refuse the very catalogs the schema demands.
        assert set(schema_json["required"]) <= gate_top, (
            f"schema-required top-level keys absent from TOP_KEYS: "
            f"{sorted(set(schema_json['required']) - gate_top)}")
        assert set(schema_json["$defs"]["plugin"]["required"]) <= gate_entry, (
            f"schema-required entry keys absent from ENTRY_KEYS: "
            f"{sorted(set(schema_json['$defs']['plugin']['required']) - gate_entry)}")

        # Closedness is the PREMISE of the key-list mirror law. If the schema
        # ever opens additionalProperties, TOP_KEYS/ENTRY_KEYS stop being
        # exhaustive parity lists and this family must be REWORKED, not
        # silently relaxed (ceiling-silence: the pin fails loud, the schema
        # stays untouched here).
        assert schema_json["additionalProperties"] is False, (
            "plugins.schema.json opened top-level additionalProperties — the "
            "gate's closed-key mirror is no longer equivalent; rework S-registry-15")
        assert schema_json["$defs"]["plugin"]["additionalProperties"] is False, (
            "plugins.schema.json opened entry-level additionalProperties — the "
            "gate's ENTRY_KEYS mirror is no longer equivalent; rework S-registry-15")

        # Every boolean-typed entry field must be enforced by the presence-
        # gated boolfield arm (the schema's type law).
        for field, spec in sorted(schema_json["$defs"]["plugin"]["properties"].items()):
            if spec.get("type") == "boolean":
                assert f'boolfield("{field}")' in gate_text, (
                    f"schema declares entry field {field!r} boolean but the "
                    "gate never type-checks it — drift")

        # Every pattern-bearing entry field must be named in the gate's
        # enforcement text (badstr/has arms).
        for field in sorted(f for f, spec in schema_json["$defs"]["plugin"]["properties"].items()
                            if "pattern" in spec):
            assert f'"{field}"' in gate_text, (
                f"schema constrains entry field {field!r} with a pattern but "
                "the gate never mentions it — drift")

        # maxServerVersion mirrors the STRICT semver authority grammar —
        # pinned as the literal badstr call so a silent widening (e.g. a new
        # loose regex) reddens here even though S-registry-08 owns the def.
        assert 'badstr("maxServerVersion"; SEMVER)' in gate_text, (
            "maxServerVersion no longer mirrors the SEMVER def — the gate "
            "silently loosened past the schema's pattern")

        # const and minItems mirrors, by the refusal text that owns them.
        assert schema_json["properties"]["schemaVersion"]["const"] == 2
        assert "schemaVersion must be the number 2" in gate_text, (
            "schemaVersion const mirror arm is dead or renamed")
        assert schema_json["properties"]["plugins"]["minItems"] == 1
        assert "plugins array is empty" in gate_text, (
            "minItems mirror (vacuous empty arm) is dead or renamed")

    @pytest.mark.parametrize("mutate, expect", [
        # --- entry-level schema keywords the pre-S-registry-15 gate never
        # --- checked (the finding's core drift set) ---
        pytest.param(_gate_neg_set_field(0, maxServerVersion="banana"),
                     "malformed entry", id="maxServerVersion-banana"),
        pytest.param(_gate_neg_set_field(0, maxServerVersion="1.0.0-01"),
                     "malformed entry", id="maxServerVersion-leading-zero-prerelease"),
        pytest.param(_gate_neg_set_field(0, deprecated="yes"),
                     "malformed entry", id="deprecated-yes"),
        pytest.param(_gate_neg_set_field(0, yanked=1),
                     "malformed entry", id="yanked-integer"),
        pytest.param(_gate_neg_set_field(0, verified="yes"),
                     "malformed entry", id="verified-string"),
        pytest.param(_gate_neg_set_field(1, retired="true"),
                     "malformed entry", id="retired-string"),
        pytest.param(_gate_neg_set_field(0, summary=7),
                     "malformed entry", id="summary-integer"),
        pytest.param(_gate_neg_set_field(0, author=["x"]),
                     "malformed entry", id="author-array"),
        pytest.param(_gate_neg_set_field(0, deprecationMessage={"a": 1}),
                     "malformed entry", id="deprecationMessage-object"),
        pytest.param(_gate_neg_set_field(0, unknownField="surprise"),
                     "malformed entry", id="entry-unknown-key"),
        # --- top-level document laws the gate did not enforce at all ---
        pytest.param(_parity_set_top(vendor="evil"),
                     "unexpected top-level key", id="extra-top-level-key"),
        pytest.param(_parity_set_top(schemaVersion=3),
                     "schemaVersion", id="wrong-schemaVersion-const-3"),
        pytest.param(_parity_set_top(schemaVersion="2"),
                     "schemaVersion", id="wrong-schemaVersion-string-two"),
        pytest.param(_parity_drop_top("name"),
                     "top-level name", id="missing-top-level-name"),
        pytest.param(_parity_set_top(description=5),
                     "description/homepage", id="top-description-integer"),
        # --- minItems mirror: the schema's floor vs the gate's empty arm ---
        pytest.param(_parity_plugins_empty(),
                     "plugins array is empty", id="plugins-below-minItems"),
    ])
    def test_schema_parity_mutation_refused_by_both(self, repo_root, tmp_path, schema_json,
                                                    mutate, expect):
        """Each mutation is ILLEGAL under the committed schema (jsonschema
        premise leg) AND refused BY THE GATE AT THE OWNING ARM (plain jq, rc
        non-zero, stderr names the law). Acceptance mutations —
        maxServerVersion:"banana", deprecated:"yes", a wrong schemaVersion, an
        extra top-level key — each carry a named row here."""
        doc = mutate(_gate_neg_catalog())
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(instance=doc, schema=schema_json)
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(doc))
        result = TestCatalogGateNegative._run_gate(repo_root, path)
        assert result.returncode != 0, (
            "gate ACCEPTED a catalog the schema itself rejects — the mirror "
            f"arm for {expect!r} is dead; stdout={result.stdout!r} "
            f"stderr={result.stderr!r}")
        assert expect in result.stderr, (
            f"refused at the WRONG arm (expected {expect!r}): "
            f"stderr={result.stderr!r}")

    def test_schema_parity_control_clean_and_live_pass_both(self, repo_root, tmp_path,
                                                            schema_json, plugins_json):
        """Both authorities green on BOTH catalog shapes the law applies to:
        the synthetic base (jsonschema + gate 'OK: 3 entries') and the LIVE
        plugins.json (jsonschema + gate rc 0). Without this control the
        refusals above could hide a broken baseline."""
        base = _gate_neg_catalog()
        jsonschema.validate(instance=base, schema=schema_json)
        jsonschema.validate(instance=plugins_json, schema=schema_json)
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(base))
        synthetic = TestCatalogGateNegative._run_gate(repo_root, path)
        assert synthetic.returncode == 0, synthetic.stderr
        assert "OK: 3 entries" in synthetic.stdout, synthetic.stdout
        live = TestCatalogGateNegative._run_gate(repo_root, repo_root / "plugins.json")
        assert live.returncode == 0, live.stderr


class TestTarHardening:
    """(S-registry-11 / review phlix-plugins-012) Archive-extraction hardening in
    fetchTargetTarball(): the extraction legs must run tar into a FRESH mktemp -d
    directory with --no-same-owner --no-same-permissions, capture tar's exit
    status, and ABORT the entry (no digest written, no state, no catalog write)
    when the archive fails to unpack — instead of the old `mkdir -p ... 2>&1`
    leg that swallowed the status and pinned a digest computed over bytes whose
    tar payload was never validated. The static pins lock the invocation
    contract; the executable legs drive the real updater with fake gh/curl and a
    gzip-valid but tar-truncated fixture to prove the abort is observable."""

    NAME = "phlix-plugin-tarh"
    FAKE_SHA = "0123456789abcdef0123456789abcdef01234567"

    @pytest.fixture
    def updater_php(self, repo_root):
        return (repo_root / "scripts" / "update-checksums.php").read_text()

    @staticmethod
    def _build_tar_fixtures(tmp_path):
        """(clean, truncated) tar.gz paths. The truncated fixture is a COMPLETE
        gzip stream whose tar payload dies mid-member: gzip -t passes (the bug
        class this step closes is exactly the gap gzip -t cannot see), tar exits
        non-zero."""
        import gzip as _gz
        import hashlib as _hl
        import io as _io
        import tarfile as _tf
        manifest = json.dumps({
            "name": TestTarHardening.NAME, "type": "metadata-provider",
            "version": "9.9.9", "phlix_min_server_version": "1.0.0",
        }).encode()
        buf = _io.BytesIO()
        with _tf.open(fileobj=buf, mode="w") as tf:
            ti = _tf.TarInfo("pkg/plugin.json")
            ti.size = len(manifest)
            tf.addfile(ti, _io.BytesIO(manifest))
            ti2 = _tf.TarInfo("pkg/padding.bin")
            ti2.size = 10240
            tf.addfile(ti2, _io.BytesIO(b"x" * 10240))
        raw = buf.getvalue()
        clean = tmp_path / "clean.tar.gz"
        clean.write_bytes(_gz.compress(raw))
        trunc = tmp_path / "trunc.tar.gz"
        trunc.write_bytes(_gz.compress(raw[: 512 + 512 + 4096]))  # mid padding member
        return clean, trunc, _hl

    def test_tar_hardening_contract_pins_the_extraction_invocation(self, updater_php):
        """The extraction legs carry the three closures: fresh mktemp dir,
        ownership/mode drops, and an rc capture that aborts before readManifest."""
        assert "trim((string) shell_exec('mktemp -d'))" in updater_php, \
            "extraction must target a fresh mktemp -d directory"
        tar_leg = ("shell_exec('tar -xzf ' . escapeshellarg($tarball) . ' -C ' . escapeshellarg($extract) . "
                   "' --strip-components=1 --no-same-owner "
                   "--no-same-permissions 2>/dev/null; echo $?'));")
        assert tar_leg in updater_php, \
            "tar invocation must drop same-owner/same-permissions and capture rc"
        assert "if ($tarStatus !== '0') {" in updater_php, \
            "non-zero tar status must guard the entry"
        # The old swallowing legs are gone: fixed pre-cleaned path, mkdir chain,
        # and the '2>&1' status-laundering suffix must not return.
        assert "$dir . '/phlix_extract_'" not in updater_php
        assert "mkdir -p ' . $extract" not in updater_php
        assert "--strip-components=1 2>&1" not in updater_php
        # Ordering: the curl rc guard precedes extraction; the tar guard precedes
        # any manifest read, so a half-extracted tree can never be trusted.
        assert updater_php.index("if ($curlExit !== '0') {") < updater_php.index(
            "trim((string) shell_exec('mktemp -d'))"), "mktemp must follow the curl guard"
        assert updater_php.index("if ($tarStatus !== '0') {") < updater_php.index(
            "$manifest = readManifest($extract . '/plugin.json');"), \
            "tar rc abort must precede readManifest"

    def _live_run(self, tmp_path, tarball_fixture):
        """Drive the staged updater LIVE (no PHLIX_SKIP_FETCH) with fake gh +
        fake curl serving `tarball_fixture`; returns the CompletedProcess plus
        the paths the entry could have touched."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover - ubuntu runners ship php
            pytest.skip("php binary unavailable in this venue")
        script = TestWorkflowContract._stage_updater_copy("", tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": []}))
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps({"admit": [self.NAME], "pending": [], "retired": []}))
        bindir = tmp_path / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            'case "$*" in\n'
            '  */commits/*) echo ' + self.FAKE_SHA + ' ;;\n'
            '  *tags*) exit 0 ;;\n'
            '  *) printf \'{"default_branch":"master","topics":[],'
            '"owner":"detain","full_name":"detain/' + self.NAME + '"}\\n\' ;;\n'
            "esac\n"
        )
        gh.chmod(0o755)
        curl = bindir / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            "out=; url=\n"
            'for a in "$@"; do\n'
            '  case "$prev" in -o) out="$a" ;; esac\n'
            '  case "$a" in http*) url="$a" ;; esac\n'
            '  prev="$a"\n'
            "done\n"
            'cp "$FAKE_TARBALL" "$out" || exit 22\n'
            'printf \'%s\\t0\\n\' "$url"\n'
        )
        curl.chmod(0o755)
        ws = tmp_path / "ws"
        ws.mkdir()
        env = {
            "PATH": f"{bindir}:/usr/bin:/bin",
            "TMPDIR": str(tmp_path),
            "PHLIX_STATE_DIR": str(state),
            "PHLIX_DISCOVERY_JSON": json.dumps([self.NAME]),
            "PHLIX_ADMISSION_ALLOWLIST": str(allow),
            "GITHUB_WORKSPACE": str(ws),
            "GITHUB_OUTPUT": str(tmp_path / "gh_output"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "step_summary.md"),
            "FAKE_TARBALL": str(tarball_fixture),
        }
        r = subprocess.run([php, str(script)], env=env, capture_output=True, text=True, timeout=60)
        return r, state, ws

    def test_tar_hardening_truncated_tar_aborts_entry_without_digest(self, tmp_path):
        """A gzip-valid but tar-truncated archive must abort the entry: REFUSE on
        stderr, SKIP on stdout, no state file, no catalog write, red run."""
        _, trunc, _ = self._build_tar_fixtures(tmp_path)
        r, state, ws = self._live_run(tmp_path, trunc)
        assert r.returncode == 1, f"aborted sole entry is a red run: {r.stderr}\n{r.stdout}"
        assert "REFUSE:" in r.stderr and "failed tar extraction integrity test" in r.stderr, r.stderr
        assert "SKIP " + self.NAME + ": tarball failed tar extraction check" in r.stdout, r.stdout
        assert "SKIP " + self.NAME + ": dev tarball fetch failed at HEAD" in r.stdout, r.stdout
        assert not (state / f"sha256_{self.NAME}.txt").exists(), \
            "no digest may be written for an entry whose extraction failed"
        assert not (ws / "plugins.json").exists(), \
            "the aborted entry must never reach the catalog write-back"
        assert "all discovered repos were skipped or failed" in r.stderr

    def test_tar_hardening_clean_entry_still_pins_tarball_digest(self, tmp_path):
        """Behavior-neutral proof: the hardening did not move the digest source —
        a clean archive still lands its dev row with artifactSha256 equal to the
        sha256 of the tarball bytes."""
        import hashlib
        clean, _, _ = self._build_tar_fixtures(tmp_path)
        r, state, ws = self._live_run(tmp_path, clean)
        assert r.returncode == 0, f"clean entry must go green: {r.stderr}\n{r.stdout}"
        catalog = json.loads((ws / "plugins.json").read_text())
        rows = {p["name"]: p for p in catalog["plugins"]}
        row = rows[self.NAME]
        assert row["version"] == "dev"
        assert row["ref"] == self.FAKE_SHA
        assert row["artifactSha256"] == hashlib.sha256(clean.read_bytes()).hexdigest(), \
            "dev digest must stay the tarball-bytes sha256 (S-09 conservation law)"
        assert row["verified"] is False
        assert (state / f"sha256_{self.NAME}.txt").exists()


class TestShellQuotingSafePaths:
    """(plugins-013 / plugins-027 — S-plugins-011) Shell-quoting and safe-path
    hardening of the updater's temp/state handling: every interpolated path in
    fetchTargetTarball() passes through escapeshellarg(), PHLIX_STATE_DIR is
    gated on a safe charset (fail-loud REFUSE, exit 1), writeStateFile()
    refuses a pre-existing symlink/non-regular path and lands 0600, and the
    tarball is fetched into an O_EXCL-created tempnam file instead of the
    predictable <stateDir>/phlix_plugin_<name>.tar.gz. The static pins lock
    the invocation contract; the executable legs drive the staged updater
    with fake gh/curl (the TestTarHardening harness idiom, extended so the
    fake curl reports the -o target and its mode), so every refusal is
    observed behavior — delete a guard and its leg goes red."""

    NAME = "phlix-plugin-shq"
    FAKE_SHA = "fedcba9876543210fedcba9876543210fedcba98"

    @pytest.fixture
    def updater_php(self, repo_root):
        return (repo_root / "scripts" / "update-checksums.php").read_text()

    # --- static invocation pins -------------------------------------------------

    def test_every_interpolated_path_in_the_fetch_helper_is_escaped(self, updater_php):
        """(plugins-013) curl -o, gzip -t, sha256sum, tar -xzf and rm -rf all
        receive paths; each shell_exec line that interpolates $tarball or
        $extract must wrap that variable in escapeshellarg(). A bare ' . $var
        is a shell-injection seam the moment the path carries a space or a
        metacharacter (PHLIX_STATE_DIR is an env seam; $extract is mktemp
        output — both were interpolated raw before this step)."""
        i = updater_php.index("function fetchTargetTarball")
        j = updater_php.index("function deriveTitle", i)
        body = updater_php[i:j]
        seen = 0
        for ln in body.splitlines():
            s = ln.strip()
            if "shell_exec(" not in s or s.startswith("//") or s.startswith("*"):
                continue
            # Only the COMMAND counts: `$extract = trim((string) shell_exec(
            # 'mktemp -d'))` names $extract on the assignment side of the
            # shell_exec( call, not inside it.
            cmd = s[s.index("shell_exec(") + len("shell_exec("):]
            for var in ("$tarball", "$extract"):
                if var in cmd:
                    seen += 1
                    assert f"escapeshellarg({var})" in cmd, (
                        f"unquoted {var} interpolation reached a shell command: {s}"
                    )
        # 7 variable-in-command sites: -o, gzip -t, sha256sum, tar (tarball +
        # extract = 2) and the two rm -rf legs — the census must not shrink.
        assert seen == 7, f"escapement census moved: expected 7 var-in-command sites, saw {seen}"
        assert "shell_exec('rm -rf ' . $extract)" not in updater_php, (
            "the unquoted rm -rf leg is back")

    def test_tarball_lands_in_a_private_unpredictable_tempnam_file(self, updater_php):
        """(plugins-013) The fetch target used to be a PREDICTABLE path in
        world-writable /tmp with default perms — a co-tenant could pre-create
        it (symlink) or read the bytes between fetch and unlink. tempnam()
        creates with O_EXCL and 0600, so the name is unpredictable and the
        inode is ours before a single byte is requested."""
        assert "$dir . '/phlix_plugin_' . $name . $suffix . '.tar.gz'" not in updater_php, (
            "the predictable tarball path is back")
        assert "tempnam($dir, 'phlix_plugin_' . $name . $suffix . '_')" in updater_php, (
            "fetch target must be an O_EXCL-created tempnam file")
        assert "REFUSE: tarball for" in updater_php, "tempnam failure must speak REFUSE"

    def test_state_dir_charset_guard_is_pinned(self, updater_php):
        """(plugins-027) PHLIX_STATE_DIR scopes every state path and reaches
        shell command lines through the fetch legs; the seam accepts nothing
        but a plain absolute path over ^/[A-Za-z0-9._/-]+$, and a mismatch
        fails loud (REFUSE + exit 1) rather than sanitizing."""
        assert "const STATE_DIR_RE = '~^/[A-Za-z0-9._/-]+$~';" in updater_php
        assert "if (!preg_match(STATE_DIR_RE, $dir)) {" in updater_php
        assert "REFUSE: PHLIX_STATE_DIR fails the safe-path charset" in updater_php

    def test_state_file_writer_refuses_unsafe_paths_and_locks_mode(self, updater_php):
        """(plugins-027) writeStateFile must refuse a pre-existing SYMLINK or
        NON-REGULAR file at the state path (Phase C trusts exactly what these
        files hold), and chmod 0600 with a loud failure — the mode is the law."""
        assert "is_link($path) || (file_exists($path) && !is_file($path))" in updater_php
        assert "REFUSE: state path is a symlink or non-regular file" in updater_php
        assert "chmod($path, 0600)" in updater_php
        assert "ERROR: could not chmod state file to 0600" in updater_php

    # --- executable legs ---------------------------------------------------------

    def _live_run(self, tmp_path, tarball_fixture, pre=None):
        """Drive the staged updater LIVE (no PHLIX_SKIP_FETCH) with fake gh +
        fake curl serving `tarball_fixture`. The fake curl appends
        '<mode> <path>' for its -o target to $OUTLOG, so the fetch file's
        name and mode are observable even though the updater unlinks it.
        `pre(tmp_path, state)` runs after the state dir exists and before the
        subprocess starts (plant hostile paths there)."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover - ubuntu runners ship php
            pytest.skip("php binary unavailable in this venue")
        script = TestWorkflowContract._stage_updater_copy("", tmp_path)
        state = tmp_path / "state"
        state.mkdir()
        (state / "plugins.json").write_text(json.dumps({"schemaVersion": 2, "plugins": []}))
        allow = tmp_path / "allowlist.json"
        allow.write_text(json.dumps({"admit": [self.NAME], "pending": [], "retired": []}))
        bindir = tmp_path / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            'case "$*" in\n'
            '  */commits/*) echo ' + self.FAKE_SHA + ' ;;\n'
            '  *tags*) exit 0 ;;\n'
            '  *) printf \'{"default_branch":"master","topics":[],'
            '"owner":"detain","full_name":"detain/' + self.NAME + '"}\\n\' ;;\n'
            "esac\n"
        )
        gh.chmod(0o755)
        curl = bindir / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            "out=; url=\n"
            'for a in "$@"; do\n'
            '  case "$prev" in -o) out="$a" ;; esac\n'
            '  case "$a" in http*) url="$a" ;; esac\n'
            '  prev="$a"\n'
            "done\n"
            'printf \'%s %s\\n\' "$(stat -c \'%a\' "$out" 2>/dev/null || echo nosuch)" "$out" >> "$OUTLOG"\n'
            'cp "$FAKE_TARBALL" "$out" || exit 22\n'
            'printf \'%s\\t0\\n\' "$url"\n'
        )
        curl.chmod(0o755)
        ws = tmp_path / "ws"
        ws.mkdir()
        if pre is not None:
            pre(tmp_path, state)
        env = {
            "PATH": f"{bindir}:/usr/bin:/bin",
            "TMPDIR": str(tmp_path),
            "PHLIX_STATE_DIR": str(state),
            "PHLIX_DISCOVERY_JSON": json.dumps([self.NAME]),
            "PHLIX_ADMISSION_ALLOWLIST": str(allow),
            "GITHUB_WORKSPACE": str(ws),
            "GITHUB_OUTPUT": str(tmp_path / "gh_output"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "step_summary.md"),
            "FAKE_TARBALL": str(tarball_fixture),
            "OUTLOG": str(tmp_path / "outlog"),
        }
        r = subprocess.run([php, str(script)], env=env, capture_output=True, text=True, timeout=60)
        return r, state, ws

    def test_fetch_target_is_private_and_unpredictable(self, tmp_path):
        """The real fetch leg lands on a 0600 tempnam file inside the state
        dir carrying the recognizable prefix — never the old predictable
        phlix_plugin_<name>.tar.gz path."""
        from pathlib import Path
        clean, _, _ = TestTarHardening._build_tar_fixtures(tmp_path)
        r, state, _ws = self._live_run(tmp_path, clean)
        assert r.returncode == 0, f"clean entry must go green: {r.stderr}\n{r.stdout}"
        targets = [ln.split(" ", 1) for ln in (tmp_path / "outlog").read_text().splitlines() if ln]
        assert len(targets) == 1, f"expected exactly one fetch target, saw {targets}"
        mode, path = targets[0]
        assert mode == "600", f"fetch file must be private (0600), got mode {mode}: {path}"
        p = Path(path)
        assert p.parent == state, f"fetch target escaped the state dir: {path}"
        assert p.name.startswith(f"phlix_plugin_{self.NAME}_"), (
            f"fetch name lost the operator-recognizable prefix: {p.name}")
        assert p.name != f"phlix_plugin_{self.NAME}.tar.gz", (
            "the predictable tarball path is back")

    def test_state_files_land_0600(self, tmp_path):
        """Every state file Phase C trusts (ref, digest, manifest, topics)
        must be private: 0600 on a fresh live run."""
        clean, _, _ = TestTarHardening._build_tar_fixtures(tmp_path)
        r, state, _ws = self._live_run(tmp_path, clean)
        assert r.returncode == 0, f"clean entry must go green: {r.stderr}\n{r.stdout}"
        for fname in (f"ref_{self.NAME}.txt", f"sha256_{self.NAME}.txt",
                      f"manifest_{self.NAME}.json", f"topics_{self.NAME}.json"):
            fpath = state / fname
            assert fpath.exists(), f"missing state file {fname}"
            assert fpath.stat().st_mode & 0o777 == 0o600, (
                f"state file {fname} is not 0600: {oct(fpath.stat().st_mode & 0o777)}")

    def test_planted_symlink_state_path_is_refused_not_written_through(self, tmp_path):
        """A co-tenant symlink planted at the first state path (ref_<name>.txt)
        must abort the run RED with the REFUSE token — the write must never
        follow the link to its target."""
        clean, _, _ = TestTarHardening._build_tar_fixtures(tmp_path)
        victim = tmp_path / "victim.txt"
        victim.write_text("ORIGINAL")

        def plant(_tmp, state):
            (state / f"ref_{self.NAME}.txt").symlink_to(victim)

        r, _state, ws = self._live_run(tmp_path, clean, pre=plant)
        assert r.returncode == 1, f"a symlinked state path must exit red: {r.stdout}"
        assert "REFUSE: state path is a symlink or non-regular file" in r.stderr, r.stderr
        assert victim.read_text() == "ORIGINAL", "the write followed the planted symlink"
        assert not (ws / "plugins.json").exists(), (
            "the refused run must never reach the catalog write-back")

    def test_planted_fifo_state_path_is_refused(self, tmp_path):
        """A fifo at a state path would HANG file_put_contents (no reader) —
        the non-regular refusal fires before the write, so the run dies red
        and loud instead of sitting until the job timeout."""
        clean, _, _ = TestTarHardening._build_tar_fixtures(tmp_path)

        def plant(_tmp, state):
            os.mkfifo(state / f"ref_{self.NAME}.txt")

        r, _state, _ws = self._live_run(tmp_path, clean, pre=plant)
        assert r.returncode == 1, f"a fifo state path must exit red: {r.stdout}"
        assert "REFUSE: state path is a symlink or non-regular file" in r.stderr, r.stderr

    @pytest.mark.parametrize("value, expect_ok", [
        ("/tmp", True),
        ("/var/tmp/phlix.state-1_2", True),
        ("", True),  # empty is the documented envOr unset-default leg -> /tmp
        ("relative/path", False),
        ("/tmp; touch PWNED", False),
        ("/tmp/a b", False),
        ("/tmp/$(id)", False),
        ("/tmp/`x`", False),
        ("/tmp/a|b", False),
        ("/tmp/a&b", False),
        ("/tmp/a'b", False),
        ('/tmp/a"b', False),
        ("/tmp/a\nb", False),
        ("/tmp/a\\b", False),
        ("/tmp/a*b", False),
        ("/tmp/\u00e9", False),
    ], ids=[
        "tmp", "charset-plain", "empty-is-default", "relative", "semicolon-injection",
        "space", "dollar-paren", "backtick", "pipe", "ampersand", "single-quote",
        "double-quote", "newline", "backslash", "glob", "non-ascii",
    ])
    def test_state_dir_charset_table_accept_reject(self, repo_root, tmp_path, value, expect_ok):
        """Table-driven charset law driven through the updater's own
        --check-state-dir seam (the --print-semver-re idiom): stateDir() is
        called exactly as the pipeline calls it. The injection rows run with
        cwd=tmp_path, so a value that ever reached a shell would leave a
        PWNED file behind — its absence is asserted too."""
        php = shutil.which("php")
        if php is None:  # pragma: no cover - ubuntu runners ship php
            pytest.skip("php binary unavailable in this venue")
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
        if value:
            env["PHLIX_STATE_DIR"] = value
        r = subprocess.run(
            [php, str(repo_root / "scripts" / "update-checksums.php"), "--check-state-dir"],
            env=env, cwd=str(tmp_path), capture_output=True, text=True, timeout=30,
        )
        if expect_ok:
            assert r.returncode == 0, f"safe value refused: {value!r} -> {r.stderr}"
        else:
            assert r.returncode == 1, f"unsafe value accepted: {value!r} -> {r.stdout}"
            assert "REFUSE: PHLIX_STATE_DIR fails the safe-path charset" in r.stderr, r.stderr
        assert not (tmp_path / "PWNED").exists(), "state-dir value reached a shell"


class TestLifecycleCarry:
    """(phlix-plugins-011 / S-registry-10) Automation no longer decides
    lifecycle: deprecated/yanked/deprecationMessage are AUTHOR curation.

    The roll-forward carries the trio exactly like curated text does (the
    lifecycle_carry fixture: a deprecated 1.0.0 is still deprecated at 1.1.0
    with its message; a yanked dev row keeps its curation through an in-place
    refresh that legitimately re-decides ONLY verified); a fresh plugin with
    nothing curated to carry lands unflagged — default-deny, and no message
    key minted. scripts/catalog-gate.jq gained the paired refusal: a bare
    deprecated:true without a non-blank deprecationMessage never ships. The
    schema descriptions state the carried-and-never-re-decided posture;
    server/admin-UI consumption of the flags stays the routed owner decision.
    """

    CARRY = "phlix-plugin-lifecarry"
    FRESH = "phlix-plugin-lifefresh"
    MSG = "Use phlix-plugin-lifecarry-next instead."
    DEV_MSG = "Dev builds are withdrawn too."

    def _sim(self, repo_root, tmp_path):
        return TestUpdaterSimFixtures._run_sim(repo_root, "lifecycle_carry", tmp_path)

    def _row(self, catalog, name, version):
        rows = [e for e in TestUpdaterSimFixtures._entries(catalog, name)
                if e["version"] == version]
        assert len(rows) == 1, f"expected exactly one {name}@{version}"
        return rows[0]

    def test_lifecycle_flags_and_message_carry_through_roll_forward(self, repo_root, tmp_path):
        catalog, log = self._sim(repo_root, tmp_path)
        row = self._row(catalog, self.CARRY, "1.1.0")
        assert row["verified"] is True
        assert "verified carry=true" in log  # trust law untouched by this carry
        assert row["deprecated"] is True, \
            "roll-forward re-decided a lifecycle flag — automation must carry it"
        assert row["yanked"] is False
        assert row["deprecationMessage"] == self.MSG
        assert row["summary"] == "HAND-AUTHORED lifecycle one-liner."

    def test_lifecycle_curation_survives_dev_refresh(self, repo_root, tmp_path):
        catalog, log = self._sim(repo_root, tmp_path)
        dev = self._row(catalog, self.CARRY, "dev")
        assert dev["ref"] == "a" * 40, "the stale dev ref must have been refreshed"
        assert "Plugin phlix-plugin-lifecarry dev:" in log
        assert dev["verified"] is False  # the dev trust floor still applies
        assert dev["deprecated"] is True
        assert dev["yanked"] is True
        assert dev["deprecationMessage"] == self.DEV_MSG

    def test_lifecycle_fresh_plugin_lands_unflagged(self, repo_root, tmp_path):
        catalog, _log = self._sim(repo_root, tmp_path)
        for version in ("1.2.0", "dev"):
            row = self._row(catalog, self.FRESH, version)
            assert row["deprecated"] is False
            assert row["yanked"] is False
            assert "deprecationMessage" not in row, \
                "nothing curated to carry — a fresh entry must not gain a message key"

    def test_lifecycle_sim_output_passes_catalog_gate(self, repo_root, tmp_path):
        catalog, _log = self._sim(repo_root, tmp_path)
        out = tmp_path / "plugins.json"
        out.write_text(json.dumps(catalog))
        result = TestCatalogGateNegative._run_gate(repo_root, out)
        assert result.returncode == 0, result.stderr
        assert "OK: 4 entries" in result.stdout

    # --- the gate arm: deprecated:true must speak with a non-blank message ---

    def _gate_probe(self, repo_root, tmp_path, overrides):
        path = tmp_path / "plugins.json"
        path.write_text(json.dumps(
            _gate_neg_set_field(0, **overrides)(_gate_neg_catalog())))
        return TestCatalogGateNegative._run_gate(repo_root, path)

    def test_lifecycle_gate_refuses_flagless_deprecated(self, repo_root, tmp_path):
        result = self._gate_probe(repo_root, tmp_path, {"deprecated": True})
        assert result.returncode != 0, "flagless deprecated shipped past the gate"
        assert "deprecated entries with no deprecationMessage" in result.stderr, \
            f"refused at the wrong arm: {result.stderr!r}"

    def test_lifecycle_gate_refuses_blank_message(self, repo_root, tmp_path):
        result = self._gate_probe(repo_root, tmp_path,
                                  {"deprecated": True, "deprecationMessage": "   "})
        assert result.returncode != 0
        assert "deprecated entries with no deprecationMessage" in result.stderr, \
            f"refused at the wrong arm: {result.stderr!r}"

    def test_lifecycle_gate_accepts_deprecated_with_message(self, repo_root, tmp_path):
        result = self._gate_probe(repo_root, tmp_path,
                                  {"deprecated": True, "deprecationMessage": "Use the successor plugin."})
        assert result.returncode == 0, result.stderr
        assert "OK: 3 entries" in result.stdout

    def test_lifecycle_gate_does_not_gate_yanked_alone(self, repo_root, tmp_path):
        # The explanation requirement is the DEPRECATED flag's law (the refusal
        # the step names); a yanked mark must not be forced into that arm.
        result = self._gate_probe(repo_root, tmp_path, {"yanked": True})
        assert result.returncode == 0, result.stderr
        assert "OK: 3 entries" in result.stdout

    def test_lifecycle_schema_descriptions_document_the_carry(self, repo_root):
        schema = json.loads((repo_root / "plugins.schema.json").read_text())
        props = schema["$defs"]["plugin"]["properties"]
        deprecated = props["deprecated"]["description"]
        yanked = props["yanked"]["description"]
        message = props["deprecationMessage"]["description"]
        for desc in (deprecated, yanked, message):
            assert "metadata only" in desc.lower()
        assert "carries" in deprecated.lower() and "gate refuses" in deprecated.lower()
        assert "carry" in yanked.lower()
        assert "requires a non-blank value" in message.lower()
        assert "carries it alongside the flags" in message.lower()

    def test_lifecycle_updater_states_the_carry_law(self, repo_root):
        source = (repo_root / "scripts/update-checksums.php").read_text()
        assert "carryLifecycleBool(" in source
        assert "carryLifecycleMessage(" in source
        assert "Lifecycle flags (deprecated/" in source  # header docblock law
        # The dev wipe is gone: exactly the fresh-dev default-deny assignment
        # remains as a hardcoded false, and the release path carries instead.
        assert source.count("$entry['deprecated'] = false;") == 1
        assert source.count("$entry['yanked'] = false;") == 1
        assert source.count("$entry['deprecated'] = carryLifecycleBool($oldEntries, 'deprecated');") == 1


# ---------------------------------------------------------------------------
# S-plugins-004 / phlix-plugins-004: the suite's own inventory floor.
#
# Everything above this banner is a law about the CATALOG; this one is a law
# about the SUITE. The suite is the sabotage-guard spine of the repo, and
# until now it was guarded only by substring pins — nothing counted what the
# file actually carries. The review recorded a TEST-lane run that deleted
# TestNearDuplicateGateLaw wholesale and reported "271 passed" green: the
# whole near-duplicate family retired in silence, which is the amplifier
# behind plugins-001/002. These meta-tests parse this module's own AST and
# floor the collected Test* class count plus two named law families,
# following the `seen >= 8` precedent of TestWorkflowContract's
# test_all_action_uses_are_sha_pinned.
#
# ROTATE-ON-ADD: the literals below are blessed from measurement at landing,
# so they bite on deletion and on a rename that drops the Test prefix (an
# uncollected class is a retired class). A step that ADDS a law class or a
# family member raises its floor in the same commit — this is a ratchet, not
# a ceiling.
# ---------------------------------------------------------------------------


class TestSuiteInventoryFloor:
    """(phlix-plugins-004 / S-plugins-004) Floor the suite's own inventory.

    AST-based rather than binary-dependent: the point is to notice a law that
    is no longer there, so the check must run on every green-path CI job and
    must never be one of the legs that skips when php/jq/git are missing."""

    # Wholesale-class-deletion floor, blessed from the LANDED inventory (this
    # class included): the review-time file carried 32 Test* classes and the
    # shipped steps rotated it up. Measuring after the addition is what makes
    # the plant work — a floor copied from the pre-edit count would still be
    # met by the very deletion it exists to catch.
    CLASS_FLOOR = 35

    # The guard is never a witness for the family it guards: its own method
    # names carry the family words, so they are excluded from the counts.
    SELF_CLASS = "TestSuiteInventoryFloor"

    # near-duplicate family (plugins-019): the refusals of the prefix /
    # hyphen-fold tripwire and its two-view exemption ledger — at landing
    # exactly the eight members of TestNearDuplicateGateLaw.
    NEAR_DUP_RE = re.compile(r"near_dup|near_duplicate")
    NEAR_DUP_FLOOR = 8

    # retag/trust family (plugins-008/011): the pins that stop a recreated
    # tag from silently re-minting install bytes and that hold the trust
    # boundary — at landing test_trust_boundary_guards_are_carried,
    # test_updater_log_sanitizes_untrusted_strings,
    # test_updater_fixture_release_lineage_ahead_and_missing,
    # test_updater_fixture_same_version_repin_resets_trust, and (S-plugins-009)
    # test_updater_fixture_same_version_non_lineage_holds_the_pin.
    RETAG_TRUST_RE = re.compile(r"retag|repin|lineage|trust")
    RETAG_TRUST_FLOOR = 5

    @staticmethod
    def _law_classes(repo_root):
        """(class name, [test method name]) for every top-level Test* class of
        this module, read from the module's own source AST."""
        source = (repo_root / "tests" / "test_catalog.py").read_text()
        tree = ast.parse(source)
        return [
            (
                node.name,
                [
                    fn.name
                    for fn in node.body
                    if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")
                ],
            )
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test")
        ]

    def _family(self, repo_root, pattern):
        """`Class.method` names of every test whose method matches `pattern`,
        the guard class itself excluded (its own names carry the family words)."""
        return sorted(
            f"{name}.{fn}"
            for name, fns in self._law_classes(repo_root)
            if name != self.SELF_CLASS
            for fn in fns
            if pattern.search(fn)
        )

    def test_collected_law_classes_meet_the_floor(self, repo_root):
        """Deleting an entire Test* class must redden the run, not simply lower
        the count of what passes: the inventory itself is now a pinned law."""
        names = sorted(name for name, _ in self._law_classes(repo_root))
        assert len(names) >= self.CLASS_FLOOR, (
            f"expected at least {self.CLASS_FLOOR} Test* law classes, found "
            f"{len(names)} — a class was deleted wholesale or renamed off the "
            f"Test prefix (uncollected is retired). Present: {names}"
        )

    def test_near_duplicate_family_meets_the_floor(self, repo_root):
        """(finding plugins-004 plant) The near-duplicate refusals are the
        family a lane actually deleted once; floor them by name so that
        deletion is a red run whatever else survives around it."""
        members = self._family(repo_root, self.NEAR_DUP_RE)
        assert len(members) >= self.NEAR_DUP_FLOOR, (
            f"expected at least {self.NEAR_DUP_FLOOR} near-duplicate law "
            f"tests, found {len(members)} — the near-duplicate tripwire is "
            f"being retired. Survivors: {members}"
        )

    def test_retag_trust_family_meets_the_floor(self, repo_root):
        """The retag/trust family spans two classes (workflow pins + updater
        fixtures), so it is floored by method name rather than by class: no
        single class deletion can retire the recreated-tag law."""
        members = self._family(repo_root, self.RETAG_TRUST_RE)
        assert len(members) >= self.RETAG_TRUST_FLOOR, (
            f"expected at least {self.RETAG_TRUST_FLOOR} retag/trust law "
            f"tests, found {len(members)} — the recreated-tag / trust-boundary "
            f"law is being retired. Survivors: {members}"
        )

    def test_no_law_class_is_empty_of_tests(self, repo_root):
        """A count floor is only worth what it counts: a stubbed Test* shell
        keeps the inventory green while retiring every law that was inside
        it, so a class must still carry at least one test_ method."""
        empty = sorted(name for name, fns in self._law_classes(repo_root) if not fns)
        assert not empty, f"Test* class carrying no test_ method: {empty}"
