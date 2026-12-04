"""EDA-independent PCB intermediate representation and provenance primitives."""
from __future__ import annotations

from dataclasses import MISSING, dataclass, fields, is_dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
import hashlib
import json
import types
from collections import abc as collections_abc
from typing import Any, Mapping, Protocol, Sequence, Union, get_args, get_origin, get_type_hints


IR_SCHEMA_VERSION = "1.0.0"


class EvidenceStatus(str, Enum):
    OBSERVED = "observed"
    DERIVED = "derived"
    CANDIDATE = "candidate"
    UNKNOWN = "unknown"
    CONFLICT = "conflict"
    UNSUPPORTED = "unsupported"


class DiagnosticLevel(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ValidationStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    PARTIAL = "partial"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class EvidenceRef:
    artifact_sha256: str
    artifact_name: str | None = None
    archive_member: str | None = None
    line: int | None = None
    document_type: str | None = None
    document_uuid: str | None = None
    record_type: str | None = None
    record_id: str | None = None
    ticket: int | float | None = None
    locator: str | None = None


@dataclass(frozen=True)
class Diagnostic:
    level: DiagnosticLevel
    code: str
    message: str
    evidence: tuple[EvidenceRef, ...] = ()
    entity_type: str | None = None
    entity_id: str | None = None


_UNIT_FACTORS: dict[str, tuple[str, Decimal]] = {
    "mm": ("length", Decimal("1")),
    "mil": ("length", Decimal("0.0254")),
    "10mil": ("length", Decimal("0.254")),
    "um": ("length", Decimal("0.001")),
    "inch": ("length", Decimal("25.4")),
    "ohm": ("resistance", Decimal("1")),
    "kohm": ("resistance", Decimal("1000")),
    "A": ("current", Decimal("1")),
    "mA": ("current", Decimal("0.001")),
    "V": ("voltage", Decimal("1")),
    "mV": ("voltage", Decimal("0.001")),
    "C": ("temperature", Decimal("1")),
    "oz": ("copper_weight", Decimal("1")),
    "count": ("count", Decimal("1")),
    "ratio": ("dimensionless", Decimal("1")),
    "degree": ("angle", Decimal("1")),
}


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str

    @classmethod
    def create(cls, value: int | float | str | Decimal, unit: str) -> "Quantity":
        if unit not in _UNIT_FACTORS:
            raise ValueError(f"Unsupported unit {unit!r}.")
        try:
            number = value if isinstance(value, Decimal) else Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError("Quantity value must be a finite decimal number.") from exc
        if not number.is_finite():
            raise ValueError("Quantity value must be finite.")
        return cls(number, unit)

    @property
    def dimension(self) -> str:
        return _UNIT_FACTORS[self.unit][0]

    def to(self, unit: str) -> "Quantity":
        if unit not in _UNIT_FACTORS or _UNIT_FACTORS[unit][0] != self.dimension:
            raise ValueError(f"Cannot convert {self.unit!r} to {unit!r}.")
        source_factor = _UNIT_FACTORS[self.unit][1]
        target_factor = _UNIT_FACTORS[unit][1]
        return Quantity(self.value * source_factor / target_factor, unit)


@dataclass(frozen=True)
class Coordinate2D:
    x: Quantity
    y: Quantity
    frame_id: str
    status: EvidenceStatus = EvidenceStatus.OBSERVED

    def __post_init__(self) -> None:
        if self.x.dimension != "length" or self.y.dimension != "length":
            raise ValueError("Coordinate axes must use length units.")
        if self.x.dimension != self.y.dimension:
            raise ValueError("Coordinate axes must use compatible units.")

    def in_unit(self, unit: str) -> "Coordinate2D":
        return Coordinate2D(self.x.to(unit), self.y.to(unit), self.frame_id, self.status)


@dataclass(frozen=True)
class Pose2D:
    origin: Coordinate2D
    rotation_degrees: Decimal | None
    side: str | None
    mirror_x: bool | None
    status: EvidenceStatus
    source_rotation: Decimal | None = None
    source_angle_convention: str | None = None


@dataclass(frozen=True)
class NativeRecord:
    record_type: str
    record_id: str | None
    ticket: int | float | None
    body: Any
    evidence: EvidenceRef
    payload_present: bool = True


@dataclass(frozen=True)
class NativeDocument:
    document_type: str
    document_uuid: str | None
    header: Mapping[str, Any]
    metadata: Mapping[str, Any] | None
    records: tuple[NativeRecord, ...]
    tombstones: tuple[NativeRecord, ...]
    evidence: EvidenceRef


@dataclass(frozen=True)
class SchematicPin:
    id: str
    component_id: str
    reference: str | None
    part_id: str
    number: str | None
    name: str | None
    electrical_type: str | None
    local_position: Coordinate2D | None
    page_position: Coordinate2D | None
    local_rotation_degrees: Decimal | None
    connection_status: EvidenceStatus
    evidence: EvidenceRef
    explicit_no_connect: bool = False
    no_connect_evidence: EvidenceRef | None = None


@dataclass(frozen=True)
class SchematicComponent:
    id: str
    reference: str | None
    device_uuid: str | None
    symbol_uuid: str | None
    part_id: str | None
    pose: Pose2D | None
    attributes: Mapping[str, Any]
    kind: str
    evidence: EvidenceRef


@dataclass(frozen=True)
class WireSegment:
    id: str
    group_id: str
    start: Coordinate2D
    end: Coordinate2D
    evidence: EvidenceRef


@dataclass(frozen=True)
class SchematicEndpoint:
    component_id: str
    reference: str | None
    pin_id: str
    pin_number: str | None
    label: str | None
    status: EvidenceStatus
    evidence: EvidenceRef


@dataclass(frozen=True)
class SchematicNet:
    id: str
    name: str | None
    aliases: tuple[str, ...]
    endpoints: tuple[SchematicEndpoint, ...]
    status: EvidenceStatus
    evidence: tuple[EvidenceRef, ...]


@dataclass(frozen=True)
class SchematicPage:
    uuid: str
    title: str | None
    components: tuple[SchematicComponent, ...]
    pins: tuple[SchematicPin, ...]
    wire_segments: tuple[WireSegment, ...]
    nets: tuple[SchematicNet, ...]
    native_record_counts: Mapping[str, int]
    evidence: EvidenceRef


@dataclass(frozen=True)
class Schematic:
    uuid: str
    title: str | None
    board_uuid: str | None
    pages: tuple[SchematicPage, ...]
    nets: tuple[SchematicNet, ...]
    evidence: EvidenceRef


@dataclass(frozen=True)
class PcbComponent:
    id: str
    reference: str | None
    device_uuid: str | None
    footprint_uuid: str | None
    pose: Pose2D | None
    locked: bool | None
    attributes: Mapping[str, Any]
    evidence: EvidenceRef


@dataclass(frozen=True)
class PhysicalPad:
    id: str
    pcb_component_id: str
    reference: str | None
    logical_number: str | None
    net_name: str | None
    footprint_pad_id: str | None
    local_position: Coordinate2D | None
    native_geometry: Mapping[str, Any]
    evidence: EvidenceRef


@dataclass(frozen=True)
class PinPadBinding:
    schematic_id: str
    board_uuid: str
    reference: str
    pin_id: str
    pin_number: str
    physical_pad_id: str
    pad_number: str
    method: str
    status: EvidenceStatus
    evidence: tuple[EvidenceRef, ...]


@dataclass(frozen=True)
class PcbNet:
    id: str
    name: str
    attributes: Mapping[str, Any]
    evidence: EvidenceRef


@dataclass(frozen=True)
class BoardLayer:
    id: int | str | None
    name: str | None
    native_type: str | None
    enabled: bool | None
    is_copper: bool
    evidence: EvidenceRef


@dataclass(frozen=True)
class GeometryPrimitive:
    id: str | None
    kind: str
    layer_id: int | str | None
    net_name: str | None
    geometry: Mapping[str, Any]
    evidence: EvidenceRef
    semantic_status: EvidenceStatus


@dataclass(frozen=True)
class NativeRuleRecord:
    id: str | None
    record_type: str
    payload: Any
    semantic_status: EvidenceStatus
    evidence: EvidenceRef


@dataclass(frozen=True)
class ConstraintReference:
    constraint_id: str
    rule_pack_id: str | None
    constraint_class: str
    target_type: str
    target_id: str | None
    applicability_status: EvidenceStatus
    source: EvidenceRef | None
    native_record_id: str | None = None


@dataclass(frozen=True)
class VerificationResult:
    result_id: str
    subject_type: str
    subject_id: str
    status: ValidationStatus
    validator_id: str
    validator_version: str
    subject_sha256: str
    rule_pack_sha256: str | None
    summary: Mapping[str, Any]
    evidence: tuple[EvidenceRef, ...]


@dataclass(frozen=True)
class PadNetFact:
    reference: str
    pad_number: str
    net_name: str | None
    component_id: str | None = None
    physical_pad_id: str | None = None


@dataclass(frozen=True)
class NativeNetlistSnapshot:
    format: str
    version: str | None
    project_id: str | None
    source_sha256: str
    facts: tuple[PadNetFact, ...]
    native_payload: Mapping[str, Any]


@dataclass(frozen=True)
class NetlistComparison:
    status: ValidationStatus
    source_sha256: str
    native_netlist_sha256: str
    source_pad_instances: int
    native_pad_instances: int
    matched_instances: int
    missing_instances: int
    extra_instances: int
    mismatch_samples: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True)
