"""The npm_token wrappers hand the keychain tokens to the wrapped call and nothing else."""

import shutil
import subprocess
from pathlib import Path

import pytest

FUNCTIONS = Path(__file__).resolve().parents[1]
WRAPPERS = FUNCTIONS / "npm_token"
UI = FUNCTIONS / "ui"


@pytest.fixture
def harness(tmp_path):
    fish = shutil.which("fish")
    if fish is None:
        pytest.skip("Fish is required for wrapper tests")
    stubs = tmp_path / "bin"
    stubs.mkdir()
    security = stubs / "security"
    security.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> "$SECURITY_ARGS"\n'
        'case "$3" in\n'
        '  personal-service) test -n "$PERSONAL" || exit 44; printf "%s\\n" "$PERSONAL" ;;\n'
        '  work-service) test -n "$WORK" || exit 44; printf "%s\\n" "$WORK" ;;\n'
        '  personal-read) test -n "$PERSONAL_READ" || exit 44; printf "%s\\n" "$PERSONAL_READ" ;;\n'
        '  work-read) test -n "$WORK_READ" || exit 44; printf "%s\\n" "$WORK_READ" ;;\n'
        "  *) exit 44 ;;\n"
        "esac\n"
    )
    npm = stubs / "npm"
    npm.write_text(
        "#!/bin/sh\n"
        'printf "child NPM_TOKEN=%s\\n" "${NPM_TOKEN:-unset}"\n'
        'printf "child PERSONAL_NPM_TOKEN=%s\\n" "${PERSONAL_NPM_TOKEN:-unset}"\n'
        'printf "child DID_NPM_TOKEN=%s\\n" "${DID_NPM_TOKEN:-unset}"\n'
        'printf "args=%s\\n" "$*"\n'
    )
    for stub in (security, npm):
        stub.chmod(0o755)
    args = tmp_path / "security-args"

    def run(items, command="publish @scope/pkg", runner="npm", work_dir=False, **tokens):
        listed = " ".join(f"'{item}'" for item in items)
        scope = 'set -g NPM_TOKEN_WORK_DIRECTORY "$PWD"; ' if work_dir else ""
        script = (
            f'set -g fish_function_path "{WRAPPERS}" "{UI}" $fish_function_path; '
            f"set -g NPM_TOKEN_KEYCHAIN_ITEMS {listed}; {scope}"
            f"{runner} {command}; set -l outcome $status; "
            "set -q NPM_TOKEN; or set -q PERSONAL_NPM_TOKEN; or set -q DID_NPM_TOKEN; "
            "and echo parent=set; or echo parent=unset; exit $outcome"
        )
        return subprocess.run(
            [fish, "--no-config", "--command", script],
            env={
                "HOME": str(tmp_path),
                "PATH": f"{stubs}:/usr/bin:/bin",
                "NO_COLOR": "1",
                "SECURITY_ARGS": str(args),
                **tokens,
            },
            capture_output=True,
            text=True,
            timeout=10,
        )

    run.security_args = args
    return run


PERSONAL_ITEM = "NPM_TOKEN:personal-service:me"
WORK_ITEM = "DID_NPM_TOKEN:work-service:me"
PERSONAL_READ_ITEM = "NPM_READ_TOKEN:personal-read:me"
WORK_READ_ITEM = "DID_NPM_READ_TOKEN:work-read:me"


def test_the_personal_profile_injects_only_its_token(harness):
    result = harness([PERSONAL_ITEM], PERSONAL="personal-token")
    assert result.returncode == 0, result.stderr
    assert "child PERSONAL_NPM_TOKEN=personal-token" in result.stdout
    assert "child NPM_TOKEN=unset" in result.stdout
    assert "child DID_NPM_TOKEN=unset" in result.stdout
    assert "args=publish @scope/pkg" in result.stdout
    assert "parent=unset" in result.stdout
    assert harness.security_args.read_text().split() == [
        "find-generic-password", "-s", "personal-service", "-a", "me", "-w",
    ]
    assert result.stderr == ""


def test_a_personal_publish_on_the_work_profile_does_not_read_the_work_token(harness):
    result = harness([PERSONAL_ITEM, WORK_ITEM], PERSONAL="personal-token", WORK="work-token")
    assert result.returncode == 0, result.stderr
    assert "child PERSONAL_NPM_TOKEN=personal-token" in result.stdout
    assert "child DID_NPM_TOKEN=unset" in result.stdout
    assert "work-service" not in harness.security_args.read_text()
    assert "parent=unset" in result.stdout


