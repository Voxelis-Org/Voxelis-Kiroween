// The laptop viewer: the horizontal field of view on every window shape, a showcase entry's
// settings checked and clamped, and the full-window stage's full screen, keys and idle bar.
// Run by tests/test_viewer.py with Node's own test runner, so no npm package is needed.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
    MAX_HORIZONTAL_FOV, MIN_HORIZONTAL_FOV, clampHorizontalFov, pictureHorizontalFov, verticalFov,
} from '../../app/viewer/cameras.js';
import { DEFAULTS, MAX_SPEED, MAX_STOPS, MIN_SPEED, checkView, viewerSettings } from '../../app/viewer/settings.js';
import { IDLE_MS, fullscreenApi, helpLines, idleClock, stageKey } from '../../app/viewer/stage-controls.js';

const CLOSE = 1e-9;
const tan = (degrees) => Math.tan((degrees * Math.PI) / 360);

test('the horizontal field of view stays the same on every window shape', () => {
    for (const [width, height] of [[1920, 1080], [1280, 800], [800, 1200], [390, 844], [3440, 1440]]) {
        for (const horizontal of [60, 100, 120]) {
            const vertical = verticalFov(horizontal, width, height);
            // tan(h/2) = tan(v/2) * width / height, so the sides show the same angle.
            assert.ok(Math.abs(tan(vertical) * (width / height) - tan(horizontal)) < 1e-9 || vertical === 150,
                `${horizontal} on ${width}x${height}`);
        }
    }
    assert.ok(verticalFov(100, 1920, 1080) < verticalFov(100, 1280, 1024));
    assert.ok(verticalFov(120, 100, 4000) <= 150);            // a sliver of a window stays drawable
});

test("a job's own picture gives the horizontal field of view, kept in 60 to 120 degrees", () => {
    const wide = { width: 1920, height: 1080, fx: 1100 };
    const expected = (2 * Math.atan(960 / 1100) * 180) / Math.PI;
    assert.ok(Math.abs(pictureHorizontalFov(wide) - expected) < CLOSE);
    assert.equal(pictureHorizontalFov({ width: 1080, height: 1920, fx: 3000 }), MIN_HORIZONTAL_FOV);
    assert.equal(pictureHorizontalFov({ width: 4000, height: 1000, fx: 300 }), MAX_HORIZONTAL_FOV);
    assert.equal(clampHorizontalFov(Number.NaN), MIN_HORIZONTAL_FOV);
});

test("a showcase entry's settings come from settings.json and are clamped", () => {
    const settings = viewerSettings({
        fov: 100, start_view: { position: [1, 2, 3], yaw: 30, pitch: -20 }, fullscreen: false,
        tour: false, haunted: true, move_speed: 150, smash: false, layout: { pumpkins: [] },
    });
    assert.deepEqual(settings, {
        fov: 100, startView: { position: [1, 2, 3], yaw: 30, pitch: -20 }, fullscreen: false,
        tour: false, haunted: true, ghosts: true, moveSpeed: 1.5, smash: false,
        layout: { pumpkins: [] }, tourStops: [],
    });
    const wild = viewerSettings({ fov: 400, move_speed: 9000, start_view: { position: [0, 0], yaw: 0, pitch: 0 } });
    assert.equal(wild.fov, MAX_HORIZONTAL_FOV);
    assert.equal(wild.moveSpeed, MAX_SPEED);
    assert.equal(wild.startView, null);
    assert.equal(viewerSettings({ fov: 10, move_speed: 1 }).fov, MIN_HORIZONTAL_FOV);
    assert.equal(viewerSettings({ move_speed: 1 }).moveSpeed, MIN_SPEED);
    assert.equal(viewerSettings({ start_view: { position: [0, 0, 0], yaw: 0, pitch: 120 } }).startView.pitch, 89);
});

