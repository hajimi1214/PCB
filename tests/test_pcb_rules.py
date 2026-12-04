import json
from pathlib import Path
import sys
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from pcb_ir import Quantity
from pcb_rules import (
    ConstraintClass,
    RuleError,
    RulePack,
    RuleStatus,
    evaluate_rule_pack,
    summarize_results,
)


ROOT = Path(__file__).resolve().parents[1]


class PcbRuleTests(unittest.TestCase):
    def setUp(self):
        self.pack_data = json.loads((ROOT / "templates" / "rules" / "four-layer-mcu.example.json").read_text(encoding="utf-8"))

    def test_sourced_rule_pack_separates_hard_conditional_and_objective(self):
        pack = RulePack.from_dict(self.pack_data)
        facts = {
            "board": [{"id": "board-1", "enabled_copper_layer_count": 4,
                       "routing": {"via_count": 18}}],
            "trace": [{"id": "track-1", "width": Quantity.create(4, "mil"),
                       "manufacturing": {"stackup_confirmed": True,
                                         "layer_count": 4,
                                         "copper_weight_oz": Quantity.create(1, "oz")}}],
        }
        results = evaluate_rule_pack(pack, facts)
        self.assertEqual([item.status for item in results],
                         [RuleStatus.PASS, RuleStatus.PASS, RuleStatus.MEASURED])
        summary = summarize_results(results)
        self.assertEqual(summary["hard_constraint_status"], "pass")
        self.assertEqual(summary["counts"]["measured"], 1)
        self.assertEqual(pack.constraints[0].constraint_class, ConstraintClass.HARD)
        self.assertEqual(pack.constraints[1].constraint_class, ConstraintClass.CONDITIONAL)
        self.assertEqual(pack.constraints[2].constraint_class, ConstraintClass.OBJECTIVE)

    def test_conditional_rule_is_unknown_until_applicability_is_known(self):
        pack = RulePack.from_dict(self.pack_data)
        results = evaluate_rule_pack(pack, {
            "board": [{"id": "board-1", "enabled_copper_layer_count": 4,
                       "routing": {"via_count": 18}}],
            "trace": [{"id": "track-1", "width": Quantity.create(2.0, "mil"),
                       "manufacturing": {"layer_count": 4, "copper_weight_oz": 1}}],
        })
        self.assertEqual(results[0].status, RuleStatus.PASS)
        self.assertEqual(results[1].status, RuleStatus.UNKNOWN)
        self.assertEqual(results[2].status, RuleStatus.MEASURED)

    def test_conditional_rule_distinguishes_not_applicable_from_failure(self):
        pack = RulePack.from_dict(self.pack_data)
        not_applicable = evaluate_rule_pack(pack, {
            "trace": [{"id": "track-1", "width": Quantity.create(2.0, "mil"),
                       "manufacturing": {"stackup_confirmed": False,
                                         "layer_count": 4,
                                         "copper_weight_oz": Quantity.create(1, "oz")}}],
        })
        self.assertEqual(not_applicable[1].status, RuleStatus.NOT_APPLICABLE)

        failed = evaluate_rule_pack(pack, {
            "trace": [{"id": "track-1", "width": Quantity.create(2.0, "mil"),
                       "manufacturing": {"stackup_confirmed": True,
                                         "layer_count": 4,
                                         "copper_weight_oz": Quantity.create(1, "oz")}}],
        })
        self.assertEqual(failed[1].status, RuleStatus.FAIL)

    def test_unit_conversion_checks_dimension_and_preserves_precision(self):
        self.assertEqual(Quantity.create("3.5", "mil").to("mm").value, Quantity.create("0.0889", "mm").value)
        with self.assertRaises(ValueError):
            Quantity.create(1, "A").to("mm")

    def test_dimensional_predicate_without_requirement_unit_is_unknown(self):
        rule = dict(self.pack_data["constraints"][1])
        rule["predicate"] = dict(rule["predicate"])
        rule["predicate"].pop("unit")
        pack_data = dict(self.pack_data, constraints=[rule])
        pack = RulePack.from_dict(pack_data)
        result = evaluate_rule_pack(pack, {"trace": [{"id": "t", "width": Quantity.create(4, "mil"),
            "manufacturing": {"stackup_confirmed": True, "layer_count": 4,
                              "copper_weight_oz": Quantity.create(1, "oz")}}]})
        self.assertEqual(result[0].status, RuleStatus.UNKNOWN)

    def test_missing_facts_remain_unknown_and_bad_rule_shape_is_rejected(self):
        pack = RulePack.from_dict(self.pack_data)
        results = evaluate_rule_pack(pack, {"board": [{"id": "board-1"}], "trace": [{"id": "track-1"}]})
        self.assertEqual(results[0].status, RuleStatus.UNKNOWN)
        self.assertEqual(results[1].status, RuleStatus.UNKNOWN)
        self.assertEqual(results[2].status, RuleStatus.UNKNOWN)

        invalid = dict(self.pack_data)
        invalid["constraints"] = [dict(self.pack_data["constraints"][1], applies_if=[])]
        with self.assertRaises(RuleError):
            RulePack.from_dict(invalid)

    def test_pack_without_hard_constraints_has_unknown_hard_status(self):
        pack_data = dict(self.pack_data, constraints=[self.pack_data["constraints"][2]])
        summary = summarize_results(evaluate_rule_pack(RulePack.from_dict(pack_data),
                                                       {"board": [{"routing": {"via_count": 9}}]}))
        self.assertEqual(summary["hard_constraint_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
