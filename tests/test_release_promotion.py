import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Never, TypedDict

import pytest

from scripts import promote_release as promotion

REVISION = "a" * 40
DIGEST = "sha256:" + "b" * 64
REPOSITORY = "jdcb4/podcast-ad-remover-lite"
SOURCE = REPOSITORY + "@" + DIGEST


class Registry(TypedDict):
    calls: list[list[str]]
    published: bool
    version: str | None
    local_head: str
    dirty: bool
    verify_failure: bool
    inspection: str | None
    main: str
    ancestor: int
    labels: dict[str, str]
    tag_digest: str
    registry_error: bool
    publish_failure: bool


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> Registry:
    state: Registry = {
        "calls": [],
        "published": False,
        "version": None,
        "local_head": REVISION,
        "dirty": False,
        "verify_failure": False,
        "inspection": None,
        "main": REVISION,
        "ancestor": 0,
        "labels": {
            "org.opencontainers.image.revision": REVISION,
            "org.opencontainers.image.version": "2.0.1",
            "io.par.channel": "dev",
        },
        "tag_digest": DIGEST,
        "registry_error": False,
        "publish_failure": False,
    }

    def execute(command: list[str], **kwargs: object) -> SimpleNamespace:
        state["calls"].append(command)
        output, error, code = "", "", 0
        if command[:2] == ["git", "rev-parse"]:
            output = state["main"] if command[2] == "origin/main" else state["local_head"]
        elif command[:2] == ["git", "status"]:
            output = " M package.json" if state["dirty"] else ""
        elif command[:2] == ["git", "merge-base"]:
            code = state["ancestor"]
        elif command[1] == "scripts/verify.py":
            if state["verify_failure"]:
                raise subprocess.CalledProcessError(1, command)
        elif command[:3] == ["docker", "image", "inspect"]:
            output = state["inspection"] or json.dumps(
                [
                    {
                        "Config": {"Labels": state["labels"]},
                        "Os": "linux",
                        "Architecture": "amd64",
                        "RepoDigests": [SOURCE],
                    }
                ]
            )
        elif command[:4] == ["docker", "buildx", "imagetools", "inspect"]:
            reference = command[4]
            if state["registry_error"]:
                code, error = 1, "Registry access denied"
            elif reference == SOURCE:
                output = json.dumps({"digest": DIGEST})
            elif reference.endswith(":2.0.1") and not state["published"]:
                if state["version"]:
                    output = json.dumps({"digest": state["version"]})
                else:
                    code, error = 1, f"ERROR: docker.io/{reference}: not found"
            else:
                output = json.dumps({"digest": state["tag_digest"]})
        elif command[:4] == ["docker", "buildx", "imagetools", "create"]:
            if state["publish_failure"]:
                raise subprocess.CalledProcessError(1, command)
            state["published"] = True
        return SimpleNamespace(returncode=code, stdout=output, stderr=error)

    monkeypatch.setattr(promotion.subprocess, "run", execute)
    return state


def promote(push: bool = True, source: str = SOURCE) -> str:
    return promotion.promote(
        source, REPOSITORY, "2.0.1", REVISION, docker="docker", git="git", push=push
    )


def test_promotion_copies_exact_digest_without_building(registry: Registry) -> None:
    assert promote() == REPOSITORY + ":2.0.1"
    creates = [c for c in registry["calls"] if "create" in c]
    assert creates == [
        [
            "docker",
            "buildx",
            "imagetools",
            "create",
            "--prefer-index=false",
            "--tag",
            REPOSITORY + ":2.0.1",
            "--tag",
            REPOSITORY + ":latest",
            SOURCE,
        ]
    ]
    calls = registry["calls"]
    assert not any("build" in c or c[0] == "gh" for c in calls)
    verification = [c for c in calls if "scripts/verify.py" in c]
    assert len(verification) == 1
    assert verification[0][2:] == ["--full", "--image", SOURCE]
    assert calls.index(verification[0]) < calls.index(creates[0])
    assert calls.count(["git", "rev-parse", "HEAD"]) == 2
    assert any(
        c[4] == REPOSITORY + ":latest"
        for c in registry["calls"]
        if "inspect" in c and "imagetools" in c
    )


def test_promotion_plan_does_not_publish(registry: Registry) -> None:
    promote(push=False)
    assert not registry["published"]