def test_a_work_publish_does_not_send_the_work_token_to_the_personal_registry(harness):
    result = harness([PERSONAL_ITEM, WORK_ITEM], work_dir=True, PERSONAL="personal-token", WORK="work-token")
    assert result.returncode == 0, result.stderr
    assert "child NPM_TOKEN=work-token" in result.stdout
    assert "child DID_NPM_TOKEN=work-token" in result.stdout
    assert "child PERSONAL_NPM_TOKEN=unset" in result.stdout
    assert "personal-service" not in harness.security_args.read_text()
    assert "parent=unset" in result.stdout


@pytest.mark.parametrize("scope, variable, value", [
    ("personal", "PERSONAL_NPM_TOKEN", "personal-read-token"),
    ("work", "DID_NPM_TOKEN", "work-read-token"),
])
def test_explicit_private_installs_use_only_the_selected_read_only_token(harness, scope, variable, value):
    result = harness(
        [PERSONAL_ITEM, WORK_ITEM, PERSONAL_READ_ITEM, WORK_READ_ITEM], command="ci", runner=f"_npm_token {scope} npm",
        PERSONAL="personal-publish-token", WORK="work-publish-token",
        PERSONAL_READ="personal-read-token", WORK_READ="work-read-token",
    )
    assert result.returncode == 0, result.stderr
    assert f"child {variable}={value}" in result.stdout
    assert "publish-token" not in result.stdout
    assert harness.security_args.read_text().splitlines() == [f"find-generic-password -s {scope}-read -a me -w"]
    assert "parent=unset" in result.stdout


def test_an_auto_install_in_a_work_repo_uses_the_work_read_only_token(harness):
    result = harness(
        [PERSONAL_READ_ITEM, WORK_READ_ITEM], command="install", runner="_npm_token auto npm", work_dir=True,
        PERSONAL_READ="personal-read-token", WORK_READ="work-read-token",
    )
    assert result.returncode == 0, result.stderr
    assert "child NPM_TOKEN=work-read-token" in result.stdout
    assert "child PERSONAL_NPM_TOKEN=unset" in result.stdout
    assert "personal-read" not in harness.security_args.read_text()


def test_an_explicit_install_refuses_a_package_runner(harness):
    result = harness([WORK_READ_ITEM], command="install", runner="_npm_token work npx", WORK_READ="work-read-token")
    assert result.returncode != 0
    assert not harness.security_args.exists()


def test_a_missing_read_token_never_falls_back_to_publishing_credentials(harness):
    result = harness([PERSONAL_ITEM, WORK_ITEM], command="ci", runner="_npm_token work npm", WORK="work-token")
    assert result.returncode != 0
    assert "child" not in result.stdout
    assert not harness.security_args.exists()
    assert "DID_NPM_READ_TOKEN" in result.stderr


def test_an_install_never_receives_the_token(harness):
    result = harness(
        [PERSONAL_ITEM, WORK_ITEM], command="install @scope/pkg", PERSONAL="personal-token", WORK="work-token",
        NPM_TOKEN="ambient-personal", PERSONAL_NPM_TOKEN="ambient-personal", DID_NPM_TOKEN="ambient-work",
    )
    assert result.returncode == 0, result.stderr
    assert "child NPM_TOKEN=unset" in result.stdout
    assert "child DID_NPM_TOKEN=unset" in result.stdout
    assert "child PERSONAL_NPM_TOKEN=unset" in result.stdout
    assert "args=install @scope/pkg" in result.stdout
    assert not harness.security_args.exists()
    assert result.stderr == ""


def test_no_listed_items_passes_the_call_through_silently(harness):
    result = harness([], command="install @scope/pkg")
    assert result.returncode == 0, result.stderr
    assert "child NPM_TOKEN=unset" in result.stdout
    assert "args=install @scope/pkg" in result.stdout
    assert not harness.security_args.exists()
    assert result.stderr == ""


@pytest.mark.parametrize("source", sorted(WRAPPERS.glob("*.fish")), ids=lambda path: path.name)
def test_wrapper_sources_parse(source):
    fish = shutil.which("fish")
    if fish is None:
        pytest.skip("Fish is required for wrapper tests")
    result = subprocess.run([fish, "--no-execute", str(source)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
