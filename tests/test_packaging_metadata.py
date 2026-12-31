"""Validate packaging metadata, README top-fold links, and MCP server.json."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT_PATH = ROOT / "pyproject.toml"
README_PATH = ROOT / "README.md"
SERVER_JSON_PATH = ROOT / "server.json"
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "publish.yml"
SUBMISSIONS_DOC_PATH = ROOT / "docs" / "distribution" / "registry_submissions.md"


def test_pyproject_metadata_and_urls() -> None:
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    project = data["project"]

    assert project["name"] == "pythia-xbrl"
    assert project["authors"] == [{"name": "OneStack Data LLC"}]

    urls = project["urls"]
    assert urls["Homepage"] == "https://pythia-analytics.com/pythia-xbrl"
    assert urls["Documentation"] == "https://pythia-analytics.com/pythia-xbrl"
    assert urls["Repository"] == "https://github.com/OneStack-Data/pythia-xbrl"
    assert urls["Issues"] == "https://github.com/OneStack-Data/pythia-xbrl/issues"


def test_readme_top_fold_links_and_install_command() -> None:
    readme = README_PATH.read_text(encoding="utf-8")
    top_fold = readme.split("\n---\n", 1)[0]

    assert "https://pythia-analytics.com/pythia-xbrl" in top_fold
    assert "https://pythia-analytics.com/" in top_fold
    assert "https://onestackdata.com/" in top_fold
    assert "pip install pythia-xbrl" in top_fold

    install_pos = readme.index("pip install pythia-xbrl")
    git_install_pos = readme.index("pip install git+https://github.com/OneStack-Data/pythia-xbrl.git")
    assert install_pos < git_install_pos


def test_server_json_matches_mcp_registry_contract() -> None:
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    expected_version = pyproject["project"]["version"]

    server = json.loads(SERVER_JSON_PATH.read_text(encoding="utf-8"))
    assert server["$schema"] == "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
    assert server["name"] == "io.github.OneStack-Data/pythia-xbrl"
    assert re.fullmatch(r"^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$", server["name"])
    assert 1 <= len(server["description"]) <= 100
    assert server["version"] == expected_version
    assert server["websiteUrl"] == "https://pythia-analytics.com/pythia-xbrl"
    assert server["repository"] == {
        "url": "https://github.com/OneStack-Data/pythia-xbrl",
        "source": "github",
    }

    packages = server["packages"]
    assert len(packages) == 1
    pkg = packages[0]
    assert pkg["registryType"] == "pypi"
    assert pkg["identifier"] == "pythia-xbrl"
    assert pkg["version"] == expected_version
    assert pkg["transport"] == {"type": "stdio"}
    assert pkg["packageArguments"] == [
        {
            "type": "positional",
            "value": "mcp",
            "description": pkg["packageArguments"][0]["description"],
        }
    ]

    env_vars = {item["name"]: item for item in pkg["environmentVariables"]}
    assert "SEC_USER_AGENT" in env_vars
    sec_ua = env_vars["SEC_USER_AGENT"]
    assert sec_ua["isRequired"] is False
    assert sec_ua["isSecret"] is False
    assert "--offline --cache-dir" in sec_ua["description"]


def test_publish_workflow_and_registry_drafts_present() -> None:
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "pypa/gh-action-pypi-publish@release/v1" in workflow
    assert "id-token: write" in workflow
    assert "twine check --strict dist/*" in workflow

    drafts = SUBMISSIONS_DOC_PATH.read_text(encoding="utf-8")
    for required_target in (
        "https://pythia-analytics.com/pythia-xbrl",
        "mcp-publisher",
        "smithery.ai",
        "glama.ai/mcp",
        "pulsemcp.com",
        "punkpeye/awesome-mcp-servers",
        "wilsonfreitas/awesome-quant",
        "fundamental-analysis",
        "ai-agents",
    ):
        assert required_target in drafts
