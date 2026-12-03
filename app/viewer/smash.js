// Pumpkin smash, the viewer's Halloween game, as a template that runs on any scene. After Play,
// the room dims, Wisp floats in and a haunted paper unrolls with the rules; then a 3-2-1 and three
// rounds: still pumpkins, pumpkins that hop between spots, and lantern pumpkins that take two hits
// with a rare golden one. Throw candy corn to smash them; quick smashes build a combo, the candy
// runs out, and candy bowls fill it up again. The paper comes back as the score sheet.
//
// createPumpkinSmash() adds the game to the viewer and runs it. This file joins the parts to the
// engine and the page:
// - smash-rules.js: the rounds, clock, score, combo, candy, bowls, stars and the local best, from
//   game/rounds.json.
// - smash-layout.js: where things go, from the scene's Layout (game/<scene>.json or a showcase
//   entry's), or near the filmed path with none.
// - smash-story.js: Wisp, the paper with each level's rules, the countdown and the score sheet.
// - smash-play.js: the throw and the flying bits; smash-place.js: the walls from the splat;
//   smash-physics.js: your body; smash-meshes.js and smash-human.js: the shapes; smash-sound.js.
//
// - Like a PC game on a laptop: the mouse is locked to the view while a round runs, so moving it
//   looks around and a click throws at the aim dot in the middle. Esc frees the mouse and pauses;
//   Esc again, or End smash, ends the game. Phones keep drag to look and tap to throw.
// - Walls: you walk on the floor with gravity (Space jumps, G flies with Q and E), and you bump
//   into walls and things in the room, which come from the splat, leaving out floaters and fog.
// - The light: the splat is dimmed and lit through the engine's gsplatModifyVS chunk on the gsplat
//   template material, with warm light from you and every pumpkin, falling off with distance.
// - The pumpkins, lanterns, bowls, flying bits and your body are real meshes in the world layer,
//   drawn before the splat, which is drawn depth-tested over them, so a wall in front hides them.
// - Wisp lives on the page, never in the scene, so nothing can be thrown at it.

import * as pc from './vendor/playcanvas.min.mjs';
import { projectPoint } from './haunt.js';
import { GRID_MARGIN, PATH_OPEN, boxAround, buildOpenGrid, openDepth, screenFit } from './smash-place.js';
import { WEDGES, pumpkinParts, shapes } from './smash-meshes.js';
import { HUMAN_PARTS, humanPose, humanShapes, rightHand } from './smash-human.js';
import {
    bodyFits, bodyFor, canSee, chaseStep, createBody, eyeOf, followCamera, mouseLook, rescueBody, stepBody, viewDepth,
} from './smash-physics.js';
import {
    CANDY_SIZE, FURY_CAUGHT, FURY_SMASH, FURY_THROW, LANTERN_SIZE, MAX_PARTICLES, MISS_DISTANCE, PUMPKIN_RADIUS,
    blankBit, blankPose, bitAt, chaseSpeed, clockText, createPool, createThrow, furyAfter, furyKick,
    launchParts, launchShards, launchSweets, lightingFor, partPose, pointAlong, quatAxis, screenRay, smoothstep,
    targetShape, throwAt, throwHit, throwSeconds, throwStart,
} from './smash-play.js';
import { DEFAULT_RULES, MAX_TARGETS, controlsLine, createGame, levelRules, readRules } from './smash-rules.js';
import {
    AUTO_BOWLS, SPARE_SPOTS, autoSpots, freeSpot, hopAt, inBounds, keepOutOfBlocks, openestStart, planeHeight,
    readLayout, seat,
} from './smash-layout.js';
import { yawPitchOf } from './cameras.js';
import { createStory, levelLines } from './smash-story.js';
import { createSounds } from './smash-sound.js';

// The room darkens over DARK_IN seconds and comes back over DARK_OUT; during the opening it goes
// only STORY_DARK of the way. The pumpkins' light reaches LIGHT_REACH scene lengths.
const DARK_IN = 1.2;
const DARK_OUT = 0.8;
const STORY_DARK = 0.6;
const LIGHT_REACH = 0.2;
// A burst's pieces and sweets are drawn at most this share of the view's height, so one that
// flies at the camera never fills the screen.
const PIECE_SHARE = 0.1;
const LANTERN_LIGHT = 0.75;
// The pumpkins bob by BOB radii BOB_RATE times a second, sway SWAY degrees either side, and pop up
// over POP_IN seconds, one after another at the start of a round.
const BOB = 0.12;
const BOB_RATE = 0.4;
const SWAY = 25;
const SWAY_RATE = 0.11;
const POP_IN = 0.45;
const POP_STAGGER = 0.12;
// A lantern pumpkin is this many pumpkin radii tall, and a candy bowl this many across.
const LANTERN_SCALE = 2.4;
const BOWL_SCALE = 1.5;
// Walking within this many bowl sizes of a full bowl grabs its candy too.
const BOWL_REACH = 2.5;
const GOLD = [1.25, 0.95, 0.32];
const CRACKED = [1.3, 0.75, 0.55];
// A miss fades over MISS_FADE seconds once it's flown its way.
const MISS_FADE = 0.15;
const CANDY_SPIN = 14;
// A tap or a click with a free mouse moves at most TAP_SLOP pixels and lasts at most TAP_MS.
const TAP_SLOP = 10;
const TAP_MS = 600;
const MOUSE_DEGREES = 0.12;
const UNLOCK_ESC_MS = 600;
const THIRD_BACK = 0.9;
const THIRD_SIDE = 0.3;
const THIRD_UP = 0.12;
// The controls line shows for this long at the start of a round, in seconds, and a score pop for POP.
const HINT_SECONDS = 7;
const POP = 1.1;
const GO_SECONDS = 0.7;
// The pools: pieces for 8 bursts at a time, and 8 candy corns in the air.
const PIECES = 8 * (WEDGES + 1);
const THROWS = 8;
const STYLE_ID = 'splat-viewer-smash-style';
const SWEETS_PER_BOWL = 5;
// The chase, as the first game had it: a pumpkin notices you once it's on screen with nothing in
// the way, looked at every SEE_EVERY seconds, or once you're within HEAR scene lengths. It waits
// NOTICE seconds, then comes after you around the walls. A new one appears at least KEEP_AWAY
// scene lengths from you, so it doesn't catch you at once.
const SEE_EVERY = 0.2;
const HEAR = 0.25;
const NOTICE = 0.8;
const KEEP_AWAY = 0.35;
// The light: steady, with no flicker. A pumpkin's light fades in as it pops up and out over
// LIGHT_FADE seconds once it's smashed, and how fired up you are moves the room's light only
// slowly, over about FURY_SMOOTH seconds, so nothing blinks.
const LIGHT_FADE = 0.5;
const FURY_SMOOTH = 1.2;
// A jump pressed up to JUMP_BUFFER seconds before landing still happens. With a move key held but
// the body going nowhere for UNSTICK seconds, the body slips through whatever holds it, so it can
// never be stuck.
const JUMP_BUFFER = 0.15;
const UNSTICK = 0.5;
// The soft orange glow at the edges when a pumpkin catches you, in seconds.
const CAUGHT_GLOW = 0.5;
// With a Layout's floor, standing more than this share of your height above it is standing on
// the splat's loose bits, so the body goes back down to the floor.
const FLOOR_SLACK = 0.05;

