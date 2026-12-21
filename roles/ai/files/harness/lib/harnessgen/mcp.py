"""Translate the shared MCP inventory and merge only names installed by this harness."""

import json
import re
from pathlib import Path

ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}\Z")
STATE_FILE = ".harness-mcp-owned.json"
CODEX_TOOL_APPROVAL = "prompt"


def load(root):
    servers = json.loads((Path(root) / "mcp.json").read_text())
    if set(servers) != {"mcpServers"} or not isinstance(servers["mcpServers"], dict):
        raise ValueError("mcp.json must contain only an mcpServers object")
    claimed_names = {name.replace("-", "_") for name in servers["mcpServers"]}
    for name, entry in servers["mcpServers"].items():
        if not isinstance(name, str) or not name:
            raise ValueError("mcp.json: server names must be non-empty strings")
        if not isinstance(entry, dict):
            raise ValueError(f"mcp.json: {name}: expected a server object")
        if entry.get("type") == "http":
            if set(entry) - {"type", "url", "aliases"} or not isinstance(entry.get("url"), str):
                raise ValueError(f"mcp.json: {name}: unsupported HTTP fields")
            if "aliases" in entry:
                aliases = entry["aliases"]
                if not isinstance(aliases, list) or not aliases or any(
                    not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", alias) for alias in aliases
                ):
                    raise ValueError(f"mcp.json: {name}: expected non-empty MCP aliases")
                for alias in aliases:
                    normalized = alias.replace("-", "_")
                    if normalized in claimed_names:
                        raise ValueError(f"mcp.json: {name}: duplicate MCP alias: {alias}")
                    claimed_names.add(normalized)
        elif "command" in entry and entry.get("type", "stdio") == "stdio":
            if set(entry) - {"type", "command", "args", "env", "cwd"}:
                raise ValueError(f"mcp.json: {name}: unsupported stdio fields")
            if not isinstance(entry["command"], str) or not isinstance(entry.get("args", []), list) or any(not isinstance(arg, str) for arg in entry.get("args", [])):
                raise ValueError(f"mcp.json: {name}: invalid stdio command or args")
            if "cwd" in entry and not isinstance(entry["cwd"], str):
                raise ValueError(f"mcp.json: {name}: invalid cwd")
            env = entry.get("env", {})
            if not isinstance(env, dict) or any(not isinstance(key, str) or not isinstance(value, str) or not ENV_REF.fullmatch(value) for key, value in env.items()):
                raise ValueError(f"mcp.json: {name}: env must contain only variable references")
        else:
            raise ValueError(f"mcp.json: {name}: unsupported transport")
    return servers["mcpServers"]


def expand_aliases(servers, overrides):
    expanded = {}
    for name, entry in servers.items():
        config = {key: value for key, value in entry.items() if key != "aliases"}
        for alias in entry.get("aliases", [name]):
            expanded[alias] = {**config, **overrides.get(name, {})}
    return expanded


def for_claude(entry):
    return entry if "type" in entry else {"type": "stdio", **entry}


def for_codex(entry):
    # Codex runs a tool its server marks read-only without asking, and a read is how
    # injected text arrives, so every managed server asks as it does under Claude and pi.
    approval = {"default_tools_approval_mode": CODEX_TOOL_APPROVAL}
    if entry.get("type") == "http":
        return {"url": entry["url"], **approval}
    config = {key: entry[key] for key in ("command", "args", "cwd") if key in entry}
    if "env" in entry:
        config["env_vars"] = sorted({ENV_REF.fullmatch(value).group(1) for value in entry["env"].values()})
        if any(key != ENV_REF.fullmatch(value).group(1) for key, value in entry["env"].items()):
            raise ValueError("Codex cannot rename inherited stdio environment variables")
    return {**config, **approval}


def plan(config, state_path, desired, key, *, adopt=()):
    old_names = names(state_path)
    installed = config.get(key, {})
    if not isinstance(installed, dict):
        raise ValueError(f"{key} must be an object")
    collisions = (desired.keys() - old_names) & installed.keys()
    adopted = {name for name in collisions.intersection(adopt) if installed[name] == desired[name]}
    if conflicts := collisions - adopted:
        raise ValueError(f"unmanaged MCP server name collision: {', '.join(sorted(conflicts))}")
    changes = sorted(name for name in old_names | desired.keys()
                     if (name in old_names and name not in desired) or
                     (name in installed) != (name in desired) or installed.get(name) != desired.get(name))
    return changes, sorted(desired), adopted


def merge(config, key, old_names, desired):
    installed = config.setdefault(key, {})
    for name in old_names - desired.keys():
        installed.pop(name, None)
    installed.update(desired)


def names(state_path):
    return set(json.loads(state_path.read_text())) if state_path.is_file() else set()


def save_names(state_path, names):
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(names, indent=2) + "\n")
