'use strict';

/**
 * Shared builders for the Layer A unit tests (node:test, zero extra deps).
 *
 * The tests use the real seed data and reference tables via store.loadSeed(),
 * so a boundary test fails if someone edits mue-limits.json, codes.json or
 * bundles.json without updating docs/business-rules.md.
 */

const store = require('../store');

store.loadSeed();

/** A clean, VALIDATED claim for MBR-00001 / PRV-00001 / ENC-00001 (no rule fires). */
function claim(overrides = {}) {
  return {
    claimId: 'CLM-T0001',
    memberId: 'MBR-00001',
    providerId: 'PRV-00001',
    encounterId: 'ENC-00001',
    payerId: 'PAYER-A',
    serviceDate: '2026-04-10',
    status: 'VALIDATED',
    lines: [{ procedureCode: 'PROC-OFFICE-VISIT-1', units: 1, billedAmount: 100, modifiers: [] }],
    ...overrides,
  };
}

function line(procedureCode, overrides = {}) {
  return { procedureCode, units: 1, billedAmount: 100, modifiers: [], ...overrides };
}

/** A prior (history) claim. Status defaults to PAID so it counts as history. */
function prior(claimId, memberId, serviceDate, lines, overrides = {}) {
  return {
    claimId,
    memberId,
    providerId: 'PRV-00001',
    payerId: 'PAYER-A',
    serviceDate,
    status: 'PAID',
    lines,
    ...overrides,
  };
}

/** Encounter record builder (not persisted). */
function encounter(memberId, providerId, serviceDate, diagnosisCodes, encounterId = 'ENC-T0001') {
  return { encounterId, memberId, providerId, serviceDate, diagnosisCodes };
}

/**
 * Build the rule context the same way pipeline/submit.js does, with explicit
 * overrides for history / encounter / provider / refData.
 */
function ctxFor(c, opts = {}) {
  const resolvedEncounter =
    'encounter' in opts ? opts.encounter : c.encounterId ? store.encounters.get(c.encounterId) : null;
  return {
    claim: c,
    member: store.members.get(c.memberId),
    provider: 'provider' in opts ? opts.provider : store.providers.get(c.providerId),
    encounter: resolvedEncounter,
    allClaims: 'allClaims' in opts ? opts.allClaims : [...store.claims.list(), c],
    refData: opts.refData || store.refData,
  };
}

/**
 * refData wrapper that overrides selected procedures (for branches the seed
 * catalog cannot reach, e.g. a tier-2 E/M code or a code without an MUE entry).
 */
function refDataWith({ procedures = {}, mue = {}, windows = {} } = {}) {
  return {
    ...store.refData,
    procedureByCode: (code) => (code in procedures ? procedures[code] : store.refData.procedureByCode(code)),
    mueLimit: (code) => (code in mue ? mue[code] : store.refData.mueLimit(code)),
    frequencyWindow: (code) => (code in windows ? windows[code] : store.refData.frequencyWindow(code)),
  };
}

module.exports = { store, claim, line, prior, encounter, ctxFor, refDataWith };
