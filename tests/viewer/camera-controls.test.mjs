// The engine's own camera controls as the viewer sets them up, run for real in Node: the pinned
// engine and vendor/camera-controls.mjs, as scripts/fetch_viewer_engine.py writes them, on the
// engine's NullGraphicsDevice, fed pointer, wheel and key events by hand. Skipped until the fetch
// step has run, because git ignores vendor/.
// Run by tests/test_viewer.py with Node's own test runner, so no npm package is needed.

import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { test } from 'node:test';

import { forwardOf } from '../../app/viewer/cameras.js';
import { MOVE_SPEED, configure, createNavigation, keepKeysInside, orbitPivot } from '../../app/viewer/navigate.js';

const VENDOR = new URL('../../app/viewer/vendor/', import.meta.url);
const fetched = existsSync(new URL('camera-controls.mjs', VENDOR)) && existsSync(new URL('playcanvas.min.mjs', VENDOR));
const skip = fetched ? false : 'run uv run python scripts/fetch_viewer_engine.py first';

// Just enough of a browser for the engine's input sources: a window that hears keys, a canvas
// that hears pointers, and no gamepads.
const WIDTH = 800;
const HEIGHT = 600;
globalThis.window = Object.assign(new EventTarget(), { innerWidth: WIDTH, innerHeight: HEIGHT, devicePixelRatio: 1 });
globalThis.navigator.getGamepads = () => [];

const pc = fetched ? await import(new URL('playcanvas.min.mjs', VENDOR)) : null;
const { CameraControls } = fetched ? await import(new URL('camera-controls.mjs', VENDOR)) : {};

const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const unit = (a) => a.map((value) => value / Math.hypot(...a));
const xyz = (v) => [v.x, v.y, v.z];

// A viewer's camera with the controls on it, at a start like startView's: 1 scene length is 4
// units, the camera stands at (0, 1, 4) looking along -z, a little down, and the middle of the
// scene is 3 ahead of it.
function rig({ touch = false } = {}) {
    const canvas = Object.assign(new EventTarget(), {
        width: WIDTH, height: HEIGHT, clientWidth: WIDTH, clientHeight: HEIGHT, style: {},
        getBoundingClientRect: () => ({ left: 0, top: 0, x: 0, y: 0, width: WIDTH, height: HEIGHT, right: WIDTH, bottom: HEIGHT }),
        setPointerCapture() {},
        releasePointerCapture() {},
    });
    const inside = new EventTarget();
    const container = Object.assign(new EventTarget(), { contains: (node) => node === container || node === inside || node === canvas });
    const options = new pc.AppOptions();
    options.graphicsDevice = new pc.NullGraphicsDevice(canvas);
    options.componentSystems = [pc.CameraComponentSystem, pc.ScriptComponentSystem];
    const app = new pc.AppBase(canvas);
    app.init(options);
    const camera = new pc.Entity('camera');
    camera.addComponent('camera', { fov: 60 });
    app.root.addChild(camera);
    const view = { position: [0, 1, 4], yaw: 0, pitch: -10, fov: 60, sceneLength: 4, centre: [0.5, 0.5, 1] };
    const yawQ = new pc.Quat();
    const pitchQ = new pc.Quat();
    // viewer.js's place().
    const place = () => {
        camera.setPosition(...view.position);
        yawQ.setFromAxisAngle(pc.Vec3.UP, view.yaw);
        pitchQ.setFromAxisAngle(pc.Vec3.RIGHT, view.pitch);
        camera.setRotation(yawQ.mul(pitchQ));
    };
    camera.addComponent('script');
    const controls = camera.script.create(CameraControls);
    configure(controls, view.sceneLength, pc.Vec2);
    const nav = createNavigation({ controls, camera, Vec3: pc.Vec3, view, centre: view.centre, touch, place });
    nav.setMode('orbit');
    const unkeep = keepKeysInside(controls._desktopInput, container, window);

    const run = (frames = 120) => {
        for (let i = 0; i < frames; i++) {
            app.update(1 / 60);
        }
    };
    const pointer = (type, { id = 1, kind = 'mouse', button = 0, x, y }) => {
        canvas.dispatchEvent(Object.assign(new Event(type), {
            pointerId: id, pointerType: kind, button, clientX: x, clientY: y, screenX: x, screenY: y, offsetX: x, offsetY: y,
        }));
    };
    // A drag by one or more pointers, from and to [x, y] each, a frame between moves.
    const drag = (paths, { kind = 'mouse', button = 0, steps = 10 } = {}) => {
        paths.forEach(([from], i) => pointer('pointerdown', { id: i + 1, kind, button, x: from[0], y: from[1] }));
        for (let s = 1; s <= steps; s++) {
            paths.forEach(([from, to], i) => pointer('pointermove', {
                id: i + 1, kind, button, x: from[0] + ((to[0] - from[0]) * s) / steps, y: from[1] + ((to[1] - from[1]) * s) / steps,
            }));
            run(1);
        }
        paths.forEach(([, to], i) => pointer('pointerup', { id: i + 1, kind, button, x: to[0], y: to[1] }));
        run();
    };
    const wheel = (deltaY) => {
        canvas.dispatchEvent(Object.assign(new Event('wheel', { cancelable: true }), { deltaY, deltaMode: 0 }));
    };
    // A key event on the window, as if pressed with target focused.
    const key = (type, code, target = inside, extra = {}) => {
        const event = Object.assign(new Event(type), { code, key: extra.key ?? code, altKey: false, metaKey: false, ...extra });
        Object.defineProperty(event, 'target', { value: target });
        window.dispatchEvent(event);
    };
    const hold = (code, seconds, target = inside) => {
        key('keydown', code, target);
        run(Math.round(seconds * 60));
        key('keyup', code, target);
        run();
    };
    const pose = () => ({ position: xyz(camera.getPosition()), forward: xyz(camera.forward), focus: xyz(controls.focusPoint) });
    const done = () => {
        unkeep();
        app.destroy();
    };
    return { app, canvas, container, camera, controls, nav, view, place, run, pointer, drag, wheel, key, hold, pose, done };
}

