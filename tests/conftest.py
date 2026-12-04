"""
Pytest configuration and fixtures for phlix-plugins tests.
"""
import json
import re
import pytest
from pathlib import Path


@pytest.fixture
def repo_root():
    """Return the repository root directory."""
    return Path(__file__).parent.parent


@pytest.fixture
def plugins_json(repo_root):
    """Load and return the plugins.json catalog."""
    with open(repo_root / "plugins.json") as f:
        return json.load(f)


@pytest.fixture
def schema_json(repo_root):
    """Load and return the plugins.schema.json."""
    with open(repo_root / "plugins.schema.json") as f:
        return json.load(f)


@pytest.fixture
def catalog(plugins_json):
    """Return just the catalog object."""
    return plugins_json


@pytest.fixture
def plugins(plugins_json):
    """Return the plugins array from the catalog."""
    return plugins_json["plugins"]


# ---------------------------------------------------------------------------
# Schema-derived law helpers (phlix-plugins-029 / S-registry-22)
#
# The tests must carry NO second copy of any grammar, property set, or
# required list that plugins.schema.json already states — hand-copied mirrors
# are exactly what drifted before (the S-registry-08 semver lesson). These
# helpers derive everything at runtime from the committed schema fixture:
# move the schema, the pins move with it, fail-closed on silence.
# ---------------------------------------------------------------------------


@pytest.fixture
def plugin_patterns(schema_json):
    """Field name -> compiled regex, for every plugin property the schema
    constrains with `pattern` (name, repo, ref, artifactSha256, version,
    minServerVersion, maxServerVersion, ...). The strict semver authority is
    `minServerVersion` (S-registry-08); the `version` pattern is its
    dev-alternation splice, pinned byte-equal by the semver_parity family."""
    props = schema_json["$defs"]["plugin"]["properties"]
    return {
        name: re.compile(spec["pattern"])
        for name, spec in props.items()
        if "pattern" in spec
    }


@pytest.fixture
def plugin_property_names(schema_json):
    """The schema's authoritative set of plugin entry property names."""
    return set(schema_json["$defs"]["plugin"]["properties"])


@pytest.fixture
def plugin_required_names(schema_json):
    """The schema's authoritative per-entry `required` list."""
    return list(schema_json["$defs"]["plugin"]["required"])


@pytest.fixture
def plugin_additional_properties(schema_json):
    """The schema's additionalProperties law on plugin entries (closedness)."""
    return schema_json["$defs"]["plugin"]["additionalProperties"]
