// How the visitor gets around: the engine's own camera controls, vendor/camera-controls.mjs, set
// up for a splat in orbit mode or walk mode, and who drives the camera when. It takes the engine's
// objects as arguments and imports none of them, so the tests run it in Node.
//
// - Orbit mode, the default, turns around a point in the middle of the scene, so the room can be
//   seen from every side like a dollhouse. Walk mode looks around from where the camera stands,
//   and on a touch screen moves and turns with the engine's two on-screen joysticks.
// - On a laptop both modes keep the engine's own switching between orbiting and flying: the keys
//   fly, and the wheel and a right drag work on the point ahead. Only a left drag differs: it
//   orbits in orbit mode and looks in walk mode, and with Shift held it pans in both.
// - The controls write the camera every frame. While the tour plays, or while something borrows
//   the camera, like a game round, the controls still read their input, so their counts of held
//   keys, buttons and fingers stay right, and the viewer puts the camera where the tour or the
//   borrower wants it after them. When the camera comes back, the controls pick up from wherever
//   it was left.

import { forwardOf } from './cameras.js';

// Moving with the keys or a joystick, in scene lengths a second, the same speed as walking with
// controls.js: crossing the cameras' path takes about 2.5 seconds. Shift doubles it, Ctrl halves it.
export const MOVE_SPEED = 0.4;
const FAST = 2;
const SLOW = 0.5;
// How near and how far the orbit's point can be, in scene lengths.
export const ZOOM_RANGE = [0.01, 10];
// The nearest the orbit's point is put in front of the camera, in scene lengths, so a camera that
// looks away from the middle of the scene still turns around something ahead of it.
export const PIVOT_NEAREST = 0.1;
// Looking further up or down than this, in degrees, would flip the view over.
const MAX_PITCH = 89;
// A tap moves at most TAP_SLOP CSS pixels and lasts at most TAP_MS. A double tap's second tap
// starts within DOUBLE_TAP_MS of the first one's end, within DOUBLE_TAP_GAP pixels of it.
const TAP_SLOP = 10;
const TAP_MS = 300;
const DOUBLE_TAP_MS = 350;
const DOUBLE_TAP_GAP = 30;

// The keys the controls move with, by KeyboardEvent.code: WASD, the arrows, and Q and E for down
// and up. Any of them takes the camera back from the tour.
export const MOVE_KEYS = new Set([
    'KeyW', 'KeyA', 'KeyS', 'KeyD', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'KeyQ', 'KeyE',
]);

const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));

// The point the orbit turns around when the controls take the camera: on the view's line of
// sight, as far ahead as the middle of the scene is, but at least PIVOT_NEAREST and at most the
// far end of ZOOM_RANGE away. view is { position, yaw, pitch, sceneLength } and centre is the
// middle of the scene, both in the viewer's frame.
export function orbitPivot(view, centre) {
    const f = forwardOf(view.yaw, view.pitch);
    const p = view.position;
    const ahead = (centre[0] - p[0]) * f[0] + (centre[1] - p[1]) * f[1] + (centre[2] - p[2]) * f[2];
    const reach = clamp(ahead, PIVOT_NEAREST * view.sceneLength, ZOOM_RANGE[1] * view.sceneLength);
    return [p[0] + f[0] * reach, p[1] + f[1] * reach, p[2] + f[2] * reach];
}

// The yaw and pitch, in degrees, of a camera with no roll, from its forward and right directions,
// the way cameras.js's yawPitchOf reads them. The yaw comes from the right direction, which stays
// level and defined even when the camera looks straight up or down.
export function yawPitchOfAxes(forward, right) {
    return {
        yaw: (Math.atan2(-right[2], right[0]) * 180) / Math.PI,
        pitch: (Math.asin(clamp(forward[1], -1, 1)) * 180) / Math.PI,
    };
}