test('the fetched camera controls import our engine file, so they share its classes', { skip }, () => {
    const code = readFileSync(new URL('camera-controls.mjs', VENDOR), 'utf8');
    assert.ok(code.includes("} from './playcanvas.min.mjs';"));
    assert.ok(!code.includes("} from 'playcanvas';"));
    assert.ok(CameraControls.prototype instanceof pc.Script, 'the same Script class as the engine the viewer imports');
});

test('the viewer starts at its starting camera, in orbit mode, turning around the middle of the scene', { skip }, () => {
    const r = rig();
    r.run();
    const start = r.pose();
    assert.ok(dist(start.position, [0, 1, 4]) < 1e-5, `position ${start.position}`);
    assert.ok(dot(start.forward, forwardOf(0, -10)) > 1 - 1e-9, `forward ${start.forward}`);
    assert.ok(dist(start.focus, orbitPivot(r.view, r.view.centre)) < 1e-5, `focus ${start.focus}`);
    assert.equal(r.nav.mode, 'orbit');
    // view keeps following the camera.
    r.nav.read();
    assert.ok(Math.abs(r.view.yaw) < 1e-6 && Math.abs(r.view.pitch + 10) < 1e-6, JSON.stringify(r.view));
    r.done();
});

test('laptop, orbit mode: a left drag orbits, a right drag or a Shift drag pans, the wheel zooms', { skip }, () => {
    const r = rig();
    r.run();
    const a = r.pose();
    r.drag([[[400, 300], [600, 300]]]);
    const b = r.pose();
    assert.ok(dist(a.position, b.position) > 0.5, 'the camera moved round');
    assert.ok(Math.abs(dist(b.position, b.focus) - dist(a.position, a.focus)) < 1e-4, 'at the same distance');
    assert.ok(dist(a.focus, b.focus) < 1e-4, 'around the same point');
    assert.ok(dot(b.forward, unit([b.focus[0] - b.position[0], b.focus[1] - b.position[1], b.focus[2] - b.position[2]])) > 1 - 1e-6,
        'still looking at it');

    r.drag([[[400, 300], [300, 350]]], { button: 2 });
    const c = r.pose();
    assert.ok(dist(c.focus, b.focus) > 0.1, 'a right drag moves the point');
    assert.ok(dot(c.forward, b.forward) > 1 - 1e-9, 'without turning');

    r.nav.press(true);
    r.drag([[[400, 300], [450, 280]]]);
    const d = r.pose();
    assert.ok(dist(d.focus, c.focus) > 0.05, 'a Shift drag moves the point');
    assert.ok(dot(d.forward, c.forward) > 1 - 1e-9, 'without turning');
    r.nav.press(false);

    const radius = dist(d.position, d.focus);
    for (let i = 0; i < 3; i++) {
        r.wheel(-100);
        r.run(2);
    }
    r.run();
    const e = r.pose();
    assert.ok(dist(e.position, e.focus) < 0.8 * radius, `zoomed in: ${radius} -> ${dist(e.position, e.focus)}`);
    r.done();
});

