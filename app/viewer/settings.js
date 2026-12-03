// A showcase entry's viewer and game settings, as the website's settings.json gives them, checked
// again and clamped here, so a hand-edited or old value can never break the viewer. Pure, so the
// tests run it in Node. The website checks the same limits (config.toml's showcase_* keys).
//
//   fov          horizontal degrees, MIN_HORIZONTAL_FOV to MAX_HORIZONTAL_FOV; null keeps the
//                picture's own
//   startView    { position: [x, y, z], yaw, pitch } in the viewer's frame, or null
//   fullscreen   whether the first click enters real full screen
//   tour         whether the Tour button is there
//   haunted      whether haunted mode is on from the start
//   ghosts       whether H or tapping the logo may turn haunted mode on; a listing turns it off
//   moveSpeed    a factor on the normal move speed, MIN_SPEED to MAX_SPEED
//   smash        whether Pumpkin smash is there
//   layout       the game's Layout for this scene, or null; smash-layout.js checks it
//   tourStops    the owner's tour stops, [{ name, view }] in the order the tour walks them; with
//                none, the tour picks its own views from the filmed path (stops.js)
import { MAX_HORIZONTAL_FOV, MIN_HORIZONTAL_FOV, clampHorizontalFov } from './cameras.js';

export { MAX_HORIZONTAL_FOV, MIN_HORIZONTAL_FOV };
export const MIN_SPEED = 0.25;
export const MAX_SPEED = 4;
const MAX_PITCH = 89;
// The most tour stops the viewer takes, and the longest name it shows, in characters. The website
// keeps tighter limits (config.toml's showcase_max_stops and showcase_stop_name_chars).
export const MAX_STOPS = 32;
export const MAX_STOP_NAME = 60;
export const DEFAULTS = Object.freeze({
    fov: null,
    startView: null,
    fullscreen: true,
    tour: true,
    haunted: false,
    ghosts: true,
    moveSpeed: 1,
    smash: true,
    layout: null,
    tourStops: Object.freeze([]),
});

const finite = (value) => typeof value === 'number' && Number.isFinite(value);
const flag = (value, fallback) => (typeof value === 'boolean' ? value : fallback);

// A view, { position: [x, y, z], yaw, pitch } in degrees, checked, or null.
export function checkView(raw) {
    if (raw === null || typeof raw !== 'object') {
        return null;
    }
    const { position, yaw, pitch } = raw;
    if (!Array.isArray(position) || position.length !== 3 || !position.every(finite) || !finite(yaw) || !finite(pitch)) {
        return null;
    }
    return { position: [...position], yaw, pitch: Math.max(-MAX_PITCH, Math.min(MAX_PITCH, pitch)) };
}

// Tour stops, [{ name, view }]: each needs a name and a view checkView takes; the rest are left out.
export function readStops(raw) {
    const stops = [];
    for (const item of Array.isArray(raw) ? raw : []) {
        const name = typeof item?.name === 'string' ? item.name.trim().slice(0, MAX_STOP_NAME) : '';
        const view = checkView(item?.view ?? null);
        if (name !== '' && view !== null && stops.length < MAX_STOPS) {
            stops.push({ name, view });
        }
    }
    return stops;
}

// The settings from settings.json's object (snake_case, move_speed in percent), or from a plain
// object already in this file's names. Anything missing or unusable takes its default.
export function viewerSettings(raw) {
    const data = raw !== null && typeof raw === 'object' ? raw : {};
    const percent = data.move_speed;
    const speed = finite(percent) ? percent / 100 : data.moveSpeed;
    return {
        fov: finite(data.fov) ? clampHorizontalFov(data.fov) : DEFAULTS.fov,
        startView: checkView(data.start_view ?? data.startView ?? null),
        fullscreen: flag(data.fullscreen, DEFAULTS.fullscreen),
        tour: flag(data.tour, DEFAULTS.tour),
        haunted: flag(data.haunted, DEFAULTS.haunted),
        ghosts: flag(data.ghosts, DEFAULTS.ghosts),
        moveSpeed: finite(speed) ? Math.max(MIN_SPEED, Math.min(MAX_SPEED, speed)) : DEFAULTS.moveSpeed,
        smash: flag(data.smash, DEFAULTS.smash),
        layout: data.layout !== null && typeof data.layout === 'object' && !Array.isArray(data.layout) ? data.layout : null,
        tourStops: readStops(data.tour_stops ?? data.tourStops),
    };
}
