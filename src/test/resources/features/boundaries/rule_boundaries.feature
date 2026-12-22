@boundary @regression
Feature: Rule boundaries and legitimate near misses through the real API

  # Each pair sits on the edge of a documented threshold. At baseline only one
  # side of most thresholds was exercised (see docs/quality/coverage-audit.md).

  Background:
    * call read('classpath:features/_common/reset.feature')
    * configure headers = headers
    * def consistency = 'classpath:features/_common/consistency.feature'
    * def submitOne =
      """
      function(memberId, providerId, serviceDate, dx, line) {
        var enc = karate.call('classpath:features/_common/helpers.feature@createEncounter', { memberId: memberId, providerId: providerId, serviceDate: serviceDate, diagnosisCodes: dx });
        var body = { memberId: memberId, providerId: providerId, encounterId: enc.encounterId, payerId: 'PAYER-A', serviceDate: serviceDate, lines: [ line ] };
        var created = karate.call('classpath:features/_common/helpers.feature@createClaim', { body: body });
        var sub = karate.call('classpath:features/_common/helpers.feature@submitClaim', { claimId: created.claimId });
        return { claimId: created.claimId, adjudication: sub.adjudication };
      }
      """

  Scenario: MUE limit + 1 (5 CBC units, limit 4) fires WASTE_MEDICALLY_UNLIKELY_UNITS
    * def r = submitOne('MBR-00012', 'PRV-00001', '2026-05-22', ['DX-CHECKUP'], { procedureCode: 'PROC-LAB-CBC', units: 5, billedAmount: 150.0 })
    # 150 -> 127.50 allowed -> 102 plan share -> halved to 51; patient owes 76.50
    * def expected = { status: 'ADJUSTED', winningAction: 'ADJUST', paidAmount: 51, patientResponsibility: 76.5, reasonCodes: ['CO-45', 'CO-97'], ruleCodes: ['WASTE_MEDICALLY_UNLIKELY_UNITS'] }
    * call read(consistency) { claimId: '#(r.claimId)', expected: '#(expected)' }

  Scenario: second office visit in the 7-day window is exactly at the frequency limit - no alert
    # CLM-00050 (MBR-00010, 2026-03-01) + this 2026-03-05 visit = 2 occurrences, limit 2.
    * def r = submitOne('MBR-00010', 'PRV-00001', '2026-03-05', ['DX-CHECKUP'], { procedureCode: 'PROC-OFFICE-VISIT-1', units: 1, billedAmount: 100.0 })
    * def expected = { status: 'PAID', winningAction: 'APPROVE', paidAmount: 68, patientResponsibility: 17, reasonCodes: ['CO-45'], ruleCodes: [] }
    * call read(consistency) { claimId: '#(r.claimId)', expected: '#(expected)' }

  Scenario: frequency window is inclusive - a prior exactly 7 days back still counts
    # MBR-00011 priors: CLM-00051 (03-15, 7 days back) and CLM-00052 (03-17) -> 3 occurrences.
    * def r = submitOne('MBR-00011', 'PRV-00001', '2026-03-22', ['DX-HYPERTENSION'], { procedureCode: 'PROC-OFFICE-VISIT-1', units: 1, billedAmount: 100.0 })
    * def expected = { status: 'ADJUSTED', winningAction: 'ADJUST', paidAmount: 34, patientResponsibility: 51, reasonCodes: ['CO-45', 'CO-97'], ruleCodes: ['ABUSE_EXCESSIVE_FREQUENCY'] }
    * call read(consistency) { claimId: '#(r.claimId)', expected: '#(expected)' }

  Scenario: day 8 drops out of the frequency window - legitimate
    * def r = submitOne('MBR-00011', 'PRV-00001', '2026-03-23', ['DX-HYPERTENSION'], { procedureCode: 'PROC-OFFICE-VISIT-1', units: 1, billedAmount: 100.0 })
    * def expected = { status: 'PAID', winningAction: 'APPROVE', paidAmount: 68, patientResponsibility: 17, reasonCodes: ['CO-45'], ruleCodes: [] }
    * call read(consistency) { claimId: '#(r.claimId)', expected: '#(expected)' }

  Scenario: repeat CBC exactly 30 days after CLM-00053 fires WASTE_DUPLICATE_SERVICE (alert only, full payment)
    * def r = submitOne('MBR-00012', 'PRV-00001', '2026-05-05', ['DX-CHECKUP'], { procedureCode: 'PROC-LAB-CBC', units: 1, billedAmount: 30.0 })
    * def expected = { status: 'PAID', winningAction: 'MANUAL_REVIEW', paidAmount: 20.4, patientResponsibility: 5.1, reasonCodes: ['CO-45'], ruleCodes: ['WASTE_DUPLICATE_SERVICE'] }
    * call read(consistency) { claimId: '#(r.claimId)', expected: '#(expected)' }

  Scenario: repeat CBC 31 days after CLM-00053 - legitimate
    * def r = submitOne('MBR-00012', 'PRV-00001', '2026-05-06', ['DX-CHECKUP'], { procedureCode: 'PROC-LAB-CBC', units: 1, billedAmount: 30.0 })
    * def expected = { status: 'PAID', winningAction: 'APPROVE', paidAmount: 20.4, patientResponsibility: 5.1, reasonCodes: ['CO-45'], ruleCodes: [] }
    * call read(consistency) { claimId: '#(r.claimId)', expected: '#(expected)' }

  Scenario: rebill of CLM-00050 one cent higher is a legitimate near miss for FRAUD_DUPLICATE_CLAIM
    Given url baseUrl + '/api/claims'
    And request
      """
      {
        memberId: 'MBR-00010', providerId: 'PRV-00001', encounterId: 'ENC-00010',
        payerId: 'PAYER-A', serviceDate: '2026-03-01',
        lines: [ { procedureCode: 'PROC-OFFICE-VISIT-1', units: 1, billedAmount: 100.01 } ]
      }
      """
    When method post
    Then status 201
    * def claimId = response.claimId
    * call read('classpath:features/_common/helpers.feature@submitClaim') { claimId: '#(claimId)' }
    # 100.01 -> 85.01 allowed -> 68.01 paid; patient 17.00
    * def expected = { status: 'PAID', winningAction: 'APPROVE', paidAmount: 68.01, patientResponsibility: 17, reasonCodes: ['CO-45'], ruleCodes: [] }
    * call read(consistency) { claimId: '#(claimId)', expected: '#(expected)' }

  Scenario: encounter of another member is accepted at create time but FRAUD_PHANTOM_BILLING denies it at submit
    # ENC-00001 belongs to MBR-00001 on 2026-04-10. The validator only checks that
    # the encounter exists, so the mismatch branch is reachable through the API.
    Given url baseUrl + '/api/claims'
    And request
      """
      {
        memberId: 'MBR-00010', providerId: 'PRV-00001', encounterId: 'ENC-00001',
        payerId: 'PAYER-A', serviceDate: '2026-03-01',
        lines: [ { procedureCode: 'PROC-OFFICE-VISIT-1', units: 1, billedAmount: 120.0 } ]
      }
      """
    When method post
    Then status 201
    * def claimId = response.claimId
    * call read('classpath:features/_common/helpers.feature@submitClaim') { claimId: '#(claimId)' }
    * def expected = { status: 'DENIED', winningAction: 'DENY', paidAmount: 0, patientResponsibility: 0, reasonCodes: ['CO-45', 'CO-29'], ruleCodes: ['FRAUD_PHANTOM_BILLING'] }
    * call read(consistency) { claimId: '#(claimId)', expected: '#(expected)' }

    Given url baseUrl + '/api/claims/' + claimId + '/alerts'
    When method get
    Then status 200
    And match response.items[0].evidence.mismatches == { memberMismatch: true, providerMismatch: false, dateMismatch: true }

  Scenario: an unsubmitted sibling DRAFT is not billing history - submitting one of two identical drafts pays
    * def body = { memberId: 'MBR-00001', providerId: 'PRV-00001', encounterId: 'ENC-00001', payerId: 'PAYER-A', serviceDate: '2026-04-10', lines: [ { procedureCode: 'PROC-OFFICE-VISIT-1', units: 1, billedAmount: 100.0 } ] }
    * def first = call read('classpath:features/_common/helpers.feature@createClaim') { body: '#(body)' }
    * def second = call read('classpath:features/_common/helpers.feature@createClaim') { body: '#(body)' }
    * match second.claim.status == 'DRAFT'
    * call read('classpath:features/_common/helpers.feature@submitClaim') { claimId: '#(first.claimId)' }
    * def expected = { status: 'PAID', winningAction: 'APPROVE', paidAmount: 68, patientResponsibility: 17, reasonCodes: ['CO-45'], ruleCodes: [] }
    * call read(consistency) { claimId: '#(first.claimId)', expected: '#(expected)' }