test("a listing's settings turn haunted mode's keys and taps off, and a room's view is checked", () => {
    assert.equal(viewerSettings({ ghosts: false, haunted: false }).ghosts, false);
    assert.equal(viewerSettings({ ghosts: 'no' }).ghosts, true);
    assert.deepEqual(checkView({ position: [1, 2, 3], yaw: 45, pitch: -95 }),
        { position: [1, 2, 3], yaw: 45, pitch: -89 });
    for (const bad of [null, 'kitchen', { position: [1, 2], yaw: 0, pitch: 0 },
        { position: [1, 2, Number.NaN], yaw: 0, pitch: 0 }, { position: [1, 2, 3], yaw: '0', pitch: 0 }]) {
        assert.equal(checkView(bad), null);
    }
});
test("an entry's tour stops are read in order, and a stop without a name or a view is left out", () => {
    const view = { position: [1, 2, 3], yaw: 30, pitch: -20 };
    const settings = viewerSettings({ tour_stops: [{ name: ' Door ', view }, { name: '', view }, { name: 'Bad', view: { position: [1] } },
        'x', { name: 'Window', view: { ...view, pitch: 120 } }] });
    assert.deepEqual(settings.tourStops, [{ name: 'Door', view }, { name: 'Window', view: { ...view, pitch: 89 } }]);
    assert.equal(viewerSettings({ tour_stops: Array.from({ length: 50 }, () => ({ name: 'S', view })) }).tourStops.length, MAX_STOPS);
    assert.deepEqual(viewerSettings({ tour_stops: 'Door' }).tourStops, []);
});
test('missing or broken settings are the defaults', () => {
    for (const raw of [null, undefined, 'x', [], { fov: 'wide', tour: 'yes', layout: [1] }]) {
        assert.deepEqual(viewerSettings(raw), { ...DEFAULTS });
    }
});

test('full screen uses the standard calls, then WebKit, else none (an iPhone)', () => {
    const calls = [];
    const standard = fullscreenApi(
        { exitFullscreen: () => calls.push('exit'), fullscreenElement: null },
        { requestFullscreen: (options) => calls.push(['enter', options.navigationUI]) },
    );
    assert.equal(standard.event, 'fullscreenchange');
    standard.enter();
    standard.exit();
    assert.deepEqual(calls, [['enter', 'hide'], 'exit']);
    assert.equal(standard.active(), false);
    const webkit = fullscreenApi(
        { webkitExitFullscreen: () => {}, webkitFullscreenElement: {} },
        { webkitRequestFullscreen: () => {} },
    );
    assert.equal(webkit.event, 'webkitfullscreenchange');
    assert.equal(webkit.active(), true);
    assert.equal(fullscreenApi({}, {}), null);
});

test('F toggles full screen and ? the help, but not while typing or with a modifier', () => {
    const key = (k, extra = {}) => stageKey({ key: k, target: { tagName: 'CANVAS' }, ...extra });
    assert.equal(key('f'), 'fullscreen');
    assert.equal(key('F'), 'fullscreen');
    assert.equal(key('?'), 'help');
    assert.equal(key('w'), null);
    assert.equal(key('Escape'), null);            // the browser leaves full screen itself
    assert.equal(key('f', { ctrlKey: true }), null);
    assert.equal(key('f', { repeat: true }), null);
    assert.equal(key('f', { target: { tagName: 'INPUT' } }), null);
    assert.equal(key('f', { target: { tagName: 'DIV', isContentEditable: true } }), null);
});

test('the bar hides after 3 seconds without input, and never while held', () => {
    assert.equal(IDLE_MS, 3000);
    const clock = idleClock(0);
    assert.equal(clock.idle(2999), false);
    assert.equal(clock.idle(3000), true);
    clock.poke(3500);
    assert.equal(clock.idle(6000), false);
    assert.equal(clock.idle(6500), true);
    clock.hold();
    assert.equal(clock.idle(60000), false);
    clock.release(60000);
    assert.equal(clock.idle(62999), false);
    assert.equal(clock.idle(63000), true);
});

test('the help names the controls for the screen, and the tour and game when there', () => {
    const laptop = helpLines({ touch: false, tour: true, game: true }).join(' ');
    assert.match(laptop, /WASD/);
    assert.match(laptop, /pinch the trackpad/);
    assert.match(laptop, /F toggles full screen, Esc leaves it/);
    assert.match(laptop, /Tour walks from stop to stop: Space pauses it, ← and → change the stop, Esc ends it/);
    assert.match(laptop, /Pumpkin smash/);
    assert.match(laptop, /Explore, Tour and Play are in the top bar: one runs at a time/);
    assert.match(helpLines({ touch: false, tour: true, game: false }).join(' '), /Explore and Tour are in the top bar/);
    const phone = helpLines({ touch: true, tour: false, game: false }).join(' ');
    assert.match(phone, /pinch to zoom/);
    assert.doesNotMatch(phone, /WASD|Tour|Pumpkin/);
});
