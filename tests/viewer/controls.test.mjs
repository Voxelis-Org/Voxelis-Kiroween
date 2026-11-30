import assert from 'node:assert/strict';
import { test } from 'node:test';

import { forwardOf } from '../../app/viewer/cameras.js';
import { turn } from '../../app/viewer/controls.js';

test('a horizontal drag turns the camera in the direction of the pointer', () => {
    for (const direction of [-1, 1]) {
        const view = { yaw: 0, pitch: 0, fov: 60 };
        turn(view, direction * 100, 0, 600);
        const [x] = forwardOf(view.yaw, view.pitch);
        assert.equal(Math.sign(x), direction);
    }
});
