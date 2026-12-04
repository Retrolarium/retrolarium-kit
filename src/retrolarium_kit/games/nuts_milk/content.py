"""Maintained source projects for Nuts & Milk Japan."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from retrolarium_kit.core import assets, source_snapshot
from retrolarium_kit.core.build_toolchains import materialize_build_toolchain
from retrolarium_kit.core.project import _ca65_build
from retrolarium_kit.games import catalog
from retrolarium_kit.games.nuts_milk import preview_data
from retrolarium_kit.core.errors import KitError

PROFILE = "nuts-milk-jp.v1"
SOURCE_DIRECTORY = "nuts-milk-source"
FOLDERS = ("generated", "assets", "config")
MANIFEST = "assets/manifest.json"
DOCUMENT = "content/graphics.json"
ROM_NAME = "nuts-milk-j.nes"
OUTPUT = "build/nuts-milk-edited.nes"


class NutsMilkContentError(ValueError, KitError):
    """The source snapshot or its build is invalid."""


NutsMilkError = NutsMilkContentError


def _profile(snapshot: Path) -> Path:
    return snapshot / "config/game_profile.json"


def _cut(revision: str):
    def cut(snapshot: Path, rom: Path) -> list[str]:
        manifest = assets.load(snapshot / MANIFEST, snapshot)
        assets.split(manifest, [revision], {revision: rom})
        preview_data.write(snapshot, rom)
        return sorted(
            {preview_data.RELATIVE_PATH, *(f"{manifest.output}/{asset.path}" for asset in manifest.assets_of(revision))}
        )

    return cut


def _export(snapshot: Path):
    def export() -> None:
        (snapshot / "content").mkdir(parents=True, exist_ok=True)
        catalog.extract_game(
            snapshot / ROM_NAME, snapshot / DOCUMENT, custom_profile=_profile(snapshot), resource="resource-bundle"
        )

    return export


def revisions(root: Path) -> dict[str, str]:
    profile = json.loads((root / "config/game_profile.json").read_text(encoding="utf-8"))
    return {item["id"]: item["sha256"] for item in profile["revisions"]}


def documents() -> list[str]:
    return [DOCUMENT]


def import_source(source_root: Path, rom: Path, project_root: Path, revision: str, rom_name: str) -> list[str]:
    try:
        source_snapshot.create(
            source_root,
            rom,
            Path(project_root) / SOURCE_DIRECTORY,
            folders=FOLDERS,
            revision=revision,
            rom_name=ROM_NAME,
            cut=_cut(revision),
            export=lambda snapshot: _export(snapshot)(),
        )
        return documents()
    except (source_snapshot.SnapshotError, assets.AssetsError, catalog.AuthoringError, OSError, ValueError) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def refresh_source(source_root: Path, project_root: Path, original: Path) -> list[str] | None:
    """Refresh maintained source, carrying edits over an unchanged resource baseline."""
    snapshot = Path(project_root) / SOURCE_DIRECTORY
    try:
        record = source_snapshot.verify(snapshot)
        if source_snapshot.current(snapshot, source_root, FOLDERS) and preview_data.RELATIVE_PATH in record["files"]:
            return None

        def remake(fresh: Path) -> None:
            source_snapshot.create(
                source_root,
                snapshot / record["rom"],
                fresh,
                folders=FOLDERS,
                revision=record["revision"],
                rom_name=record["rom"],
                cut=_cut(record["revision"]),
                export=lambda root: _export(root)(),
            )

        return source_snapshot.refresh(snapshot, original, documents(), remake, _validate_snapshot)
    except (source_snapshot.SnapshotError, assets.AssetsError, catalog.AuthoringError, OSError, ValueError) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def _validate_actor_configuration_records(records: object) -> None:
    if not isinstance(records, list) or len(records) != 2:
        raise NutsMilkContentError("actor-configurations must contain two records")
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise NutsMilkContentError(f"actor configuration {index + 1} is not a record")
        direction = record.get("direction")
        start_x = record.get("start_x")
        if type(direction) is not int or direction not in (0, 1) or type(start_x) is not int:
            raise NutsMilkContentError(f"actor configuration {index + 1} has an invalid direction or X")
        valid_x = 1 <= start_x <= 240 if direction == 0 else 0 <= start_x <= 239
        if not valid_x:
            movement = "left" if direction == 0 else "right"
            bounds = "1–240" if direction == 0 else "0–239"
            raise NutsMilkContentError(
                f"actor configuration {index + 1} moving {movement} needs an initial X in {bounds} "
                "to avoid 8-bit wrap before the boundary check"
            )


def _validate_actor_configuration_document(document: Path) -> None:
    payload = json.loads(document.read_text(encoding="utf-8"))
    resources = payload.get("resources")
    if not isinstance(resources, list):
        raise NutsMilkContentError("resource bundle has no resource list")
    resource = next(
        (item for item in resources if isinstance(item, dict) and item.get("id") == "actor-configurations"), None
    )
    if resource is None:
        raise NutsMilkContentError("resource bundle has no actor-configurations table")
    _validate_actor_configuration_records(resource.get("records"))


def _validate_snapshot(snapshot: Path) -> dict[str, str]:
    source_snapshot.verify(snapshot)
    preview_data.load(snapshot / preview_data.RELATIVE_PATH)
    doc = snapshot / DOCUMENT
    catalog.validate_game(snapshot / ROM_NAME, doc, custom_profile=_profile(snapshot))
    _validate_actor_configuration_document(doc)
    return {DOCUMENT: hashlib.sha256(doc.read_bytes()).hexdigest()}


def validate(project_root: Path) -> dict[str, str]:
    try:
        return _validate_snapshot(Path(project_root) / SOURCE_DIRECTORY)
    except (source_snapshot.SnapshotError, catalog.AuthoringError, OSError, ValueError) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def build(project_root: Path, **_: object) -> dict[str, object]:
    project = Path(project_root)
    snapshot = project / SOURCE_DIRECTORY
    try:
        record = source_snapshot.verify(snapshot)
        _validate_actor_configuration_document(snapshot / DOCUMENT)
        base = snapshot / "generated/build/source-base.nes"
        base.parent.mkdir(parents=True, exist_ok=True)
        suite = materialize_build_toolchain("nes")
        _ca65_build(
            {"source": "main.asm", "linker_config": "linker.cfg", "object": "build/main.o", "map": "build/main.map"},
            snapshot / "generated",
            base,
            suite,
        )
        output = project / OUTPUT
        report = catalog.build_game(
            base,
            snapshot / DOCUMENT,
            output,
            custom_profile=_profile(snapshot),
            report_path=project / "build/nuts-milk-resource-write.json",
        )
        return {
            "artifact": str(output),
            "size": output.stat().st_size,
            "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "source_sha256": record["rom_sha256"],
            "documents": {DOCUMENT: hashlib.sha256((snapshot / DOCUMENT).read_bytes()).hexdigest()},
            "changed": [
                "graphics",
                "levels",
                "main-palettes",
                "stage-palettes",
                "title-screen",
                "music",
                "actor-motion",
                "actor-configurations",
                "stage-timers",
                "stage-bonus-steps",
            ],
            "assembly": str(base),
            "resource_writer": report,
        }
    except (source_snapshot.SnapshotError, catalog.AuthoringError, OSError, ValueError, RuntimeError) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def original(project: Path) -> Path:
    return Path(project) / SOURCE_DIRECTORY / ROM_NAME
