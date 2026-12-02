// Half resolution while the camera moves (motion.js), and that the viewer runs it on every frame's
// end. Run by tests/test_viewer.py with Node's own test runner, so no npm package is needed.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { MOVING_SHARE, STILL_MS, createMotionScale, transformMoved } from '../../app/viewer/motion.js';

const IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];

test('moving drops to half the resting ratio at once, and still for 250 ms brings it back', () => {
    assert.equal(STILL_MS, 250);
    assert.equal(MOVING_SHARE, 0.5);
    const scale = createMotionScale(1.5);
    assert.deepEqual(scale.step(false, 0), { ratio: 1.5, changed: false, waiting: false });
    assert.deepEqual(scale.step(true, 16), { ratio: 0.75, changed: true, waiting: true });
    assert.deepEqual(scale.step(true, 32), { ratio: 0.75, changed: false, waiting: true });
    // Still, but not for long enough: it stays at half and asks for more frames.
    assert.deepEqual(scale.step(false, 48), { ratio: 0.75, changed: false, waiting: true });
    assert.deepEqual(scale.step(false, 32 + 249), { ratio: 0.75, changed: false, waiting: true });
    // A move in the wait starts it again.
    scale.step(true, 200);
    assert.deepEqual(scale.step(false, 440), { ratio: 0.75, changed: false, waiting: true });
    assert.deepEqual(scale.step(false, 450), { ratio: 1.5, changed: true, waiting: false });
    assert.deepEqual(scale.step(false, 2000), { ratio: 1.5, changed: false, waiting: false });
});

test('property: at any frame rate the ratio is half while moving and full 250 ms after the last move', () => {
    let seed = 7;
    const random = () => {
        seed = (seed * 1664525 + 1013904223) >>> 0;
        return seed / 4294967296;
    };
    for (let run = 0; run < 40; run++) {
        const resting = [1, 1.25, 1.5, 2][run % 4];
        const scale = createMotionScale(resting);
        let now = 0;
        let lastMove = -Infinity;
        let ratio = resting;
        for (let frame = 0; frame < 400; frame++) {
            now += 4 + random() * 60;
            const moved = random() < 0.3;
            if (moved) {
                lastMove = now;
            }
            const state = scale.step(moved, now);
            const expected = now - lastMove < STILL_MS ? resting * MOVING_SHARE : resting;
            assert.equal(state.ratio, expected, `run ${run} frame ${frame}`);
            assert.equal(state.changed, state.ratio !== ratio);
            assert.equal(state.waiting, state.ratio !== resting);
            ratio = state.ratio;
        }
    }
});

test('a turn or a step of the camera counts as moving, a rounding error does not', () => {
    const still = [...IDENTITY];
    assert.equal(transformMoved(IDENTITY, still, 4), false);
    assert.equal(transformMoved(IDENTITY, IDENTITY.map((v, i) => (i === 12 ? v + 1e-7 : v)), 4), false);
    assert.equal(transformMoved(IDENTITY, IDENTITY.map((v, i) => (i === 12 ? v + 0.01 : v)), 4), true);
    const turned = [...IDENTITY];
    turned[0] = Math.cos(0.01);
    turned[2] = -Math.sin(0.01);
    assert.equal(transformMoved(IDENTITY, turned, 4), true);
    // The position's part scales with the scene: a tiny step in a huge scene is still.
    assert.equal(transformMoved(IDENTITY, IDENTITY.map((v, i) => (i === 13 ? v + 0.001 : v)), 1000), false);
});

test('the viewer runs it on every frame end, from the camera, and never stores it', () => {
    const viewer = readFileSync(new URL('../../app/viewer/viewer.js', import.meta.url), 'utf8');
    assert.match(viewer, /app\.on\('frameend'/);
    assert.match(viewer, /camera\.getWorldTransform\(\)/);
    assert.match(viewer, /device\.maxPixelRatio = state\.ratio;\s+resize\(\);/);
    assert.match(viewer, /app\.renderNextFrame = true/);
    const motion = readFileSync(new URL('../../app/viewer/motion.js', import.meta.url), 'utf8');
    for (const code of [viewer, motion]) {
        assert.doesNotMatch(code, /localStorage|sessionStorage|document\.cookie/);
    }
});
