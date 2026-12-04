// navigate.js's own maths and bookkeeping: the orbit's point, reading the camera's yaw and pitch,
// what a left drag does, double taps, the joysticks' places and who drives the camera. The
// engine's controls themselves are tested in camera-controls.test.mjs.
// Run by tests/test_viewer.py with Node's own test runner, so no npm package is needed.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { forwardOf } from '../../app/viewer/cameras.js';
import {
    MOVE_KEYS, PIVOT_NEAREST, ZOOM_RANGE, applyWalk, cameraDriver, doubleTaps, joystickSpot, leftButtonFor, orbitPivot,
    yawPitchOfAxes,
} from '../../app/viewer/navigate.js';

const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

function seeded(seed) {
    let state = seed >>> 0;
    return () => {
        state = (state * 1664525 + 1013904223) >>> 0;
        return state / 2 ** 32;
    };
}

test("the orbit turns around the point ahead that's as far as the middle of the scene", () => {
    const view = { position: [0, 0, 0], yaw: 0, pitch: 0, sceneLength: 4 };
    // Looking along -z at a middle 3 ahead and 1 to the side: the point is 3 ahead.
    assert.deepEqual(orbitPivot(view, [1, 0, -3]), [0, 0, -3]);
    // A middle behind the camera still gives a point in front, PIVOT_NEAREST scene lengths ahead.
    assert.deepEqual(orbitPivot(view, [0, 0, 5]), [0, 0, -PIVOT_NEAREST * 4]);
    // And a middle further than the zoom allows gives the zoom's far end.
    assert.deepEqual(orbitPivot(view, [0, 0, -1000]), [0, 0, -ZOOM_RANGE[1] * 4]);
});

test('property: the orbit point is always on the line of sight, in front, within the zoom', () => {
    const random = seeded(7);
    for (let i = 0; i < 300; i++) {
        const view = {
            position: [random() * 10 - 5, random() * 10 - 5, random() * 10 - 5],
            yaw: random() * 720 - 360,
            pitch: random() * 178 - 89,
            sceneLength: 0.1 + random() * 20,
        };
        const centre = [random() * 40 - 20, random() * 40 - 20, random() * 40 - 20];
        const pivot = orbitPivot(view, centre);
        const offset = [pivot[0] - view.position[0], pivot[1] - view.position[1], pivot[2] - view.position[2]];
        const reach = Math.hypot(...offset);
        assert.ok(dot(offset, forwardOf(view.yaw, view.pitch)) > reach * (1 - 1e-9), 'on the line of sight');
        assert.ok(reach >= PIVOT_NEAREST * view.sceneLength * (1 - 1e-9), `not nearer than PIVOT_NEAREST: ${reach}`);
        assert.ok(reach <= ZOOM_RANGE[1] * view.sceneLength * (1 + 1e-9), `not past the zoom: ${reach}`);
    }
});

test("property: the yaw and pitch read off the camera's axes are the ones it was turned by", () => {
    const random = seeded(11);
    for (let i = 0; i < 300; i++) {
        const yaw = random() * 360 - 180;
        const pitch = random() * 180 - 90;
        const y = (yaw * Math.PI) / 180;
        const right = [Math.cos(y), 0, -Math.sin(y)];
        const read = yawPitchOfAxes(forwardOf(yaw, pitch), right);
        assert.ok(Math.abs(read.yaw - yaw) < 1e-9, `yaw ${read.yaw} vs ${yaw}`);
        assert.ok(Math.abs(read.pitch - pitch) < 1e-6, `pitch ${read.pitch} vs ${pitch}`);
    }
    // Straight down still has its heading, from the right direction.
    const down = yawPitchOfAxes([0, -1, 0], [0, 0, -1]);
    assert.ok(Math.abs(down.yaw - 90) < 1e-9 && Math.abs(down.pitch + 90) < 1e-9, JSON.stringify(down));
});

test('a left drag looks around, and pans with Shift held', () => {
    assert.equal(leftButtonFor(false), 'look');
    assert.equal(leftButtonFor(true), 'pan');
});

test('walking keeps the wheel on a laptop and leaves a touch screen to its joysticks', () => {
    const laptop = { enableFly: false, enableOrbit: true, leftButton: 'orbit' };
    applyWalk(laptop, false);
    assert.deepEqual(laptop, { enableFly: true, enableOrbit: true, leftButton: 'look' });
    const phone = { enableFly: false, enableOrbit: true, leftButton: 'orbit' };
    applyWalk(phone, true);
    assert.deepEqual(phone, { enableFly: true, enableOrbit: false, leftButton: 'look' });
});