class Board:
    uuid: str
    title: str | None
    pcb_document_uuid: str | None
    schematic_uuid: str | None
    components: tuple[PcbComponent, ...]
    pads: tuple[PhysicalPad, ...]
    nets: tuple[PcbNet, ...]
    layers: tuple[BoardLayer, ...]
    physical_stackup_records: tuple[NativeRecord, ...]
    manufacturing_stackup_status: EvidenceStatus
    geometry: tuple[GeometryPrimitive, ...]
    native_rules: tuple[NativeRuleRecord, ...]
    constraints: tuple[ConstraintReference, ...]
    pin_pad_bindings: tuple[PinPadBinding, ...]
    native_record_counts: Mapping[str, int]
    source_status: EvidenceStatus
    evidence: EvidenceRef


@dataclass(frozen=True)
class LibraryPart:
    uuid: str
    title: str | None
    parts: tuple[Mapping[str, Any], ...]
    pins: tuple[SchematicPin, ...]
    native_document: NativeDocument


@dataclass(frozen=True)
class Device:
    uuid: str
    title: str | None
    symbol_uuid: str | None
    default_footprint_uuid: str | None
    attributes: Mapping[str, Any]
    native_document: NativeDocument


@dataclass(frozen=True)
class FootprintPad:
    id: str
    number: str | None
    local_position: Coordinate2D | None
    geometry: Mapping[str, Any]
    evidence: EvidenceRef


