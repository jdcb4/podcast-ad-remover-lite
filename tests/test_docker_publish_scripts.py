import json
from pathlib import Path

import pytest

from scripts.publish_dev_docker import dev_tags, validate_dev_checkout
from scripts.publish_docker import validate_release_checkout
from scripts.publish_experimental_docker import validate_tags


def test_validate_experimental_tags_deduplicates_tags() -> None:
    assert validate_tags(["experimental", "audit-work", "experimental"]) == [
        "experimental",
        "audit-work",
    ]


def test_validate_experimental_tags_rejects_latest() -> None:
    with pytest.raises(SystemExit):
        validate_tags(["latest"])


def test_validate_experimental_tags_rejects_semver_release_tag() -> None:
    with pytest.raises(SystemExit):
        validate_tags(["1.3.1"])


def test_package_exposes_arm64_experimental_api_speech_build() -> None:
    package_json = json.loads(Path("package.json").read_text(encoding="utf-8"))

    script = package_json["scripts"]["docker:experimental:arm64"]

    assert "--platform linux/arm64" in script
    assert "--no-tts" not in script
    assert "--tag experimental-arm64" in script


def test_dev_tags_include_rolling_and_immutable_sha_tags() -> None:
    assert dev_tags("example/podcast-ad-remover", "abc1234") == [
        "example/podcast-ad-remover:dev",
        "example/podcast-ad-remover:dev-abc1234",
    ]


def test_validate_dev_checkout_requires_dev_branch() -> None:
    with pytest.raises(SystemExit, match="must be built from branch 'dev'"):
        validate_dev_checkout("feature/test", True)


def test_validate_dev_checkout_requires_clean_tree() -> None:
    with pytest.raises(SystemExit, match="clean committed checkout"):
        validate_dev_checkout("dev", False)


@pytest.mark.parametrize("branch", ["dev", "master", "codex/test", ""])
def test_validate_release_checkout_requires_main_branch(branch: str) -> None:
    with pytest.raises(SystemExit, match="must be built from branch 'main'"):
        validate_release_checkout(branch, True)


def test_validate_release_checkout_accepts_clean_main() -> None:
    validate_release_checkout("main", True)


def test_validate_release_checkout_requires_clean_tree() -> None:
    with pytest.raises(SystemExit, match="clean committed checkout"):
        validate_release_checkout("main", False)


def test_package_exposes_separate_dev_build_and_publish_commands() -> None:
    package_json = json.loads(Path("package.json").read_text(encoding="utf-8"))

    assert package_json["scripts"]["docker:dev"] == "python scripts/publish_dev_docker.py"
    assert package_json["scripts"]["docker:dev:publish"].endswith("--push")


@pytest.mark.parametrize(
    "available,push", [(True, False), (True, True), (False, False), (False, True)]
)
def test_build_commands(monkeypatch: pytest.MonkeyPatch, available: bool, push: bool) -> None:
    from types import SimpleNamespace

    from scripts import publish_experimental_docker as build

    calls: list[list[str]] = []

    def execute(command: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append(command)
        return SimpleNamespace(
            returncode=0 if available or command[1] != "buildx" else 1, stdout="linux/x86_64"
        )

    monkeypatch.setattr(build.subprocess, "run", execute)
    build.build_image("linux/amd64", ["repo:test", "repo:test2"], ["X=1"], push)
    command = next(c for c in calls if "--platform" in c)
    assert "--build-arg" in command
    assert "X=1" in command
    assert "repo:test2" in command
    assert ("--push" in command) == (available and push)
    assert len([c for c in calls if c[1] == "push"]) == (2 if push and not available else 0)


@pytest.mark.parametrize(
    "target,host",
    [("linux/arm64", "linux/x86_64"), ("linux/amd64", "linux/aarch64"), ("linux/amd64", "")],
)
def test_fallback_rejects_wrong_architecture(
    monkeypatch: pytest.MonkeyPatch, target: str, host: str
) -> None:
    from types import SimpleNamespace

    from scripts import publish_experimental_docker as build

    def unavailable(command: list[str], **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=1, stdout=host)

    monkeypatch.setattr(build.subprocess, "run", unavailable)
    with pytest.raises(SystemExit):
        build.build_image(target, ["repo:test"], [], False)


def test_build_failure_does_not_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    from types import SimpleNamespace

    from scripts import publish_experimental_docker as build

    calls: list[list[str]] = []

    def execute(command: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append(command)
        if "--platform" in command:
            raise subprocess.CalledProcessError(1, command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(build.subprocess, "run", execute)
    with pytest.raises(subprocess.CalledProcessError):
        build.build_image("linux/amd64", ["repo:test"], [], True)
    assert len(calls) == 2


def test_fallback_push_failure_is_propagated(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    from types import SimpleNamespace

    from scripts import docker_build as build

    calls: list[list[str]] = []

    def execute(command: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append(command)
        if command[1] == "push":
            raise subprocess.CalledProcessError(1, command)
        return SimpleNamespace(returncode=1 if command[1] == "buildx" else 0, stdout="linux/amd64")

    monkeypatch.setattr(build.subprocess, "run", execute)
    with pytest.raises(subprocess.CalledProcessError):
        build.build_image("linux/amd64", ["repo:a", "repo:b"], [], True, labels=["revision=test"])
    command = next(c for c in calls if c[1] == "build")
    assert command[command.index("--label") + 1] == "revision=test"
    assert calls[-1][1:] == ["push", "repo:a"]


def test_lite_publication_targets_are_independent() -> None:
    from scripts import publish_dev_docker, publish_docker, publish_experimental_docker

    for script in (publish_dev_docker, publish_docker, publish_experimental_docker):
        assert script.DEFAULT_REPOSITORY == "jdcb4/podcast-ad-remover-lite"
