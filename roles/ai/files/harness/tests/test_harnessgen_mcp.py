"""The shared inventory merges by name and preserves unrelated app-owned servers."""

import json
import re
import shutil
import tomllib

import pytest
import yaml
from harnessgen import cli, emit_pi, manifest, mcp

ROOT = manifest.find_root()
FIXTURE_SERVERS = {
    "notion": {"type": "http", "url": "https://mcp.notion.com/mcp"},
    "slack": {"type": "http", "url": "https://mcp.slack.com/mcp"},
}


def inventory(root, servers):
    (root / "mcp.json").write_text(json.dumps({"mcpServers": servers}))


@pytest.fixture
def harness(tmp_path, monkeypatch):
    """The merge tests run over a fixed inventory, so adding a real server does not rewrite them."""
    for relative in ["harness.toml", "policy", "adapters/claude/adapter.toml", "adapters/codex/adapter.toml"]:
        source, target = ROOT / relative, tmp_path / "source" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if source.is_dir() else shutil.copy)(source, target)
    inventory(tmp_path / "source", FIXTURE_SERVERS)
    claude_excludes(tmp_path / "source", ["slack"])
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "source", tmp_path / "home"


def claude_excludes(root, names):
    adapter = root / "adapters/claude/adapter.toml"
    adapter.write_text(re.sub(r"(?m)^mcp_exclude = .*$", f"mcp_exclude = {json.dumps(names)}", adapter.read_text()))


def test_shared_servers_and_notion_policy():
    assert mcp.load(ROOT) == {
        "drawio": {"type": "http", "url": "https://mcp.draw.io/mcp"},
        "figma-personal": {"type": "http", "url": "https://mcp.figma.com/mcp"},
        "figma-work": {"type": "http", "url": "https://mcp.figma.com/mcp"},
        "notion": {"type": "http", "url": "https://mcp.notion.com/mcp"},
        "slack": {"type": "http", "url": "https://mcp.slack.com/mcp", "aliases": ["slack-didomi", "slack-pentla"]},
    }
    assert {"notion", "Notion"} <= set(manifest.load(ROOT).permissions["mcp"]["deny"])


def test_pi_native_config_merges_shared_servers_with_its_overrides():
    shared = mcp.load(ROOT)
    native = json.loads((ROOT / emit_pi.MCP).read_text())["mcpServers"]
    assert native == emit_pi.files(manifest.load(ROOT))[emit_pi.MCP]["mcpServers"]
    assert set(native) == (set(shared) - {"slack"}) | {"slack-didomi", "slack-pentla"}
    assert native["notion"] == {**shared["notion"], "enabled": False}
    assert "enabled" not in shared["notion"]
    slack = {
        "type": "http",
        "url": shared["slack"]["url"],
        "oauth": {
            "clientId": "185316078694.12036247391600",
            "callbackUrl": "http://localhost:19876/callback",
            "scope": "search:read.public channels:read channels:history users:read search:read.users search:read.private search:read.im search:read.mpim groups:read groups:history im:read im:history mpim:read mpim:history",
        },
    }
    assert native["slack-didomi"] == native["slack-pentla"] == slack

    ai_role = ROOT.parents[1]
    links = yaml.safe_load((ai_role / "defaults/main.yml").read_text())["HARNESS_LINKS"]["pi"]["files"]
    assert {"src": emit_pi.MCP, "dest": "{{ HOME }}/.pi/agent/mcp.json"} in links
    assert "npm:pi-mcp-adapter" not in json.loads((ROOT / "adapters/pi/settings.json").read_text())["packages"]


SLACK_CLAUDE = {
    "type": "http",
    "url": "https://mcp.slack.com/mcp",
    "oauth": {"clientId": "1601185624273.8899143856786", "callbackPort": 3118},
}


