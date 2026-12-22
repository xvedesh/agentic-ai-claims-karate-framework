@overlap @regression
Feature: Co-firing rules - the priority model picks one terminal outcome and every record agrees

  # docs/business-rules.md lists "Multi-rule co-firing examples". At baseline no
  # API scenario made two rules fire on one claim, so rulesEngine.compareScore()
  # never executed (see docs/quality/coverage-audit.md). Each scenario below
  # asserts the full rule set, the 835 amounts and the cross-record consistency.

  Background:
    * call read('classpath:features/_common/reset.feature')
    * configure headers = headers
    * def consistency = 'classpath:features/_common/consistency.feature'

  Scenario: exact rebill of a PAID lab claim - FRAUD_DUPLICATE_CLAIM (DENY) outranks WASTE_DUPLICATE_SERVICE
    # Seeded CLM-00053: MBR-00012 / PRV-00001 / 2026-04-05 / PROC-LAB-CBC x1 / $30, PAID.
    Given url baseUrl + '/api/encounters'
    And request { memberId: 'MBR-00012', providerId: 'PRV-00001', serviceDate: '2026-04-05', diagnosisCodes: [ 'DX-CHECKUP' ] }
    When method post
    Then status 201
    * def encounterId = response.encounterId

    Given url baseUrl + '/api/claims'
    And request
      """
      {
        memberId: 'MBR-00012', providerId: 'PRV-00001', encounterId: '#(encounterId)',
        payerId: 'PAYER-A', serviceDate: '2026-04-05',
        lines: [ { procedureCode: 'PROC-LAB-CBC', units: 1, billedAmount: 30.0 } ]
      }
      """
    When method post
    Then status 201
    * def claimId = response.claimId

    Given url baseUrl + '/api/claims/' + claimId + '/submit'
    When method post
    Then status 200
    * def expected = { status: 'DENIED', winningAction: 'DENY', paidAmount: 0, patientResponsibility: 0, reasonCodes: ['CO-45', 'CO-29'], ruleCodes: ['FRAUD_DUPLICATE_CLAIM', 'WASTE_DUPLICATE_SERVICE'] }
    * call read(consistency) { claimId: '#(claimId)', expected: '#(expected)' }

  Scenario: two bundle components and no encounter - FRAUD_PHANTOM_BILLING (DENY) outranks ABUSE_UNBUNDLING (ADJUST)
    Given url baseUrl + '/api/claims'
    And request
      """
      {
        memberId: 'MBR-00011', providerId: 'PRV-00003',
        payerId: 'PAYER-A', serviceDate: '2026-04-25',
        lines: [
          { procedureCode: 'PROC-PROC-LAP-A', units: 1, billedAmount: 500.0 },
          { procedureCode: 'PROC-PROC-LAP-B', units: 1, billedAmount: 500.0 }
        ]
      }
      """
    When method post
    Then status 201
    * def claimId = response.claimId

    Given url baseUrl + '/api/claims/' + claimId + '/submit'
    When method post
    Then status 200
    * def expected = { status: 'DENIED', winningAction: 'DENY', paidAmount: 0, patientResponsibility: 0, reasonCodes: ['CO-45', 'CO-29'], ruleCodes: ['FRAUD_PHANTOM_BILLING', 'ABUSE_UNBUNDLING'] }
    * call read(consistency) { claimId: '#(claimId)', expected: '#(expected)' }

  Scenario: 10 CBC units five days after a CBC - MUE (ADJUST) outranks WASTE_DUPLICATE_SERVICE (MANUAL_REVIEW)
    # Frequency edit for PROC-LAB-CBC is 7 days / max 2: CLM-00053 + this claim = 2, so it must NOT fire.
    Given url baseUrl + '/api/encounters'
    And request { memberId: 'MBR-00012', providerId: 'PRV-00001', serviceDate: '2026-04-10', diagnosisCodes: [ 'DX-CHECKUP' ] }
    When method post
    Then status 201
    * def encounterId = response.encounterId

    Given url baseUrl + '/api/claims'
    And request
      """
      {
        memberId: 'MBR-00012', providerId: 'PRV-00001', encounterId: '#(encounterId)',
        payerId: 'PAYER-A', serviceDate: '2026-04-10',
        lines: [ { procedureCode: 'PROC-LAB-CBC', units: 10, billedAmount: 300.0 } ]
      }
      """
    When method post
    Then status 201
    * def claimId = response.claimId

    Given url baseUrl + '/api/claims/' + claimId + '/submit'
    When method post
    Then status 200
    # 300 billed -> 255 allowed -> 204 plan share -> halved to 102; patient owes 153
    * def expected = { status: 'ADJUSTED', winningAction: 'ADJUST', paidAmount: 102, patientResponsibility: 153, reasonCodes: ['CO-45', 'CO-97'], ruleCodes: ['WASTE_MEDICALLY_UNLIKELY_UNITS', 'WASTE_DUPLICATE_SERVICE'] }
    * call read(consistency) { claimId: '#(claimId)', expected: '#(expected)' }

  Scenario: two MRI units without a supporting Dx - ADJUST outranks MANUAL_REVIEW, payment is reduced
    # ENC-00011: MBR-00012 / PRV-00002 (RADIOLOGY) / 2026-05-01 / DX-CHECKUP only.
    Given url baseUrl + '/api/claims'
    And request
      """
      {
        memberId: 'MBR-00012', providerId: 'PRV-00002', encounterId: 'ENC-00011',
        payerId: 'PAYER-A', serviceDate: '2026-05-01',
        lines: [ { procedureCode: 'PROC-IMG-MRI-BRAIN', units: 2, billedAmount: 1000.0 } ]
      }
      """
    When method post
    Then status 201
    * def claimId = response.claimId

    Given url baseUrl + '/api/claims/' + claimId + '/submit'
    When method post
    Then status 200
    # 1000 billed -> 850 allowed -> 680 plan share -> halved to 340; patient owes 510
    * def expected = { status: 'ADJUSTED', winningAction: 'ADJUST', paidAmount: 340, patientResponsibility: 510, reasonCodes: ['CO-45', 'CO-97'], ruleCodes: ['WASTE_MEDICALLY_UNLIKELY_UNITS', 'WASTE_UNNECESSARY_PATTERN'] }
    * call read(consistency) { claimId: '#(claimId)', expected: '#(expected)' }
