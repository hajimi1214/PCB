"""Authenticate the registered Raspberry Pi RP2040 placement challenge inputs.

This verifier covers source identity, imported source members, schematic-to-board
declarations, source-derived footprint/outline/hole geometry and KiCad rules.
It deliberately does not certify JLCEDA library bindings or user-specific board
rules, which must remain unknown until separately observed or approved.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import tempfile
from typing import Any, Mapping
import zipfile

from tools.board_challenge import (
    compare_kicad_schematic_to_board,
    extract_kicad_footprint_geometry,
    extract_kicad_schematic_connectivity,
)
from tools.board_mechanics import extract_rp2040_reference_mechanical_geometry
from tools.placement_inputs import read_kicad_design_rules


class PlacementProvenanceError(ValueError):
    """The normalized placement input does not match authenticated RP2040 sources."""


OFFICIAL_ARCHIVE_URL = "https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip"
SOURCE_ARCHIVE_SHA256 = "8fdae5c1d3d8e58f43a45cd604ce9836b1ad4649f11eca4a9bea97eec6c2093a"
COMPAT_ARCHIVE_SHA256 = "a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c"
COMPAT_RECEIPT_SHA256 = "54cae6a97ea8524d3ea3e9c5f8ad2604fc3e835666d659c3b001eca25ab00f70"
COMPAT_ARCHIVE_BYTES = 811073
SOURCE_LICENSE_ID = "case-rp2040-license"
RP2040_PROJECT_ID = "rp2040-minimal-open-source"
SOURCE_PACKAGE_DIRECTORY = (
    "local/board-challenges/sources/rp2040-minimal/package/"
    "RPI-RP2040-MINIMAL_R3-S1_public"
)
COMPAT_ARCHIVE_PATH = "local/board-challenges/sources/rp2040-minimal-pro-global-label-compat-v3.zip"
COMPAT_RECEIPT_PATH = "research/cases/snapshots/rp2040-pro-compatible-kicad-archive-receipt.json"
CONNECTIVITY_RECEIPT_PATH = (
    "local/board-challenges/analysis/"
    "rp2040-placement-v40-source-declaration-comparison-2026-11-29.json"
)
CONNECTIVITY_RECEIPT_SHA256 = "280ae693e204529d0f97cf48dce74e53a875403628e9b7541635818170319a9d"

PROJECT_BASENAME = "RPI-RP2040-MINIMAL_R3-S1"
ZIP_ROOT = "RPI-RP2040-MINIMAL_R3-S1_public"
KICAD_RULES_REFERENCE_ID = "rules-kicad9-board-setup-constraints"
KICAD_RULES_REFERENCE = "https://docs.kicad.org/9.0/en/pcbnew/pcbnew.html#board-setup-constraints"
_BOARD_RULE_PHASE_DISPOSITIONS: dict[str, tuple[str, str, str, str, str]] = {
    "max_error": (
        "geometry_approximation_tolerance", "not_a_design_limit",
        "check parser arc approximation precision", "Arc approximation tolerance, not clearance or feature size.", "reviewed",
    ),
    "min_clearance": (
        "placement_class_floor_and_routing_drc", "modeled_via_netclass_floor",
        "route DRC for track, via, zone, and other copper pairs",
        "Global value is zero. Source netclass floor is 0.15 mm and feeds placement Pad-Pad clearance.", "reviewed",
    ),
    "min_connection": (
        "zero_value_no_additional_layout_predicate", "not_applicable_to_pose",
        "routing DRC for copper connection neck-down width", "Zero adds no positive minimum neck width.", "reviewed",
    ),
    "min_copper_edge_clearance": (
        "placement_hard_predicate_with_route_drc_residual", "modeled_for_pad_copper_and_outline",
        "route DRC for tracks, vias, and zones against board edge",
        "Placement checks source Pad copper envelopes against the source board outline.", "reviewed",
    ),
    "min_groove_width": (
        "unresolved_schema_semantics", "unresolved",
        "identify the constrained groove object and checker", "The zero-valued field semantics were not established by the reviewed manual section.", "unresolved",
    ),
    "min_hole_clearance": (
        "placement_hard_predicate_with_route_drc_residual", "modeled_for_drilled_pads_and_fixed_holes",
        "route DRC for drilled vias and routed copper near holes",
        "Placement checks source drilled Pads and fixed mechanical holes; later route geometry needs DRC.", "reviewed",
    ),
    "min_hole_to_hole": (
        "placement_hard_predicate_with_route_drc_residual", "modeled_for_drilled_pads_and_fixed_holes",
        "route DRC for vias added after placement", "Placement checks source drilled Pads and fixed holes; future via geometry is deferred.", "reviewed",
    ),
    "min_microvia_diameter": (
        "conditional_microvia_routing_drc", "not_applicable_without_via_geometry",
        "if microvias are routed, check stackup and fabrication applicability",
        "Microvia geometry is not present in the placement model.", "reviewed",
    ),
    "min_microvia_drill": (
        "conditional_microvia_routing_drc", "not_applicable_without_via_geometry",
        "if microvias are routed, check stackup and fabrication applicability",
        "Microvia geometry is not present in the placement model.", "reviewed",
    ),
    "min_resolved_spokes": (
        "post_pour_drc", "not_applicable_before_copper_fill",
        "after refill, check thermal spoke count with native DRC",
        "Spoke count depends on filled copper zones and pad connection style.", "reviewed",
    ),
    "min_silk_clearance": (
        "zero_value_no_positive_silkscreen_spacing_floor", "not_a_pose_predicate",
        "manufacturing DRC and separate silkscreen readability review",
        "Zero adds no positive silk-spacing floor; readability and clipping remain separate checks.", "reviewed",
    ),
    "min_text_height": (
        "post_placement_text_drc_and_dfm", "not_applicable_without_text_geometry",
        "before fabrication, check text and silkscreen height", "Text geometry is absent from the component-pose model.", "reviewed",
    ),
    "min_text_thickness": (
        "post_placement_text_drc_and_dfm", "not_applicable_without_text_geometry",
        "before fabrication, check text stroke thickness", "Text geometry is absent from the component-pose model.", "reviewed",
    ),
    "min_through_hole_diameter": (
        "placement_hard_predicate_for_plated_mechanical_drills", "modeled_for_source_plated_through_hole_pads",
        "native DRC for drilled vias and manufacturing drill classes",
        "Placement checks source plated through-hole Pads; NPTH and microvia applicability differ.", "reviewed",
    ),
    "min_track_width": (
        "routing_drc", "not_applicable_without_track_geometry",
        "route DRC for every generated track", "Track width is a routing geometry rule, not a component-pose predicate.", "reviewed",
    ),
    "min_via_annular_width": (
        "conditional_standard_via_routing_drc", "not_applicable_without_via_geometry",
        "if standard vias are routed, check annular ring with DRC and fabrication rules",
        "Via copper geometry is absent from the placement model.", "reviewed",
    ),
    "min_via_diameter": (
        "conditional_standard_via_routing_drc", "not_applicable_without_via_geometry",
        "if standard vias are routed, check diameter with DRC and fabrication rules",
        "Via geometry is absent from the placement model.", "reviewed",
    ),
    "solder_mask_to_copper_clearance": (
        "post_placement_dfm_semantics_unresolved", "unresolved",
        "resolve exact schema meaning and sign convention before DFM sign-off",
        "Placement has no solder-mask geometry and the reviewed manual did not establish this field's precise semantics.", "unresolved",
    ),
    "use_height_for_length_calcs": (
        "routing_length_tuning_configuration", "not_a_pose_predicate",
        "bind actual stackup height before route-length tuning",
        "This setting affects length tuning; target stackup remains unknown.", "reviewed",
    ),
}
ZIP_MEMBERS = {
    f"{ZIP_ROOT}/LICENSE.txt": "b01f852b57e955edeb4001c02fb3a204bd7309a19d8185a6312598f977d656cc",
    f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_pcb": "f6c8e633a567ca884b269dc7ec934bebbce28534d0fdb84623a007840a01a471",
    f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_pro": "0d871e3c2f2c76fd2141c46c03371d295adff3d63da2477bc3840ed9aedfe6d6",
    f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_sch": "b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25",
    f"{ZIP_ROOT}/{PROJECT_BASENAME}.pdf": "f5ba61887e5964b21e8aae50ddc1e69a605a381a78e9c0831d719f65e474710c",
    f"{ZIP_ROOT}/{PROJECT_BASENAME}_BOM.xlsx": "7388ee7e75a497553225aed9d118cdc4a150b8b552f87e86315d116795273287",
}
RP2040_BOARD_SHA256 = ZIP_MEMBERS[f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_pcb"]
RP2040_PROJECT_SHA256 = ZIP_MEMBERS[f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_pro"]
COMPAT_ZIP_MEMBERS = {
    **ZIP_MEMBERS,
    f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_sch": "537498f052fe408972d91ea1a143ed4647452be4d1eea069f1e3feacfe274e66",
}

SOURCE_ROWS = {
    "case-rp2040-pcb": (
        "research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_pcb",
        ZIP_MEMBERS[f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_pcb"],
    ),
    "case-rp2040-schematic": (
        "research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_sch",
        "b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25",
    ),
    "case-rp2040-project": (
        "research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_pro",
        ZIP_MEMBERS[f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_pro"],
    ),
    "case-rp2040-bom": (
        "research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1_BOM.xlsx",
        ZIP_MEMBERS[f"{ZIP_ROOT}/{PROJECT_BASENAME}_BOM.xlsx"],
    ),
    SOURCE_LICENSE_ID: (
        "research/cases/snapshots/rp2040-LICENSE.txt",
        ZIP_MEMBERS[f"{ZIP_ROOT}/LICENSE.txt"],
    ),
    "case-amphenol-10103594-mechanical-drawing": (
        "research/cases/snapshots/amphenol-10103594-0001lf-datasheet-2026-11-28.pdf",
        "e119d95457dcdcda632b90b3be38ee6ec44b97191be37b54b5b56745e4d5611e",
    ),
    "case-rp2040-pro-compatible-kicad-archive": (COMPAT_RECEIPT_PATH, COMPAT_RECEIPT_SHA256),
}


def verify_rp2040_challenge_provenance(
    problem: Mapping[str, Any],
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Verify authenticated source facts embedded in the current RP2040 input.

    The returned status authenticates the registered source artifacts and the
    source-derived fields checked here. It does not authenticate arbitrary
    derived objective weights or any JLCEDA/user-specific rule declaration.
    """
    if not isinstance(problem, Mapping):
        raise PlacementProvenanceError("Placement input must be a JSON object.")
    if problem.get("schema_version") != "pcb-placement-problem/1.6.0":
        raise PlacementProvenanceError("RP2040 source provenance verification requires placement schema 1.6.0.")
    repository_root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    try:
        repository_root = repository_root.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise PlacementProvenanceError("Repository root is unavailable.") from exc

    manifest = _read_json(_root_file(repository_root, "research/cases/sources.json"), "case source manifest")
    if not isinstance(manifest, list):
        raise PlacementProvenanceError("Case source manifest must be an array.")
    rows = _unique_manifest_rows(manifest)
    _verify_registered_sources(repository_root, rows)
    member_hashes = _verify_compatible_archive(repository_root, rows)

    source_paths = {
        source_id: _root_file(repository_root, relative_path)
        for source_id, (relative_path, _sha256) in SOURCE_ROWS.items()
        if source_id not in {"case-rp2040-pro-compatible-kicad-archive"}
    }
    board_path = _root_file(repository_root, _package_path(f"{PROJECT_BASENAME}.kicad_pcb"))
    schematic_path = _root_file(repository_root, SOURCE_ROWS["case-rp2040-schematic"][0])
    project_path = _root_file(repository_root, SOURCE_ROWS["case-rp2040-project"][0])

    _verify_compat_schematic_partition(repository_root, rows, schematic_path)
    schematic = extract_kicad_schematic_connectivity(schematic_path, source_id=SOURCE_ROWS["case-rp2040-schematic"][0])
    board_footprints = extract_kicad_footprint_geometry(board_path, source_id=_package_path(f"{PROJECT_BASENAME}.kicad_pcb"))
    declaration_comparison = compare_kicad_schematic_to_board(schematic, board_footprints)
    if declaration_comparison.get("status") != "pass":
        raise PlacementProvenanceError("Registered source schematic and board declarations do not compare cleanly.")
    _verify_connectivity_receipt(repository_root, problem, declaration_comparison)

    mechanical = extract_rp2040_reference_mechanical_geometry(board_path)
    rules = read_kicad_design_rules(project_path)
    _verify_problem_identity(problem, source_paths)
    _verify_problem_connectivity_and_geometry(problem, schematic, board_footprints)
    _verify_problem_mechanics(problem, mechanical, board_footprints)
    _verify_problem_rules(problem, rules, schematic, board_footprints)
    rule_coverage = _summarize_source_rule_coverage(project_path, problem, rules)

    return {
        "status": "source_provenance_verified",
        "challenge_id": "rp2040-minimal-open-source",
        "input_schema_version": problem.get("schema_version"),
        "source_archive_sha256": SOURCE_ARCHIVE_SHA256,
        "compat_archive_sha256": COMPAT_ARCHIVE_SHA256,
        "compat_receipt_sha256": COMPAT_RECEIPT_SHA256,
        "compat_member_sha256": member_hashes,
        "source_declaration_comparison": {
            "status": "pass",
            "schematic_components": declaration_comparison["counts"]["schematic_components"],
            "physical_pad_instances": declaration_comparison["counts"]["physical_pad_instances"],
        },
        "source_derived_facts": {
            "outline": "matched",
            "fixed_holes": "matched",
            "fixed_hole_component_pad_crosswalk": "matched",
            "fixed_hole_component_poses": "locked_to_source",
            "kicad_rule_values": "matched",
            "footprint_local_geometry_and_pad_nets": "matched",
            "mounting_hole_surface_keepouts": {
                "diameter_mm": 6.0,
                "layers": ["F.Cu", "B.Cu"],
                "disallow_flags": ["tracks", "vias", "pads", "copperpour", "footprints"],
                "placement_enabled": False,
                "enforced_placement_clearance": False,
            },
        },
        "source_rule_coverage": rule_coverage,
        "source_hard_rules_verified": False,
        "user_specific_eda_conditions": "unknown",
        "authenticated_scope": [
            "registered Raspberry Pi source and MIT license snapshots",
            "exact Pro-compatible ZIP receipt and member hashes",
            "source schematic-to-board declaration comparison",
            "source-derived footprint, outline, fixed-hole and KiCad rule values",
        ],
        "not_authenticated": [
            "JLCEDA Device/Footprint/Pin-to-Pad library bindings",
            "JLCEDA native source-library UUID identities",
            "target-project stackup, impedance, copper obstacles, thermal or power-integrity conditions",
            "internal-layer copper clearance from the source mounting-hole zones",
            "unverified connector/enclosure/assembly conditions",
            "derived soft-objective weights and other caller-supplied optimizer preferences",
        ],
    }