@dataclass(frozen=True)
class Footprint:
    uuid: str
    title: str | None
    pads: tuple[FootprintPad, ...]
    native_document: NativeDocument


@dataclass(frozen=True)
class ConversionAudit:
    status: ValidationStatus
    semantic_coverage: EvidenceStatus
    source_record_count: int
    preserved_record_count: int
    normalized_record_count: int
    opaque_record_count: int
    record_reference_only_count: int
    unsupported_deletion_count: int
    diagnostics: tuple[Diagnostic, ...]


@dataclass(frozen=True)
class ProjectIR:
    schema_version: str
    source_sha256: str
    source_name: str
    source_bytes: int
    source_format: str
    source_editor_version: str | None
    title: str | None
    native_payload_sha256: str
    boards: tuple[Board, ...]
    schematics: tuple[Schematic, ...]
    devices: tuple[Device, ...]
    symbols: tuple[LibraryPart, ...]
    footprints: tuple[Footprint, ...]
    native_documents: tuple[NativeDocument, ...]
    verification_results: tuple[VerificationResult, ...]
    native_payload: Mapping[str, Any]
    audit: ConversionAudit


class EdaAdapter(Protocol):
    """Boundary for format-specific readers that produce the shared project IR."""

    adapter_id: str

    def read(self, source: Any) -> ProjectIR: ...


