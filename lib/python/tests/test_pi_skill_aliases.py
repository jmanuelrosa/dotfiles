"""Pi's short skill commands and their session-local shipping evidence."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from dotkit.testing import PI_EXTENSIONS, SKILLS

EXTENSION = PI_EXTENSIONS / "skill-aliases"
CHECKS = Path("claude/mods/cc-proof/hooks/checks.js")
PI_PACKAGE = "@earendil-works/pi-coding-agent"


def pi_package():
    binary = shutil.which("pi")
    if binary is None:
        return None
    root = Path(binary).resolve().parent.parent
    for candidate in (
        root / "lib/node_modules" / PI_PACKAGE,
        root / "libexec/lib/node_modules" / PI_PACKAGE,
    ):
        if candidate.is_dir():
            return candidate
    return None


@pytest.fixture(scope="module")
def extension(tmp_path_factory):
    package = pi_package()
    if package is None or shutil.which("node") is None:
        pytest.skip("pi and node are needed to execute the extension")
    root = tmp_path_factory.mktemp("skill-aliases")
    scope = root / "node_modules" / "@earendil-works"
    scope.mkdir(parents=True)
    (scope / "pi-coding-agent").symlink_to(package)
    adapters = root / "adapters"
    copied = adapters / "pi/extensions/skill-aliases"
    shutil.copytree(EXTENSION, copied)
    (adapters / CHECKS).parent.mkdir(parents=True)
    shutil.copyfile(PI_EXTENSIONS.parent.parent / CHECKS, adapters / CHECKS)
    linked = root / "extensions/skill-aliases"
    linked.parent.mkdir()
    linked.symlink_to(copied, target_is_directory=True)
    return linked / "index.ts"


def invoke(extension, cwd, name, args="", *, idle=True, ui=True, answer=False, setup=""):
    script = f'''
      import register from {json.dumps(str(extension))};
      const commands = {{}};
      const hooks = {{}};
      const sent = [], confirmations = [], entries = [], notices = [];
      let widget, waits = 0, onIdle, idle = {str(idle).lower()};
      const ctx = {{
        cwd: {json.dumps(str(cwd))},
        isIdle: () => idle,
        waitForIdle: async () => {{ waits++; await onIdle?.(); idle = true; }},
        hasUI: {str(ui).lower()},
        ui: {{
          confirm: async (title, message) => {{
            confirmations.push([title, message]);
            return {json.dumps(answer)};
          }},
          setWidget: (_key, rows) => {{ widget = rows; }},
          notify: (message) => notices.push(message),
        }},
        sessionManager: {{ getEntries: () => entries, getBranch: () => [] }},
      }};
      const pi = {{
        registerCommand: (name, options) => commands[name] = options,
        sendUserMessage: (...args) => sent.push(args),
        on: (event, handler) => hooks[event] = handler,
        appendEntry: (customType, data) => entries.push({{ type: "custom", customType, data }}),
      }};
      register(pi);
      const emit = (event, payload = {{}}) => hooks[event]?.({{ type: event, ...payload }}, ctx);
      const call = (toolName, toolCallId, input) =>
        emit("tool_call", {{ toolName, toolCallId, input }});
      const result = (toolName, toolCallId, input, fields) =>
        emit("tool_result", {{ toolName, toolCallId, input, isError: false, ...fields }});
      const check = async (id, command, fields = {{ structuredContent: {{ exit_code: 0 }} }}) => {{
        await call("bash", id, {{ command }});
        await result("bash", id, {{ command }}, fields);
      }};
      const edit = async (id, path, tool = "edit", fields = {{}}) => {{
        await call(tool, id, {{ path }});
        await result(tool, id, {{ path }}, fields);
      }};
      await emit("session_start");
      {setup}
      await commands[{json.dumps(name)}].handler({json.dumps(args)}, ctx);
      process.stdout.write(JSON.stringify({{
        names: Object.keys(commands).sort(), sent, confirmations, waits, entries, notices, widget,
      }}));
    '''
    result = subprocess.run(
        [shutil.which("node"), "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_commit_alias_expands_the_skill_and_forwards_arguments(extension, tmp_path):
    result = invoke(extension, tmp_path, "commit", "dashboard", idle=False)

    assert result["names"] == ["cc-fewer-permission-prompts", "commit", "deliver", "pr", "proof"]
    assert result["waits"] == 0
    assert result["sent"] == [[
        "/skill:commit dashboard",
        {"expandPromptTemplates": True, "deliverAs": "followUp"},
    ]]


def test_permission_prompt_alias_forwards_arguments(extension, tmp_path):
    result = invoke(extension, tmp_path, "cc-fewer-permission-prompts", " --min-count 5 ")

    assert result["waits"] == 0
    assert result["sent"] == [[
        "/skill:cc-fewer-permission-prompts --min-count 5",
        {"expandPromptTemplates": True},
    ]]


@pytest.mark.parametrize("name", ["pr", "deliver"])
@pytest.mark.parametrize(("ui", "answer"), [(True, False), (True, None), (False, True)])
def test_shipping_alias_does_not_dispatch_without_approval(extension, tmp_path, name, ui, answer):
    (tmp_path / "Makefile").write_text("test:\n")
    result = invoke(extension, tmp_path, name, "develop", idle=False, ui=ui, answer=answer)

    assert result["waits"] == 1
    assert result["sent"] == []
    if ui:
        [(title, message)] = result["confirmations"]
        assert title == "Ship anyway?"
        assert "tests not run" in message
    else:
        assert result["confirmations"] == []


def test_shipping_alias_dispatches_when_idle_checks_are_green(extension, tmp_path):
    (tmp_path / "Makefile").write_text("test:\n")
    (tmp_path / "package.json").write_text('{"scripts":{"typecheck":"tsc"}}')
    result = invoke(
        extension, tmp_path, "pr", "  develop   guidance  ", idle=False, ui=False,
        setup='''
          await edit("change", "src/app.ts");
          await check("typecheck", "pnpm run typecheck");
          onIdle = () => check("tests", "make test");
        ''',
    )

    assert result["waits"] == 1
    assert result["confirmations"] == []
    assert result["sent"] == [["/skill:pr develop   guidance", {"expandPromptTemplates": True}]]


def test_shipping_alias_dispatches_with_explicit_override(extension, tmp_path):
    (tmp_path / "package.json").write_text('{"scripts":{"test":"vitest"}}')
    result = invoke(extension, tmp_path, "deliver", "  ", answer=True)

    assert len(result["confirmations"]) == 1
    assert result["sent"] == [["/skill:deliver", {"expandPromptTemplates": True}]]


@pytest.mark.parametrize(
    "setup",
    [
        'await check("tests", "make test", { content: [{ type: "text", text: "exit_code: 0" }] });',
        'await check("tests", "make test", { structuredContent: { exit_code: "0" } });',
        'await check("tests", "make test", { structuredContent: { exit_code: 1 } });',
        'await check("tests", "make test", { isError: true, structuredContent: { exit_code: 0 } });',
        'await check("tests", "make test || true");',
        'await check("tests", "make test & wait");',
        'await check("tests", "make test | tee log");',
        'await check("tests", "make test && make lint");',
        'await check("tests", "make test -n");',
        'await check("tests", "make test --ignore-errors");',
        'await check("tests", "MAKEFLAGS=-n make test");',
        'await check("tests", "pytest -h");',
        'await check("tests", "pytest --co");',
        'await call("bash", "denied", { command: "make test" });',
        'await result("bash", "replay", { command: "make test" }, { structuredContent: { exit_code: 0 } });',
        '''
          await call("bash", "tests", { command: "make test" });
          await edit("change", "src/app.ts", "write");
          await result("bash", "tests", { command: "make test" }, { structuredContent: { exit_code: 0 } });
        ''',
        '''
          await call("bash", "older", { command: "make test" });
          await check("newer", "make test", { structuredContent: { exit_code: 1 } });
          await result("bash", "older", { command: "make test" }, { structuredContent: { exit_code: 0 } });
        ''',
    ],
)
def test_unverified_or_stale_checks_do_not_dispatch(extension, tmp_path, setup):
    (tmp_path / "Makefile").write_text("test:\n")
    result = invoke(extension, tmp_path, "pr", setup=setup)

    assert result["sent"] == []
    assert len(result["confirmations"]) == 1


def test_proof_renders_session_metadata_after_navigation_and_resume(extension, tmp_path):
    (tmp_path / "Makefile").write_text("test:\nlint:\nbuild:\n")
    result = invoke(
        extension, tmp_path, "proof",
        setup='''
          await check("test", "make test PRIVATE=value", {
            structuredContent: { exit_code: 0 }, content: [{ type: "text", text: "private output" }],
          });
          await edit("change", "private-path.ts");
          await check("lint", "make lint", { structuredContent: { exit_code: 1 } });
          widget = undefined;
          await emit("session_tree");
          if (!widget?.join().includes("lint failed")) throw new Error("tree dropped evidence");
          register(pi);
          await emit("session_start");
          await check("lint-2", "make lint");
          await edit("outside", new URL("../outside.ts", `file://${ctx.cwd}/`).href);
          await edit("failed", "inside.ts", "write", { isError: true });
        ''',
    )

    assert result["sent"] == []
    assert result["waits"] == 0
    for view in (result["widget"], result["notices"]):
        report = "\\n".join(view)
        assert "tests stale" in report
        assert "lint passed" in report
        assert "build not run" in report
    assert len(result["entries"]) == 4
    metadata = json.dumps(result["entries"])
    for private in ("make test", "PRIVATE=value", "private-path.ts", "private output"):
        assert private not in metadata


def test_pi_loads_proof_through_the_extension_directory_link(extension):
    loader = extension.parents[2] / "node_modules" / PI_PACKAGE / "dist/core/extensions/loader.js"
    result = subprocess.run(
        [shutil.which("node"), "--input-type=module", "-e", f'''
          import assert from "node:assert/strict";
          import {{ loadExtensions }} from {json.dumps(str(loader))};
          const loaded = await loadExtensions([{json.dumps(str(extension.parent))}], process.cwd());
          assert.deepEqual(loaded.errors, []);
          assert.ok(loaded.extensions[0].commands.has("proof"));
        '''],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_every_aliased_skill_exists():
    for name in ("commit", "pr", "deliver", "cc-fewer-permission-prompts"):
        assert (SKILLS / name / "SKILL.md").is_file(), name