// What a left drag does: it orbits in orbit mode and looks in walk mode, and pans with Shift held.
export function leftButtonFor(mode, shift) {
    if (shift) {
        return 'pan';
    }
    return mode === 'walk' ? 'look' : 'orbit';
}

// The controls' speeds and ranges for a scene of the given length, and the parts that don't
// change with the mode: the right and middle buttons pan, and a touch screen's walk mode has two
// joysticks. Vec2 is the engine's.
// speed is a factor on the normal move speed, like a showcase entry's move speed.
export function configure(controls, sceneLength, Vec2, speed = 1) {
    controls.moveSpeed = MOVE_SPEED * speed * sceneLength;
    controls.moveFastSpeed = MOVE_SPEED * FAST * speed * sceneLength;
    controls.moveSlowSpeed = MOVE_SPEED * SLOW * speed * sceneLength;
    controls.zoomRange = new Vec2(ZOOM_RANGE[0] * sceneLength, ZOOM_RANGE[1] * sceneLength);
    controls.pitchRange = new Vec2(-MAX_PITCH, MAX_PITCH);
    controls.middleButton = 'pan';
    controls.rightButton = 'pan';
    controls.mobileInputLayout = 'joystick-joystick';
}

// Puts the controls in orbit or walk mode through their public switches: turning one of
// enableOrbit and enableFly off moves them into the other mode. On a laptop the other is turned
// back on, so the keys still fly in orbit mode and the wheel still zooms in walk mode. On a touch
// screen walk mode leaves orbiting off, or a double tap's focus would end in orbit mode and the
// joysticks would stop working.
export function applyMode(controls, mode, touch) {
    if (mode === 'walk') {
        controls.enableFly = true;
        controls.enableOrbit = false;
        controls.enableOrbit = !touch;
    } else {
        controls.enableOrbit = true;
        controls.enableFly = false;
        controls.enableFly = true;
    }
    controls.leftButton = leftButtonFor(mode, false);
}

// The viewer's side of the controls. options:
//   controls     the CameraControls script on the camera
//   camera       the camera's entity
//   Vec3         the engine's Vec3
//   view         the viewer's view object, which place() puts the camera at
//   centre       the middle of the scene, which the orbit turns around
//   touch        whether this is a touch screen
//   place()      puts the camera where view says
//
// Returns { mode, setMode(mode), attach(), press(shift), focusOn(point), read() }.
export function createNavigation({ controls, camera, Vec3, view, centre, touch, place }) {
    let mode = 'orbit';
    // Gives the camera to the controls where view puts it, in the visitor's mode, turning around
    // orbitPivot. The mode is put back because keys pressed meanwhile can leave the controls
    // flying, where two fingers don't pan.
    const attach = () => {
        applyMode(controls, mode, touch);
        place();
        const [x, y, z] = orbitPivot(view, centre);
        controls.focusPoint = new Vec3(x, y, z);
    };
    return {
        get mode() {
            return mode;
        },
        attach,
        setMode(next) {
            mode = next === 'walk' ? 'walk' : 'orbit';
            attach();
        },
        // A left mouse press, before the controls read it: with Shift held, it pans.
        press(shift) {
            controls.leftButton = leftButtonFor(mode, shift);
        },
        // A double-click or double tap on a point of the splat: orbit mode glides to turn around
        // it and walk mode turns to face it.
        focusOn([x, y, z]) {
            const point = new Vec3(x, y, z);
            if (mode === 'walk') {
                controls.look(point);
            } else {
                controls.focus(point);
            }
        },
        // Writes where the controls left the camera into view.
        read() {
            const p = camera.getPosition();
            const f = camera.forward;
            const r = camera.right;
            view.position = [p.x, p.y, p.z];
            Object.assign(view, yawPitchOfAxes([f.x, f.y, f.z], [r.x, r.y, r.z]));
        },
    };
}