test('laptop: WASD and the arrows move at the walking speed, Q and E go down and up', { skip }, () => {
    const r = rig();
    r.run();
    const a = r.pose();
    r.hold('KeyW', 1);
    const b = r.pose();
    const step = MOVE_SPEED * r.view.sceneLength;
    const ahead = dot([b.position[0] - a.position[0], b.position[1] - a.position[1], b.position[2] - a.position[2]], a.forward);
    assert.ok(Math.abs(ahead - step) < 0.05 * step, `W went ${ahead} forward, not ${step}`);
    r.hold('KeyE', 0.5);
    const c = r.pose();
    assert.ok(Math.abs(c.position[1] - b.position[1] - step / 2) < 0.05 * step, `E rose ${c.position[1] - b.position[1]}`);
    r.hold('KeyQ', 0.5);
    const d = r.pose();
    assert.ok(Math.abs(d.position[1] - c.position[1] + step / 2) < 0.05 * step, `Q sank ${d.position[1] - c.position[1]}`);
    r.hold('ArrowLeft', 0.5);
    const e = r.pose();
    assert.ok(dist(e.position, d.position) > 0.4 * step, 'the arrows move too');
    r.done();
});

test("keys typed outside the viewer, or with Cmd or Alt, don't move it, and leaving it lets go of the keys", { skip }, () => {
    const r = rig();
    r.run();
    const a = r.pose();
    r.hold('KeyW', 0.5, new EventTarget());
    assert.ok(dist(a.position, r.pose().position) < 1e-9, 'a key typed into the rest of the page');
    r.key('keydown', 'KeyW', undefined, { metaKey: true });
    r.run(30);
    assert.ok(dist(a.position, r.pose().position) < 1e-9, 'Cmd+W');
    r.key('keyup', 'KeyW');
    r.key('keydown', 'KeyW');
    r.run(30);
    r.container.dispatchEvent(Object.assign(new Event('focusout'), { relatedTarget: null }));
    r.run();
    const b = r.pose();
    r.run(60);
    assert.ok(dist(a.position, b.position) > 0.1, 'W moved it while the viewer had the focus');
    assert.ok(dist(b.position, r.pose().position) < 1e-6, 'and it stopped when the focus left');
    r.done();
});

