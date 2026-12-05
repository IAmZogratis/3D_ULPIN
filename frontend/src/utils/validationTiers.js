/**
 * Map the backend topology report (POST /api/validation/run) onto the console's
 * T0–T4 tiers. A tier with no checks is UNVERIFIABLE, never PASS: nothing was
 * verified, so nothing passes ("zero silent PASS").
 */
export const TIER_DEFS = [
  { tier: 'T0', name: 'Data Integrity & Schema', checks: ['CHK_VERT_BOUNDS'] },
  { tier: 'T1', name: 'Geometric Validity', checks: ['CHK_2D_RING', 'CHK_2D_AREA', 'CHK_3D_SOLID'] },
  { tier: 'T2', name: 'Cadastral Topology & Containment', checks: ['CHK_FLOOR_ORDER', 'CHK_PARCEL_CONTAIN'] },
  { tier: 'T3', name: 'Plan-vs-As-Built Reconciliation', checks: [],
    unverifiable: 'No approved building plan is linked to this record, so plan-vs-as-built cannot be checked.' },
  { tier: 'T4', name: 'Administrative & Rights Consistency', checks: [],
    unverifiable: 'No rights (RRR) records are linked to this building, so administrative checks cannot run.' },
];

const SEVERITY = { FAIL: 'FAIL', WARN: 'WARN', SKIP: 'UNVERIFIABLE' };

export function tierStatus(checks) {
  if (!checks.length) return 'UNVERIFIABLE';
  if (checks.some(c => c.status === 'FAIL')) return 'FAIL';
  if (checks.some(c => c.status === 'WARN')) return 'WARN';
  if (checks.every(c => c.status === 'SKIP')) return 'UNVERIFIABLE';
  return 'PASS';
}

export function tiersFromReport(buildingId, report) {
  const byId = Object.fromEntries((report?.checks || []).map(c => [c.id, c]));
  return TIER_DEFS.map(def => {
    const checks = def.checks.map(id => byId[id]).filter(Boolean);
    const findings = checks.filter(c => c.status !== 'PASS').map(c => ({
      finding_id: `${buildingId}:${c.id}`,
      finding_type: c.name,
      severity: SEVERITY[c.status] || c.status,
      message: c.detail,
      rule_id: c.id,
    }));
    if (!checks.length && def.unverifiable) {
      findings.push({ finding_id: `${buildingId}:${def.tier}:UNVERIFIABLE`, finding_type: 'Not verifiable',
                      severity: 'UNVERIFIABLE', message: def.unverifiable, rule_id: def.tier });
    }
    return { tier: def.tier, name: def.name, status: tierStatus(checks), findings,
             passed: checks.filter(c => c.status === 'PASS') };
  });
}

export function unreachableTiers(buildingId, message) {
  return TIER_DEFS.map(def => ({
    tier: def.tier, name: def.name, status: 'UNVERIFIABLE', passed: [],
    findings: [{ finding_id: `${buildingId}:${def.tier}:OFFLINE`, finding_type: 'Validation not run',
                 severity: 'UNVERIFIABLE', message, rule_id: def.tier }],
  }));
}
