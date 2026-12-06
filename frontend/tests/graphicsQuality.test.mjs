import { test } from 'node:test';
import assert from 'node:assert/strict';
import { QUALITY_ORDER, QUALITY_PRESETS, detectQuality } from '../src/utils/graphicsQuality.js';

const gpu = (renderer, maxTexture = 16384) => ({ renderer, vendor: '', maxTexture, webgl2: true });
const nav = (extra = {}) => ({ hardwareConcurrency: 8, deviceMemory: 8, userAgent: 'X11; Linux x86_64', ...extra });

test('software renderers get Low', () => {
  for (const r of ['Google SwiftShader', 'llvmpipe (LLVM 17.0.6, 256 bits)', 'Microsoft Basic Render Driver']) {
    assert.equal(detectQuality(gpu(r), nav()).id, 'low', r);
  }
});

test('no WebGL gets Low', () => {
  assert.equal(detectQuality(null, nav()).id, 'low');
});

test('older integrated and mobile GPUs get Balanced', () => {
  assert.equal(detectQuality(gpu('ANGLE (Intel, Intel(R) UHD Graphics 620, D3D11)'), nav()).id, 'balanced');
  assert.equal(detectQuality(gpu('ANGLE (Intel, Intel(R) HD Graphics 520, D3D11)'), nav()).id, 'balanced');
  assert.equal(detectQuality(gpu('Adreno (TM) 740'), nav({ userAgent: 'Android 14; Mobile' })).id, 'balanced');
});

test('current integrated GPUs keep High', () => {
  for (const r of ['Mesa Intel(R) Arc(tm) Graphics (LNL)', 'ANGLE (Intel, Intel(R) Iris(R) Xe Graphics, D3D11)',
                   'AMD Radeon(TM) Graphics', 'AMD Radeon 780M Graphics']) {
    assert.equal(detectQuality(gpu(r), nav()).id, 'high', r);
  }
});

test('dedicated GPUs get High, never Ultra', () => {
  const d = detectQuality(gpu('ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11)'), nav());
  assert.equal(d.id, 'high');
  assert.match(d.reason, /RTX 4070/);
});

test('little memory or few cores lowers the tier', () => {
  assert.equal(detectQuality(gpu('NVIDIA GeForce GTX 1050'), nav({ deviceMemory: 2 })).id, 'low');
  assert.equal(detectQuality(gpu('NVIDIA GeForce GTX 1050'), nav({ hardwareConcurrency: 4 })).id, 'balanced');
  assert.equal(detectQuality(gpu('Some GPU', 4096), nav()).id, 'low');
});

test('presets get monotonically heavier', () => {
  const sse = QUALITY_ORDER.map(id => QUALITY_PRESETS[id].googleSse);
  assert.deepEqual(sse, [...sse].sort((a, b) => b - a));
  const cache = QUALITY_ORDER.map(id => QUALITY_PRESETS[id].googleCacheMb);
  assert.deepEqual(cache, [...cache].sort((a, b) => a - b));
  assert.equal(QUALITY_PRESETS.low.google3d, false);
  for (const id of QUALITY_ORDER) {
    assert.deepEqual(Object.keys(QUALITY_PRESETS[id]).sort(), Object.keys(QUALITY_PRESETS.high).sort(), id);
  }
});

test('GPU names are shortened for display', () => {
  const d = detectQuality(gpu('ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 (0x00002786) Direct3D11 vs_5_0 ps_5_0, D3D11)'), nav());
  assert.equal(d.reason, 'dedicated GPU (NVIDIA GeForce RTX 4070)');
  const s = detectQuality(gpu('ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)'), nav());
  assert.equal(s.id, 'low');
  assert.ok(s.reason.length < 80, s.reason);
});
