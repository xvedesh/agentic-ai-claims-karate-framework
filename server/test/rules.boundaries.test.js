'use strict';

/**
 * Boundary and near-miss tests for the nine FWA rules.
 *
 * Each block pairs the firing edge with the closest legitimate claim that must
 * NOT fire (the guardrail), using the real reference tables. These are the
 * branches the Karate API suite did not reach at baseline (see
 * docs/quality/coverage-audit.md, "rule branch gaps").
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const { store, claim, line, prior, encounter, ctxFor, refDataWith } = require('./helpers');

const dup = require('../rules/fraud-duplicate-claim');
const phantom = require('../rules/fraud-phantom-billing');
const invalidProvider = require('../rules/fraud-invalid-provider');
const upcoding = require('../rules/abuse-upcoding');
const frequency = require('../rules/abuse-excessive-frequency');
const unbundling = require('../rules/abuse-unbundling');
const dupService = require('../rules/waste-duplicate-service');
const mue = require('../rules/waste-medically-unlikely-units');
const unnecessary = require('../rules/waste-unnecessary-pattern');

// ---------------------------------------------------------------- FRAUD_DUPLICATE_CLAIM
test.describe('FRAUD_DUPLICATE_CLAIM', () => {
  const rebill = (overrides) =>
    claim({ memberId: 'MBR-00010', providerId: 'PRV-00001', encounterId: 'ENC-00010', serviceDate: '2026-03-01', ...overrides });

  test('exact rebill of seeded PAID CLM-00050 fires DENY with evidence', () => {
    const draft = dup.evaluate(ctxFor(rebill()));
    assert.equal(draft.recommendedAction, 'DENY');
    assert.equal(draft.evidence.duplicateOf, 'CLM-00050');
    assert.equal(draft.evidence.priorStatus, 'PAID');
    assert.equal(draft.evidence.billedAmount, 100);
  });

  test('billed amount one cent different is a legitimate near miss', () => {
    const c = rebill({ lines: [line('PROC-OFFICE-VISIT-1', { billedAmount: 100.01 })] });
    assert.equal(dup.evaluate(ctxFor(c)), null);
  });

  test('sub-cent difference is treated as the same amount (epsilon 0.01)', () => {
    const c = rebill({ lines: [line('PROC-OFFICE-VISIT-1', { billedAmount: 100.005 })] });
    assert.equal(dup.evaluate(ctxFor(c)).evidence.duplicateOf, 'CLM-00050');
  });

  test('different service date or provider does not fire', () => {
    assert.equal(dup.evaluate(ctxFor(rebill({ serviceDate: '2026-03-02' }))), null);
    assert.equal(dup.evaluate(ctxFor(rebill({ providerId: 'PRV-00002' }))), null);
  });

  test('a DRAFT sibling with identical lines is not history', () => {
    const c = rebill({ claimId: 'CLM-T0002' });
    const draftSibling = prior('CLM-T0003', 'MBR-00010', '2026-03-01', [line('PROC-OFFICE-VISIT-1')], { status: 'DRAFT' });
    assert.equal(dup.evaluate(ctxFor(c, { allClaims: [draftSibling, c] })), null);
  });

  test('a prior DENIED claim still counts as history (non-DRAFT)', () => {
    const c = rebill({ claimId: 'CLM-T0004' });
    const denied = prior('CLM-T0005', 'MBR-00010', '2026-03-01', [line('PROC-OFFICE-VISIT-1')], { status: 'DENIED' });
    const draft = dup.evaluate(ctxFor(c, { allClaims: [denied, c] }));
    assert.equal(draft.evidence.priorStatus, 'DENIED');
  });
});

// ---------------------------------------------------------------- FRAUD_PHANTOM_BILLING
test.describe('FRAUD_PHANTOM_BILLING', () => {
  test('missing encounterId fires DENY', () => {
    const c = claim({ encounterId: undefined });
    const draft = phantom.evaluate(ctxFor(c));
    assert.equal(draft.recommendedAction, 'DENY');
    assert.equal(draft.evidence.encounterId, null);
  });

  test('encounter of another member and date fires with exact mismatch flags', () => {
    // ENC-00001 belongs to MBR-00001 on 2026-04-10; the claim is for MBR-00010 on 2026-03-01.
    const c = claim({ memberId: 'MBR-00010', serviceDate: '2026-03-01', encounterId: 'ENC-00001' });
    const draft = phantom.evaluate(ctxFor(c));
    assert.deepEqual(draft.evidence.mismatches, { memberMismatch: true, providerMismatch: false, dateMismatch: true });
  });

  test('encounterId that resolves to nothing fires the defensive branch', () => {
    const c = claim({ encounterId: 'ENC-GONE' });
    const draft = phantom.evaluate(ctxFor(c, { encounter: null }));
    assert.equal(draft.evidence.encounterId, 'ENC-GONE');
    assert.equal(draft.recommendedAction, 'DENY');
  });

  test('matching encounter does not fire', () => {
    assert.equal(phantom.evaluate(ctxFor(claim())), null);
  });
});

// ---------------------------------------------------------------- FRAUD_INVALID_PROVIDER
test.describe('FRAUD_INVALID_PROVIDER', () => {
  test('inactive PRV-00099 fires DENY even for an allowed procedure', () => {
    const draft = invalidProvider.evaluate(ctxFor(claim({ providerId: 'PRV-00099' })));
    assert.equal(draft.evidence.active, false);
    assert.equal(draft.recommendedAction, 'DENY');
  });

  test('GENERAL provider billing a RADIOLOGY/NEUROLOGY-only MRI fires', () => {
    const c = claim({ lines: [line('PROC-IMG-MRI-BRAIN', { billedAmount: 500 })] });
    const draft = invalidProvider.evaluate(ctxFor(c));
    assert.equal(draft.evidence.providerSpecialty, 'GENERAL');
    assert.deepEqual(draft.evidence.allowedSpecialties, ['RADIOLOGY', 'NEUROLOGY']);
  });

  test('RADIOLOGY provider billing the MRI is legitimate', () => {
    const c = claim({ providerId: 'PRV-00002', lines: [line('PROC-IMG-MRI-BRAIN', { billedAmount: 500 })] });
    assert.equal(invalidProvider.evaluate(ctxFor(c)), null);
  });

  test('procedure without allowedSpecialties is universal', () => {
    const refData = refDataWith({ procedures: { 'PROC-UNIVERSAL': { code: 'PROC-UNIVERSAL', category: 'LAB', complexityTier: 1 } } });
    const c = claim({ providerId: 'PRV-00002', lines: [line('PROC-UNIVERSAL')] });
    assert.equal(invalidProvider.evaluate(ctxFor(c, { refData })), null);
  });

  test('unresolved provider is ignored by the rule (validator owns that check)', () => {
    assert.equal(invalidProvider.evaluate(ctxFor(claim(), { provider: null })), null);
  });
});

// ---------------------------------------------------------------- ABUSE_UPCODING
test.describe('ABUSE_UPCODING', () => {
  test('tier-3 E/M on a DX-CHECKUP-only encounter fires MANUAL_REVIEW', () => {
    const c = claim({ lines: [line('PROC-OFFICE-VISIT-3', { billedAmount: 200 })] });
    const draft = upcoding.evaluate(ctxFor(c));
    assert.equal(draft.recommendedAction, 'MANUAL_REVIEW');
    assert.deepEqual(draft.evidence.encounterDiagnoses, ['DX-CHECKUP']);
  });

  test('tier-1 E/M never fires', () => {
    assert.equal(upcoding.evaluate(ctxFor(claim())), null);
  });

  test('MIN_TIER boundary: a tier-2 E/M without support fires, tier-1 does not', () => {
    const em = (tier) => ({ code: 'PROC-EM-T', category: 'EM', complexityTier: tier, supportingDiagnoses: ['DX-DIAB-T2'] });
    const c = claim({ lines: [line('PROC-EM-T')] });
    assert.ok(upcoding.evaluate(ctxFor(c, { refData: refDataWith({ procedures: { 'PROC-EM-T': em(2) } }) })));
    assert.equal(upcoding.evaluate(ctxFor(c, { refData: refDataWith({ procedures: { 'PROC-EM-T': em(1) } }) })), null);
  });

  test('one supporting diagnosis is enough (ENC-00013 has DX-DIAB-T2)', () => {
    const c = claim({ memberId: 'MBR-00010', serviceDate: '2026-03-10', encounterId: 'ENC-00013', lines: [line('PROC-OFFICE-VISIT-3')] });
    assert.equal(upcoding.evaluate(ctxFor(c)), null);
  });

  test('no encounter: upcoding is silent (phantom billing owns that case)', () => {
    const c = claim({ encounterId: undefined, lines: [line('PROC-OFFICE-VISIT-3')] });
    assert.equal(upcoding.evaluate(ctxFor(c)), null);
  });
});

// ---------------------------------------------------------------- ABUSE_EXCESSIVE_FREQUENCY
test.describe('ABUSE_EXCESSIVE_FREQUENCY (PROC-OFFICE-VISIT-1: 7 days, max 2)', () => {
  const history = [
    prior('CLM-H0001', 'MBR-00011', '2026-03-15', [line('PROC-OFFICE-VISIT-1')]),
    prior('CLM-H0002', 'MBR-00011', '2026-03-17', [line('PROC-OFFICE-VISIT-1')]),
  ];
  const visit = (serviceDate, memberId = 'MBR-00011') => claim({ memberId, serviceDate, encounterId: undefined });

  test('third occurrence inside the window fires ADJUST with prior IDs', () => {
    const c = visit('2026-03-18');
    const draft = frequency.evaluate(ctxFor(c, { allClaims: [...history, c] }));
    assert.equal(draft.recommendedAction, 'ADJUST');
    assert.equal(draft.evidence.observedOccurrences, 3);
    assert.deepEqual(draft.evidence.priorClaimIds, ['CLM-H0001', 'CLM-H0002']);
  });

  test('window is inclusive: a prior exactly 7 days back still counts', () => {
    const c = visit('2026-03-22'); // 7 days after 03-15, 5 after 03-17
    assert.equal(frequency.evaluate(ctxFor(c, { allClaims: [...history, c] })).evidence.observedOccurrences, 3);
  });

  test('8 days back falls out of the window: exactly at the limit, no alert', () => {
    const c = visit('2026-03-23'); // 8 days after 03-15 (out), 6 after 03-17 (in) => 2 total
    assert.equal(frequency.evaluate(ctxFor(c, { allClaims: [...history, c] })), null);
  });

  test('history of a different member does not count', () => {
    const c = visit('2026-03-18', 'MBR-00012');
    assert.equal(frequency.evaluate(ctxFor(c, { allClaims: [...history, c] })), null);
  });

  test('codes without a frequency window are skipped', () => {
    const lap = (id, d) => prior(id, 'MBR-00011', d, [line('PROC-PROC-LAP-A')]);
    const c = claim({ memberId: 'MBR-00011', providerId: 'PRV-00003', serviceDate: '2026-04-03', lines: [line('PROC-PROC-LAP-A')] });
    const all = [lap('CLM-H0010', '2026-04-01'), lap('CLM-H0011', '2026-04-02'), c];
    assert.equal(frequency.evaluate(ctxFor(c, { allClaims: all })), null);
  });
});

// ---------------------------------------------------------------- ABUSE_UNBUNDLING
test.describe('ABUSE_UNBUNDLING', () => {
  const lap = (...codes) => claim({ providerId: 'PRV-00003', lines: codes.map((code) => line(code, { billedAmount: 500 })) });

  test('both components without the parent fire ADJUST', () => {
    const draft = unbundling.evaluate(ctxFor(lap('PROC-PROC-LAP-A', 'PROC-PROC-LAP-B')));
    assert.equal(draft.evidence.bundleParentCode, 'PROC-PROC-LAP-COMBO');
    assert.deepEqual(draft.evidence.componentsBilled, ['PROC-PROC-LAP-A', 'PROC-PROC-LAP-B']);
  });

  test('one component alone does not fire', () => {
    assert.equal(unbundling.evaluate(ctxFor(lap('PROC-PROC-LAP-A'))), null);
  });

  test('components billed together with the parent code do not fire', () => {
    assert.equal(unbundling.evaluate(ctxFor(lap('PROC-PROC-LAP-A', 'PROC-PROC-LAP-B', 'PROC-PROC-LAP-COMBO'))), null);
  });
});

// ---------------------------------------------------------------- WASTE_DUPLICATE_SERVICE
test.describe('WASTE_DUPLICATE_SERVICE (LAB/IMG, 30 days)', () => {
  const cbc = (serviceDate) => claim({ memberId: 'MBR-00012', serviceDate, encounterId: undefined, lines: [line('PROC-LAB-CBC', { billedAmount: 30 })] });

  test('repeat CBC 10 days after seeded CLM-00053 fires MANUAL_REVIEW', () => {
    const draft = dupService.evaluate(ctxFor(cbc('2026-04-15')));
    assert.deepEqual(draft.evidence.priorClaimIds, ['CLM-00053']);
    assert.equal(draft.recommendedAction, 'MANUAL_REVIEW');
  });

  test('window is inclusive at exactly 30 days', () => {
    assert.ok(dupService.evaluate(ctxFor(cbc('2026-05-05'))));
  });

  test('31 days later is legitimate', () => {
    assert.equal(dupService.evaluate(ctxFor(cbc('2026-05-06'))), null);
  });

  test('E/M repeats never fire this rule (category guardrail)', () => {
    const c = claim({ memberId: 'MBR-00010', serviceDate: '2026-03-05', encounterId: undefined });
    assert.equal(dupService.evaluate(ctxFor(c)), null); // CLM-00050 is an E/M visit 4 days earlier
  });
});

// ---------------------------------------------------------------- WASTE_MEDICALLY_UNLIKELY_UNITS
test.describe('WASTE_MEDICALLY_UNLIKELY_UNITS (PROC-LAB-CBC limit 4)', () => {
  const units = (n) => claim({ lines: [line('PROC-LAB-CBC', { units: n, billedAmount: 30 * n })] });

  test('exactly at the limit is legitimate', () => {
    assert.equal(mue.evaluate(ctxFor(units(4))), null);
  });

  test('limit + 1 fires ADJUST with the limit in evidence', () => {
    assert.deepEqual(mue.evaluate(ctxFor(units(5))).evidence, { procedureCode: 'PROC-LAB-CBC', units: 5, mueLimit: 4 });
  });

  test('codes without an MUE entry are skipped', () => {
    const refData = refDataWith({ mue: { 'PROC-LAB-CBC': null } });
    assert.equal(mue.evaluate(ctxFor(units(50), { refData })), null);
  });
});

// ---------------------------------------------------------------- WASTE_UNNECESSARY_PATTERN
test.describe('WASTE_UNNECESSARY_PATTERN', () => {
  const mri = (encounterId, serviceDate) =>
    claim({ memberId: 'MBR-00012', providerId: 'PRV-00002', encounterId, serviceDate, lines: [line('PROC-IMG-MRI-BRAIN', { billedAmount: 500 })] });

  test('tier-4 MRI on a DX-CHECKUP encounter fires MANUAL_REVIEW', () => {
    const draft = unnecessary.evaluate(ctxFor(mri('ENC-00011', '2026-05-01')));
    assert.equal(draft.evidence.complexityTier, 4);
    assert.equal(draft.recommendedAction, 'MANUAL_REVIEW');
  });

  test('a supporting diagnosis (ENC-00012, DX-HEADACHE-CHRONIC) is legitimate', () => {
    assert.equal(unnecessary.evaluate(ctxFor(mri('ENC-00012', '2026-05-15'))), null);
  });

  test('MIN_TIER boundary: tier-2 imaging is skipped, tier-3 fires', () => {
    const img = (tier) => ({ code: 'PROC-IMG-T', category: 'IMG', complexityTier: tier, supportingDiagnoses: ['DX-SEIZURE'] });
    const c = claim({ memberId: 'MBR-00012', providerId: 'PRV-00002', encounterId: 'ENC-00011', serviceDate: '2026-05-01', lines: [line('PROC-IMG-T')] });
    assert.equal(unnecessary.evaluate(ctxFor(c, { refData: refDataWith({ procedures: { 'PROC-IMG-T': img(2) } }) })), null);
    assert.ok(unnecessary.evaluate(ctxFor(c, { refData: refDataWith({ procedures: { 'PROC-IMG-T': img(3) } }) })));
  });

  test('tier-3 PROC without a supportingDiagnoses list is skipped', () => {
    const c = claim({ providerId: 'PRV-00003', encounterId: 'ENC-00001', lines: [line('PROC-PROC-LAP-A')] });
    assert.equal(unnecessary.evaluate(ctxFor(c, { encounter: encounter('MBR-00001', 'PRV-00003', '2026-04-10', ['DX-CHECKUP']) })), null);
  });

  test('LAB category is out of scope', () => {
    const c = claim({ lines: [line('PROC-LAB-A1C', { billedAmount: 40 })] });
    assert.equal(unnecessary.evaluate(ctxFor(c)), null);
  });
});

test('every registered rule has a boundary block in this file', () => {
  const { registeredRules } = require('../rules/rulesEngine');
  const covered = [dup, phantom, invalidProvider, upcoding, frequency, unbundling, dupService, mue, unnecessary].map((r) => r.code);
  assert.deepEqual([...registeredRules()].sort(), [...covered].sort());
  assert.equal(store.refData.procedureByCode('PROC-LAB-CBC').category, 'LAB');
});