test('laptop, walk mode: a left drag looks around in place, and the wheel and a right drag still work', { skip }, () => {
    const r = rig();
    r.nav.setMode('walk');
    r.run();
    assert.equal(r.controls.enableOrbit, true, "a laptop's walk mode keeps the wheel's zoom");
    const a = r.pose();
    r.drag([[[400, 300], [550, 300]]]);
    const b = r.pose();
    assert.ok(dist(a.position, b.position) < 1e-6, 'it stays where it is');
    assert.ok(dot(a.forward, b.forward) < Math.cos((10 * Math.PI) / 180), 'and turns');
    r.wheel(-200);
    r.run();
    const c = r.pose();
    assert.ok(dot([c.position[0] - b.position[0], c.position[1] - b.position[1], c.position[2] - b.position[2]], b.forward) > 0.05,
        'the wheel moves forward');
    r.drag([[[400, 300], [300, 300]]], { button: 2 });
    const d = r.pose();
    assert.ok(dist(c.position, d.position) > 0.01 && dot(c.forward, d.forward) > 1 - 1e-9, 'a right drag pans');
    r.drag([[[400, 300], [300, 300]]]);
    const e = r.pose();
    assert.ok(dist(d.position, e.position) < 1e-6, 'and a left drag looks again afterwards');
    r.nav.setMode('orbit');
    r.drag([[[400, 300], [500, 300]]]);
    assert.ok(dist(e.position, r.pose().position) > 0.1, 'back in orbit mode, a left drag orbits');
    r.done();
});

test('phone, orbit mode: one finger orbits, two fingers pan, a pinch zooms', { skip }, () => {
    const r = rig({ touch: true });
    r.run();
    const a = r.pose();
    r.drag([[[400, 300], [550, 300]]], { kind: 'touch' });
    const b = r.pose();
    assert.ok(dist(a.position, b.position) > 0.5, 'one finger moves the camera round');
    assert.ok(Math.abs(dist(b.position, b.focus) - dist(a.position, a.focus)) < 1e-4 && dist(a.focus, b.focus) < 1e-4,
        'about the same point');
    r.drag([[[300, 300], [360, 340]], [[420, 300], [480, 340]]], { kind: 'touch' });
    const c = r.pose();
    assert.ok(dist(c.focus, b.focus) > 0.05 && dot(c.forward, b.forward) > 1 - 1e-9, 'two fingers pan');
    const radius = dist(c.position, c.focus);
    r.drag([[[380, 300], [300, 300]], [[420, 300], [500, 300]]], { kind: 'touch' });
    const d = r.pose();
    assert.ok(dist(d.position, d.focus) < 0.8 * radius, `spreading the fingers zooms in: ${radius} -> ${dist(d.position, d.focus)}`);
    r.done();
});

test("phone, walk mode: the engine's left joystick moves and its right one turns", { skip }, () => {
    const r = rig({ touch: true });
    r.nav.setMode('walk');
    assert.equal(r.controls.enableOrbit, false, "a touch screen's walk mode is the controls' fly mode only");
    const sticks = [];
    r.app.on('joystick:left', (bx, by, sx, sy) => sticks.push(['left', [bx, by, sx, sy]]));
    r.app.on('joystick:right', (bx, by, sx, sy) => sticks.push(['right', [bx, by, sx, sy]]));
    r.run();
    const a = r.pose();
    // Hold the left half's stick pushed up, for a second.
    r.pointer('pointerdown', { kind: 'touch', x: 100, y: 400 });
    r.pointer('pointermove', { kind: 'touch', x: 100, y: 330 });
    r.run(60);
    r.pointer('pointerup', { kind: 'touch', x: 100, y: 330 });
    r.run();
    const b = r.pose();
    const moved = [b.position[0] - a.position[0], b.position[1] - a.position[1], b.position[2] - a.position[2]];
    assert.ok(dot(moved, a.forward) > 0.5 * MOVE_SPEED * r.view.sceneLength, `forward ${dot(moved, a.forward)}`);
    assert.ok(dot(a.forward, b.forward) > 1 - 1e-9, 'without turning');
    assert.deepEqual(sticks[0], ['left', [100, 400, 100, 400]], 'the stick appears under the finger');
    assert.deepEqual(sticks.at(-1), ['left', [-1, -1, -1, -1]], 'and goes when it lifts');
    // The right half's stick pushed right turns to the right, on the spot.
    r.pointer('pointerdown', { id: 2, kind: 'touch', x: 700, y: 400 });
    r.pointer('pointermove', { id: 2, kind: 'touch', x: 770, y: 400 });
    r.run(60);
    r.pointer('pointerup', { id: 2, kind: 'touch', x: 770, y: 400 });
    r.run();
    const c = r.pose();
    assert.ok(dist(b.position, c.position) < 1e-6, 'it stays put');
    assert.ok(dot(b.forward, c.forward) < Math.cos((10 * Math.PI) / 180), 'and turns');
    assert.ok(sticks.some(([side]) => side === 'right'));
    r.done();
});

