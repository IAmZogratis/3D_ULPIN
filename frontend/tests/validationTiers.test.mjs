import { test } from 'node:test';
import assert from 'node:assert/strict';
import { tiersFromReport, unreachableTiers } from '../src/utils/validationTiers.js';

const report = { checks: [
  { id: 'CHK_2D_RING', name: '2D Ring', status: 'PASS', detail: 'ok' },
  { id: 'CHK_2D_AREA', name: 'Area', status: 'PASS', detail: 'ok' },
  { id: 'CHK_3D_SOLID', name: 'Solid', status: 'PASS', detail: 'ok' },
  { id: 'CHK_VERT_BOUNDS', name: 'Bounds', status: 'PASS', detail: 'ok' },
  { id: 'CHK_FLOOR_ORDER', name: 'Floors', status: 'FAIL', detail: 'overlap' },
  { id: 'CHK_PARCEL_CONTAIN', name: 'Parcel', status: 'SKIP', detail: 'no parcel' },
] };

test('tiers follow the real checks', () => {
  const t = Object.fromEntries(tiersFromReport('B1', report).map(x => [x.tier, x]));
  assert.equal(t.T0.status, 'PASS');
  assert.equal(t.T1.status, 'PASS');
  assert.equal(t.T1.passed.length, 3);
  assert.equal(t.T2.status, 'FAIL');
  assert.deepEqual(t.T2.findings.map(f => f.severity), ['FAIL', 'UNVERIFIABLE']);
  assert.equal(t.T2.findings[0].finding_id, 'B1:CHK_FLOOR_ORDER');
});

test('tiers without checks are never PASS', () => {
  const t = Object.fromEntries(tiersFromReport('B1', report).map(x => [x.tier, x]));
  for (const id of ['T3', 'T4']) {
    assert.equal(t[id].status, 'UNVERIFIABLE');
    assert.equal(t[id].findings.length, 1);
  }
  const empty = tiersFromReport('B1', { checks: [] });
  assert.ok(empty.every(x => x.status === 'UNVERIFIABLE'));
});

test('unreachable backend gives unverifiable tiers with the reason', () => {
  const t = unreachableTiers('B1', 'Backend unreachable');
  assert.ok(t.every(x => x.status === 'UNVERIFIABLE' && x.findings[0].message === 'Backend unreachable'));
});
