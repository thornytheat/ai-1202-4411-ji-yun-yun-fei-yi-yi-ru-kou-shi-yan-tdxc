from dataclasses import replace
import unittest

from freightdispute.fixtures import load_scenario, load_settings
from freightdispute.review_variants.contracts import ReviewVariantsEntry
from freightdispute.case_eligibility.contracts import CaseEligibilityDemand
from freightdispute.charge_intent.contracts import ChargeIntentInquiry
from freightdispute.charge_intent.service import token_values
from freightdispute.review_timing.contracts import ReviewTimingFeature
from freightdispute.entry_recall.contracts import EntryRecallMatch
from freightdispute.billing_trials.contracts import BillingTrialsCandidate, BillingTrialsDecisionInput
from freightdispute.billing_trials.selection import plan


class TestDecision(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings()
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        self.candidates = tuple(BillingTrialsCandidate(ReviewVariantsEntry.read(row), EntryRecallMatch(row['identifier'],(),0.17,0.85),
                                          ReviewTimingFeature(value,'live',0,None))
                                for row, value in zip(rows, (4, 2, 7)))
        first = scenario['query']
        terms = token_values('运费异议')
        self.view = BillingTrialsDecisionInput(ChargeIntentInquiry('运费异议', terms, (), (), (), (), {}), CaseEligibilityDemand.read(first,'reader'),
                                  first['at'],first['limit'],first['subject'],first['request_id'],(),{})

    def decide(self, candidates=None, view=None):
        return plan(self.candidates if candidates is None else candidates, view or self.view, self.settings)

    def test_empty_candidates_have_typed_reason(self):
        self.assertEqual(self.decide(()).reasons, {'no_candidates':1})

    def test_online_business_outcome_from_measured_inputs(self):
        result = self.decide()
        self.assertEqual(result.status, 'routed')
        self.assertTrue(result.lines)
        supplied = {item.review_reference:item.entry.daily_intake for item in self.candidates}
        self.assertTrue(all(0 < item.quantity <= supplied[item.candidate.review_reference] for item in result.lines))

    def test_optional_order_is_deterministic(self):
        result = self.decide()
        backwards = self.decide(tuple(reversed(self.candidates)))
        self.assertEqual(backwards, result)

    def test_display_budget_caps_recommendations(self):
        result = self.decide(view=replace(self.view,limit=1))
        self.assertLessEqual(len(result.lines),1)

    def test_domain_edge_changes_actual_recommendation(self):
        control = replace(self.view,control={'variant':'treatment','reason':'assigned','name':'entry'})
        self.assertEqual(self.decide(view=control).lines[0].candidate.review_reference,self.candidates[1].review_reference)
        shortcut = self.decide(self.candidates[::2],control)
        self.assertEqual(shortcut.details['routing']['reason'],'variant_unavailable')

    def test_explanation_tracks_the_returned_items(self):
        result = self.decide()
        documents = result.describe()['items']
        observed = {item.review_reference:item.feature.value for item in self.candidates}
        for item in documents:
            self.assertEqual(item['signals']['value'], observed[item['identifier']])
            self.assertTrue(item['reason'])
