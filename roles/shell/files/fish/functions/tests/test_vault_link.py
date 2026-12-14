import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[6]
VAULT_LINK_FISH = Path(__file__).parent.parent / "vault_link/vault_link.fish"


@pytest.fixture
def run(tmp_path):
    fish = shutil.which("fish")
    if fish is None:
        pytest.skip("Fish is required for shell behavior tests")

    root = tmp_path / "Developer"
    vault = root / "brain"
    vault.mkdir(parents=True)
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=str(tmp_path / "gitconfig"),
        OBSIDIAN_VAULT=str(vault),
        OBSIDIAN_VAULT_GROUPS="work",
    )

    def invoke(cwd, *args):
        commands = f"source {shlex.quote(str(VAULT_LINK_FISH))}\n" + r"""
function _ui
    if test "$argv[1]" = path
        printf '%s\n' "$argv[2]"
    else
        printf '%s\n' "$argv"
    end
end
""" + "vault_link " + " ".join(shlex.quote(a) for a in args)
        return subprocess.run(
            [fish, "--no-config", "--command", commands],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

    return root, vault, env, invoke


def project_with_notes(path):
    (path / ".work/feature").mkdir(parents=True)
    (path / ".work/feature/work.md").write_text("# Feature\n")
    return path


def test_moves_notes_into_the_company_folder_and_links_back(run):
    root, vault, _, invoke = run
    project = project_with_notes(root / "work/acme/app")

    result = invoke(project)

    assert result.returncode == 0, result
    assert (vault / "acme/app/feature/work.md").read_text() == "# Feature\n"
    assert (project / ".work").is_symlink()
    assert (project / ".work").resolve() == (vault / "acme/app").resolve()


def test_running_again_is_a_no_op(run):
    root, _, _, invoke = run
    project = project_with_notes(root / "work/acme/app")
    assert invoke(project).returncode == 0

    result = invoke(project)

    assert result.returncode == 0, result
    assert "Already linked" in result.stdout


def test_folders_outside_a_group_keep_their_path(run):
    root, vault, _, invoke = run
    project = project_with_notes(root / "side/app")

    assert invoke(project).returncode == 0
    assert (vault / "side/app/feature/work.md").is_file()


def test_a_project_without_notes_gets_an_empty_folder(run):
    root, vault, _, invoke = run
    project = root / "work/acme"
    project.mkdir(parents=True)

    assert invoke(project).returncode == 0
    assert (vault / "acme").is_dir()
    assert (project / ".work").is_symlink()


def test_as_overrides_the_derived_folder(run):
    root, vault, _, invoke = run
    project = project_with_notes(root / "work/acme/app")

    assert invoke(project, "--as", "clients/acme").returncode == 0
    assert (vault / "clients/acme/feature/work.md").is_file()


def test_dry_run_changes_nothing(run):
    root, vault, _, invoke = run
    project = project_with_notes(root / "work/acme/app")

    result = invoke(project, "--dry-run")

    assert result.returncode == 0, result
    assert "Would move" in result.stdout
    assert not (project / ".work").is_symlink()
    assert not (vault / "acme").exists()


def test_refuses_when_both_sides_hold_notes(run):
    root, vault, _, invoke = run
    project = project_with_notes(root / "work/acme/app")
    (vault / "acme/app").mkdir(parents=True)
    (vault / "acme/app/other.md").write_text("x")

    result = invoke(project)

    assert result.returncode == 1
    assert not (project / ".work").is_symlink()


def test_refuses_a_project_outside_the_vault_parent_without_as(run, tmp_path):
    _, _, _, invoke = run
    project = project_with_notes(tmp_path / "elsewhere")

    assert invoke(project).returncode == 1


def test_excludes_the_symlink_when_the_repo_ignore_misses_it(run):
    root, _, env, invoke = run
    project = project_with_notes(root / "work/acme/app")
    subprocess.run(["git", "init", "-q"], cwd=project, env=env, check=True)
    (project / ".gitignore").write_text(".work/\n")

    assert invoke(project).returncode == 0
    assert ".work" in (project / ".git/info/exclude").read_text().split()
    ignored = subprocess.run(["git", "check-ignore", "-q", ".work"], cwd=project, env=env)
    assert ignored.returncode == 0


def test_vault_path_agrees_across_the_role_the_shell_and_the_sandbox():
    defaults = yaml.safe_load((REPO / "roles/apps/defaults/main.yml").read_text())
    role_path = defaults["OBSIDIAN_VAULT"].replace("{{ HOME }}", "~")

    exports = (REPO / "roles/shell/files/fish/conf.d/exports/exports.fish").read_text()
    shell_path = re.search(r'set -gx OBSIDIAN_VAULT "([^"]+)"', exports).group(1).replace("$HOME", "~")

    sandbox = (REPO / "roles/ai/files/harness/policy/sandbox.toml").read_text()

    assert role_path == shell_path
    assert f'"{role_path}"' in sandbox
