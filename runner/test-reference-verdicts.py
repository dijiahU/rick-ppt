"""The review schema must cover every supplied reference; no network, no models."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow


BASE = {'type': 'object', 'properties': {'summary': {'type': 'string'}}, 'required': ['summary']}


class ReferenceVerdictSchemaTest(unittest.TestCase):
    def test_no_packet_file_leaves_the_schema_alone(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIs(workflow.reference_verdict_schema(BASE, Path(root)), BASE)

    def test_a_packet_without_applied_references_leaves_it_alone(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'design-references.json').write_text(json.dumps({'references': []}))
            self.assertIs(workflow.reference_verdict_schema(BASE, Path(root)), BASE)

    def test_every_supplied_reference_becomes_a_required_verdict(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'design-references.json').write_text(json.dumps({'references': [
                {'id': 'R1', 'principle': 'one object at extreme scale'},
                {'id': 'R2', 'principle': 'text follows the object'}]}))
            schema = workflow.reference_verdict_schema(BASE, root=Path(root))
        self.assertIn('reference_verdicts', schema['required'])
        verdicts = schema['properties']['reference_verdicts']
        self.assertEqual(verdicts['minItems'], 2)
        self.assertEqual(verdicts['items']['properties']['reference_id']['enum'], ['R1', 'R2'])
        self.assertEqual(verdicts['items']['properties']['verdict']['enum'],
                         ['synthesized', 'partial', 'over_copied', 'clashed', 'generic'])
        self.assertEqual(verdicts['items']['required'], ['reference_id', 'verdict', 'where', 'kept', 'lost'])
        self.assertNotIn('reference_verdicts', BASE['required'])  # the caller's schema is not mutated

    def test_an_unreadable_packet_does_not_break_the_review(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'design-references.json').write_text('{not json')
            self.assertIs(workflow.reference_verdict_schema(BASE, Path(root)), BASE)

    def test_report_accepts_each_v2_verdict_and_rejects_retired_labels(self):
        row = {'reference_id': 'R1', 'where': 'title', 'kept': 'framing', 'lost': 'warmth'}
        report = {'summary': 'reviewed', 'pages_reviewed': [1], 'limitations': [], 'findings': []}
        for label in ('synthesized', 'partial', 'over_copied', 'clashed', 'generic'):
            workflow.validate_report({**report, 'reference_verdicts': [{**row, 'verdict': label}]}, 1)
        for label in ('transferred', 'copied'):
            with self.assertRaises(ValueError):
                workflow.validate_report({**report, 'reference_verdicts': [{**row, 'verdict': label}]}, 1)

    def test_the_requirement_survives_the_completion_wrapper(self):
        """completion_schema rebuilds from VISUAL_REPORT_SCHEMA; the verdicts must be applied after it."""
        import design_completion
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'design-references.json').write_text(json.dumps({'references': [{'id': 'R1'}]}))
            wrapped = design_completion.schema(workflow.VISUAL_REPORT_SCHEMA, None)
            self.assertNotIn('reference_verdicts', wrapped['required'])
            final = workflow.reference_verdict_schema(wrapped, Path(root))
        self.assertIn('reference_verdicts', final['required'])
        self.assertIn('design_assessment', final['required'])


    def test_the_host_accepts_the_verdicts_it_asked_for(self):
        """The reviewer complied, then validate_report rejected the field as unknown: every job failed."""
        report = {'summary': 'ok', 'pages_reviewed': [1], 'limitations': [], 'findings': [],
                  'reference_verdicts': [{'reference_id': 'R1', 'verdict': 'generic',
                                          'where': 'the title block', 'kept': 'the palette',
                                          'lost': 'who carries the evidence'}]}
        workflow.validate_report(report, 1)
        bad = {**report, 'reference_verdicts': [{'reference_id': 'R1', 'verdict': 'nice'}]}
        with self.assertRaises(ValueError):
            workflow.validate_report(bad, 1)
        with self.assertRaises(ValueError):
            workflow.validate_report({**report, 'reference_verdicts': 'transferred'}, 1)

if __name__ == '__main__':
    unittest.main()
