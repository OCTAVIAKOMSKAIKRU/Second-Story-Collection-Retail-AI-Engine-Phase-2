"""scripts/publish_dataform_release.sh: dataform/ becomes the top of the release branch, by fast-forward only."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "publish_dataform_release.sh"
pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")

ENV = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
       "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull}


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def publish(cwd):
    return subprocess.run(["bash", str(SCRIPT)], cwd=cwd, env=ENV, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(tmp_path, "init", "-q", "-b", "main", str(work))
    git(work, "remote", "add", "origin", str(remote))
    (work / "dataform" / "definitions").mkdir(parents=True)
    (work / "dataform" / "workflow_settings.yaml").write_text("defaultProject: p\n")
    (work / "dataform" / "definitions" / "a.sqlx").write_text("select 1\n")
    (work / "app.py").write_text("print('not for Dataform')\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "first")
    return work, remote


def release_files(remote):
    return sorted(git(remote, "ls-tree", "-r", "--name-only", "dataform-release").splitlines())


def test_first_publish_puts_dataform_at_the_top(repo):
    work, remote = repo
    r = publish(work)
    assert r.returncode == 0, r.stderr
    assert release_files(remote) == ["definitions/a.sqlx", "workflow_settings.yaml"]
    assert git(work, "rev-parse", "HEAD") in git(remote, "log", "-1", "--format=%B", "dataform-release")


def test_unchanged_dataform_publishes_nothing(repo):
    work, remote = repo
    publish(work)
    before = git(remote, "rev-parse", "dataform-release")
    (work / "app.py").write_text("print('changed, but not Dataform')\n")
    git(work, "commit", "-qam", "app only")
    r = publish(work)
    assert r.returncode == 0 and "nothing to publish" in r.stdout
    assert git(remote, "rev-parse", "dataform-release") == before


def test_a_change_is_a_fast_forward_on_the_last_release(repo):
    work, remote = repo
    publish(work)
    first = git(remote, "rev-parse", "dataform-release")
    (work / "dataform" / "definitions" / "b.sqlx").write_text("select 2\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "second")
    assert publish(work).returncode == 0
    assert git(remote, "rev-parse", "dataform-release^") == first
    assert "definitions/b.sqlx" in release_files(remote)


def test_no_settings_file_means_no_publish(repo):
    work, remote = repo
    git(work, "rm", "-q", "dataform/workflow_settings.yaml")
    git(work, "commit", "-q", "-m", "broken")
    assert publish(work).returncode != 0
    assert git(remote, "branch", "--list", "dataform-release") == ""


def test_builds_on_a_release_it_did_not_write(repo, tmp_path):
    """Someone else pushed to the branch: the next release builds on their commit, never replaces it."""
    work, remote = repo
    publish(work)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "dataform-release", str(remote), str(other))
    (other / "extra.txt").write_text("someone else's commit\n")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "elsewhere")
    git(other, "push", "-q", "origin", "HEAD:dataform-release")
    theirs = git(other, "rev-parse", "HEAD")
    (work / "dataform" / "definitions" / "c.sqlx").write_text("select 3\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "third")
    r = publish(work)
    assert r.returncode == 0, r.stderr
    assert git(remote, "rev-parse", "dataform-release^") == theirs
