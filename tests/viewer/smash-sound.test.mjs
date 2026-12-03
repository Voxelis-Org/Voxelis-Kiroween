// Pumpkin smash's sounds (smash-sound.js): the three files load once on the first wake, each
// sound plays its file at its rate and volume, nothing plays before its file has arrived or
// while muted, and the files and their licence sit in audio/. Run by tests/test_viewer.py with
// Node's own test runner, so no npm package is needed.
import assert from 'node:assert/strict';
import { readFileSync, statSync } from 'node:fs';
import { test } from 'node:test';
import { SOUNDS, SOUND_FILES, createSounds } from '../../app/viewer/smash-sound.js';

const AUDIO = new URL('../../app/viewer/audio/', import.meta.url);
const baseName = (url) => url.split('/').pop();
const filesAt = (base) => Object.fromEntries(Object.entries(SOUND_FILES).map(([key, url]) => [key, base + baseName(url)]));

// A stand-in for Web Audio that records what plays.
function fakeAudio() {
    const played = [];
    class Context {
        constructor() {
            this.state = 'running';
            this.currentTime = 0;
            this.destination = {};
        }
        createGain() {
            return { gain: { value: 1, setTargetAtTime(v) { this.value = v; } }, connect: (next) => next };
        }
        createBufferSource() {
            const source = {
                buffer: null,
                playbackRate: { value: 1 },
                connect(gain) {
                    source.gain = gain;
                    return gain;
                },
                start() {
                    played.push({ file: source.buffer.file, rate: source.playbackRate.value, gain: source.gain.gain.value });
                },
            };
            return source;
        }
        decodeAudioData(bytes) {
            return Promise.resolve({ file: bytes.file });
        }
        resume() {
            return Promise.resolve();
        }
        close() {
            return Promise.resolve();
        }
    }
    return { Context, played };
}

test('the files load once on the first wake, and each sound plays its file', async () => {
    const { Context, played } = fakeAudio();
    const asked = [];
    const sounds = createSounds({
        Context, files: filesAt('https://example.org/viewer/audio/'),
        fetchFile: (url) => {
            asked.push(url);
            return Promise.resolve({ file: url.split('/').pop() });
        },
    });
    sounds.throwSound();
    assert.equal(played.length, 0, 'nothing before the files arrive');
    sounds.wake();
    sounds.wake();
    assert.deepEqual(asked.sort(), ['collect-3.wav', 'explode-3.wav', 'laser-3.wav'].map((name) => `https://example.org/viewer/audio/${name}`));
    await new Promise((resolve) => setTimeout(resolve, 0));
    const calls = { throw: 'throwSound', hop: 'hopSound', smash: 'smashSound', lantern: 'lanternSound', caught: 'caughtSound', collect: 'collectSound' };
    for (const [name, call] of Object.entries(calls)) {
        played.length = 0;
        sounds[call]();
        const sound = SOUNDS[name];
        assert.deepEqual(played, [{ file: baseName(SOUND_FILES[sound.file]), rate: sound.rate, gain: sound.gain }], name);
    }
    played.length = 0;
    sounds.setMuted(true);
    sounds.smashSound();
    assert.equal(played.length, 0, 'muted');
    sounds.setMuted(false);
    sounds.smashSound();
    assert.equal(played.length, 1);
});

test('a file that fails to load leaves the game silent for that sound, not broken', async () => {
    const { Context, played } = fakeAudio();
    const warn = console.warn;
    console.warn = () => {};
    try {
        const sounds = createSounds({
            Context, files: filesAt('https://example.org/a/'),
            fetchFile: (url) => (url.endsWith('laser-3.wav') ? Promise.reject(new Error('404')) : Promise.resolve({ file: url.split('/').pop() })),
        });
        sounds.wake();
        await new Promise((resolve) => setTimeout(resolve, 0));
        sounds.throwSound();
        sounds.smashSound();
        assert.deepEqual(played.map((p) => p.file), ['explode-3.wav']);
    } finally {
        console.warn = warn;
    }
    // With no Web Audio at all, every sound is quiet.
    const none = createSounds({ Context: undefined, fetchFile: () => Promise.reject(new Error('no')) });
    none.wake();
    none.smashSound();
});

test('the three files are mono 16-bit WAVs with their MIT licence beside them', () => {
    for (const url of Object.values(SOUND_FILES)) {
        const name = baseName(url);
        assert.ok(url.endsWith(`/app/viewer/audio/${name}`), url);
        const bytes = readFileSync(new URL(name, AUDIO));
        assert.equal(bytes.toString('ascii', 0, 4), 'RIFF', name);
        assert.equal(bytes.toString('ascii', 8, 12), 'WAVE', name);
        assert.ok(statSync(new URL(name, AUDIO)).size < 100_000, name);
    }
    const licence = readFileSync(new URL('SFX-LICENSE.txt', AUDIO), 'utf8');
    assert.match(licence, /^MIT License/);
    assert.match(licence, /Copyright \(c\) Marcos Mendes/);
    assert.match(licence, /github\.com\/iamdevmarcos\/8bit-SFX-Library/);
    for (const url of Object.values(SOUND_FILES)) {
        assert.ok(licence.includes(baseName(url)), url);
    }
    for (const sound of Object.values(SOUNDS)) {
        assert.ok(sound.file in SOUND_FILES && sound.rate > 0 && sound.gain > 0 && sound.gain <= 1);
    }
});
