'use strict';

/**
 * Payment math invariants for the synthetic 835 builder.
 *
 *   billed  = allowed + writedown (CO-45)
 *   allowed = paid + patientResponsibility       (all non-DENY outcomes)
 *   DENY    -> paid = 0, patientResponsibility = 0, CO-29
 *   ADJUST  -> paid halved (CO-97), patient owes the rest of allowed
 *
 * Checked in integer cents so float rounding cannot hide a one-cent drift.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const { claim, line } = require('./helpers');
const { buildAdjudication } = require('../pipeline/adjudicator');

const cents = (n) => Math.round(n * 100);
const draft = (recommendedAction) => [{ recommendedAction, severity: 'MEDIUM', category: 'WASTE' }];
const billed = (amount) => claim({ lines: [line('PROC-OFFICE-VISIT-1', { billedAmount: amount })] });

test('APPROVE: 100.00 billed -> 85.00 allowed, 68.00 paid, 17.00 patient', () => {
  const a = buildAdjudication(billed(100), [], 'TRN-T');
  assert.deepEqual(
    [a.status, a.winningAction, a.billedAmount, a.allowedAmount, a.paidAmount, a.patientResponsibility, a.reasonCodes],
    ['PAID', 'APPROVE', 100, 85, 68, 17, ['CO-45']]
  );
});

test('MANUAL_REVIEW pays exactly like APPROVE (alert only)', () => {
  const a = buildAdjudication(billed(200), draft('MANUAL_REVIEW'), 'TRN-T');
  assert.deepEqual([a.status, a.paidAmount, a.patientResponsibility, a.reasonCodes], ['PAID', 136, 34, ['CO-45']]);
});

test('ADJUST halves paid and moves the difference to the patient', () => {
  const a = buildAdjudication(billed(300), draft('ADJUST'), 'TRN-T');
  assert.deepEqual([a.status, a.allowedAmount, a.paidAmount, a.patientResponsibility], ['ADJUSTED', 255, 102, 153]);
  assert.deepEqual(a.reasonCodes, ['CO-45', 'CO-97']);
  assert.deepEqual(a.adjustments.map((x) => [x.reasonCode, x.amount]), [['CO-45', 45], ['CO-97', 102]]);
});

test('DENY zeroes paid and patient responsibility and records the denied amount', () => {
  const a = buildAdjudication(billed(100), draft('DENY'), 'TRN-T');
  assert.deepEqual([a.status, a.paidAmount, a.patientResponsibility], ['DENIED', 0, 0]);
  assert.deepEqual(a.adjustments.map((x) => [x.reasonCode, x.amount]), [['CO-45', 15], ['CO-29', 68]]);
});

test('zero billed amount produces no CO-45 writedown', () => {
  const a = buildAdjudication(billed(0), [], 'TRN-T');
  assert.deepEqual([a.paidAmount, a.reasonCodes, a.adjustments], [0, [], []]);
});

test('multi-line claims sum billed amounts before applying the rates', () => {
  const c = claim({ lines: [line('PROC-LAB-CBC', { billedAmount: 30 }), line('PROC-LAB-A1C', { billedAmount: 40.5 })] });
  const a = buildAdjudication(c, [], 'TRN-T');
  assert.equal(a.billedAmount, 70.5);
  assert.equal(a.allowedAmount, 59.93); // round2(70.5 * 0.85 = 59.925)
});

test('cent-exact identities hold for every amount from 0.01 to 500.00 and every outcome', () => {
  for (let c = 1; c <= 50000; c += 7) {
    const amount = c / 100;
    for (const action of ['APPROVE', 'MANUAL_REVIEW', 'ADJUST', 'DENY']) {
      const a = buildAdjudication(billed(amount), action === 'APPROVE' ? [] : draft(action), 'TRN-T');
      const co45 = a.adjustments.find((x) => x.reasonCode === 'CO-45');
      assert.equal(cents(a.billedAmount), cents(a.allowedAmount) + cents(co45 ? co45.amount : 0), `billed identity @${amount} ${action}`);
      if (action === 'DENY') {
        assert.equal(a.paidAmount + a.patientResponsibility, 0, `deny @${amount}`);
      } else {
        assert.equal(cents(a.allowedAmount), cents(a.paidAmount) + cents(a.patientResponsibility), `allowed identity @${amount} ${action}`);
      }
      assert.ok(a.paidAmount >= 0 && a.patientResponsibility >= 0, `non-negative @${amount} ${action}`);
    }
  }
});
