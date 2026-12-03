// The showcase stage's modes: the address's ?mode=, and one mode at a time with a clean hand-over.
// Run by tests/test_viewer.py with Node's own test runner, so no npm package is needed.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { MODES, createModeSwitch, modeFromSearch } from '../../app/viewer/modes.js';

function seeded(seed) {
    let state = seed >>> 0;
    return () => {
        state = (state * 1664525 + 1013904223) >>> 0;
        return state / 2 ** 32;
    };
}

test('the address picks the mode: ?mode=explore, tour or play, the old ?play, and Explore otherwise', () => {
    assert.equal(modeFromSearch('?mode=tour'), 'tour');
    assert.equal(modeFromSearch('?mode=play'), 'play');
    assert.equal(modeFromSearch('?mode=explore'), 'explore');
    assert.equal(modeFromSearch('?mode=PLAY'), 'play');
    assert.equal(modeFromSearch('?play'), 'play');
    assert.equal(modeFromSearch('?mode=tour&play'), 'tour');
    for (const other of ['', '?', '?mode=dance', '?mode=', null, undefined, '?view=1,2,3,0,0']) {
        assert.equal(modeFromSearch(other), 'explore', String(other));
    }
});

test('switching stops the mode that was on before starting the next, and Explore needs neither', () => {
    const log = [];
    const modes = createModeSwitch({
        start: (mode) => log.push(`start ${mode}`),
        stop: (mode) => log.push(`stop ${mode}`),
        onChange: (mode) => log.push(`now ${mode}`),
    });
    assert.equal(modes.mode, 'explore');
    modes.switchTo('tour');
    modes.switchTo('tour');                     // on already: nothing happens
    modes.switchTo('play');
    modes.switchTo('explore');
    assert.deepEqual(log, ['start tour', 'now tour', 'stop tour', 'start play', 'now play', 'stop play',
        'now explore']);
    assert.equal(modes.switchTo('dance'), 'explore');
});

test("a mode that can't run here leaves Explore on, and one that ends on its own is synced", () => {
    const stopped = [];
    const modes = createModeSwitch({ start: (mode) => mode !== 'tour', stop: (mode) => stopped.push(mode) });
    assert.equal(modes.switchTo('tour'), 'explore');
    assert.equal(modes.switchTo('play'), 'play');
    // The game ended from its score sheet: Explore is on, with nothing stopped twice.
    assert.equal(modes.sync('explore'), 'explore');
    assert.deepEqual(stopped, []);
    assert.equal(modes.sync('nonsense'), 'explore');
});

test('property: any run of switches and syncs has one mode on, each stopped once before the next starts', () => {
    const random = seeded(5);
    for (let run = 0; run < 200; run++) {
        const running = new Set();
        const can = { tour: random() < 0.8, play: random() < 0.8 };
        const modes = createModeSwitch({
            start: (mode) => {
                assert.equal(running.size, 0, `run ${run}: ${mode} started with ${[...running]} still on`);
                if (!can[mode]) {
                    return false;
                }
                running.add(mode);
                return true;
            },
            stop: (mode) => {
                assert.ok(running.has(mode), `run ${run}: ${mode} stopped while off`);
                running.delete(mode);
            },
        });
        for (let k = 0; k < 30; k++) {
            const mode = MODES[Math.floor(random() * MODES.length)];
            if (random() < 0.2 && modes.mode !== 'explore') {
                running.delete(modes.mode);         // it ended on its own
                modes.sync('explore');
            } else {
                modes.switchTo(mode);
            }
            assert.ok(running.size <= 1);
            assert.equal(running.size === 0 ? 'explore' : [...running][0], modes.mode);
        }
    }
});