def test_fresh_claude_provisions_two_slack_entries_without_changing_codex(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.apply_claude(ROOT) == ["mcp: drawio", "mcp: slack-didomi", "mcp: slack-pentla"]
    servers = json.loads((tmp_path / ".claude.json").read_text())["mcpServers"]
    assert servers["slack-didomi"] == servers["slack-pentla"] == SLACK_CLAUDE
    assert "slack" not in servers
    codex = cli.apply_codex(ROOT, check_only=True)
    assert "mcp: slack" in codex
    assert "mcp: slack-didomi" not in codex and "mcp: slack-pentla" not in codex


def test_claude_adopts_matching_slack_entries_without_rewriting_config(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    state = tmp_path / ".claude" / mcp.STATE_FILE
    state.parent.mkdir()
    state.write_text('["drawio"]')
    config = tmp_path / ".claude.json"
    original = json.dumps({"mcpServers": {
        "slack-didomi": SLACK_CLAUDE, "slack-pentla": SLACK_CLAUDE, "drawio": mcp.load(ROOT)["drawio"],
    }})
    config.write_text(original)

    assert cli.apply_claude(ROOT, check_only=True) == ["mcp: slack-didomi", "mcp: slack-pentla"]
    assert state.read_text() == '["drawio"]'
    assert cli.apply_claude(ROOT) == ["mcp: slack-didomi", "mcp: slack-pentla"]
    assert config.read_text() == original
    assert not (tmp_path / ".claude.json.harness-bak").exists()
    assert json.loads(state.read_text()) == ["drawio", "slack-didomi", "slack-pentla"]
    assert cli.apply_claude(ROOT) == []


def test_claude_does_not_adopt_a_different_slack_entry(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".claude.json"
    original = json.dumps({"mcpServers": {"slack-didomi": {**SLACK_CLAUDE, "oauth": {"clientId": "custom"}}}})
    config.write_text(original)
    with pytest.raises(ValueError, match="unmanaged MCP server name collision: slack-didomi"):
        cli.apply_claude(ROOT)
    assert config.read_text() == original


def test_claude_adds_only_managed_names_and_does_not_rewrite_on_repeat(harness):
    root, home = harness
    config = home / ".claude.json"
    config.parent.mkdir(parents=True)
    original = {"numStartups": 4, "mcpServers": {"personal": {"command": "local"}}}
    config.write_text(json.dumps(original))
    assert cli.apply_claude(root, check_only=True) == ["mcp: notion"]
    assert json.loads(config.read_text()) == original
    assert cli.apply_claude(root) == ["mcp: notion"]
    notion = {"notion": mcp.load(root)["notion"]}
    assert json.loads(config.read_text()) == {**original, "mcpServers": {**original["mcpServers"], **notion}}
    assert json.loads((home / ".claude/.harness-mcp-owned.json").read_text()) == ["notion"]
    assert cli.apply_claude(root) == []
    assert json.loads((home / ".claude.json.harness-bak").read_text()) == original


def test_managed_server_is_replaced_without_touching_user_servers(harness):
    root, home = harness
    cli.apply_claude(root)
    config = home / ".claude.json"
    document = json.loads(config.read_text())
    document["mcpServers"]["notion"]["url"] = "https://edited.example.invalid/mcp"
    document["mcpServers"]["personal"] = {"command": "local"}
    config.write_text(json.dumps(document))
    assert cli.apply_claude(root) == ["mcp: notion"]
    assert json.loads(config.read_text())["mcpServers"] == {"notion": mcp.load(root)["notion"], "personal": {"command": "local"}}


def test_excluding_a_previously_managed_server_removes_it_from_claude(harness):
    root, home = harness
    claude_excludes(root, [])
    assert cli.apply_claude(root) == ["mcp: notion", "mcp: slack"]
    claude_excludes(root, ["slack"])
    assert cli.apply_claude(root) == ["mcp: slack"]
    assert "slack" not in json.loads((home / ".claude.json").read_text())["mcpServers"]
    assert json.loads((home / ".claude" / mcp.STATE_FILE).read_text()) == ["notion"]


def test_claude_exclusion_must_name_a_shared_server(harness):
    root, _ = harness
    claude_excludes(root, ["slak"])
    with pytest.raises(ValueError, match="mcp_exclude must name shared servers"):
        cli.apply_claude(root)


def test_codex_preserves_app_server_and_existing_policy(harness):
    root, home = harness
    config = home / ".codex/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[mcp_servers.node_repl]\ncommand = "app-owned"\n[projects."/workspace"]\ntrust_level = "trusted"\n')
    assert {"mcp: notion", "mcp: slack"} <= set(cli.apply_codex(root, check_only=True))
    assert not (home / ".codex/.harness-mcp-owned.json").exists()
    assert {"mcp: notion", "mcp: slack"} <= set(cli.apply_codex(root))
    servers = tomllib.loads(config.read_text())["mcp_servers"]
    assert servers == {"node_repl": {"command": "app-owned"},
                       **{name: {"url": entry["url"], "default_tools_approval_mode": "prompt"}
                          for name, entry in mcp.load(root).items()}}
    assert tomllib.loads(config.read_text())["projects"]["/workspace"]["trust_level"] == "trusted"
    assert cli.apply_codex(root) == []
    assert "node_repl" in (home / ".codex/config.toml.harness-bak").read_text()


@pytest.mark.parametrize("client,read", [("claude", json.loads), ("codex", tomllib.loads)])
def test_removal_only_deletes_managed_names_even_after_manual_edit(harness, client, read):
    root, home = harness
    config = home / (".claude.json" if client == "claude" else ".codex/config.toml")
    apply = cli.apply_claude if client == "claude" else cli.apply_codex
    claude_excludes(root, [])
    apply(root)
    text = config.read_text().replace("https://mcp.notion.com/mcp", "https://edited.example.invalid/mcp")
    config.write_text(text)
    inventory(root, {})
    assert apply(root) == ["mcp: notion", "mcp: slack"]
    assert not set(mcp.load(ROOT)) & set(read(config.read_text())["mcpServers" if client == "claude" else "mcp_servers"])
    assert json.loads((home / (".claude" if client == "claude" else ".codex") / mcp.STATE_FILE).read_text()) == []
    assert apply(root) == []


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_unmanaged_name_collision_refuses_before_writing(harness, client):
    root, home = harness
    config = home / (".claude.json" if client == "claude" else ".codex/config.toml")
    config.parent.mkdir(parents=True)
    content = '{"mcpServers":{"notion":{"url":"user"}}}' if client == "claude" else '[mcp_servers.notion]\nurl = "user"\n'
    config.write_text(content)
    with pytest.raises(ValueError, match="unmanaged MCP server name collision: notion"):
        (cli.apply_claude if client == "claude" else cli.apply_codex)(root)
    assert config.read_text() == content
    assert not (config.parent / mcp.STATE_FILE).exists()


def test_only_portable_stdio_env_and_http_fields_are_accepted(harness):
    root, _ = harness
    entry = {"command": "server", "args": [], "env": {"TOKEN": "${TOKEN}"}}
    inventory(root, {"local": entry})
    assert mcp.for_codex(mcp.load(root)["local"]) == {"command": "server", "args": [], "env_vars": ["TOKEN"],
                                                      "default_tools_approval_mode": "prompt"}
    assert mcp.for_claude(entry)["type"] == "stdio"
    inventory(root, {"local": {**entry, "env": {"TOKEN": "literal-secret"}}})
    with pytest.raises(ValueError, match="variable references"):
        mcp.load(root)
    inventory(root, {"notion": {"type": "http", "url": "https://mcp.notion.com/mcp", "headers": {"Authorization": "secret"}}})
    with pytest.raises(ValueError, match="unsupported HTTP fields"):
        mcp.load(root)


@pytest.mark.parametrize("aliases,message", [
    (["slack/work"], "expected non-empty MCP aliases"),
    (["slack-work", "slack_work"], "duplicate MCP alias"),
    (["notion"], "duplicate MCP alias"),
])
def test_http_aliases_cannot_be_invalid_or_collide_with_other_servers(harness, aliases, message):
    root, _ = harness
    servers = {**FIXTURE_SERVERS, "slack": {**FIXTURE_SERVERS["slack"], "aliases": aliases}}
    inventory(root, servers)
    with pytest.raises(ValueError, match=message):
        mcp.load(root)


def test_stdio_env_renaming_is_not_supported(harness):
    root, _ = harness
    inventory(root, {"local": {"command": "server", "env": {"TOKEN": "${OTHER_TOKEN}"}}})
    with pytest.raises(ValueError, match="cannot rename"):
        cli.apply_codex(root, check_only=True)
