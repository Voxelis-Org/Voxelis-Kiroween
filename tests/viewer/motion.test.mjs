// The camera-moved check (motion.js), and that the viewer keeps one canvas size: it asks for the
// next frame while the camera moves and resizes the canvas only when its container changes size.
// Run by tests/test_viewer.py with Node's own test runner, so no npm package is needed.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { transformMoved } from '../../app/viewer/motion.js';

const IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
const viewer = readFileSync(new URL('../../app/viewer/viewer.js', import.meta.url), 'utf8');
const motion = readFileSync(new URL('../../app/viewer/motion.js', import.meta.url), 'utf8');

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

test('property: noise under the limits is still, and one entry past them is moving', () => {
    let seed = 11;
    const random = () => {
        seed = (seed * 1664525 + 1013904223) >>> 0;
        return seed / 4294967296;
    };
    for (let run = 0; run < 500; run++) {
        const length = 0.1 + random() * 100;
        const base = Array.from({ length: 16 }, () => (random() - 0.5) * 20);
        const limit = (i) => (i >= 12 && i <= 14 ? 1e-5 * length : 1e-5);
        const noisy = base.map((v, i) => v + (random() - 0.5) * limit(i));
        assert.equal(transformMoved(base, noisy, length), false, `run ${run}`);
        const i = Math.floor(random() * 16);
        const moved = [...base];
        moved[i] += (random() < 0.5 ? -1 : 1) * limit(i) * (1.5 + random() * 100);
        assert.equal(transformMoved(base, moved, length), true, `run ${run} entry ${i}`);
    }
});

test('the viewer sets one pixel ratio, at most 1.5, and resizes the canvas only with its container', () => {
    assert.match(viewer, /const MAX_PIXEL_RATIO_TOUCH = 1\.5;/);
    assert.match(viewer, /const MAX_PIXEL_RATIO_MOUSE = 1\.5;/);
    assert.equal(viewer.match(/maxPixelRatio\s*=/g).length, 1);
    assert.match(viewer, /device\.maxPixelRatio = Math\.min\(window\.devicePixelRatio \|\| 1, touch \? MAX_PIXEL_RATIO_TOUCH : MAX_PIXEL_RATIO_MOUSE\);/);
    // resize() runs from the ResizeObserver on the container and once at the start, nowhere else.
    assert.match(viewer, /new ResizeObserver\(resize\)/);
    assert.equal(viewer.match(/\bresize\(\);/g).length, 1);
    assert.equal(viewer.match(/resizeCanvas\(/g).length, 1);
    assert.doesNotMatch(viewer, /setResolution|createMotionScale/);
    assert.doesNotMatch(motion, /createMotionScale|STILL_MS|MOVING_SHARE|export const/);
});

test('every frame end asks for the next frame while the camera moves, and never resizes', () => {
    const start = viewer.indexOf("app.on('frameend'");
    assert.ok(start > 0);
    const handler = viewer.slice(start, viewer.indexOf('});', start));
    assert.match(handler, /camera\.getWorldTransform\(\)/);
    assert.match(handler, /transformMoved\(now, lastTransform, view\?\.sceneLength \?\? 1\)/);
    assert.match(handler, /app\.renderNextFrame = true;/);
    assert.doesNotMatch(handler, /maxPixelRatio|resize/);
    for (const code of [viewer, motion]) {
        assert.doesNotMatch(code, /localStorage|sessionStorage|document\.cookie/);
    }
});
