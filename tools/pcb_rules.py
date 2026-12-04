"""Sourced PCB constraint schema with tri-state applicability and evaluation."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Mapping, Sequence

from pcb_ir import EvidenceRef, Quantity


class ConstraintClass(str, Enum):
    HARD = "hard"
    CONDITIONAL = "conditional"
    OBJECTIVE = "objective"


class RuleStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"
    MEASURED = "measured"


class RuleError(ValueError):
    pass


_MISSING = object()
_OPERATORS = {"eq", "ne", "lt", "lte", "gt", "gte", "in", "not_in", "exists"}


@dataclass(frozen=True)
class RuleSource:
    source_id: str
    uri: str
    locator: str
    retrieved_at: str | None = None
    source_sha256: str | None = None
    authority: str | None = None
    applicable_revision: str | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RuleSource":
        required = ("source_id", "uri", "locator")
        if any(not isinstance(value.get(key), str) or not value[key].strip() for key in required):
            raise RuleError("Every rule source requires source_id, uri, and locator.")
        digest = value.get("source_sha256")
        if digest is not None and (not isinstance(digest, str) or len(digest) != 64 or
                                   any(c not in "0123456789abcdef" for c in digest)):
            raise RuleError("source_sha256 must be a lowercase SHA-256 digest.")
        return cls(*(value.get(key) for key in ("source_id", "uri", "locator", "retrieved_at",
                                                 "source_sha256", "authority", "applicable_revision")))


@dataclass(frozen=True)
class RuleCondition:
    path: str
    operator: str
    value: Any = None
    unit: str | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RuleCondition":
        path, operator = value.get("path"), value.get("operator")
        if not isinstance(path, str) or not path or not isinstance(operator, str) or operator not in _OPERATORS:
            raise RuleError("Rule condition needs a non-empty path and supported operator.")
        unit = value.get("unit")
        if unit is not None:
            try:
                Quantity.create(0, unit)
            except ValueError as exc:
                raise RuleError("Rule condition unit is unsupported.") from exc
        return cls(path, operator, value.get("value"), value.get("unit"))


@dataclass(frozen=True)
class RulePredicate:
    path: str
    operator: str
    value: Any = None
    unit: str | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RulePredicate":
        condition = RuleCondition.from_dict(value)
        if condition.operator == "exists":
            raise RuleError("exists is only valid for applicability conditions.")
        if condition.value is None:
            raise RuleError("Rule predicate requires a comparison value.")
        return cls(condition.path, condition.operator, condition.value, condition.unit)


@dataclass(frozen=True)
class PcbConstraint:
    rule_id: str
    title: str
    constraint_class: ConstraintClass
    target_type: str
    target_id: str | None
    applies_if: tuple[RuleCondition, ...]
    predicate: RulePredicate | None
    objective_metric: str | None
    direction: str | None
    source: RuleSource
    validator_id: str
    validator_version: str
    rationale: str | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PcbConstraint":
        required_text = ("rule_id", "title", "target_type", "validator_id", "validator_version")
        if any(not isinstance(value.get(key), str) or not value[key].strip() for key in required_text):
            raise RuleError("Rule id, title, target type, validator id, and validator version are required.")
        try:
            constraint_class = ConstraintClass(value.get("class"))
        except ValueError as exc:
            raise RuleError("Constraint class must be hard, conditional, or objective.") from exc
        raw_conditions = value.get("applies_if", [])
        if not isinstance(raw_conditions, list) or any(not isinstance(item, Mapping) for item in raw_conditions):
            raise RuleError("applies_if must be an array of condition objects.")
        conditions = tuple(RuleCondition.from_dict(item) for item in raw_conditions)
        if len(conditions) > 32:
            raise RuleError("A rule may contain at most 32 applicability conditions.")
        raw_predicate = value.get("predicate")
        predicate = RulePredicate.from_dict(raw_predicate) if isinstance(raw_predicate, Mapping) else None
        objective_metric = value.get("objective_metric")
        direction = value.get("direction")
        if constraint_class == ConstraintClass.HARD and (conditions or predicate is None):
            raise RuleError("Hard constraints require a predicate and apply unconditionally.")
        if constraint_class == ConstraintClass.CONDITIONAL and (not conditions or predicate is None):
            raise RuleError("Conditional constraints require applicability conditions and a predicate.")
        if constraint_class == ConstraintClass.OBJECTIVE:
            if not isinstance(objective_metric, str) or direction not in {"minimize", "maximize"}:
                raise RuleError("Objectives require objective_metric and direction.")
            if predicate is not None:
                raise RuleError("Objectives are scored metrics and cannot declare a pass/fail predicate.")
        source = value.get("source")
        if not isinstance(source, Mapping):
            raise RuleError("Every constraint requires a source object.")
        return cls(
            rule_id=value["rule_id"], title=value["title"], constraint_class=constraint_class,
            target_type=value["target_type"], target_id=value.get("target_id"),
            applies_if=conditions, predicate=predicate,
            objective_metric=objective_metric if isinstance(objective_metric, str) else None,
            direction=direction if isinstance(direction, str) else None,
            source=RuleSource.from_dict(source), validator_id=value["validator_id"],
            validator_version=value["validator_version"], rationale=value.get("rationale"),
        )


@dataclass(frozen=True)
class RulePack:
    pack_id: str
    version: str
    constraints: tuple[PcbConstraint, ...]
    source_pack: RuleSource

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RulePack":
        pack_id, version = value.get("pack_id"), value.get("version")
        constraints = value.get("constraints")
        source = value.get("source")
        if not isinstance(pack_id, str) or not pack_id or not isinstance(version, str) or not version:
            raise RuleError("Rule pack requires pack_id and version.")
        if not isinstance(constraints, list) or not constraints or any(not isinstance(row, Mapping) for row in constraints):
            raise RuleError("Rule pack constraints must be a non-empty array of rule objects.")
        if len(constraints) > 256:
            raise RuleError("Rule pack may contain at most 256 constraints.")
        if not isinstance(source, Mapping):
            raise RuleError("Rule pack requires source metadata.")
        parsed = tuple(PcbConstraint.from_dict(row) for row in constraints)
        ids = [rule.rule_id for rule in parsed]
        if len(ids) != len(set(ids)):
            raise RuleError("Rule IDs must be unique within a pack.")
        return cls(pack_id, version, parsed, RuleSource.from_dict(source))


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    constraint_class: ConstraintClass
    target_type: str
    target_id: str | None
    status: RuleStatus
    observed: Any = None
    required: Any = None
    unit: str | None = None
    source: RuleSource | None = None
    validator_id: str | None = None
    reason: str | None = None


def evaluate_rule_pack(pack: RulePack, facts: Mapping[str, Any]) -> tuple[RuleResult, ...]:
    results: list[RuleResult] = []
    for rule in pack.constraints:
        targets = facts.get(rule.target_type, _MISSING)
        if targets is _MISSING:
            results.append(_result(rule, None, RuleStatus.UNKNOWN, reason="target facts are absent"))
            continue
        if isinstance(targets, Mapping):
            rows = [targets]
        elif isinstance(targets, Sequence) and not isinstance(targets, (str, bytes)):
            rows = [item for item in targets if isinstance(item, Mapping)]
        else:
            results.append(_result(rule, None, RuleStatus.UNKNOWN, reason="target facts have an unsupported shape"))
            continue
        selected = [row for row in rows if rule.target_id is None or str(row.get("id")) == rule.target_id]
        if not selected:
            results.append(_result(rule, rule.target_id, RuleStatus.UNKNOWN, reason="target selector matched no facts"))
            continue
        for row in selected:
            results.append(_evaluate_target(rule, row))
    return tuple(results)


def _evaluate_target(rule: PcbConstraint, facts: Mapping[str, Any]) -> RuleResult:
    target_id = str(facts.get("id")) if facts.get("id") is not None else rule.target_id
    applicability = [_condition(condition, facts) for condition in rule.applies_if]
    if any(value is False for value in applicability):
        return _result(rule, target_id, RuleStatus.NOT_APPLICABLE, reason="applicability condition is false")
    if any(value is _MISSING or value is None for value in applicability):
        return _result(rule, target_id, RuleStatus.UNKNOWN, reason="applicability condition is unknown")
    if rule.constraint_class == ConstraintClass.OBJECTIVE:
        observed = _path(facts, rule.objective_metric or "")
        if observed is _MISSING or observed is None:
            return _result(rule, target_id, RuleStatus.UNKNOWN, reason="objective metric is unavailable")
        return _result(rule, target_id, RuleStatus.MEASURED, observed=observed,
                       unit=_unit_of(observed), reason=f"objective direction: {rule.direction}")
    if rule.predicate is None:
        return _result(rule, target_id, RuleStatus.UNKNOWN, reason="predicate is absent")
    observed = _path(facts, rule.predicate.path)
    if observed is _MISSING or observed is None:
        return _result(rule, target_id, RuleStatus.UNKNOWN, required=rule.predicate.value,
                       unit=rule.predicate.unit, reason="predicate fact is unavailable")
    try:
        passed = _compare(observed, rule.predicate.operator, rule.predicate.value,
                          observed_unit=_unit_of(observed), required_unit=rule.predicate.unit)
    except (TypeError, ValueError, InvalidOperation):
        return _result(rule, target_id, RuleStatus.UNKNOWN, observed=observed,
                       required=rule.predicate.value, unit=rule.predicate.unit,
                       reason="predicate values or units are incompatible")
    return _result(rule, target_id, RuleStatus.PASS if passed else RuleStatus.FAIL,
                   observed=observed, required=rule.predicate.value,
                   unit=rule.predicate.unit or _unit_of(observed))


def _condition(condition: RuleCondition, facts: Mapping[str, Any]) -> bool | None | object:
    observed = _path(facts, condition.path)
    if condition.operator == "exists":
        if observed is _MISSING:
            return None
        return observed is not None
    if observed is _MISSING or observed is None:
        return None
    try:
        return _compare(observed, condition.operator, condition.value,
                        observed_unit=_unit_of(observed), required_unit=condition.unit)
    except (TypeError, ValueError, InvalidOperation):
        return None


def _path(value: Mapping[str, Any], path: str) -> Any:
    current: Any = value
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _unit_of(value: Any) -> str | None:
    if isinstance(value, Quantity):
        return value.unit
    if isinstance(value, Mapping) and isinstance(value.get("value"), (int, float, str, Decimal)) and isinstance(value.get("unit"), str):
        return value["unit"]
    return None


def _numeric(value: Any, unit: str | None, *, allow_bare_unit: bool = False) -> Decimal:
    if isinstance(value, Quantity):
        quantity = value
    elif isinstance(value, Mapping) and "value" in value and isinstance(value.get("unit"), str):
        quantity = Quantity.create(value["value"], value["unit"])
    elif isinstance(value, (int, float, str, Decimal)) and not isinstance(value, bool):
        if unit is None:
            return Decimal(str(value))
        if unit != "count" and not allow_bare_unit:
            raise TypeError("Dimensional numeric facts must carry their source unit.")
        quantity = Quantity.create(value, unit)
    else:
        raise TypeError("Value is not numeric.")
    if unit is not None:
        quantity = quantity.to(unit)
    elif isinstance(value, Quantity):
        quantity = quantity.to(value.unit)
    return quantity.value


def _compare(observed: Any, operator: str, required: Any, *, observed_unit: str | None,
             required_unit: str | None) -> bool:
    if operator in {"in", "not_in"}:
        if not isinstance(required, list):
            raise TypeError("in predicate requires an array value")
        result = observed in required
        return result if operator == "in" else not result
    if operator in {"eq", "ne"} and observed_unit is None and required_unit is None:
        equal = observed == required
        return equal if operator == "eq" else not equal
    if observed_unit is not None and required_unit is None and _unit_of(required) is None:
        raise TypeError("Dimensional predicates must declare the requirement unit.")
    target_unit = required_unit or observed_unit or _unit_of(required)
    left = _numeric(observed, target_unit)
    right = _numeric(required, target_unit, allow_bare_unit=True)
    return {
        "eq": left == right, "ne": left != right,
        "lt": left < right, "lte": left <= right,
        "gt": left > right, "gte": left >= right,
    }[operator]


def _result(rule: PcbConstraint, target_id: str | None, status: RuleStatus, **values: Any) -> RuleResult:
    return RuleResult(rule.rule_id, rule.constraint_class, rule.target_type, target_id, status,
                      source=rule.source, validator_id=rule.validator_id, **values)


def summarize_results(results: Sequence[RuleResult]) -> dict[str, Any]:
    counts = {status.value: sum(result.status == status for result in results) for status in RuleStatus}
    hard_results = [result for result in results if result.constraint_class == ConstraintClass.HARD]
    hard_pass = all(result.status == RuleStatus.PASS for result in hard_results)
    hard_unknown = any(result.status == RuleStatus.UNKNOWN for result in hard_results)
    return {
        "result_count": len(results),
        "counts": counts,
        "hard_constraint_status": "unknown" if not hard_results or hard_unknown else ("pass" if hard_pass else "fail"),
        "results": results,
    }