test('WASD, the arrows, Q and E are the keys that move and take the camera back from the tour', () => {
    for (const code of ['KeyW', 'KeyA', 'KeyS', 'KeyD', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'KeyQ', 'KeyE']) {
        assert.ok(MOVE_KEYS.has(code), code);
    }
    for (const code of ['Space', 'KeyH', 'KeyP', 'ShiftLeft']) {
        assert.ok(!MOVE_KEYS.has(code), code);
    }
});

test('two quick taps in one place are a double tap, and nothing else is', () => {
    const tapAt = (taps, id, x, y, start, ms = 60, slide = 0) => {
        taps.down(id, x, y, start);
        taps.move(id, x + slide, y);
        return taps.up(id, x + slide, y, start + ms);
    };
    let taps = doubleTaps();
    assert.equal(tapAt(taps, 1, 100, 100, 0), false);
    assert.equal(tapAt(taps, 2, 105, 102, 200), true, 'the second tap');
    // A third tap starts counting again.
    assert.equal(tapAt(taps, 3, 105, 102, 400), false);

    taps = doubleTaps();
    tapAt(taps, 1, 100, 100, 0);
    assert.equal(tapAt(taps, 2, 100, 100, 1000), false, 'too slow');

    taps = doubleTaps();
    tapAt(taps, 1, 100, 100, 0);
    assert.equal(tapAt(taps, 2, 200, 100, 150), false, 'too far apart');

    taps = doubleTaps();
    tapAt(taps, 1, 100, 100, 0);
    assert.equal(tapAt(taps, 2, 100, 100, 150, 60, 40), false, 'the second one is a drag');

    taps = doubleTaps();
    tapAt(taps, 1, 100, 100, 0, 900);
    assert.equal(tapAt(taps, 2, 100, 100, 1000), false, 'the first one is a long press');

    // Two fingers down together are never taps.
    taps = doubleTaps();
    tapAt(taps, 1, 100, 100, 0);
    taps.down(2, 100, 100, 150);
    taps.down(3, 200, 100, 160);
    assert.equal(taps.up(2, 100, 100, 200), false, 'a finger of a pinch');
    assert.equal(taps.up(3, 200, 100, 210), false);
    assert.equal(tapAt(taps, 4, 100, 100, 300), false, 'the pinch broke the pair');
    assert.equal(tapAt(taps, 5, 100, 100, 450), true, 'and counting starts again');

    taps = doubleTaps();
    tapAt(taps, 1, 100, 100, 0);
    taps.down(2, 100, 100, 150);
    taps.cancel(2);
    assert.equal(tapAt(taps, 3, 100, 100, 250), false, 'a cancelled touch breaks the pair');
});

test("the joysticks sit where the engine says, inside the viewer's box, and hide when let go", () => {
    assert.deepEqual(joystickSpot([120, 600, 130, 560], { left: 20, top: 100 }), { base: [100, 500], knob: [110, 460] });
    assert.equal(joystickSpot([-1, -1, -1, -1], { left: 0, top: 0 }), null);
});

test('the camera goes back to the controls once each time the tour or a borrower lets go', () => {
    let backs = 0;
    const driver = cameraDriver(() => {
        backs += 1;
    });
    assert.equal(driver.current, 'controls');
    assert.equal(driver.update(false, false), 'controls');
    assert.equal(backs, 0, 'nothing to hand back at the start');
    assert.equal(driver.update(true, false), 'tour');
    assert.equal(driver.update(true, false), 'tour');
    assert.equal(driver.update(false, false), 'controls');
    assert.equal(backs, 1, 'once when the tour stops');
    assert.equal(driver.update(false, false), 'controls');
    assert.equal(backs, 1, 'and not again');
    // A borrower beats the tour, and the camera comes back once it lets go.
    assert.equal(driver.update(true, true), 'borrowed');
    assert.equal(driver.update(false, true), 'borrowed');
    assert.equal(backs, 1);
    assert.equal(driver.update(false, false), 'controls');
    assert.equal(backs, 2);
    // handBack sees the controls already in charge.
    const seen = [];
    const watched = cameraDriver(() => seen.push(watched.current));
    watched.update(true, false);
    watched.update(false, false);
    assert.deepEqual(seen, ['controls']);
});