test('a double-click or double tap focuses: orbit mode turns around the point, walk mode faces it', { skip }, () => {
    const r = rig();
    r.run();
    const point = [1.5, 0, 0];
    r.nav.focusOn(point);
    r.run(240);
    const a = r.pose();
    const toward = unit([point[0] - a.position[0], point[1] - a.position[1], point[2] - a.position[2]]);
    assert.ok(dot(a.forward, toward) > 1 - 1e-4, 'looking at the point');
    assert.ok(dist(a.focus, point) < 0.01, `the orbit turns around it: ${a.focus}`);
    r.drag([[[400, 300], [500, 300]]]);
    assert.ok(dist(r.pose().focus, point) < 0.01, 'and keeps turning around it');

    const t = rig({ touch: true });
    t.nav.setMode('walk');
    t.run();
    const b = t.pose();
    t.nav.focusOn(point);
    t.run(240);
    const c = t.pose();
    assert.ok(dist(b.position, c.position) < 1e-3, 'walk mode stays where it is');
    const facing = unit([point[0] - c.position[0], point[1] - c.position[1], point[2] - c.position[2]]);
    assert.ok(dot(c.forward, facing) > 1 - 1e-4, 'and turns to face the point');
    // The joysticks still work after the focus.
    t.pointer('pointerdown', { kind: 'touch', x: 100, y: 400 });
    t.pointer('pointermove', { kind: 'touch', x: 100, y: 330 });
    t.run(30);
    t.pointer('pointerup', { kind: 'touch', x: 100, y: 330 });
    t.run();
    assert.ok(dist(c.position, t.pose().position) > 0.1, 'the left stick still moves');
    r.done();
    t.done();
});

test('while something else drives the camera the controls stand aside, and pick up where it was left', { skip }, () => {
    const r = rig({ touch: true });
    r.run();
    // A borrower moves the camera each frame, after the controls, while the visitor holds W and
    // pinches. The controls still count the keys and fingers, so nothing goes stale.
    r.key('keydown', 'KeyW');
    r.pointer('pointerdown', { id: 1, kind: 'touch', x: 300, y: 300 });
    r.pointer('pointerdown', { id: 2, kind: 'touch', x: 500, y: 300 });
    for (let i = 0; i < 60; i++) {
        r.app.update(1 / 60);
        r.view.position = [i * 0.02, 1, 4];
        r.view.yaw = i;
        r.place();
    }
    r.key('keyup', 'KeyW');
    r.pointer('pointerup', { id: 1, kind: 'touch', x: 300, y: 300 });
    r.pointer('pointerup', { id: 2, kind: 'touch', x: 500, y: 300 });
    r.app.update(1 / 60);
    r.place();
    // The borrower lets go: the controls take the camera where it is.
    const left = { position: [...r.view.position], forward: forwardOf(r.view.yaw, r.view.pitch) };
    r.nav.attach();
    r.run();
    const a = r.pose();
    assert.ok(dist(a.position, left.position) < 1e-5, `it stays where it was left: ${a.position} vs ${left.position}`);
    assert.ok(dot(a.forward, left.forward) > 1 - 1e-9, 'looking the same way');
    assert.ok(dist(a.focus, orbitPivot(r.view, r.view.centre)) < 1e-4, 'turning around the point ahead');
    // Two fingers still pan afterwards, so the controls' count of fingers is right.
    r.drag([[[300, 300], [360, 340]], [[420, 300], [480, 340]]], { kind: 'touch' });
    const b = r.pose();
    assert.ok(dist(a.focus, b.focus) > 0.05 && dot(a.forward, b.forward) > 1 - 1e-9, 'two fingers pan after the hand-back');
    r.done();
});