def is_rp2040_challenge_input(problem: Mapping[str, Any]) -> bool:
    """Recognize an input that claims the registered RP2040 challenge identity."""
    if not isinstance(problem, Mapping):
        return False
    source = problem.get("source")
    if not isinstance(source, Mapping):
        return False
    return (
        source.get("project_id") == RP2040_PROJECT_ID
        or source.get("board_id") == RP2040_BOARD_SHA256
        or source.get("sha256") == RP2040_PROJECT_SHA256
    )


def _unique_manifest_rows(manifest: list[Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for row in manifest:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        if row["id"] in result:
            raise PlacementProvenanceError(f"Source manifest repeats {row['id']}.")
        result[row["id"]] = row
    return result


def _verify_registered_sources(root: Path, rows: Mapping[str, Mapping[str, Any]]) -> None:
    for source_id, (relative_path, expected_sha) in SOURCE_ROWS.items():
        row = rows.get(source_id)
        if not isinstance(row, Mapping):
            raise PlacementProvenanceError(f"Registered source {source_id} is absent.")
        expected_url = OFFICIAL_ARCHIVE_URL
        if source_id == "case-amphenol-10103594-mechanical-drawing":
            expected_url = "https://www.lcsc.com/datasheet/C428495.pdf"
        if (row.get("local_path") != relative_path or row.get("sha256") != expected_sha
                or row.get("url") != expected_url):
            raise PlacementProvenanceError(f"Registered source identity changed for {source_id}.")
        if source_id in {"case-rp2040-pcb", "case-rp2040-schematic", "case-rp2040-project",
                         "case-rp2040-bom", SOURCE_LICENSE_ID,
                         "case-rp2040-pro-compatible-kicad-archive"}:
            if "mit" not in str(row.get("license_or_terms", "")).casefold():
                raise PlacementProvenanceError(f"Registered MIT terms are missing for {source_id}.")
        snapshot = _root_file(root, relative_path)
        if _sha256_file(snapshot) != expected_sha:
            raise PlacementProvenanceError(f"Registered source snapshot hash differs for {source_id}.")

    license_bytes = _root_file(root, SOURCE_ROWS[SOURCE_LICENSE_ID][0]).read_bytes()
    if b"MIT License" not in license_bytes or b"Copyright (c) 2026 Raspberry Pi Ltd" not in license_bytes:
        raise PlacementProvenanceError("The registered upstream MIT license text is incomplete or changed.")

    package_files = {
        "case-rp2040-pcb": f"{PROJECT_BASENAME}.kicad_pcb",
        "case-rp2040-schematic": f"{PROJECT_BASENAME}.kicad_sch",
        "case-rp2040-project": f"{PROJECT_BASENAME}.kicad_pro",
        "case-rp2040-bom": f"{PROJECT_BASENAME}_BOM.xlsx",
        SOURCE_LICENSE_ID: "LICENSE.txt",
    }
    for source_id, filename in package_files.items():
        snapshot = _root_file(root, SOURCE_ROWS[source_id][0])
        packaged = _root_file(root, _package_path(filename))
        if _sha256_file(snapshot) != _sha256_file(packaged):
            raise PlacementProvenanceError(f"Extracted challenge package differs from registered snapshot {source_id}.")

    original_archive = _root_file(root, "research/cases/snapshots/rp2040-minimal.zip")
    if _sha256_file(original_archive) != SOURCE_ARCHIVE_SHA256:
        raise PlacementProvenanceError("The pinned official Raspberry Pi source ZIP hash differs.")
    _verify_zip_members(original_archive, ZIP_MEMBERS, expected_archive_sha=SOURCE_ARCHIVE_SHA256)


def _verify_compatible_archive(
    root: Path,
    rows: Mapping[str, Mapping[str, Any]],
) -> dict[str, str]:
    receipt_path = _root_file(root, COMPAT_RECEIPT_PATH)
    receipt = _read_json(receipt_path, "Pro-compatible archive receipt")
    expected_receipt = {
        "format": "RP2040 Pro-compatible KiCad archive receipt v1",
        "source_license_id": SOURCE_LICENSE_ID,
        "public_archive_url": OFFICIAL_ARCHIVE_URL,
        "ignored_local_artifact": COMPAT_ARCHIVE_PATH,
        "sha256": COMPAT_ARCHIVE_SHA256,
        "bytes": COMPAT_ARCHIVE_BYTES,
        "file_type": "KiCad",
        "native_output_format": "EPRJ3",
        "cloud_upload": False,
    }
    if any(receipt.get(key) != value for key, value in expected_receipt.items()):
        raise PlacementProvenanceError("Pro-compatible archive receipt does not match the registered import contract.")
    notes = receipt.get("compatibility_notes")
    if not isinstance(notes, list) or not any("global power-symbol connectivity" in str(item) for item in notes):
        raise PlacementProvenanceError("The Pro-compatible schematic transformation is not documented in its receipt.")
    archive_path = _root_file(root, COMPAT_ARCHIVE_PATH)
    if (archive_path.stat().st_size != COMPAT_ARCHIVE_BYTES
            or _sha256_file(archive_path) != COMPAT_ARCHIVE_SHA256):
        raise PlacementProvenanceError("The ignored Pro-compatible ZIP differs from its pinned receipt hash.")
    member_hashes = _verify_zip_members(archive_path, COMPAT_ZIP_MEMBERS, expected_archive_sha=COMPAT_ARCHIVE_SHA256)

    for member, expected_sha in ZIP_MEMBERS.items():
        if member.endswith(".kicad_sch"):
            if member_hashes[member] != COMPAT_ZIP_MEMBERS[member]:
                raise PlacementProvenanceError("The Pro-compatible schematic member bytes are not the registered v3 transform.")
            continue
        if member_hashes[member] != expected_sha:
            raise PlacementProvenanceError(f"Unmodified source ZIP member changed: {member}.")

    compat_row = rows.get("case-rp2040-pro-compatible-kicad-archive")
    if not isinstance(compat_row, Mapping) or compat_row.get("sha256") != _sha256_file(receipt_path):
        raise PlacementProvenanceError("The source manifest does not bind the exact Pro-compatible receipt bytes.")
    return member_hashes


def _verify_zip_members(
    archive_path: Path,
    expected_members: Mapping[str, str],
    *,
    expected_archive_sha: str,
) -> dict[str, str]:
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            items = archive.infolist()
            names = [item.filename for item in items]
            regular_names = [name for name in names if not name.endswith("/")]
            expected_names = set(expected_members)
            if (len(names) != len(set(names)) or set(regular_names) != expected_names
                    or set(names) != expected_names | {f"{ZIP_ROOT}/"}
                    or archive.testzip() is not None):
                raise PlacementProvenanceError("Source ZIP member inventory or CRC differs from the registered package.")
            for item in items:
                if (not item.filename or item.filename.startswith(("/", "\\"))
                        or "\\" in item.filename or ":" in item.filename.split("/")[0]
                        or any(part in {".", ".."} for part in item.filename.rstrip("/").split("/"))
                        or ((item.external_attr >> 16) & 0o170000) == 0o120000
                        or item.flag_bits & 1):
                    raise PlacementProvenanceError("Source ZIP contains an unsafe, linked or encrypted member.")
            hashes = {name: hashlib.sha256(archive.read(name)).hexdigest() for name in sorted(expected_names)}
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        if isinstance(exc, PlacementProvenanceError):
            raise
        raise PlacementProvenanceError("Registered RP2040 ZIP could not be verified.") from exc
    if _sha256_file(archive_path) != expected_archive_sha:
        raise PlacementProvenanceError("ZIP archive hash changed while checking its members.")
    if any(hashes.get(name) != expected_sha for name, expected_sha in expected_members.items()):
        raise PlacementProvenanceError("Source ZIP member hashes differ from the registered member manifest.")
    return hashes


def _verify_compat_schematic_partition(root: Path, rows: Mapping[str, Mapping[str, Any]], original_path: Path) -> None:
    compat_path = _root_file(root, COMPAT_ARCHIVE_PATH)
    member_name = f"{ZIP_ROOT}/{PROJECT_BASENAME}.kicad_sch"
    try:
        with zipfile.ZipFile(compat_path, "r") as archive:
            data = archive.read(member_name)
        with tempfile.TemporaryDirectory(prefix="pcb-rp2040-provenance-") as temp_dir:
            extracted = Path(temp_dir) / f"{PROJECT_BASENAME}.kicad_sch"
            extracted.write_bytes(data)
            original = extract_kicad_schematic_connectivity(original_path)
            compatible = extract_kicad_schematic_connectivity(extracted)
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError) as exc:
        raise PlacementProvenanceError("The compatibility schematic could not be independently parsed.") from exc
    if _net_partition(original) != _net_partition(compatible):
        raise PlacementProvenanceError("Pro-compatible schematic transform changes schematic pin connectivity.")
    if (original.get("component_count") != compatible.get("component_count")
            or original.get("pin_entry_count") != compatible.get("pin_entry_count")):
        raise PlacementProvenanceError("Pro-compatible schematic transform changes component or pin inventory.")


def _net_partition(schematic: Mapping[str, Any]) -> tuple[Any, ...]:
    components = schematic.get("components")
    if not isinstance(components, list):
        raise PlacementProvenanceError("Schematic parser returned no component inventory.")
    pins = []
    for component in components:
        reference = component.get("reference")
        for pin in component.get("pins", []):
            pins.append(((reference, pin.get("number")), pin.get("net_id"), pin.get("no_connect") is True))
    keys = [row[0] for row in pins]
    if len(keys) != len(set(keys)):
        raise PlacementProvenanceError("Schematic source has duplicated logical reference/pin identities.")
    connected_groups: dict[str, list[tuple[str, str]]] = {}
    no_connects = set()
    unconnected = set()
    for key, net_id, no_connect in pins:
        if net_id is not None:
            if not isinstance(net_id, str) or not net_id:
                raise PlacementProvenanceError("Schematic net identity is malformed.")
            connected_groups.setdefault(net_id, []).append(key)
        elif no_connect:
            no_connects.add(key)
        else:
            unconnected.add(key)
    return (
        tuple(sorted(tuple(sorted(group)) for group in connected_groups.values())),
        tuple(sorted(no_connects)),
        tuple(sorted(unconnected)),
    )


def _verify_connectivity_receipt(
    root: Path,
    problem: Mapping[str, Any],
    comparison: Mapping[str, Any],
) -> None:
    connectivity = problem.get("connectivity")
    if not isinstance(connectivity, Mapping) or connectivity.get("verified") is not True:
        raise PlacementProvenanceError("Placement input does not retain verified source declaration status.")
    evidence = connectivity.get("evidence")
    if (not isinstance(evidence, Mapping) or evidence.get("status") != "observed"
            or evidence.get("source_id") != CONNECTIVITY_RECEIPT_PATH
            or evidence.get("sha256") != CONNECTIVITY_RECEIPT_SHA256):
        raise PlacementProvenanceError("Placement connectivity evidence is not bound to the registered comparison receipt.")
    receipt = _read_json(_root_file(root, CONNECTIVITY_RECEIPT_PATH), "source declaration comparison receipt")
    expected = {
        "format": "rp2040-placement-v40-source-declaration-comparison-v1",
        "source_hashes": {
            "schematic": SOURCE_ROWS["case-rp2040-schematic"][1],
            "board": SOURCE_ROWS["case-rp2040-pcb"][1],
            "project": SOURCE_ROWS["case-rp2040-project"][1],
        },
        "status": "pass",
    }
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise PlacementProvenanceError("Source declaration receipt does not bind the current registered artifacts.")
    counts = comparison.get("counts")
    issue_names = (
        "missing_components", "extra_components", "schematic_component_identity_mismatches",
        "footprint_mismatches", "missing_pads", "extra_pads", "net_mismatches",
        "unexplained_no_connects", "unresolved_unconnected_pins", "diagnostics",
    )
    issues = {name: len(comparison.get(name, [])) for name in issue_names}
    if receipt.get("counts") != counts or receipt.get("issue_counts") != issues:
        raise PlacementProvenanceError("Recorded source declaration receipt differs from fresh source comparison.")
    if _sha256_file(_root_file(root, CONNECTIVITY_RECEIPT_PATH)) != CONNECTIVITY_RECEIPT_SHA256:
        raise PlacementProvenanceError("Source declaration receipt hash differs from the normalized input evidence.")


def _verify_problem_identity(
    problem: Mapping[str, Any],
    source_paths: Mapping[str, Path],
) -> None:
    source = problem.get("source")
    if (not isinstance(source, Mapping) or source.get("project_id") != "rp2040-minimal-open-source"
            or source.get("board_id") != SOURCE_ROWS["case-rp2040-pcb"][1]
            or source.get("sha256") != SOURCE_ROWS["case-rp2040-project"][1]):
        raise PlacementProvenanceError("Normalized placement source identity differs from the registered RP2040 project.")
    functional = problem.get("functional_analysis")
    if (not isinstance(functional, Mapping)
            or functional.get("source_schematic_sha256") != SOURCE_ROWS["case-rp2040-schematic"][1]):
        raise PlacementProvenanceError("Normalized functional analysis does not bind the registered schematic hash.")
    for key, source_id in (("source", "case-rp2040-project"),):
        if source.get("sha256") != _sha256_file(source_paths[source_id]):
            raise PlacementProvenanceError(f"Normalized {key} source digest differs from its registered project file.")


def _verify_problem_connectivity_and_geometry(
    problem: Mapping[str, Any],
    schematic: Mapping[str, Any],
    board_footprints: list[Mapping[str, Any]],
) -> None:
    problem_components = problem.get("components")
    geometries = problem.get("geometries")
    nets = problem.get("nets")
    if not isinstance(problem_components, list) or not isinstance(geometries, list) or not isinstance(nets, list):
        raise PlacementProvenanceError("Placement input lacks source-bound component, geometry or net arrays.")
    schematic_by_ref = {row["reference"]: row for row in schematic.get("components", [])}
    board_by_ref = {row["reference"]: row for row in board_footprints}
    components_by_ref = {row.get("reference"): row for row in problem_components if isinstance(row, Mapping)}
    if (len(components_by_ref) != len(problem_components)
            or set(components_by_ref) != set(board_by_ref)
            or set(board_by_ref) != {ref for ref, row in schematic_by_ref.items() if row.get("on_board") is True}):
        raise PlacementProvenanceError("Normalized component inventory differs from the registered schematic and board.")
    geometries_by_id = {row.get("geometry_id"): row for row in geometries if isinstance(row, Mapping)}
    if len(geometries_by_id) != len(geometries):
        raise PlacementProvenanceError("Normalized footprint geometry IDs are missing or duplicated.")

    physical_only_references = set()
    for reference, schematic_component in schematic_by_ref.items():
        footprint = board_by_ref.get(reference)
        if not isinstance(footprint, Mapping) or schematic_component.get("pins"):
            continue
        pads = footprint.get("pads", [])
        if pads and all(pad.get("plated") is False and pad.get("net_name") is None for pad in pads):
            physical_only_references.add(reference)

    expected_endpoints: dict[str, set[tuple[str, str]]] = {}
    for reference, component in components_by_ref.items():
        schematic_component = schematic_by_ref[reference]
        board_component = board_by_ref[reference]
        if (component.get("component_id") != schematic_component.get("schematic_component_id")
                or board_component.get("schematic_component_id") != component.get("component_id")):
            raise PlacementProvenanceError(f"Component {reference} identity differs from source schematic/board.")
        if component.get("physical_only") is not (reference in physical_only_references):
            raise PlacementProvenanceError(f"Component {reference} physical-only classification differs from source facts.")
        classification = component.get("physical_classification_evidence")
        if reference in physical_only_references:
            if (not isinstance(classification, Mapping) or classification.get("status") != "observed"
                    or classification.get("source_id") != CONNECTIVITY_RECEIPT_PATH
                    or classification.get("sha256") != CONNECTIVITY_RECEIPT_SHA256):
                raise PlacementProvenanceError(f"Physical-only classification for {reference} is not bound to source comparison.")
        elif classification is not None:
            raise PlacementProvenanceError(f"Electrical component {reference} is incorrectly marked physical-only.")
        evidence = component.get("evidence")
        if (not isinstance(evidence, Mapping)
                or evidence.get("sha256") != SOURCE_ROWS["case-rp2040-schematic"][1]
                or not _source_path_matches(evidence.get("source_id"), _package_path(f"{PROJECT_BASENAME}.kicad_sch"))):
            raise PlacementProvenanceError(f"Component {reference} evidence is not bound to the registered schematic.")
        geometry = geometries_by_id.get(component.get("geometry_id"))
        if not isinstance(geometry, Mapping):
            raise PlacementProvenanceError(f"Component {reference} has no exact normalized source geometry.")
        _compare_footprint_geometry(
            reference, geometry, board_component, schematic_component,
            reference in physical_only_references, expected_endpoints,
        )

    observed_endpoints = {}
    for row in nets:
        if not isinstance(row, Mapping) or not isinstance(row.get("net_id"), str):
            raise PlacementProvenanceError("Normalized net inventory contains a malformed row.")
        if row["net_id"] in observed_endpoints:
            raise PlacementProvenanceError("Normalized net inventory repeats a net identity.")
        endpoints = row.get("endpoints")
        if not isinstance(endpoints, list) or any(not isinstance(item, list) or len(item) != 2 for item in endpoints):
            raise PlacementProvenanceError("Normalized net endpoint inventory is malformed.")
        observed_endpoints[row["net_id"]] = {tuple(item) for item in endpoints}
        evidence = row.get("evidence")
        if (row.get("status") != "observed" or not isinstance(evidence, Mapping)
                or evidence.get("status") != "observed"
                or evidence.get("sha256") != SOURCE_ROWS["case-rp2040-schematic"][1]
                or not _source_path_matches(evidence.get("source_id"), _package_path(f"{PROJECT_BASENAME}.kicad_sch"))):
            raise PlacementProvenanceError("Normalized connected net is not bound to the registered schematic artifact.")
    if observed_endpoints != expected_endpoints:
        raise PlacementProvenanceError("Normalized schematic-to-physical-pad net endpoints differ from fresh source extraction.")


def _compare_footprint_geometry(
    reference: str,
    geometry: Mapping[str, Any],
    board_component: Mapping[str, Any],
    schematic_component: Mapping[str, Any],
    physical_only: bool,
    expected_endpoints: dict[str, set[tuple[str, str]]],
) -> None:
    geometry_status_matches = geometry.get("status") == board_component.get("geometry_status")
    if geometry.get("status") == "conservative" and board_component.get("courtyard_is_conservative") is True:
        geometry_status_matches = True
    if (_rounded_tree(geometry.get("courtyard")) != _rounded_tree(board_component.get("courtyard_local_mm"))
            or not geometry_status_matches):
        raise PlacementProvenanceError(f"Normalized courtyard for {reference} differs from source footprint geometry.")
    board_sha = SOURCE_ROWS["case-rp2040-pcb"][1]
    source_path = _package_path(f"{PROJECT_BASENAME}.kicad_pcb")
    evidence = geometry.get("evidence")
    if (not isinstance(evidence, Mapping) or evidence.get("status") not in {"observed", "derived"}
            or evidence.get("sha256") != board_sha
            or not _source_path_matches(evidence.get("source_id"), source_path)):
        raise PlacementProvenanceError(f"Normalized courtyard evidence for {reference} is not bound to the registered board.")

    source_pads = board_component.get("pads")
    normalized_pads = geometry.get("pads")
    if not isinstance(source_pads, list) or not isinstance(normalized_pads, list):
        raise PlacementProvenanceError(f"Pad inventory for {reference} is missing.")
    source_by_id = {pad.get("primitive_id"): pad for pad in source_pads if isinstance(pad, Mapping)}
    normalized_by_id = {pad.get("primitive_id"): pad for pad in normalized_pads if isinstance(pad, Mapping)}
    if (len(source_by_id) != len(source_pads) or len(normalized_by_id) != len(normalized_pads)
            or set(source_by_id) != set(normalized_by_id)):
        raise PlacementProvenanceError(f"Physical pad identity inventory for {reference} differs from source.")

    pins_by_number: dict[str, set[str | None]] = {}
    for pin in schematic_component.get("pins", []):
        pins_by_number.setdefault(str(pin.get("number")), set()).add(pin.get("net_id"))
    for pad_id, source_pad in source_by_id.items():
        normalized = normalized_by_id[pad_id]
        number_value = source_pad.get("number")
        number = str(number_value) if number_value not in {None, ""} else None
        if physical_only and number is None and not pins_by_number:
            expected_net = None
        else:
            pin_nets = pins_by_number.get(number or "")
            if not pin_nets or len(pin_nets) != 1:
                raise PlacementProvenanceError(f"Source footprint pad {reference}/{number} has no unique schematic pin mapping.")
            expected_net = next(iter(pin_nets))
        expected = {
            "number": number,
            "shape": source_pad.get("shape"),
            "local_x_mm": source_pad.get("local_x_mm"),
            "local_y_mm": source_pad.get("local_y_mm"),
            "width_mm": source_pad.get("width_mm"),
            "height_mm": source_pad.get("height_mm"),
            "local_rotation_degrees": source_pad.get("local_rotation_degrees"),
            "plated": source_pad.get("plated"),
            "hole_diameter_mm": source_pad.get("hole_diameter_mm"),
            "copper_layers": source_pad.get("layers"),
            "geometry_is_conservative": source_pad.get("geometry_is_conservative"),
            "custom_copper_polygons_local_mm": source_pad.get("custom_copper_polygons_local_mm"),
            "net_id": expected_net,
        }
        for key, expected_value in expected.items():
            if _rounded_tree(normalized.get(key)) != _rounded_tree(expected_value):
                raise PlacementProvenanceError(f"Normalized physical pad {reference}/{number} field {key} differs from source.")
        pad_evidence = normalized.get("evidence")
        if (not isinstance(pad_evidence, Mapping) or pad_evidence.get("status") not in {"observed", "derived"}
                or pad_evidence.get("sha256") != board_sha
                or not _source_path_matches(pad_evidence.get("source_id"), source_path)):
            raise PlacementProvenanceError(f"Normalized physical pad {reference}/{number} evidence is not source-bound.")
        if expected_net is not None:
            expected_endpoints.setdefault(expected_net, set()).add((
                str(board_component.get("schematic_component_id")), str(pad_id)
            ))


def _verify_problem_mechanics(
    problem: Mapping[str, Any],
    mechanical: Mapping[str, Any],
    board_footprints: list[Mapping[str, Any]],
) -> None:
    source = problem.get("source")
    outline_evidence = problem.get("outline_evidence")
    if not isinstance(source, Mapping) or not isinstance(outline_evidence, Mapping):
        raise PlacementProvenanceError("Placement input does not identify its source board outline.")
    board_sha = SOURCE_ROWS["case-rp2040-pcb"][1]
    board_path = _package_path(f"{PROJECT_BASENAME}.kicad_pcb")
    if (source.get("board_id") != board_sha
            or outline_evidence.get("sha256") != board_sha
            or outline_evidence.get("status") != "observed"
            or outline_evidence.get("locator") != "KiCad Edge.Cuts outline"
            or not _source_path_matches(outline_evidence.get("source_id"), board_path)):
        raise PlacementProvenanceError("Placement outline evidence differs from the registered source board.")
    if _rounded_tree(problem.get("board_outline_mm")) != _rounded_tree(mechanical["board_outline"]["sampled_polygon_mm"]):
        raise PlacementProvenanceError("Normalized board outline differs from source Edge.Cuts extraction.")
    constraints = problem.get("constraints")
    holes = mechanical.get("mounting_holes")
    input_holes = constraints.get("fixed_mechanical_holes") if isinstance(constraints, Mapping) else None
    if not isinstance(holes, list) or not isinstance(input_holes, list) or len(holes) != 4 or len(input_holes) != 4:
        raise PlacementProvenanceError("The fixed RP2040 mounting-hole inventory is incomplete.")
    normalized_components = problem.get("components")
    normalized_geometries = problem.get("geometries")
    if not isinstance(normalized_components, list) or not isinstance(normalized_geometries, list):
        raise PlacementProvenanceError("Mounting-hole bindings require normalized component and geometry arrays.")
    component_by_reference = {
        row.get("reference"): row for row in normalized_components if isinstance(row, Mapping)
    }
    board_by_reference = {
        row.get("reference"): row for row in board_footprints if isinstance(row, Mapping)
    }
    geometry_by_id = {
        row.get("geometry_id"): row for row in normalized_geometries if isinstance(row, Mapping)
    }
    if (len(component_by_reference) != len(normalized_components)
            or len(board_by_reference) != len(board_footprints)
            or len(geometry_by_id) != len(normalized_geometries)):
        raise PlacementProvenanceError("Mounting-hole component or geometry identities are duplicated.")

    expected_rows = []
    bound_components = set()
    bound_pads = set()
    for index, source_hole in enumerate(holes, start=1):
        reference = f"MH{index}"
        component = component_by_reference.get(reference)
        board_component = board_by_reference.get(reference)
        if not isinstance(component, Mapping) or not isinstance(board_component, Mapping):
            raise PlacementProvenanceError(f"Source mounting hole {reference} has no exact normalized component mapping.")
        component_id = board_component.get("schematic_component_id")
        if component.get("component_id") != component_id or component.get("physical_only") is not True:
            raise PlacementProvenanceError(f"Source mounting hole {reference} component identity or physical-only classification differs.")
        source_pads = board_component.get("pads")
        if not isinstance(source_pads, list):
            raise PlacementProvenanceError(f"Source mounting hole {reference} has no physical Pad inventory.")
        npth_pads = [
            pad for pad in source_pads
            if isinstance(pad, Mapping)
            and pad.get("plated") is False
            and pad.get("hole_diameter_mm") is not None
        ]
        if len(npth_pads) != 1:
            raise PlacementProvenanceError(f"Source mounting hole {reference} must have exactly one NPTH Pad.")
        source_pad = npth_pads[0]
        pad_primitive_id = source_pad.get("primitive_id")
        if (source_pad.get("number") not in {None, ""}
                or not _numeric_equal(source_pad.get("local_x_mm"), 0)
                or not _numeric_equal(source_pad.get("local_y_mm"), 0)
                or not _numeric_equal(source_pad.get("hole_diameter_mm"), source_hole["finished_hole_diameter_mm"])):
            raise PlacementProvenanceError(f"Source mounting hole {reference} NPTH Pad is not centered or does not match its drill.")
        geometry = geometry_by_id.get(component.get("geometry_id"))
        geometry_pads = geometry.get("pads") if isinstance(geometry, Mapping) else None
        normalized_pad_ids = {
            pad.get("primitive_id") for pad in geometry_pads if isinstance(pad, Mapping)
        } if isinstance(geometry_pads, list) else set()
        if not isinstance(pad_primitive_id, str) or pad_primitive_id not in normalized_pad_ids:
            raise PlacementProvenanceError(f"Source mounting hole {reference} Pad identity is absent from its normalized footprint.")

        source_rotation = source_hole.get("rotation_degrees")
        source_layer = source_hole.get("layer")
        source_side = "top" if source_layer == "F.Cu" else "bottom" if source_layer == "B.Cu" else None
        fixed_pose = component.get("fixed_pose")
        if (source_side is None or component.get("locked") is not True
                or component.get("side") != source_side
                or not isinstance(fixed_pose, Mapping)
                or not _numeric_equal(fixed_pose.get("x_mm"), source_hole["center_mm"][0])
                or not _numeric_equal(fixed_pose.get("y_mm"), source_hole["center_mm"][1])
                or fixed_pose.get("rotation") != source_rotation
                or fixed_pose.get("side") != source_side):
            raise PlacementProvenanceError(f"Source mounting hole {reference} component pose is not locked to its observed source pose.")

        binding = (component_id, pad_primitive_id)
        if component_id in bound_components or binding in bound_pads:
            raise PlacementProvenanceError("Source mounting-hole component/Pad crosswalk contains a duplicate mapping.")
        bound_components.add(component_id)
        bound_pads.add(binding)
        expected_rows.append({
            "hole_id": f"mounting-hole-{index}",
            "center_mm": source_hole["center_mm"],
            "drill_diameter_mm": source_hole["finished_hole_diameter_mm"],
            "source_rotation_degrees": source_rotation,
            "source_layer": source_layer,
            "component_id": component_id,
            "pad_primitive_id": pad_primitive_id,
            "surface_copper_keepout_diameter_mm": source_hole["surface_copper_keepout_diameter_mm"],
            "surface_copper_keepout_layers": source_hole["surface_copper_keepout_layers"],
            "surface_copper_keepout_disallow": source_hole["surface_copper_keepout_disallow"],
            "surface_copper_keepout_placement_enabled": source_hole["surface_copper_keepout_placement_enabled"],
            "evidence": {
                "status": "observed",
                "source_id": "kicad-mechanical-geometry-source",
                "locator": f"RP2040 source MH{index} NPTH and outer-copper keepout",
                "sha256": board_sha,
            },
        })
    if _rounded_tree(input_holes) != _rounded_tree(expected_rows):
        raise PlacementProvenanceError("Normalized fixed mounting holes differ from source MH1-MH4 extraction.")


def _verify_problem_rules(
    problem: Mapping[str, Any],
    rules: Mapping[str, Any],
    schematic: Mapping[str, Any],
    board_footprints: list[Mapping[str, Any]],
) -> None:
    constraints = problem.get("constraints")
    hard_rules = problem.get("hard_rules")
    if not isinstance(constraints, Mapping) or not isinstance(hard_rules, Mapping):
        raise PlacementProvenanceError("Placement input lacks source rule fields.")
    evidence = hard_rules.get("evidence")
    project_path = _package_path(f"{PROJECT_BASENAME}.kicad_pro")
    project_sha = SOURCE_ROWS["case-rp2040-project"][1]
    if (hard_rules.get("verified") is not False
            or not isinstance(evidence, Mapping)
            or evidence.get("status") != "observed"
            or evidence.get("sha256") != project_sha
            or not _source_path_matches(evidence.get("source_id"), project_path)):
        raise PlacementProvenanceError("Source KiCad rules are missing, misbound, or over-claimed as globally verified.")

    rule_values = {
        "minimum_copper_edge_clearance_mm": rules.get("minimum_copper_edge_clearance_mm"),
        "minimum_hole_gap_mm": rules.get("minimum_hole_gap_mm"),
        "minimum_hole_copper_clearance_mm": rules.get("minimum_hole_clearance_mm"),
        "minimum_through_hole_diameter_mm": rules.get("minimum_through_hole_diameter_mm"),
        "minimum_different_net_pad_clearance_mm": rules.get("minimum_netclass_clearance_mm"),
    }
    for key, expected in rule_values.items():
        if key == "minimum_through_hole_diameter_mm" and constraints.get(key) is None:
            # Historical 1.6 inputs predate this mapped predicate. They remain
            # globally blocked and report the source value as not mapped.
            continue
        if expected is None or not _numeric_equal(constraints.get(key), expected):
            raise PlacementProvenanceError(f"Normalized rule {key} differs from registered KiCad project settings.")

    unknown = constraints.get("unknown_hard_constraints")
    unknown_text = " ".join(item.casefold() for item in unknown if isinstance(item, str)) if isinstance(unknown, list) else ""
    internal_keepout_unknown = (
        "The source two-layer design does not establish mounting-hole copper keepouts on internal layers of the four-layer target."
    )
    if (not isinstance(unknown, list) or len(unknown) < 2
            or not all(isinstance(item, str) and item.strip() for item in unknown)
            or "connector" not in unknown_text or "thermal" not in unknown_text
            or "power" not in unknown_text or "target board" not in unknown_text
            or internal_keepout_unknown not in unknown):
        raise PlacementProvenanceError("User-specific EDA and assembly conditions must remain explicitly unknown.")
    usb_classes = [row for row in rules.get("net_classes", []) if row.get("name") == "USB_DIFF_90"]
    pairs = constraints.get("differential_pairs")
    if len(usb_classes) != 1 or not isinstance(pairs, list):
        raise PlacementProvenanceError("USB differential-pair source class is absent or ambiguous.")
    usb_rule = usb_classes[0]
    matching_pairs = [row for row in pairs if isinstance(row, Mapping) and row.get("netclass_name") == "USB_DIFF_90"]
    if len(matching_pairs) != 1:
        raise PlacementProvenanceError("Normalized USB pair does not match one exact source rule class.")
    pair = matching_pairs[0]
    pair_evidence = pair.get("rule_evidence")
    pairing_evidence = pair.get("pairing_evidence")
    schematic_path = _package_path(f"{PROJECT_BASENAME}.kicad_sch")
    named_net_ids: dict[str, set[str]] = {}
    for component in schematic.get("components", []):
        for pin in component.get("pins", []):
            net_id = pin.get("net_id")
            if not isinstance(net_id, str):
                continue
            for name in pin.get("net_names", []):
                if isinstance(name, str) and name:
                    named_net_ids.setdefault(name.lstrip("/"), set()).add(net_id)
    expected_positive = named_net_ids.get("USB_D+", set())
    expected_negative = named_net_ids.get("USB_D-", set())
    if (not _numeric_equal(pair.get("trace_width_mm"), usb_rule.get("diff_pair_width_mm"))
            or not _numeric_equal(pair.get("trace_gap_mm"), usb_rule.get("diff_pair_gap_mm"))
            or len(expected_positive) != 1 or len(expected_negative) != 1
            or pair.get("positive_net_id") != next(iter(expected_positive), None)
            or pair.get("negative_net_id") != next(iter(expected_negative), None)
            or pair.get("positive_net_id") == pair.get("negative_net_id")
            or pair.get("status") != "derived"
            or not isinstance(pairing_evidence, Mapping)
            or pairing_evidence.get("status") != "derived"
            or pairing_evidence.get("sha256") != SOURCE_ROWS["case-rp2040-schematic"][1]
            or not _source_path_matches(pairing_evidence.get("source_id"), schematic_path)
            or not isinstance(pair_evidence, Mapping)
            or pair_evidence.get("sha256") != project_sha
            or not _source_path_matches(pair_evidence.get("source_id"), project_path)):
        raise PlacementProvenanceError("Normalized USB pair width/gap differs from its registered KiCad rule source.")

    _verify_amphenol_edge_anchor(problem, schematic, board_footprints)


def _annotate_source_rule_phase(row: dict[str, Any], name: str) -> None:
    disposition = _BOARD_RULE_PHASE_DISPOSITIONS.get(name, (
        "unclassified_source_rule_pending_review",
        "unresolved",
        "review source semantics and assign a phase-specific check",
        "No reviewed disposition exists for this source field.",
        "unresolved",
    ))
    row.update({
        "source_locator": f"board.design_settings.rules.{name}",
        "source_project_id": "case-rp2040-project",
        "phase_disposition": disposition[0],
        "placement_predicate_status": disposition[1],
        "deferred_gate": disposition[2],
        "rationale": disposition[3],
        "semantic_status": disposition[4],
        "semantics_reference": {
            "source_id": KICAD_RULES_REFERENCE_ID,
            "url": KICAD_RULES_REFERENCE,
            "locator": "KiCad 9 Reference Manual, Board Setup constraints",
        },
    })


def _summarize_source_rule_coverage(
    project_path: Path,
    problem: Mapping[str, Any],
    parsed_rules: Mapping[str, Any],
) -> dict[str, Any]:
    project = _read_json(project_path, "registered KiCad project")
    board = project.get("board") if isinstance(project, Mapping) else None
    design_settings = board.get("design_settings") if isinstance(board, Mapping) else None
    source_rules = design_settings.get("rules") if isinstance(design_settings, Mapping) else None
    net_settings = project.get("net_settings") if isinstance(project, Mapping) else None
    source_classes = net_settings.get("classes") if isinstance(net_settings, Mapping) else None
    source_patterns = net_settings.get("netclass_patterns") if isinstance(net_settings, Mapping) else None
    if (not isinstance(source_rules, Mapping) or not isinstance(source_classes, list)
            or not isinstance(source_patterns, list)):
        raise PlacementProvenanceError("Registered KiCad rule coverage inventory is malformed.")

    constraints = problem.get("constraints")
    if not isinstance(constraints, Mapping):
        raise PlacementProvenanceError("Placement input lacks normalized rule constraints.")
    modeled_fields = {
        "min_copper_edge_clearance": "minimum_copper_edge_clearance_mm",
        "min_hole_clearance": "minimum_hole_copper_clearance_mm",
        "min_hole_to_hole": "minimum_hole_gap_mm",
        "min_through_hole_diameter": "minimum_through_hole_diameter_mm",
    }
    rule_rows = []
    for name, value in sorted(source_rules.items()):
        if name in modeled_fields:
            input_field = modeled_fields[name]
            normalized_value = constraints.get(input_field)
            mapped = _numeric_equal(value, normalized_value)
            if name == "min_through_hole_diameter" and normalized_value is None:
                rule_rows.append({
                    "name": name,
                    "source_value": value,
                    "placement_input_field": input_field,
                    "normalized_value": None,
                    "coverage_status": "source_value_observed_not_mapped_to_placement_predicate",
                    "predicate_scope": None,
                })
                _annotate_source_rule_phase(rule_rows[-1], name)
                continue
            rule_rows.append({
                "name": name,
                "source_value": value,
                "placement_input_field": input_field,
                "normalized_value": normalized_value,
                "coverage_status": "modeled_source_value_matches" if mapped else "normalized_value_mismatch",
                "predicate_scope": {
                    "min_copper_edge_clearance": "source component-pad copper envelope to board outline",
                    "min_hole_clearance": "source-observed drilled-hole to component-pad copper",
                    "min_hole_to_hole": "source-observed drilled-hole pair clearance",
                    "min_through_hole_diameter": "source plated through-hole drill diameter",
                }[name],
            })
        else:
            rule_rows.append({
                "name": name,
                "source_value": value,
                "placement_input_field": None,
                "normalized_value": None,
                "coverage_status": "source_value_observed_not_mapped_to_placement_predicate",
                "predicate_scope": None,
            })

        _annotate_source_rule_phase(rule_rows[-1], name)

    class_rows = []
    for row in source_classes:
        if not isinstance(row, Mapping) or not isinstance(row.get("name"), str):
            raise PlacementProvenanceError("Registered KiCad net class inventory is malformed.")
        class_rows.append({
            "name": row["name"],
            "clearance_mm": row.get("clearance"),
            "track_width_mm": row.get("track_width"),
            "diff_pair_width_mm": row.get("diff_pair_width"),
            "diff_pair_gap_mm": row.get("diff_pair_gap"),
        })
    usb_patterns = [
        row for row in source_patterns
        if isinstance(row, Mapping) and row.get("netclass") == "USB_DIFF_90"
    ]
    class_clearances = [
        row.get("clearance") for row in source_classes
        if isinstance(row, Mapping)
        and type(row.get("clearance")) in {int, float}
        and math.isfinite(row.get("clearance"))
    ]
    normalized_clearance = constraints.get("minimum_different_net_pad_clearance_mm")
    minimum_class_clearance = min(class_clearances) if class_clearances else None
    netclass_clearance_matches = _numeric_equal(normalized_clearance, minimum_class_clearance)
    minimum_clearance_row = next(
        (row for row in rule_rows if row["name"] == "min_clearance"), None
    )
    if minimum_clearance_row is not None and not netclass_clearance_matches:
        minimum_clearance_row["placement_predicate_status"] = "netclass_clearance_floor_mismatch"
        minimum_clearance_row["semantic_status"] = "unresolved"

    phase_counts: dict[str, int] = {}
    for row in rule_rows:
        phase = row["phase_disposition"]
        phase_counts[phase] = phase_counts.get(phase, 0) + 1
    dispositioned_count = sum(row["semantic_status"] == "reviewed" for row in rule_rows)
    unresolved_disposition_count = len(rule_rows) - dispositioned_count

    return {
        "status": "partial",
        "source_sha256": parsed_rules.get("source_sha256"),
        "source_values_authenticated": True,
        "board_rule_count": len(rule_rows),
        "board_rules_modeled_in_placement": sum(
            row["coverage_status"] == "modeled_source_value_matches" for row in rule_rows
        ),
        "board_rules_observed_but_not_mapped": sum(
            row["coverage_status"] == "source_value_observed_not_mapped_to_placement_predicate"
            for row in rule_rows
        ),
        "board_rules_phase_dispositioned": dispositioned_count,
        "board_rules_phase_disposition_unresolved": unresolved_disposition_count,
        "board_rules_by_phase_disposition": phase_counts,
        "board_rules": rule_rows,
        "net_class_count": len(class_rows),
        "net_classes": class_rows,
        "netclass_pattern_count": len(source_patterns),
        "usb_diff_netclass_pattern_count": len(usb_patterns),
        "usb_diff_patterns": [
            {"netclass": row.get("netclass"), "pattern": row.get("pattern")}
            for row in usb_patterns
        ],
        "netclass_clearance_floor": {
            "minimum_source_clearance_mm": minimum_class_clearance,
            "placement_input_field": "minimum_different_net_pad_clearance_mm",
            "normalized_value_mm": normalized_clearance,
            "coverage_status": "modeled_as_global_class_floor" if netclass_clearance_matches
                else "normalized_value_mismatch",
            "limitation": "The placement input uses the most conservative class clearance floor. It does not model all KiCad selector or router predicates.",
        },
        "target_applicability": "unknown",
        "limitation": "Source values and phase dispositions are recorded separately from placement-predicate coverage. Unresolved field semantics, a four-layer target, board-order rules, and predicates outside placement remain unsigned.",
    }


def _verify_amphenol_edge_anchor(
    problem: Mapping[str, Any],
    schematic: Mapping[str, Any],
    board_footprints: list[Mapping[str, Any]],
) -> None:
    constraints = problem.get("constraints")
    anchors = constraints.get("edge_anchors") if isinstance(constraints, Mapping) else None
    if not isinstance(anchors, list):
        raise PlacementProvenanceError("Placement input lacks source-derived PCB-edge anchors.")
    matching = [row for row in anchors if isinstance(row, Mapping) and row.get("anchor_id") == "board-edge:J1:0"]
    if len(matching) != 1:
        raise PlacementProvenanceError("The exact J1 PCB-END source anchor is absent or ambiguous.")
    anchor = matching[0]
    schematic_components = {
        row.get("reference"): row for row in schematic.get("components", []) if isinstance(row, Mapping)
    }
    board_components = {row.get("reference"): row for row in board_footprints if isinstance(row, Mapping)}
    component = schematic_components.get("J1")
    board = board_components.get("J1")
    source_datums = board.get("board_edge_datums") if isinstance(board, Mapping) else None
    if (not isinstance(component, Mapping) or not isinstance(board, Mapping)
            or component.get("value") != "10103594-0001LF"
            or not isinstance(source_datums, list)):
        raise PlacementProvenanceError("J1 source BOM value or local PCB-edge datum is unavailable.")
    datums = [row for row in source_datums if isinstance(row, Mapping) and row.get("name") == "PCB Edge"]
    if len(datums) != 1:
        raise PlacementProvenanceError("J1 source footprint must contain exactly one PCB Edge datum.")
    datum = datums[0]
    expected_support = [
        {
            "status": "observed",
            "source_id": "case-rp2040-bom",
            "locator": "BOM row for J1, Manufacturer-PN",
            "sha256": SOURCE_ROWS["case-rp2040-bom"][1],
        },
        {
            "status": "observed",
            "source_id": "case-amphenol-10103594-mechanical-drawing",
            "locator": "Product number 10103594-0001LF, PCB END datum, recommended PCB pattern tolerance ±0.05 mm",
            "sha256": SOURCE_ROWS["case-amphenol-10103594-mechanical-drawing"][1],
        },
    ]
    evidence = anchor.get("evidence")
    if (anchor.get("component_id") != component.get("schematic_component_id")
            or anchor.get("status") != "derived" or anchor.get("hard") is not True
            or anchor.get("edge") != "outline"
            or not _numeric_equal(anchor.get("max_distance_mm"), 0.05)
            or anchor.get("manufacturer_part_number") != "10103594-0001LF"
            or anchor.get("schematic_value") != component.get("value")
            or _rounded_tree(anchor.get("local_segment_mm")) != _rounded_tree(datum.get("local_segment_mm"))
            or not isinstance(evidence, Mapping) or evidence.get("status") != "observed"
            or evidence.get("sha256") != SOURCE_ROWS["case-rp2040-pcb"][1]
            or not _source_path_matches(evidence.get("source_id"), _package_path(f"{PROJECT_BASENAME}.kicad_pcb"))
            or evidence.get("locator") != datum.get("evidence", {}).get("locator")
            or _rounded_tree(anchor.get("supporting_evidence")) != _rounded_tree(expected_support)):
        raise PlacementProvenanceError("J1 PCB-END anchor differs from exact source footprint/BOM/drawing evidence.")


def _package_path(filename: str) -> str:
    return f"{SOURCE_PACKAGE_DIRECTORY}/{filename}"


def _source_path_matches(value: Any, expected_relative_path: str) -> bool:
    if not isinstance(value, str) or not value:
        return False
    normalized = value.replace("\\", "/").rstrip("/")
    if normalized == expected_relative_path:
        return True
    return normalized.endswith("/" + expected_relative_path)


def _root_file(root: Path, relative_path: str) -> Path:
    candidate = root / Path(relative_path)
    current = candidate
    while True:
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            raise PlacementProvenanceError(f"Registered source path traverses a link: {relative_path}.")
        if current == root or current.parent == current:
            break
        current = current.parent
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise PlacementProvenanceError(f"Registered source file is unavailable: {relative_path}.") from exc
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise PlacementProvenanceError(f"Registered source path escapes the repository or is not a file: {relative_path}.")
    return resolved


def _read_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PlacementProvenanceError(f"{label} is unavailable or malformed.") from exc


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            hasher.update(block)
    return hasher.hexdigest()


def _rounded_tree(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if type(value) in {int, float}:
        if not math.isfinite(value):
            return value
        return round(float(value), 10)
    if isinstance(value, list):
        return [_rounded_tree(item) for item in value]
    if isinstance(value, tuple):
        return [_rounded_tree(item) for item in value]
    if isinstance(value, Mapping):
        return {key: _rounded_tree(item) for key, item in value.items()}
    return value


def _numeric_equal(actual: Any, expected: Any) -> bool:
    return (type(actual) in {int, float} and not isinstance(actual, bool)
            and type(expected) in {int, float} and not isinstance(expected, bool)
            and math.isfinite(actual) and math.isfinite(expected)
            and math.isclose(float(actual), float(expected), rel_tol=0.0, abs_tol=1e-12))
