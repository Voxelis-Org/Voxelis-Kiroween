// Whether the camera moved between two frames, from its world transform. The viewer asks for the
// next frame whenever it did, so frames keep coming while the camera moves, from drags, keys, the
// tour, a joystick or a game round alike. Pure, with no engine and no page, so the tests run it in
// Node.
//
// The canvas keeps one resolution while the camera moves. Resizing a WebGL canvas clears its
// picture, so drawing at a lower resolution while moving blurs the view and flashes it black at
// every switch.

// The smallest change in a world transform that counts as moving: in its rotation's entries, and
// in its position as a share of the scene's length, so the controls' last tiny easing doesn't
// keep asking for frames.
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