// Who drives the camera: 'borrowed' while something like a game round has it, 'tour' while the
// tour plays, and 'controls' the rest of the time. update() works it out and runs handBack()
// once each time the camera comes back to the controls.
export function cameraDriver(handBack) {
    let current = 'controls';
    return {
        get current() {
            return current;
        },
        update(touring, borrowed) {
            const next = borrowed ? 'borrowed' : touring ? 'tour' : 'controls';
            const back = next === 'controls' && current !== 'controls';
            current = next;
            if (back) {
                handBack();
            }
            return current;
        },
    };
}

// The engine's keyboard source listens for keys on the whole window, so typing anywhere on the
// page would move the camera. This takes its key listeners off the window and puts back ones that
// pass on only keys pressed inside the viewer's container, and lets go of every key when the
// focus leaves the container. Keys pressed with Alt or Cmd aren't passed on, because macOS sends
// no keyup for a key let go while Cmd is down, and letting go of Cmd lets go of every key.
// source is the controls' KeyboardMouseSource and target the window it listens on. Returns a
// function that undoes it.
export function keepKeysInside(source, container, target) {
    const { _onKeyDown: down, _onKeyUp: up, _onBlur: blur } = source;
    if (![down, up, blur].every((handler) => typeof handler === 'function')) {
        throw new Error("The engine's keyboard source has changed: it has no key handlers to move.");
    }
    target.removeEventListener('keydown', down, false);
    target.removeEventListener('keyup', up, false);
    const onDown = (event) => {
        if (!event.altKey && !event.metaKey && container.contains(event.target)) {
            down(event);
        }
    };
    const onUp = (event) => {
        up(event);
        if (event.key === 'Meta') {
            blur();
        }
    };
    const onLeave = (event) => {
        if (!container.contains(event.relatedTarget)) {
            blur();
        }
    };
    target.addEventListener('keydown', onDown);
    target.addEventListener('keyup', onUp);
    container.addEventListener('focusout', onLeave);
    return () => {
        target.removeEventListener('keydown', onDown);
        target.removeEventListener('keyup', onUp);
        container.removeEventListener('focusout', onLeave);
    };
}

// Finds double taps among touch presses, by pointer id, position in CSS pixels and time in ms. A
// press while another finger is down is never a tap.
export function doubleTaps() {
    const presses = new Map();
    let crowded = false;
    let last = null;
    return {
        down(id, x, y, time) {
            presses.set(id, { x, y, time, moved: 0 });
            if (presses.size > 1) {
                crowded = true;
                last = null;
            }
        },
        move(id, x, y) {
            const press = presses.get(id);
            if (press) {
                press.moved = Math.max(press.moved, Math.hypot(x - press.x, y - press.y));
            }
        },
        // True when this lift ends the second tap of a double tap.
        up(id, x, y, time) {
            const press = presses.get(id);
            presses.delete(id);
            const alone = !crowded;
            if (presses.size === 0) {
                crowded = false;
            }
            if (!press || !alone || Math.max(press.moved, Math.hypot(x - press.x, y - press.y)) > TAP_SLOP
                || time - press.time > TAP_MS) {
                last = null;
                return false;
            }
            if (last !== null && press.time - last.time <= DOUBLE_TAP_MS
                && Math.hypot(press.x - last.x, press.y - last.y) <= DOUBLE_TAP_GAP) {
                last = null;
                return true;
            }
            last = { x: press.x, y: press.y, time };
            return false;
        },
        cancel(id) {
            presses.delete(id);
            if (presses.size === 0) {
                crowded = false;
            }
            last = null;
        },
    };
}

// Where a joystick's base and knob go in the viewer's container, in CSS pixels from its top left,
// from the engine's joystick event (the base's and the stick's client x and y, all -1 once the
// finger lifts) and the container's client rectangle. null hides the joystick.
export function joystickSpot([baseX, baseY, stickX, stickY], box) {
    if (baseX < 0 || baseY < 0 || stickX < 0 || stickY < 0) {
        return null;
    }
    return { base: [baseX - box.left, baseY - box.top], knob: [stickX - box.left, stickY - box.top] };
}