const LIGHTS = Array.from({ length: MAX_TARGETS }, (_, i) => `uSmashLight${i}`);
const sum = (names, reach) => names.map((name) => `smashLight(${name}, center, ${reach})`).join('\n        + ');
const ROOM_GLSL = `
uniform vec4 uSmashRoom;
uniform vec4 uSmashReach;
uniform vec4 uSmashPlayer;
${LIGHTS.map((name) => `uniform vec4 ${name};`).join('\n')}
const vec3 SMASH_PUMPKIN = vec3(1.0, 0.55, 0.2);
const vec3 SMASH_PLAYER = vec3(1.0, 0.86, 0.68);

// One light at a splat's centre: xyz is where it is, w how bright, and inv is one over its reach
// squared.
float smashLight(vec4 light, vec3 p, float inv) {
    vec3 d = p - light.xyz;
    float x = clamp(1.0 - dot(d, d) * inv, 0.0, 1.0);
    return light.w * x * x;
}

void modifySplatCenter(inout vec3 center) {
}

void modifySplatRotationScale(vec3 originalCenter, vec3 modifiedCenter, inout vec4 rotation, inout vec3 scale) {
}

void modifySplatColor(vec3 center, inout vec4 color) {
    float pumpkins = ${sum(LIGHTS, 'uSmashRoom.a')};
    float player = smashLight(uSmashPlayer, center, uSmashReach.x);
    color.rgb *= uSmashRoom.rgb + SMASH_PUMPKIN * pumpkins + SMASH_PLAYER * player;
}
`;

// The parts' shader: each instance is placed by aPlace (xyz and a size), turned by aTurn (a
// quaternion) and tinted by aTint (rgb, and a in extra glow). A vertex that glows (its colour's
// alpha) is drawn at full colour; the rest are shaded by how much they face the camera.
const PART_VS = `
attribute vec3 aPosition;
attribute vec3 aNormal;
attribute vec4 aColor;
attribute vec4 aPlace;
attribute vec4 aTurn;
attribute vec4 aTint;
uniform mat4 matrix_viewProjection;
uniform vec3 view_position;
varying vec3 vColor;

vec3 turnBy(vec4 q, vec3 v) {
    return v + 2.0 * cross(q.xyz, cross(q.xyz, v) + q.w * v);
}

void main(void) {
    vec3 world = aPlace.xyz + turnBy(aTurn, aPosition * aPlace.w);
    vec3 normal = turnBy(aTurn, aNormal);
    float facing = max(dot(normal, normalize(view_position - world)), 0.0);
    float shade = 0.35 + 0.5 * facing + 0.15 * max(normal.y, 0.0);
    float glow = clamp(aColor.a + aTint.a, 0.0, 1.0);
    vColor = aColor.rgb * aTint.rgb * mix(shade, 1.0, glow);
    gl_Position = matrix_viewProjection * vec4(world, 1.0);
}
`;
const PART_FS = `
varying vec3 vColor;

void main(void) {
    gl_FragColor = vec4(vColor, 1.0);
}
`;
// Floats per instance: aPlace, aTurn and aTint.
const FLOATS = 12;
const WHITE = [1, 1, 1];
const DIM = [0.45, 0.4, 0.5];
const ANGRY_FACE = [1, 0.72, 0.5];

function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text) {
        node.textContent = text;
    }
    return node;
}

// The game's stylesheet, linked once per page from beside this module, so the page's
// Content-Security-Policy (style-src 'self') allows it.
function addStyles() {
    if (document.getElementById(STYLE_ID)) {
        return;
    }
    const link = document.createElement('link');
    link.id = STYLE_ID;
    link.rel = 'stylesheet';
    link.href = new URL('./smash.css', import.meta.url).href;
    document.head.append(link);
}

// One shape drawn as one instanced mesh, with room for capacity instances a frame.
function createGroup(device, material, node, format, shape, capacity) {
    const mesh = new pc.Mesh(device);
    mesh.setPositions(shape.positions);
    mesh.setNormals(shape.normals);
    mesh.setColors(shape.colors, 4);
    mesh.setIndices(shape.indices);
    mesh.update(pc.PRIMITIVE_TRIANGLES);
    const data = new Float32Array(capacity * FLOATS);
    const buffer = new pc.VertexBuffer(device, format, capacity, { usage: pc.BUFFER_DYNAMIC, data });
    const instance = new pc.MeshInstance(mesh, material, node);
    instance.setInstancing(buffer);
    instance.instancingCount = 0;
    instance.visible = false;
    let count = 0;
    return {
        instance,
        add(position, size, turn, tint = WHITE, glow = 0) {
            if (count >= capacity || !(size > 0)) {
                return;
            }
            const o = count * FLOATS;
            data[o] = position[0];
            data[o + 1] = position[1];
            data[o + 2] = position[2];
            data[o + 3] = size;
            data[o + 4] = turn[0];
            data[o + 5] = turn[1];
            data[o + 6] = turn[2];
            data[o + 7] = turn[3];
            data[o + 8] = tint[0];
            data[o + 9] = tint[1];
            data[o + 10] = tint[2];
            data[o + 11] = glow;
            count += 1;
        },
        // Sends this frame's instances to the GPU and draws that many.
        flush() {
            if (count > 0) {
                buffer.unlock(0, count * FLOATS * 4);
            }
            instance.instancingCount = count;
            instance.visible = count > 0;
            count = 0;
        },
        destroy() {
            instance.destroy();
            buffer.destroy();
        },
    };
}

// game/rounds.json, read once per page, or the same numbers from smash-rules.js.
let rulesFile = null;
function loadRules() {
    rulesFile ??= fetch(new URL('./game/rounds.json', import.meta.url))
        .then((answer) => (answer.ok ? answer.json() : null))
        .catch(() => null);
    return rulesFile;
}