@pytest.mark.parametrize(
    "source", [REPOSITORY + ":dev", REPOSITORY + ":latest", "other/repo@" + DIGEST]
)
def test_mutable_or_other_repository_source_is_rejected(registry: Registry, source: str) -> None:
    with pytest.raises(SystemExit, match="immutable"):
        promote(source=source)
    assert not registry["calls"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("org.opencontainers.image.revision", "c" * 40),
        ("org.opencontainers.image.version", "2.0.0"),
        ("io.par.channel", "stable"),
    ],
)
def test_image_provenance_mismatch_blocks_publication(
    registry: Registry, field: str, value: str
) -> None:
    registry["labels"][field] = value
    with pytest.raises(SystemExit, match="Qualified Dev image"):
        promote()
    assert not registry["published"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("local_head", "c" * 40),
        ("dirty", True),
        ("main", "c" * 40),
        ("ancestor", 1),
        ("registry_error", True),
        ("version", "sha256:" + "c" * 64),
    ],
)
def test_unsafe_release_conditions_fail_before_tagging(
    registry: Registry, key: str, value: str | int | None
) -> None:
    match key:
        case "local_head":
            assert isinstance(value, str)
            registry["local_head"] = value
        case "dirty":
            assert isinstance(value, bool)
            registry["dirty"] = value
        case "main":
            assert isinstance(value, str)
            registry["main"] = value
        case "ancestor":
            assert type(value) is int
            registry["ancestor"] = value
        case "registry_error":
            assert isinstance(value, bool)
            registry["registry_error"] = value
        case "version":
            assert isinstance(value, str)
            registry["version"] = value
        case _:
            pytest.fail("Unknown fixture field")
    with pytest.raises(SystemExit):
        promote()
    assert not registry["published"]


def test_existing_identical_version_can_be_reconciled(registry: Registry) -> None:
    registry["version"] = DIGEST
    promote()
    assert registry["published"]


def test_published_digest_mismatch_is_failure(registry: Registry) -> None:
    registry["tag_digest"] = "sha256:" + "c" * 64
    with pytest.raises(SystemExit, match="digest mismatch"):
        promote()


def test_tagging_failure_propagates(registry: Registry) -> None:
    registry["publish_failure"] = True
    with pytest.raises(subprocess.CalledProcessError):
        promote()


def test_release_push_requires_source_and_never_builds(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import publish_docker as release

    monkeypatch.setattr(release.sys, "argv", ["publish_docker.py", "--push", "--skip-verify"])

    def git_output(command: str, *args: str) -> str:
        return "main" if command == "branch" else ""

    def no_build(*args: object, **kwargs: object) -> Never:
        pytest.fail("Release push rebuilt an image")

    monkeypatch.setattr(release, "git_output", git_output)
    monkeypatch.setattr(release, "build_image", no_build)
    with pytest.raises(SystemExit, match="requires --source-image"):
        release.main()


def test_failed_promotion_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import publish_docker as release

    monkeypatch.setattr(
        release.sys,
        "argv",
        ["publish_docker.py", "--push", "--source-image", SOURCE],
    )

    def git_output(command: str, *args: str) -> str:
        return {"branch": "main", "status": ""}.get(command, REVISION)

    monkeypatch.setattr(release, "git_output", git_output)

    def fail(*args: object, **kwargs: object) -> Never:
        raise SystemExit("Mismatch")

    monkeypatch.setattr(promotion, "promote", fail)
    with pytest.raises(SystemExit, match="Mismatch"):
        release.main()


def test_failed_local_verification_blocks_release(registry: Registry) -> None:
    registry["verify_failure"] = True
    with pytest.raises(subprocess.CalledProcessError):
        promote()
    assert not registry["published"]


@pytest.mark.parametrize("output", ["invalid", "[]", "[{},{}]", '[{"Config":{"Labels":null}}]'])
def test_malformed_image_inspection_blocks_release(registry: Registry, output: str) -> None:
    registry["inspection"] = output
    with pytest.raises(SystemExit, match="inspection result"):
        promote()
    assert not registry["published"]


def test_promotion_cannot_skip_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import publish_docker as release

    monkeypatch.setattr(
        release.sys,
        "argv",
        ["publish_docker.py", "--push", "--skip-verify", "--source-image", SOURCE],
    )

    def git_output(command: str, *args: str) -> str:
        return "main" if command == "branch" else ""

    monkeypatch.setattr(release, "git_output", git_output)
    with pytest.raises(SystemExit, match="full local verification"):
        release.main()


def test_local_promotion_smokes_the_exact_image_and_rehearses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import verify

    commands: list[list[str]] = []

    def record(command: list[str], label: str) -> None:
        commands.append(command)
        if label == "Tailwind CSS build":
            Path(command[command.index("-o") + 1]).write_bytes(
                (verify.ROOT / "app/web/static/css/output.css").read_bytes()
            )

    monkeypatch.setattr(verify, "run", record)
    monkeypatch.setattr(verify, "executable", str)
    verify.verify(docker=True, image=SOURCE, rehearse=True)
    assert not any("build" in c for c in commands)
    assert [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        SOURCE,
        "python",
        "scripts/container_smoke.py",
    ] in commands
    assert commands[-1][1:] == ["scripts/rehearse_lite.py"]