class NetlistAdapter(Protocol):
    """Boundary for native EDA netlist snapshots."""

    adapter_id: str

    def read(self, source: Any) -> Any: ...


def to_jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if is_dataclass(value):
        return {item.name: to_jsonable(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [to_jsonable(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Unsupported IR serialization value {type(value).__name__}.")


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        to_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def from_jsonable(target_type: Any, value: Any) -> Any:
    """Rehydrate the typed IR only when the serialized shape matches the schema."""
    if target_type is Any:
        return value
    if value is None:
        if target_type is type(None):
            return None
        origin = get_origin(target_type)
        if origin in (Union, types.UnionType) and type(None) in get_args(target_type):
            return None
        raise ValueError("A required non-optional IR value is null.")
    if target_type is Decimal:
        parsed = Decimal(str(value))
        if not parsed.is_finite():
            raise ValueError("IR decimal values must be finite.")
        return parsed
    if isinstance(target_type, type) and issubclass(target_type, Enum):
        return target_type(value)
    origin = get_origin(target_type)
    args = get_args(target_type)
    if origin in (Union, types.UnionType):
        errors = []
        for option in args:
            if option is type(None):
                continue
            try:
                return from_jsonable(option, value)
            except (TypeError, ValueError, KeyError) as exc:
                errors.append(exc)
        raise ValueError(f"IR value does not match any allowed union member ({len(errors)} tried).")
    if origin in (tuple, list, Sequence, collections_abc.Sequence):
        if not isinstance(value, list):
            raise ValueError("IR sequence must be encoded as an array.")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(from_jsonable(args[0], item) for item in value) if origin is tuple else [from_jsonable(args[0], item) for item in value]
        item_type = args[0] if args else Any
        return tuple(from_jsonable(item_type, item) for item in value) if origin is tuple else [from_jsonable(item_type, item) for item in value]
    if origin in (dict, Mapping, collections_abc.Mapping):
        if not isinstance(value, dict):
            raise ValueError("IR mapping must be encoded as an object.")
        key_type, item_type = args if len(args) == 2 else (Any, Any)
        return {from_jsonable(key_type, key): from_jsonable(item_type, item) for key, item in value.items()}
    if isinstance(target_type, type) and is_dataclass(target_type):
        if not isinstance(value, dict):
            raise ValueError(f"{target_type.__name__} must be encoded as an object.")
        type_hints = get_type_hints(target_type)
        declared = {item.name for item in fields(target_type)}
        if set(value) - declared:
            raise ValueError(f"{target_type.__name__} contains unknown fields.")
        decoded = {}
        for item in fields(target_type):
            if item.name in value:
                decoded[item.name] = from_jsonable(type_hints[item.name], value[item.name])
            elif item.default is not MISSING:
                decoded[item.name] = item.default
            elif item.default_factory is not MISSING:
                decoded[item.name] = item.default_factory()
            else:
                raise ValueError(f"{target_type.__name__}.{item.name} is missing.")
        return target_type(**decoded)
    if target_type is str:
        if not isinstance(value, str):
            raise ValueError("IR string field has the wrong JSON type.")
        return value
    if target_type is bool:
        if type(value) is not bool:
            raise ValueError("IR boolean field has the wrong JSON type.")
        return value
    if target_type is int:
        if type(value) is not int:
            raise ValueError("IR integer field has the wrong JSON type.")
        return value
    if target_type is float:
        if type(value) not in (float, int) or isinstance(value, bool):
            raise ValueError("IR numeric field has the wrong JSON type.")
        return float(value)
    return value


def decode_project_ir(serialized: bytes | str) -> ProjectIR:
    try:
        value = json.loads(serialized)
    except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("IR document is not valid JSON.") from exc
    project = from_jsonable(ProjectIR, value)
    if project.schema_version != IR_SCHEMA_VERSION:
        raise ValueError(f"Unsupported PCB-IR schema version {project.schema_version!r}.")
    errors = [item for item in validate_ir(project) if item.level == DiagnosticLevel.ERROR]
    if errors:
        raise ValueError(f"Decoded PCB-IR failed structural validation with {len(errors)} error(s).")
    return project


def decode_ir_artifact(serialized: bytes | str) -> ProjectIR:
    try:
        envelope = json.loads(serialized)
    except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("PCB-IR artifact is not valid JSON.") from exc
    if not isinstance(envelope, Mapping) or envelope.get("artifact_format") != "pcb-ir" or envelope.get("artifact_version") != 1:
        raise ValueError("Unsupported PCB-IR artifact envelope.")
    if set(envelope) != {"artifact_format", "artifact_version", "ir_sha256", "ir"}:
        raise ValueError("PCB-IR artifact envelope contains unknown fields.")
    content = envelope.get("ir")
    expected = envelope.get("ir_sha256")
    if not isinstance(content, Mapping) or not isinstance(expected, str) or len(expected) != 64:
        raise ValueError("PCB-IR artifact envelope is incomplete.")
    actual = hashlib.sha256(canonical_json_bytes(content)).hexdigest()
    if actual != expected:
        raise ValueError("PCB-IR artifact payload SHA-256 mismatch.")
    return decode_project_ir(json.dumps(content, ensure_ascii=False, separators=(",", ":")))


def source_ref(artifact_sha256: str, evidence: Mapping[str, Any] | None, *, record_type: str | None = None,
               record_id: str | None = None, ticket: int | float | None = None) -> EvidenceRef:
    row = evidence if isinstance(evidence, Mapping) else {}
    return EvidenceRef(
        artifact_sha256=artifact_sha256,
        archive_member=row.get("archive_member"),
        line=row.get("line"),
        document_type=row.get("doc_type"),
        document_uuid=row.get("doc_uuid"),
        record_type=record_type or row.get("record_type"),
        record_id=record_id if record_id is not None else row.get("record_id"),
        ticket=ticket if ticket is not None else row.get("ticket"),
    )


def quantity(value: Any, unit: str, *, canonical_unit: str | None = None) -> Quantity:
    result = Quantity.create(value, unit)
    return result.to(canonical_unit) if canonical_unit else result


def validate_ir(project: ProjectIR) -> tuple[Diagnostic, ...]:
    diagnostics: list[Diagnostic] = list(project.audit.diagnostics)
    if project.schema_version != IR_SCHEMA_VERSION:
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "unsupported_ir_version", "IR schema version is unsupported."))
    if len(project.source_sha256) != 64 or any(c not in "0123456789abcdef" for c in project.source_sha256):
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "invalid_source_hash", "Source artifact SHA-256 is invalid."))
    if len(project.native_payload_sha256) != 64 or any(c not in "0123456789abcdef" for c in project.native_payload_sha256):
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "invalid_native_payload_hash", "Native payload SHA-256 is invalid."))
    if canonical_sha256(project.native_payload) != project.native_payload_sha256:
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "native_payload_hash_mismatch",
                                      "The preserved source sidecar does not match its SHA-256."))
    document_keys = [(doc.document_type, doc.document_uuid) for doc in project.native_documents]
    document_key_set = set(document_keys)
    if len(document_keys) != len(set(document_keys)):
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "duplicate_document_identity", "Native document identity is duplicated."))
    board_ids = [board.uuid for board in project.boards]
    if len(board_ids) != len(set(board_ids)):
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "duplicate_board_identity", "Board identity is duplicated."))

    schematic_ids = {item.uuid for item in project.schematics}
    for schematic in project.schematics:
        for page in schematic.pages:
            for pin in page.pins:
                if pin.explicit_no_connect:
                    if pin.no_connect_evidence is None:
                        diagnostics.append(Diagnostic(
                            DiagnosticLevel.ERROR, "explicit_no_connect_evidence_missing",
                            "An explicit no-connect marker requires source evidence.",
                            (pin.evidence,), "pin", pin.id,
                        ))
                    elif pin.no_connect_evidence.artifact_sha256 != project.source_sha256:
                        diagnostics.append(Diagnostic(
                            DiagnosticLevel.ERROR, "explicit_no_connect_source_mismatch",
                            "No-connect evidence belongs to a different source artifact.",
                            (pin.evidence, pin.no_connect_evidence), "pin", pin.id,
                        ))
    for board in project.boards:
        if board.pcb_document_uuid is not None and ("PCB", board.pcb_document_uuid) not in document_key_set:
            diagnostics.append(Diagnostic(
                DiagnosticLevel.ERROR, "missing_pcb_document_reference", "Board references a missing PCB document.",
                (board.evidence,), "board", board.uuid,
            ))
    for board in project.boards:
        if board.schematic_uuid is not None and board.schematic_uuid not in schematic_ids:
            diagnostics.append(Diagnostic(
                DiagnosticLevel.ERROR, "missing_schematic_reference", "Board references a missing schematic document.",
                (board.evidence,), "board", board.uuid,
            ))
        component_ids = {item.id for item in board.components}
        if len(component_ids) != len(board.components):
            diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "duplicate_pcb_component_id", "PCB component IDs are duplicated.",
                                          (board.evidence,), "board", board.uuid))
        physical_pad_keys = [(item.pcb_component_id, item.id) for item in board.pads]
        if len(physical_pad_keys) != len(set(physical_pad_keys)):
            diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "duplicate_physical_pad_id", "Physical pad IDs are duplicated within a component.",
                                          (board.evidence,), "board", board.uuid))
        for pad in board.pads:
            if pad.pcb_component_id not in component_ids:
                diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "orphan_physical_pad", "Physical pad references a missing PCB component.",
                                              (pad.evidence,), "pad", pad.id))
        for binding in board.pin_pad_bindings:
            if binding.board_uuid != board.uuid:
                diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "pin_pad_binding_board_mismatch",
                                              "Pin-pad binding refers to a different Board UUID.",
                                              binding.evidence, "pin", binding.pin_id))
            if not any(pad.id == binding.physical_pad_id and pad.reference == binding.reference
                       for pad in board.pads):
                diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "pin_pad_binding_target_missing",
                                              "Pin-pad binding refers to a missing physical pad instance.",
                                              binding.evidence, "pin", binding.pin_id))
        for constraint in board.constraints:
            if constraint.target_type == "board" and constraint.target_id not in (None, board.uuid):
                diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "constraint_board_target_mismatch",
                                              "Board constraint reference points at a different Board.",
                                              (constraint.source,) if constraint.source else (),
                                              "constraint", constraint.constraint_id))

    verification_ids = [result.result_id for result in project.verification_results]
    if len(verification_ids) != len(set(verification_ids)):
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "duplicate_verification_result_id",
                                      "Verification result IDs are duplicated."))
    for result in project.verification_results:
        if result.subject_sha256 != project.source_sha256:
            diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "verification_subject_hash_mismatch",
                                          "Verification result is bound to another source artifact.",
                                          result.evidence, result.subject_type, result.subject_id))

    all_records = sum(len(document.records) + len(document.tombstones) for document in project.native_documents)
    if all_records != project.audit.preserved_record_count:
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "preserved_record_count_mismatch",
                                      "Native record preservation count does not match the document payload."))
    if project.audit.status == ValidationStatus.FAIL:
        diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "conversion_audit_failed",
                                      "The adapter's source-preservation audit failed."))
    return tuple(diagnostics)