// Adds pumpkin smash to a viewer whose splat has loaded and whose cameras gave a tour path.
//
// options:
//   app, container, canvas  the engine app, the viewer's element and its canvas
//   view                    the camera's view object, which the viewer keeps up to date
//   place()                 puts the engine's camera where view says
//   path                    tour.js's path of the filmed walk
//   splat, resource         the splat's entity and its loaded resource, whose centres show the walls
//   touch                   whether this is a touch screen
//   announce(text)          shows a short message
//   stopTour()              pauses the tour if it's playing
//   haunt                   haunted mode, { on, toggle(view) }
//   before                  the element the game's button goes in front of
//   layout                  the scene's Layout (smash-layout.js), or null to place things near the path
//   staged                  true when the page has its own Play button (stage.js)
//   onChange()              called when the game starts or ends
//
// Returns { active, play(), destroy() }. active is true from the opening to the score sheet.
export function createPumpkinSmash({ app, container, canvas, view, place, path, splat, resource, touch, announce, stopTour, haunt, before, layout = null, staged = false, onChange = () => {} }) {
    addStyles();
    const device = app.graphicsDevice;
    const world = app.scene.layers.getLayerById(pc.LAYERID_WORLD);
    const template = app.scene.gsplat.material;
    const still = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    const sounds = createSounds();
    const parts = pumpkinParts();
    const random = Math.random;
    const length = view.sceneLength;
    const scene = readLayout(layout);
    const radius = scene?.radius ?? PUMPKIN_RADIUS * length;
    const lanternSize = scene?.radius ? radius * LANTERN_SCALE : LANTERN_SIZE * length;
    const bowlSize = radius * BOWL_SCALE;
    const wantLock = !touch && typeof canvas.requestPointerLock === 'function';
    let rules = readRules(DEFAULT_RULES, scene?.rounds);
    loadRules().then((raw) => {
        if (raw) {
            rules = readRules(raw, scene?.rounds);
        }
    });

    // ---- the page ----

    const button = element('button', 'splat-viewer-smash');
    button.type = 'button';
    const hud = element('div', 'splat-viewer-smash-hud');
    hud.hidden = true;
    const roundText = element('span', 'splat-viewer-smash-round');
    const scoreText = element('span', 'splat-viewer-smash-score');
    const comboText = element('span', 'splat-viewer-smash-combo');
    const candyText = element('span', 'splat-viewer-smash-candy');
    const clock = element('span', 'splat-viewer-smash-clock');
    clock.setAttribute('role', 'timer');
    const mute = element('button', 'splat-viewer-smash-mute');
    mute.type = 'button';
    hud.append(roundText, scoreText, comboText, candyText, clock, mute);
    const pop = element('p', 'splat-viewer-smash-pop');
    pop.setAttribute('aria-live', 'polite');
    const aim = element('div', 'splat-viewer-smash-aim');
    aim.hidden = true;
    const keys = element('p', 'splat-viewer-smash-keys', touch
        ? 'Tap to throw · drag to look · pinch to move'
        : 'Click to throw · WASD to walk · Space to jump · Esc to pause');
    keys.hidden = true;
    const paused = element('div', 'splat-viewer-smash-paused');
    paused.hidden = true;
    paused.append(
        element('p', 'splat-viewer-smash-title', 'Paused'),
        element('p', 'splat-viewer-smash-note', 'Click to carry on. Esc or End smash ends the game.'),
    );
    container.insertBefore(button, before ?? null);
    const caughtGlow = element('div', 'splat-viewer-smash-caught');
    caughtGlow.hidden = true;
    container.append(caughtGlow, aim, hud, pop, keys, paused);

    const cleanups = [];
    const listen = (target, type, handler, options) => {
        target.addEventListener(type, handler, options);
        cleanups.push(() => target.removeEventListener(type, handler, options));
    };

    // ---- state ----

    // 'off'; 'story' while the opening's paper is up; 'on' from the countdown to the score sheet;
    // and 'leaving' while the room comes back.
    let mode = 'off';
    let game = null;
    let dark = 0;
    let now = 0;
    let hauntWas = false;
    let grid;
    let shape = null;
    let body = null;
    let lastCam = [0, 0, 0];
    let meshes = null;
    let roomOn = false;
    let level = 0;
    let thirdPerson = false;

    let locked = false;
    let everLocked = false;
    let lockFailed = false;
    let releasing = false;
    let lockLostAt = -Infinity;
    let isPaused = false;
    let hintUntil = 0;
    let popUntil = -Infinity;
    let goUntil = -Infinity;
    let counted = false;
    let shown = '';
    let spots = [];
    let bowls = [];
    let jumpUntil = -Infinity;
    let stuckFor = 0;
    let caughtAt = -Infinity;
    let shownFury = 0;
    const avatar = { phase: 0, stride: 0, throwAt: -Infinity, pose: null, lastFeet: null };
    const eye = [0, 0, 0];
    const chest = [0, 0, 0];

    const room = new Float32Array([1, 1, 1, 1 / (LIGHT_REACH * length) ** 2]);
    const reach = new Float32Array([1, 0, 0, 0]);
    const playerLight = new Float32Array(4);
    const lights = LIGHTS.map(() => new Float32Array(4));
    // A slot shows one of the rules' targets, by id, at a spot of spots.
    const newSlot = () => ({
        alive: false,
        id: 0,
        kind: 'pumpkin',
        spot: -1,
        home: [0, 0, 0],
        hop: null,
        cracked: false,
        yaw: 0,
        phase: 0,
        born: 0,
        burstAt: -Infinity,
        burstCentre: [0, 0, 0],
        lastGlow: 0,
        chasing: false,
        chaseFrom: 0,
        nextLook: 0,
        memory: { side: 1 },
        pose: { centre: [0, 0, 0], turn: [0, 0, 0, 1], radius: 0 },
    });
    const slots = Array.from({ length: MAX_TARGETS }, newSlot);
    const pieces = createPool(PIECES, blankBit);
    const particles = createPool(MAX_PARTICLES, blankBit);
    const throws = createPool(THROWS, () => ({ flight: null, kind: 'miss', index: -1, id: 0, roll: 0 }));
    const pose = blankPose();
    const flight = { position: [0, 0, 0], direction: [0, 0, 1], done: false };
    const candyTurn = [0, 0, 0, 1];
    const still4 = [0, 0, 0, 1];
    const up = [0, 1, 0];
    const hopOut = [0, 0, 0];

    const story = createStory({
        container,
        still,
        scene: scene?.scene ?? (globalThis.location?.pathname ?? 'scene'),
        storage: globalThis.localStorage,
        muted: () => sounds.muted,
        setMuted: (on) => {
            sounds.setMuted(on);
            showMute();
        },
        wispFrom: () => {
            if (scene?.wisp == null) {
                return null;
            }
            const at = projectPoint(view, scene.wisp, canvas.clientWidth, canvas.clientHeight);
            return at === null ? null : { x: at.x, y: at.y };
        },
    });

    // ---- the engine parts, made on the first game ----

    function buildMeshes() {
        const material = new pc.ShaderMaterial({
            uniqueName: 'PumpkinSmashParts',
            vertexGLSL: PART_VS,
            fragmentGLSL: PART_FS,
            attributes: {
                aPosition: pc.SEMANTIC_POSITION,
                aNormal: pc.SEMANTIC_NORMAL,
                aColor: pc.SEMANTIC_COLOR,
                aPlace: pc.SEMANTIC_ATTR12,
                aTurn: pc.SEMANTIC_ATTR13,
                aTint: pc.SEMANTIC_ATTR14,
            },
        });
        material.cull = pc.CULLFACE_NONE;
        material.update();
        const node = new pc.GraphNode('pumpkin-smash');
        const format = new pc.VertexFormat(device, [
            { semantic: pc.SEMANTIC_ATTR12, components: 4, type: pc.TYPE_FLOAT32 },
            { semantic: pc.SEMANTIC_ATTR13, components: 4, type: pc.TYPE_FLOAT32 },
            { semantic: pc.SEMANTIC_ATTR14, components: 4, type: pc.TYPE_FLOAT32 },
        ]);
        const s = shapes();
        const group = (part, capacity) => createGroup(device, material, node, format, part, capacity);
        const groups = {
            wedge: group(s.wedge, MAX_TARGETS * WEDGES + PIECES),
            stem: group(s.stem, MAX_TARGETS + PIECES),
            face: group(s.face, MAX_TARGETS),
            candy: group(s.candyCorn, THROWS),
            sweet: group(s.sweet, MAX_PARTICLES + 8 * SWEETS_PER_BOWL),
            sparkle: group(s.sparkle, MAX_PARTICLES),
            shard: group(s.shard, MAX_PARTICLES),
            lantern: group(s.lantern, MAX_TARGETS),
            bowl: group(s.bowl, 8),
        };
        const human = humanShapes();
        for (const part of HUMAN_PARTS) {
            groups[part] = group(human[part], 2);
        }
        const instances = Object.values(groups).map((g) => g.instance);
        world.addMeshInstances(instances, true);
        return { material, groups, instances };
    }

    // The splat's centres counted into the grid of open and solid space, or null with no centres.
    function buildGrid() {
        const centres = resource?.centers ?? null;
        if (!centres || centres.length < 3) {
            return null;
        }
        const m = splat.getWorldTransform().data;
        const toViewer = {
            rows: [[m[0], m[4], m[8]], [m[1], m[5], m[9]], [m[2], m[6], m[10]]],
            offset: [m[12], m[13], m[14]],
        };
        // The grid covers the filmed path and, with a Layout, every pumpkin and bowl spot, so the
        // walls between them are counted. Outside the grid counts as open, so the play bounds
        // and the start needn't be in it, which keeps its cubes small and the walls true.
        const extra = scene === null ? [] : [...scene.pumpkins.map((spot) => spot.position),
            ...scene.bowls.map((spot) => spot.position)];
        const include = [...path.positions, ...extra];
        return buildOpenGrid(centres, toViewer, boxAround(include, GRID_MARGIN * length), {
            include,
            keepOpen: path.positions,
            openRadius: PATH_OPEN * length,
        });
    }

    // Where the targets and bowls can go: the Layout's spots, or spots near the filmed path.
    function buildSpots() {
        if (scene !== null) {
            spots = scene.pumpkins;
            bowls = scene.bowls.map((spot) => ({ position: [...spot.position] }));
            return;
        }
        const most = Math.max(...rules.rounds.map((r) => r.pumpkins + r.lanterns + r.golden));
        spots = autoSpots({ path, grid, view, radius, count: most + SPARE_SPOTS, random });
        const bowlSpots = autoSpots({ path, grid, view, radius: bowlSize, count: AUTO_BOWLS, random });
        // A bowl found in the open air sits with its bottom where the point is.
        bowls = bowlSpots.map((spot) => ({ position: [spot.position[0], spot.position[1] - bowlSize * 0.25, spot.position[2]] }));
    }

    // ---- the light ----

    function setRoom(on) {
        if (on === roomOn) {
            return;
        }
        roomOn = on;
        const chunks = template.getShaderChunks(pc.SHADERLANGUAGE_GLSL);
        if (on) {
            chunks.set('gsplatModifyVS', ROOM_GLSL);
            template.setParameter('uSmashRoom', room);
            template.setParameter('uSmashReach', reach);
            template.setParameter('uSmashPlayer', playerLight);
            LIGHTS.forEach((name, i) => template.setParameter(name, lights[i]));
        } else {
            chunks.delete('gsplatModifyVS');
        }
        template.update();
    }

    // The light, steady: each pumpkin's glow rises as it pops up and sinks over LIGHT_FADE once it's
    // gone, with no flicker and no flash, and the room's own light follows how fired up you are
    // only slowly (shownFury), so it never blinks.
    function writeRoom(dt) {
        const k = smoothstep(dark);
        shownFury += (level - shownFury) * Math.min(1, dt / FURY_SMOOTH);
        const light = lightingFor(shownFury);
        for (let c = 0; c < 3; c++) {
            room[c] = 1 + (light.keep[c] - 1) * k;
        }
        reach[0] = 1 / (light.playerReach * length) ** 2;
        playerLight[0] = chest[0];
        playerLight[1] = chest[1];
        playerLight[2] = chest[2];
        playerLight[3] = (mode === 'on' ? light.playerStrength : 0) * k;
        slots.forEach((slot, i) => {
            const out = lights[i];
            const glowing = slot.alive && now >= slot.born;
            const strength = slot.kind === 'lantern' ? LANTERN_LIGHT : slot.kind === 'golden' ? 1.4 : light.pumpkinGain;
            let own;
            if (glowing) {
                own = Math.min(1, (now - slot.born) / POP_IN) * strength;
                slot.lastGlow = own;
            } else {
                own = slot.lastGlow * Math.max(0, 1 - (now - slot.burstAt) / LIGHT_FADE);
            }
            const at = glowing ? slot.pose.centre : slot.burstCentre;
            out[0] = at[0];
            out[1] = at[1];
            out[2] = at[2];
            out[3] = own * k;
        });
        // The template material's changes reach the splat's own material on its next update.
        template.update();
    }

    // ---- you ----

    function setCamera() {
        eyeOf(shape, body, eye);
        chest[0] = eye[0];
        chest[1] = eye[1] - 0.25 * shape.height;
        chest[2] = eye[2];
        let camera = [...eye];
        if (thirdPerson) {
            const above = [eye[0], eye[1] + THIRD_UP * shape.height, eye[2]];
            const roomAbove = grid === null || openDepth(grid, eye, up, THIRD_UP * shape.height + grid.cell) > THIRD_UP * shape.height;
            camera = followCamera(grid, roomAbove ? above : eye, view, THIRD_BACK * shape.height, THIRD_SIDE * shape.height);
        }
        view.position = camera;
        lastCam = [...camera];
        place();
    }

    // Takes how far the viewer's controls moved the camera this frame and moves your body that
    // far, through the walls' physics, inside the Layout's play bounds. Paused, it puts the camera back.
    // Two rules keep the body from ever being stuck: a body that doesn't fit where it is moves
    // freely until it does (stepBody), and one that's asked to move but has gone nowhere for
    // UNSTICK seconds slips through whatever holds it, this frame with no walls.
    function moveBody(step) {
        const move = [view.position[0] - lastCam[0], view.position[1] - lastCam[1], view.position[2] - lastCam[2]];
        if (step > 0) {
            const before = [...body.feet];
            const asked = Math.hypot(move[0], move[2]);
            const free = stuckFor >= UNSTICK;
            stepBody(free ? null : grid, shape, body, move, step, now < jumpUntil);
            if (body.vy > 0) {
                jumpUntil = -Infinity;   // the jump happened
            }
            if (scene?.bounds) {
                body.feet = inBounds(body.feet, scene.bounds);
            }
            if (scene?.blocks.length) {
                body.feet = keepOutOfBlocks(before, body.feet, shape.radius, shape.height, scene.blocks);
            }
            // With a Layout's floor, the body walks on it: it never drops through where the splat's
            // floor is thin, and never climbs the splat's loose bits above it, like a stair of
            // solid cubes up a wall. The Layout's blocks are the room's real furniture.
            if (scene?.floor && !body.flying) {
                const ground = planeHeight(scene.floor, body.feet[0], body.feet[2]);
                const perched = body.onGround && body.feet[1] > ground + FLOOR_SLACK * shape.height;
                if (body.feet[1] <= ground || perched) {
                    body.feet[1] = ground;
                    body.vy = Math.max(0, body.vy);
                    body.onGround = true;
                    body.airTime = 0;
                }
            }
            const moved = Math.hypot(body.feet[0] - before[0], body.feet[2] - before[2]);
            stuckFor = asked > 1e-6 && moved < 0.2 * asked ? stuckFor + step : 0;
            if (free && bodyFits(grid, shape, body.feet, body.flying || shape.gravity === null)) {
                stuckFor = 0;
            }
            const target = Math.min(1, moved / step / (0.4 * length));
            avatar.stride += (target - avatar.stride) * Math.min(1, step * 8);
            avatar.phase += (moved / (0.9 * shape.height)) * 2 * Math.PI;
        }
        setCamera();
    }

    // ---- the targets ----

    function nearestOnPath(point) {
        let best = path.positions[0];
        let bestDistance = Infinity;
        for (const p of path.positions) {
            const d = (p[0] - point[0]) ** 2 + (p[1] - point[1]) ** 2 + (p[2] - point[2]) ** 2;
            if (d < bestDistance) {
                bestDistance = d;
                best = p;
            }
        }
        return best;
    }

    const sizeOf = (kind) => (kind === 'lantern' ? lanternSize * 0.5 : radius);
    const takenSpots = () => new Set(slots.filter((slot) => slot.alive).map((slot) => slot.spot));
    const slotOf = (id) => slots.find((slot) => slot.alive && slot.id === id) ?? null;

    function face(slot) {
        const facing = nearestOnPath(slot.home);
        slot.yaw = Math.atan2(facing[0] - slot.home[0], facing[2] - slot.home[2]);
    }

    // Puts a target at a spot, popping up after delay seconds.
    function putTarget(target, spot, delay) {
        const slot = slots.find((item) => !item.alive);
        if (!slot || spot < 0) {
            return;
        }
        slot.alive = true;
        slot.id = target.id;
        slot.kind = target.kind;
        slot.spot = spot;
        slot.home = seat(spots[spot], sizeOf(target.kind));
        slot.hop = null;
        slot.cracked = false;
        slot.phase = random();
        slot.born = now + delay;
        slot.chasing = false;
        slot.nextLook = now + delay + POP_IN;
        slot.memory = { side: 1 };
        face(slot);
    }

    function hop(slot) {
        if (slot.chasing) {
            return;
        }
        const next = freeSpot(spots.length, takenSpots(), random, slot.spot);
        if (next < 0) {
            return;
        }
        slot.hop = { from: [...slot.home], start: now };
        slot.spot = next;
        slot.home = seat(spots[next], sizeOf(slot.kind));
        sounds.throwSound();
    }

    // Where a slot's target is this frame, written into slot.pose: bobbing, swaying, hopping,
    // popping up, and shrinking away while the room comes back. One never fills the screen.
    function poseTarget(slot) {
        const age = now - slot.born;
        const t = Math.min(1, Math.max(0, age / POP_IN));
        const popIn = t <= 0 ? 0 : 1 + 2.7 * (t - 1) ** 3 + 1.7 * (t - 1) ** 2;
        const size = slot.kind === 'lantern' ? lanternSize : radius;
        const bob = still || slot.kind === 'lantern' ? 0 : Math.sin(2 * Math.PI * (BOB_RATE * now + slot.phase)) * BOB * radius;
        const sway = still ? 0 : (SWAY * Math.PI / 180) * Math.sin(2 * Math.PI * (SWAY_RATE * now + slot.phase * 3.1));
        const centre = slot.pose.centre;
        let at = slot.home;
        if (slot.hop !== null) {
            const hopNow = hopAt(slot.hop.from, slot.home, now - slot.hop.start, radius, hopOut);
            at = hopNow.position;
            if (hopNow.done) {
                slot.hop = null;
                face(slot);
            }
        }
        centre[0] = at[0];
        centre[1] = at[1] + bob;
        centre[2] = at[2];
        quatAxis(up, slot.yaw + sway, slot.pose.turn);
        const away = Math.hypot(centre[0] - view.position[0], centre[1] - view.position[1], centre[2] - view.position[2]);
        const leaving = mode === 'leaving' ? smoothstep(dark) : 1;
        slot.pose.radius = size * Math.max(0, popIn) * screenFit(away, size, view.fov) * leaving;
    }

    // Shows a score change for a moment by the score.
    function showPop(text, good) {
        pop.textContent = text;
        pop.classList.toggle('is-good', good);
        popUntil = now + POP;
    }

    // A target goes: its pieces fly and its light fades out over LIGHT_FADE, never all at once.
    function burst(slot) {
        slot.alive = false;
        slot.burstAt = now;
        slot.burstCentre = [...slot.pose.centre];
        if (slot.kind === 'lantern') {
            launchShards(slot.pose.centre, Math.max(slot.pose.radius, lanternSize * 0.5), random, now, (at) => particles.spawn(at));
        } else {
            launchParts(slot.pose, parts, random, now, (at) => pieces.spawn(at));
        }
        launchSweets(slot.pose.centre, Math.max(slot.pose.radius, radius * 0.5), random, now, (at) => particles.spawn(at));
    }

    // A candy corn reached a target: the rules say what it did.
    function landHit(slot) {
        const result = game.hit(slot.id);
        if (result === null) {
            return;
        }
        if (result.result === 'crack') {
            slot.cracked = true;
            sounds.lanternSound();
            launchShards(slot.pose.centre, lanternSize * 0.3, random, now, (at) => particles.spawn(at), 8);
            showPop('Crack! One more', true);
            return;
        }
        level = furyKick(level, FURY_SMASH);
        if (slot.kind === 'lantern') {
            sounds.lanternSound();
        }
        sounds.smashSound();
        burst(slot);
        const combo = result.multiplier > 1 ? ` ×${result.multiplier} combo!` : '';
        const bonus = result.bonusSeconds > 0 ? ` +${result.bonusSeconds} s` : '';
        showPop(`+${result.points}${combo}${bonus}`, true);
    }

    function clearTargets(flash) {
        for (const slot of slots) {
            if (slot.alive) {
                if (flash) {
                    burst(slot);
                } else {
                    slot.alive = false;
                    slot.lastGlow = 0;
                }
            }
        }
    }

    // A chasing pumpkin reached you: the rules take their point, and it bursts at your feet with a
    // soft orange glow at the edges of the view.
    function caughtBy(slot) {
        const lost = game.caught(slot.id);
        if (lost === null) {
            return;
        }
        level = furyKick(level, FURY_CAUGHT);
        caughtAt = now;
        sounds.caughtSound();
        burst(slot);
        showPop(lost > 0 ? `−${lost} caught!` : 'Caught!', false);
    }

    // The chase, as the first game had it: a pumpkin that sees you, or hears you close by, waits
    // NOTICE seconds, then comes after you round the walls, slow at first and quicker as the level
    // goes on. Hoppers stop hopping once they chase.
    function chase(slot, step) {
        if (!game.chasing || now < slot.born || slot.kind === 'golden' || slot.hop !== null) {
            return;
        }
        if (!slot.chasing && now >= slot.nextLook) {
            slot.nextLook = now + SEE_EVERY;
            const width = canvas.clientWidth;
            const height = canvas.clientHeight;
            const spot = projectPoint(view, slot.home, width, height);
            const onScreen = spot !== null && spot.x >= 0 && spot.x <= width && spot.y >= 0 && spot.y <= height;
            const near = Math.hypot(slot.home[0] - chest[0], slot.home[1] - chest[1], slot.home[2] - chest[2]) < HEAR * length;
            if (near || (onScreen && canSee(grid, view.position, slot.home, radius))) {
                slot.chasing = true;
                slot.chaseFrom = now + NOTICE;
            }
        }
        if (slot.chasing && now >= slot.chaseFrom) {
            const speed = chaseSpeed(game.elapsed, game.roundSeconds) * length * (slot.kind === 'lantern' ? 0.6 : 1);
            chaseStep(grid, slot.home, chest, speed, sizeOf(slot.kind) * 0.9, step, slot.memory);
            slot.yaw = Math.atan2(chest[0] - slot.home[0], chest[2] - slot.home[2]);
            // Caught once it reaches your chest or your eyes, so it never sits in the camera.
            const gap = Math.min(
                Math.hypot(slot.home[0] - chest[0], slot.home[1] - chest[1], slot.home[2] - chest[2]),
                Math.hypot(slot.home[0] - eye[0], slot.home[1] - eye[1], slot.home[2] - eye[2]));
            if (gap < sizeOf(slot.kind) + 1.5 * shape.radius) {
                poseTarget(slot);
                caughtBy(slot);
            }
        }
    }

    // A free spot for a new target, away from you when one is, so it can't catch you at once.
    function spotAwayFromYou() {
        const taken = takenSpots();
        const away = [];
        for (let i = 0; i < spots.length; i++) {
            const p = spots[i].position;
            if (!taken.has(i) && Math.hypot(p[0] - chest[0], p[1] - chest[1], p[2] - chest[2]) >= KEEP_AWAY * length) {
                away.push(i);
            }
        }
        return away.length > 0 ? away[Math.floor(random() * away.length)] : freeSpot(spots.length, taken, random);
    }

    // ---- the bowls ----

    function bowlCentre(bowl) {
        return [bowl.position[0], bowl.position[1] + bowlSize * 0.25, bowl.position[2]];
    }

    function grabBowl(index) {
        const amount = game.grabBowl(index);
        if (amount > 0) {
            sounds.smashSound();
            launchSweets(bowlCentre(bowls[index]), bowlSize * 0.4, random, now, (at) => particles.spawn(at), 6, 10);
            showPop(`+${amount} candy corn`, true);
        }
        return amount > 0;
    }

    // ---- throwing ----

    function throwCandy(x, y, width, height) {
        if (game === null || game.state !== 'playing' || isPaused) {
            return;
        }
        const ray = screenRay(view, x, y, width, height);
        const furthest = MISS_DISTANCE * length * 1.5;
        const wall = grid ? openDepth(grid, ray.origin, ray.direction, furthest) : Infinity;
        // A click on a candy bowl grabs its candy, and needs none.
        const bowlHit = throwHit(ray.origin, ray.direction,
            bowls.map((bowl, i) => (game.bowlFull(i) ? { centre: bowlCentre(bowl), radius: bowlSize * 0.6 } : null)),
            Math.min(furthest, wall + bowlSize));
        if (bowlHit !== null && grabBowl(bowlHit.index)) {
            return;
        }
        if (!game.throwCandy()) {
            showPop('Out of candy corn! Grab a candy bowl', false);
            sounds.caughtSound();
            return;
        }
        const targets = slots.map((slot) => (slot.alive && slot.pose.radius > 0
            ? targetShape(slot.kind, slot.pose.centre, slot.pose.radius) : null));
        const hit = throwHit(ray.origin, ray.direction, targets, Math.min(furthest, wall));
        const candy = throws.spawn(now);
        if (hit !== null) {
            candy.kind = 'target';
            candy.index = hit.index;
            candy.id = slots[hit.index].id;
        } else {
            candy.kind = wall < furthest ? 'wall' : 'miss';
            candy.index = -1;
            candy.id = 0;
        }
        const distance = hit !== null ? hit.distance : Math.min(furthest, wall);
        const target = ray.origin.map((value, c) => value + ray.direction[c] * distance);
        const hand = thirdPerson && avatar.pose ? rightHand(avatar.pose) : null;
        const from = hand ?? throwStart(view, ray);
        candy.flight = createThrow(from, target, throwSeconds(Math.hypot(target[0] - from[0], target[1] - from[1], target[2] - from[2]), length));
        candy.roll = random() * Math.PI * 2;
        avatar.throwAt = now;
        level = furyKick(level, FURY_THROW);
        sounds.throwSound();
    }

    function throwAtAim() {
        throwCandy(canvas.clientWidth / 2, canvas.clientHeight / 2, canvas.clientWidth, canvas.clientHeight);
    }

    // ---- the mouse ----

    function requestLock() {
        if (!wantLock || lockFailed || document.pointerLockElement === canvas) {
            return;
        }
        try {
            const asked = canvas.requestPointerLock();
            asked?.catch?.(() => {});
        } catch {
            lockFailed = !everLocked;
        }
    }

    function releaseLock() {
        if (document.pointerLockElement === canvas) {
            releasing = true;
            document.exitPointerLock();
        }
    }

    function pause() {
        isPaused = true;
        paused.hidden = false;
        keys.hidden = false;
        showAim();
    }

    function resume() {
        isPaused = false;
        paused.hidden = true;
        hintUntil = Math.max(hintUntil, now + 3);
        showAim();
    }

    const playing = () => mode === 'on' && game !== null && game.state === 'playing';

    function showAim() {
        aim.hidden = !(locked && playing() && !isPaused);
    }

    // ---- the game on screen ----

    function showHud() {
        if (game === null) {
            return;
        }
        const multiplier = game.multiplierAt();
        const text = [game.round, game.score, multiplier, game.candy, clockText(game.timeLeft), game.state].join('|');
        if (text === shown) {
            return;
        }
        shown = text;
        roundText.textContent = `Level ${game.round + 1}/3`;
        scoreText.textContent = `🎃 ${game.score}`;
        scoreText.setAttribute('aria-label', `Score: ${game.score}`);
        comboText.textContent = multiplier > 1 ? `×${multiplier}` : '';
        comboText.hidden = multiplier <= 1;
        candyText.textContent = `🍬 ${game.candy}`;
        candyText.setAttribute('aria-label', `${game.candy} candy corn left`);
        candyText.classList.toggle('is-low', game.candy <= 3);
        candyText.hidden = game.state === 'countdown';
        clock.textContent = game.state === 'playing' ? clockText(game.timeLeft) : '';
        clock.classList.toggle('is-low', game.state === 'playing' && game.timeLeft <= 10);
    }

    function showButton() {
        const on = mode !== 'off' && mode !== 'leaving';
        // On a page with its own Play button (stage.js) the game's button shows only while a game
        // runs, to end it.
        button.hidden = staged && !on;
        button.textContent = on ? '■ End smash' : '🎃 Pumpkin smash';
        button.setAttribute('aria-pressed', String(on));
        button.setAttribute('aria-label', on
            ? 'End pumpkin smash and put the room back'
            : 'Play pumpkin smash: three levels of throwing candy corn at the pumpkins that come after you');
        onChange();
    }

    function showMute() {
        mute.textContent = sounds.muted ? '🔇' : '🔊';
        mute.setAttribute('aria-pressed', String(sounds.muted));
        mute.setAttribute('aria-label', sounds.muted ? 'Turn the sounds on' : 'Mute the sounds');
    }

    function toggleMute() {
        sounds.setMuted(!sounds.muted);
        showMute();
    }

    // Sets up the engine parts and your body once, and the room's light. Returns false when
    // the scene has nowhere to put a pumpkin.
    function prepare() {
        meshes ??= buildMeshes();
        if (grid === undefined) {
            grid = buildGrid();
            shape = bodyFor(grid, path, length);
        }
        // A Layout can say where a game starts, so the pumpkins are in reach. With none, the game
        // starts at the filmed spot that sees the most open room, level, never nose to a wall.
        if (scene !== null && scene.start !== null) {
            view.position = [...scene.start.position];
            view.yaw = scene.start.yaw;
            view.pitch = scene.start.pitch;
        } else if (grid !== null) {
            const reach = MISS_DISTANCE * length * 2;
            const i = openestStart(path, (p, f) => viewDepth(grid, p, yawPitchOf(f).yaw, reach));
            view.position = [...path.positions[i]];
            view.yaw = yawPitchOf(path.forwards[i]).yaw;
            view.pitch = 0;
        }
        thirdPerson = false;
        body = createBody(shape, view.position);
        rescueBody(grid, shape, body, path);
        avatar.stride = 0;
        if (spots.length === 0) {
            buildSpots();
        }
        if (spots.length > 0) {
            setRoom(true);
        }
        return spots.length > 0;
    }

    // Play: the opening. The room dims, Wisp floats in and the paper unrolls.
    function open() {
        sounds.wake();
        stopTour();
        if (mode === 'off' || mode === 'leaving') {
            hauntWas = haunt.on;
            if (haunt.on) {
                haunt.toggle(view);
            }
        }
        if (!prepare()) {
            announce('There was nowhere in this scene to put a pumpkin.');
            return;
        }
        mode = 'story';
        clearTargets(false);
        hud.hidden = true;
        const viewerHint = container.querySelector('.splat-viewer-hint');
        if (viewerHint) {
            viewerHint.hidden = true;
        }
        setCamera();
        showButton();
        showRules(0, startGame);
    }

    // A level's rules page on the paper, before it starts. onStart() when the player presses Start.
    function showRules(i, onStart) {
        story.rules({
            title: `Level ${i + 1} of ${rules.rounds.length}: ${rules.rounds[i].name}`,
            lines: levelLines(rules.rounds[i], i),
            items: levelRules(rules, i, touch),
            controls: controlsLine(touch),
            onStart,
        });
    }

    // Start: the countdown, then the rounds.
    function startGame() {
        if (mode === 'off' || mode === 'leaving') {
            return;
        }
        sounds.wake();
        game = createGame(rules, random);
        game.start();
        mode = 'on';
        counted = false;
        level = 0;
        shownFury = 0;
        stuckFor = 0;
        jumpUntil = -Infinity;
        caughtAt = -Infinity;
        isPaused = false;
        paused.hidden = true;
        pieces.clear();
        particles.clear();
        throws.clear();
        clearTargets(false);
        shown = '';
        hud.hidden = false;
        keys.hidden = false;
        hintUntil = now + HINT_SECONDS + rules.countdown_seconds;
        popUntil = -Infinity;
        showHud();
        showButton();
        // Space jumps, so it mustn't press a button that still has focus, like End smash.
        container.focus({ preventScroll: true });
        requestLock();
        showAim();
        if (shape.gravity === null && grid === null) {
            announce('This splat has no walls to find, so you fly through it.');
        }
    }

    // What the rules said happened this frame.
    function onEvents(events) {
        for (const event of events) {
            if (event.type === 'count') {
                story.countdown(event.n, !counted);
                counted = true;
            } else if (event.type === 'go') {
                story.countdown(0);
                goUntil = now + GO_SECONDS;
                // Each one on its own spot, away from you where the scene has room.
                game.targets.forEach((target, i) => putTarget(target, spotAwayFromYou(), i * POP_STAGGER));
            } else if (event.type === 'spawn') {
                // A smashed or caught one's place is filled somewhere away from you.
                putTarget(event.target, spotAwayFromYou(), 0);
            } else if (event.type === 'golden') {
                putTarget(event.target, spotAwayFromYou(), 0);
                showPop('A golden pumpkin!', true);
            } else if (event.type === 'golden-gone') {
                const slot = slotOf(event.id);
                if (slot) {
                    burst(slot);
                }
            } else if (event.type === 'hop') {
                const slot = slotOf(event.id);
                if (slot && slot.hop === null && now >= slot.born) {
                    hop(slot);
                }
            } else if (event.type === 'round-end') {
                clearTargets(true);
                throws.clear();
            } else if (event.type === 'rules') {
                // The next level's rules page: the mouse comes free to press Start, which locks
                // it again, as browsers allow only after a click.
                releaseLock();
                keys.hidden = true;
                aim.hidden = true;
                showRules(event.round, () => {
                    if (game?.next()) {
                        hintUntil = now + HINT_SECONDS + rules.countdown_seconds;
                        keys.hidden = false;
                        container.focus({ preventScroll: true });
                        requestLock();
                        showAim();
                    }
                });
            } else if (event.type === 'over') {
                gameOver(event);
            }
        }
    }

    function gameOver(event) {
        releaseLock();
        keys.hidden = true;
        aim.hidden = true;
        showHud();
        story.sheet({
            score: game.score,
            stars: event.stars,
            results: game.results,
            line: event.line,
            onAgain: () => {
                startGame();
            },
            onBack: () => finish(),
        });
    }

    function finish() {
        if (mode === 'off' || mode === 'leaving') {
            return;
        }
        game?.end();
        mode = 'leaving';
        isPaused = false;
        releaseLock();
        throws.clear();
        story.hide();
        hud.hidden = true;
        paused.hidden = true;
        keys.hidden = true;
        aim.hidden = true;
        pop.textContent = '';
        showButton();
        if (hauntWas && !haunt.on) {
            haunt.toggle(view);
        }
        hauntWas = false;
        if (container.contains(document.activeElement) && document.activeElement !== button) {
            container.focus({ preventScroll: true });
        }
    }

    function toggle() {
        if (mode === 'story' || mode === 'on') {
            finish();
        } else {
            open();
        }
    }

    // ---- every frame ----

    function drawTargets(groups) {
        for (const slot of slots) {
            if (!slot.alive) {
                continue;
            }
            poseTarget(slot);
            if (slot.pose.radius <= 0) {
                continue;
            }
            if (slot.kind === 'lantern') {
                const tint = slot.cracked ? CRACKED : WHITE;
                groups.lantern.add(slot.pose.centre, slot.pose.radius, slot.pose.turn, tint, slot.cracked ? 0.3 : 0);
                continue;
            }
            const tint = slot.kind === 'golden' ? GOLD : WHITE;
            // A chasing pumpkin glows a little hotter and its face turns angry, so you see it coming.
            const glow = slot.kind === 'golden' ? 0.35 : slot.chasing ? 0.22 : 0;
            for (const part of parts) {
                partPose(slot.pose, part, pose);
                (part.kind === 'stem' ? groups.stem : groups.wedge).add(pose.position, pose.size, pose.turn, tint, glow);
            }
            groups.face.add(slot.pose.centre, slot.pose.radius, slot.pose.turn,
                slot.kind === 'golden' ? GOLD : slot.chasing ? ANGRY_FACE : WHITE);
        }
    }

    function drawBowls(groups) {
        if (!(mode === 'on' && game !== null)) {
            return;
        }
        const leaving = 1;
        bowls.forEach((bowl, i) => {
            const full = game.bowlFull(i);
            groups.bowl.add(bowl.position, bowlSize * leaving, still4, full ? WHITE : DIM, full ? 0.1 : 0);
            if (!full) {
                return;
            }
            for (let k = 0; k < SWEETS_PER_BOWL; k++) {
                const a = (2 * Math.PI * k) / SWEETS_PER_BOWL + (still ? 0 : now * 0.4);
                const p = [bowl.position[0] + Math.cos(a) * bowlSize * 0.18, bowl.position[1] + bowlSize * 0.5,
                    bowl.position[2] + Math.sin(a) * bowlSize * 0.18];
                groups.sweet.add(p, bowlSize * 0.22, quatAxis(up, a, [0, 0, 0, 1]), [1, 0.6 + 0.08 * k, 0.2]);
            }
        });
    }

    // A piece's size, shrunk when it's so near the camera that it would fill more than
    // PIECE_SHARE of the view.
    function nearFit(p, size) {
        const away = Math.hypot(p[0] - view.position[0], p[1] - view.position[1], p[2] - view.position[2]);
        const allowed = away * Math.tan((view.fov * Math.PI) / 360) * PIECE_SHARE;
        return size > allowed ? Math.max(0, allowed) : size;
    }

    function walkToBowls() {
        if (!playing()) {
            return;
        }
        bowls.forEach((bowl, i) => {
            const c = bowlCentre(bowl);
            if (game.bowlFull(i) && Math.hypot(c[0] - chest[0], c[1] - chest[1], c[2] - chest[2]) < bowlSize * BOWL_REACH + shape.radius) {
                grabBowl(i);
            }
        });
    }

    function update(dt) {
        if (mode === 'off') {
            return;
        }
        const real = Math.min(dt, 0.1);
        const step = isPaused ? 0 : real;
        now += step;
        const goal = mode === 'on' ? 1 : mode === 'story' ? STORY_DARK : 0;
        dark = dark < goal ? Math.min(goal, dark + real / DARK_IN) : Math.max(goal, dark - real / DARK_OUT);
        level = furyAfter(level, step);
        if (mode === 'on' && game !== null) {
            onEvents(game.step(step));
        }
        if (mode === 'on' || mode === 'story') {
            if (mode === 'on') {
                showHud();
            }
            moveBody(mode === 'on' && game?.state !== 'rules' ? step : 0);
            walkToBowls();
        }
        if (playing() && step > 0) {
            for (const slot of slots) {
                if (slot.alive) {
                    chase(slot, step);
                }
            }
        }
        caughtGlow.hidden = now - caughtAt > CAUGHT_GLOW;
        if (!caughtGlow.hidden) {
            caughtGlow.style.opacity = String(0.7 * (1 - (now - caughtAt) / CAUGHT_GLOW));
        }
        if (now > goUntil && goUntil > 0) {
            goUntil = -Infinity;
            story.countdown(null);
        }
        const { groups } = meshes;
        drawTargets(groups);
        drawBowls(groups);

        for (const candy of throws.items) {
            if (!candy.alive) {
                continue;
            }
            const age = now - candy.born;
            throwAt(candy.flight, age, flight);
            if (flight.done && candy.kind === 'target') {
                const slot = slots[candy.index];
                if (slot.alive && slot.id === candy.id && playing()) {
                    landHit(slot);
                }
                throws.retire(candy);
                continue;
            }
            if (flight.done && candy.kind === 'wall') {
                launchSweets(flight.position, radius * 0.4, random, now, (at) => particles.spawn(at), 0, 6);
                candy.kind = 'miss';
            }
            const fade = flight.done ? 1 - (age - candy.flight.seconds) / MISS_FADE : 1;
            if (fade <= 0) {
                throws.retire(candy);
                continue;
            }
            pointAlong(flight.direction, candy.roll + CANDY_SPIN * age, candyTurn);
            groups.candy.add(flight.position, CANDY_SIZE * radius * fade, candyTurn);
        }

        for (const bit of pieces.items) {
            if (!bit.alive) {
                continue;
            }
            const age = now - bit.born;
            if (age >= bit.life) {
                pieces.retire(bit);
                continue;
            }
            bitAt(bit, age, pose);
            (bit.kind === 'stem' ? groups.stem : groups.wedge).add(pose.position, nearFit(pose.position, pose.size), pose.turn);
        }
        for (const bit of particles.items) {
            if (!bit.alive) {
                continue;
            }
            const age = now - bit.born;
            if (age >= bit.life) {
                particles.retire(bit);
                continue;
            }
            bitAt(bit, age, pose);
            const g = bit.kind === 'sweet' ? groups.sweet : bit.kind === 'shard' ? groups.shard : groups.sparkle;
            g.add(pose.position, nearFit(pose.position, pose.size), pose.turn, bit.tint);
        }

        if (mode === 'on' && thirdPerson && body !== null) {
            avatar.pose = humanPose(body.feet, view.yaw, shape.height, {
                phase: avatar.phase,
                stride: avatar.stride,
                air: !body.onGround && !body.flying && shape.gravity !== null,
                flying: body.flying || shape.gravity === null,
                throwAge: now - avatar.throwAt,
            });
            for (const item of avatar.pose) {
                groups[item.part].add(item.position, shape.height, item.turn);
            }
        } else {
            avatar.pose = null;
        }

        writeRoom(real);
        Object.values(groups).forEach((g) => g.flush());

        const popLeft = popUntil - now;
        pop.style.opacity = String(Math.max(0, Math.min(1, popLeft / 0.4)));
        if (playing() && !isPaused && now > hintUntil) {
            keys.hidden = true;
        }

        if (mode === 'leaving' && dark <= 0) {
            mode = 'off';
            setRoom(false);
            clearTargets(false);
            pieces.clear();
            particles.clear();
            Object.values(groups).forEach((g) => g.flush());
            showButton();
        }
    }

    // ---- input ----

    const presses = new Map();
    let crowded = false;
    // With the mouse locked, a click throws at the aim dot. It's taken on its way down to the
    // canvas, so the viewer's own drag handling never sees it: browsers refuse setPointerCapture
    // while the pointer is locked.
    listen(container, 'pointerdown', (event) => {
        if (!locked || event.target !== canvas) {
            return;
        }
        event.stopPropagation();
        event.preventDefault();
        if (event.button === 0 && mode === 'on' && !isPaused) {
            throwAtAim();
        }
    }, { capture: true });
    listen(canvas, 'pointerdown', (event) => {
        if (event.pointerType === 'mouse' && event.button !== 0) {
            return;
        }
        if (mode !== 'on' || locked) {
            return;
        }
        sounds.wake();
        if (isPaused || (wantLock && !lockFailed && playing() && event.pointerType === 'mouse')) {
            requestLock();
            return;
        }
        presses.set(event.pointerId, { x: event.clientX, y: event.clientY, time: event.timeStamp, moved: 0 });
        if (presses.size > 1) {
            crowded = true;
        }
    });
    listen(canvas, 'pointermove', (event) => {
        const press = presses.get(event.pointerId);
        if (press) {
            press.moved = Math.max(press.moved, Math.hypot(event.clientX - press.x, event.clientY - press.y));
        }
    });
    listen(canvas, 'pointerup', (event) => {
        const press = presses.get(event.pointerId);
        presses.delete(event.pointerId);
        const tap = press && !crowded && press.moved <= TAP_SLOP && event.timeStamp - press.time <= TAP_MS;
        if (presses.size === 0) {
            crowded = false;
        }
        if (tap && mode === 'on' && !locked) {
            const box = canvas.getBoundingClientRect();
            throwCandy(event.clientX - box.left, event.clientY - box.top, box.width, box.height);
        }
    });
    listen(canvas, 'pointercancel', (event) => {
        presses.delete(event.pointerId);
        if (presses.size === 0) {
            crowded = false;
        }
    });
    listen(document, 'mousemove', (event) => {
        if (locked && mode === 'on' && !isPaused) {
            mouseLook(view, event.movementX, event.movementY, MOUSE_DEGREES);
        }
    });
    listen(document, 'pointerlockchange', () => {
        const nowLocked = document.pointerLockElement === canvas;
        if (nowLocked) {
            locked = true;
            everLocked = true;
            if (isPaused) {
                resume();
            }
        } else if (locked) {
            locked = false;
            lockLostAt = performance.now();
            if (!releasing && playing()) {
                pause();
            }
            releasing = false;
        }
        showAim();
    });
    listen(document, 'pointerlockerror', () => {
        // Before the mouse was ever locked this browser won't lock it, so the game keeps a free
        // mouse. After, it's the short wait browsers ask for after Esc; the next click tries again.
        if (!everLocked) {
            lockFailed = true;
            if (isPaused) {
                resume();
            }
        }
    });
    listen(paused, 'click', requestLock);
    listen(container, 'keydown', (event) => {
        if (event.altKey || event.ctrlKey || event.metaKey) {
            return;
        }
        const key = event.key.toLowerCase();
        if (key === 'p' && !event.repeat) {
            event.preventDefault();
            toggle();
            return;
        }
        if (mode !== 'on' && mode !== 'story') {
            return;
        }
        if (event.key === 'Escape') {
            // The Esc that frees a locked mouse pauses; the next one ends the game.
            if (locked || document.pointerLockElement === canvas || performance.now() - lockLostAt < UNLOCK_ESC_MS) {
                return;
            }
            event.preventDefault();
            finish();
        } else if (mode !== 'on') {
            // The opening's paper has its own buttons.
        } else if (event.code === 'Space') {
            if (!(event.target instanceof HTMLButtonElement)) {
                event.preventDefault();
                // Held for one frame only, a press could fall between the frames that stand on the
                // floor; buffered, it jumps on landing if it came up to JUMP_BUFFER seconds early.
                if (!event.repeat) {
                    jumpUntil = now + JUMP_BUFFER;
                }
            }
        } else if (key === 'g' && !event.repeat) {
            if (shape.gravity === null) {
                announce('No floor was found in this splat, so you can only fly.');
            } else {
                body.flying = !body.flying;
                body.vy = 0;
                announce(body.flying ? 'Flying: Q and E go down and up. G to walk again.' : 'Walking, with gravity. G to fly.');
            }
        } else if (key === 'v' && !event.repeat) {
            thirdPerson = !thirdPerson;
            announce(thirdPerson ? 'Seeing yourself from behind. V to look through your eyes.' : 'Looking through your eyes. V to see yourself.');
        } else if (key === 'm' && !event.repeat) {
            toggleMute();
        }
    });
    listen(button, 'click', toggle);
    listen(mute, 'click', () => {
        toggleMute();
        container.focus({ preventScroll: true });
    });
    app.on('update', update);
    cleanups.push(() => app.off('update', update));

    showButton();
    showMute();

    return {
        // The camera is the game's from the opening to the score sheet.
        get active() {
            return mode === 'on' || mode === 'story';
        },
        play() {
            if (mode === 'off' || mode === 'leaving') {
                open();
            }
        },
        // Ends a game from wherever it is, as End smash does, and puts the room back.
        stop() {
            finish();
        },
        destroy() {
            cleanups.forEach((cleanup) => cleanup());
            releaseLock();
            story.destroy();
            if (roomOn) {
                setRoom(false);
            }
            if (meshes !== null) {
                world.removeMeshInstances(meshes.instances, true);
                Object.values(meshes.groups).forEach((g) => g.destroy());
                meshes.material.destroy();
                meshes = null;
            }
            sounds.destroy();
            for (const node of [button, hud, pop, aim, keys, paused, caughtGlow]) {
                node.remove();
            }
        },
    };
}
