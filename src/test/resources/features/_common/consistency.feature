@ignore
Feature: Cross-record consistency helper - decision, amount, alerts and lifecycle must agree

  # Usage:
  #   * call read('classpath:features/_common/consistency.feature') { claimId: '#(claimId)', expected: '#(expected)' }
  # where expected = { status, winningAction, paidAmount, patientResponsibility, reasonCodes, ruleCodes }
  #
  # Baseline gap this closes: single-rule features asserted the adjudication
  # OR the alert list, never that claim status, 835 amounts, alert records,
  # adjudication.alerts and the event log tell the same story.

  Background:
    * configure headers = headers
    * def toCents = function(n){ return Math.round(n * 100) }

  Scenario: one claim is consistent across every read endpoint
    Given url baseUrl + '/api/claims/' + claimId
    When method get
    Then status 200
    * def claim = response
    And match claim.status == expected.status
    And match claim.statusHistory[*].status == ['DRAFT', 'SUBMITTED', 'VALIDATED', '#(expected.status)']

    Given url baseUrl + '/api/claims/' + claimId + '/adjudication'
    When method get
    Then status 200
    * def adj = response
    And match adj.status == expected.status
    And match adj.winningAction == expected.winningAction
    And match adj.paidAmount == expected.paidAmount
    And match adj.patientResponsibility == expected.patientResponsibility
    And match adj.reasonCodes == expected.reasonCodes
    And match adj.trn == claim.correlationId
    * def co45 = karate.filter(adj.adjustments, function(a){ return a.reasonCode == 'CO-45' })
    * def writedown = co45.length > 0 ? co45[0].amount : 0
    And match toCents(adj.billedAmount) == toCents(adj.allowedAmount) + toCents(writedown)
    # allowed = paid + patient responsibility for every non-DENIED outcome; DENIED pays and bills nothing
    * def splitCents = adj.status == 'DENIED' ? toCents(adj.allowedAmount) : toCents(adj.paidAmount) + toCents(adj.patientResponsibility)
    And match toCents(adj.allowedAmount) == splitCents
    * def deniedSplit = adj.status == 'DENIED' ? toCents(adj.paidAmount) + toCents(adj.patientResponsibility) : 0
    And match deniedSplit == 0

    Given url baseUrl + '/api/claims/' + claimId + '/alerts'
    When method get
    Then status 200
    * def alerts = response.items
    * def byValue = function(a, b){ return a < b ? -1 : a > b ? 1 : 0 }
    * def sortedRuleCodes = karate.map(alerts, function(a){ return a.ruleCode }).sort(byValue)
    * def expectedRuleCodes = karate.map(expected.ruleCodes, function(x){ return x }).sort(byValue)
    And match sortedRuleCodes == expectedRuleCodes
    * def sortedAlertIds = karate.map(alerts, function(a){ return a.alertId }).sort(byValue)
    * def adjAlertIds = karate.map(adj.alerts, function(x){ return x }).sort(byValue)
    And match sortedAlertIds == adjAlertIds
    # karate's `match each` rejects an empty list, and an APPROVE claim has no alerts
    * def foreignAlerts = karate.filter(alerts, function(a){ return a.claimId != claimId })
    And match foreignAlerts == []

    Given url baseUrl + '/api/pipeline/events'
    And param claimId = claimId
    When method get
    Then status 200
    * def events = response.items
    And match events == '#[_ > 0]'
    And match each events[*].correlationId == adj.trn
    * def raised = karate.filter(events, function(e){ return e.eventType == 'ALERT_RAISED' })
    And match karate.sizeOf(raised) == karate.sizeOf(alerts)
    * def adjudicated = karate.filter(events, function(e){ return e.eventType == 'CLAIM_ADJUDICATED' })
    And match adjudicated == '#[1]'
    And match adjudicated[0].metadata.terminalStatus == expected.status
    And match adjudicated[0].metadata.paidAmount == expected.paidAmount
    And match adjudicated[0].metadata.alertCount == karate.sizeOf(alerts)
