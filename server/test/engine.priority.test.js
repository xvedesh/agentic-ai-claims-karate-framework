'use strict';

/**
 * Rules-engine priority model and failure isolation.
 *
 * Baseline finding: compareScore() and the INTERNAL_RULE_ERROR branch were
 * never executed by the Karate suite, because no API scenario made two rules
 * fire on one claim and no rule can be made to throw through the API.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const { claim, line, ctxFor } = require('./helpers');
const { evaluate, pickWinningAction } = require('../rules/rulesEngine');
const { rules } = require('../rules/index');

const d = (recommendedAction, severity, category, ruleCode = 'X') => ({ recommendedAction, severity, category, ruleCode });

test('no drafts means APPROVE', () => {
  assert.equal(pickWinningAction([]), 'APPROVE');
  assert.equal(pickWinningAction(undefined), 'APPROVE');
});

test('action outranks severity: a MEDIUM ADJUST beats a HIGH MANUAL_REVIEW', () => {
  assert.equal(pickWinningAction([d('MANUAL_REVIEW', 'HIGH', 'ABUSE'), d('ADJUST', 'MEDIUM', 'WASTE')]), 'ADJUST');
});

test('DENY beats everything regardless of order', () => {
  const drafts = [d('ADJUST', 'MEDIUM', 'ABUSE'), d('DENY', 'HIGH', 'FRAUD'), d('MANUAL_REVIEW', 'LOW', 'WASTE')];
  assert.equal(pickWinningAction(drafts), 'DENY');
  assert.equal(pickWinningAction([...drafts].reverse()), 'DENY');
});

test('a SYSTEM error alert never outranks a business ADJUST', () => {
  assert.equal(pickWinningAction([d('MANUAL_REVIEW', 'HIGH', 'SYSTEM', 'INTERNAL_RULE_ERROR'), d('ADJUST', 'MEDIUM', 'WASTE')]), 'ADJUST');
});

test('unknown action strings score 0 and cannot win over a real action', () => {
  assert.equal(pickWinningAction([d('REVIEW', 'CRITICAL', 'FRAUD'), d('MANUAL_REVIEW', 'LOW', 'WASTE')]), 'MANUAL_REVIEW');
});

test('co-firing on a real context: phantom + unbundling resolves to DENY', () => {
  const c = claim({
    memberId: 'MBR-00011',
    providerId: 'PRV-00003',
    encounterId: undefined,
    serviceDate: '2026-04-25',
    lines: [line('PROC-PROC-LAP-A', { billedAmount: 500 }), line('PROC-PROC-LAP-B', { billedAmount: 500 })],
  });
  const drafts = evaluate(ctxFor(c));
  assert.deepEqual(drafts.map((x) => x.ruleCode), ['FRAUD_PHANTOM_BILLING', 'ABUSE_UNBUNDLING']);
  assert.equal(pickWinningAction(drafts), 'DENY');
});

test('a throwing rule is isolated as SYSTEM/INTERNAL_RULE_ERROR and the other rules still run', () => {
  const broken = {
    code: 'TEST_BROKEN_RULE',
    category: 'WASTE',
    severity: 'LOW',
    evaluate() {
      throw new TypeError('boom');
    },
  };
  rules.push(broken);
  try {
    const c = claim({ lines: [line('PROC-LAB-CBC', { units: 10, billedAmount: 300 })] });
    const drafts = evaluate(ctxFor(c));
    const system = drafts.find((x) => x.ruleCode === 'INTERNAL_RULE_ERROR');
    assert.ok(system, 'expected an INTERNAL_RULE_ERROR draft');
    assert.equal(system.category, 'SYSTEM');
    assert.equal(system.recommendedAction, 'MANUAL_REVIEW');
    assert.deepEqual(system.evidence, { failedRuleCode: 'TEST_BROKEN_RULE', errorMessage: 'boom', errorName: 'TypeError' });
    assert.ok(drafts.some((x) => x.ruleCode === 'WASTE_MEDICALLY_UNLIKELY_UNITS'), 'other rules must still evaluate');
    assert.equal(pickWinningAction(drafts), 'ADJUST', 'a framework error must not change the business outcome');
  } finally {
    rules.splice(rules.indexOf(broken), 1);
  }
});
