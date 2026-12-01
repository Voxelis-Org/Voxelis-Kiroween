// Drawing at half resolution while the camera moves. A splat costs the GPU about the same for
// every pixel, so while the view turns or travels the viewer draws half as many pixels per CSS
// pixel, and once the camera has been still for STILL_MS it draws the full picture again. On a
// MacBook Air M1, turning in a filmed room went from 23 to 58 frames a second at half resolution.
//
// It watches the camera itself, so drags, keys, the tour, walk mode and game rounds all count, and
// it's never a setting anyone stores. Pure, with no engine and no page, so the tests run it in Node.

// How long the camera must be still before the full resolution comes back, in milliseconds.
export const STILL_MS = 250;
// The share of the resting pixel ratio drawn while the camera moves.
export const MOVING_SHARE = 0.5;
// The smallest change in a world transform that counts as moving: in its rotation's entries, and
// in its position as a share of the scene's length, so the controls' last tiny easing doesn't
// keep the picture soft.
const TURN_EPSILON = 1e-5;
const MOVE_EPSILON = 1e-5;

// Whether two 4 by 4 world transforms (16 numbers, column-major as the engine keeps them) differ
// by enough to call the camera moving. sceneLength scales the position's part.
export function transformMoved(a, b, sceneLength = 1) {
    const reach = MOVE_EPSILON * Math.max(sceneLength, 1e-9);
    for (let i = 0; i < 16; i++) {
        const limit = i >= 12 && i <= 14 ? reach : TURN_EPSILON;
        if (Math.abs(a[i] - b[i]) > limit) {
            return true;
        }
    }
    return false;
}

// The pixel ratio to draw at, for a camera that is or isn't moving. resting is the ratio when
// still. step(moved, now) takes whether the camera moved this frame and the time in milliseconds,
// and returns { ratio, changed, waiting }: the ratio to draw at, whether it just changed (so the
// canvas needs resizing), and whether more frames should be drawn to see the camera settle.
export function createMotionScale(resting, { stillMs = STILL_MS, share = MOVING_SHARE } = {}) {
    const moving = resting * share;
    let ratio = resting;
    let lastMove = -Infinity;
    return {
        get ratio() {
            return ratio;
        },
        get resting() {
            return resting;
        },
        step(moved, now) {
            if (moved) {
                lastMove = now;
                const changed = ratio !== moving;
                ratio = moving;
                return { ratio, changed, waiting: true };
            }
            if (ratio === resting) {
                return { ratio, changed: false, waiting: false };
            }
            if (now - lastMove >= stillMs) {
                ratio = resting;
                return { ratio, changed: true, waiting: false };
            }
            return { ratio, changed: false, waiting: true };
        },
    };
}
