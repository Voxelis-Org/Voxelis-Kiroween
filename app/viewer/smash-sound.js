// Pumpkin smash's sounds: three 8-bit sound files from Marcos Mendes's 8bit-SFX-Library (MIT,
// audio/SFX-LICENSE.txt), unmodified, played through Web Audio. laser-3.wav is a candy corn's
// throw, and quieter and higher a pumpkin's hop. explode-3.wav is a pumpkin bursting, higher a
// lantern's glass and lower a catch. collect-3.wav is a candy bowl's refill.
//
// The files load once, on the first wake(), the Play click, so a page loads none of them before a
// game. A sound asked for before its file has arrived is skipped. The audio context starts on the
// first sound, which always comes from a tap, a click or a key, so browsers that only allow sound
// after the visitor does something let it play. Muting turns the main volume down to nothing; it
// isn't saved.

const VOLUME = 0.6;
// The files, in audio/ beside this module, each named in full so the website's file list can be
// checked against them.
export const SOUND_FILES = Object.freeze({
    laser: new URL('./audio/laser-3.wav', import.meta.url).href,
    explode: new URL('./audio/explode-3.wav', import.meta.url).href,
    collect: new URL('./audio/collect-3.wav', import.meta.url).href,
});
// Each sound: its file, how fast it plays (1 is as recorded, 2 an octave up) and how loud.
export const SOUNDS = Object.freeze({
    throw: Object.freeze({ file: 'laser', rate: 1, gain: 0.5 }),
    hop: Object.freeze({ file: 'laser', rate: 1.5, gain: 0.2 }),
    smash: Object.freeze({ file: 'explode', rate: 1, gain: 0.8 }),
    lantern: Object.freeze({ file: 'explode', rate: 1.6, gain: 0.6 }),
    caught: Object.freeze({ file: 'explode', rate: 0.6, gain: 0.6 }),
    collect: Object.freeze({ file: 'collect', rate: 1, gain: 0.6 }),
});

// options, for the tests: Context, the AudioContext class, fetchFile(url), which gives the file's
// bytes as an ArrayBuffer, and files, SOUND_FILES's addresses.
export function createSounds({ Context = globalThis.AudioContext ?? globalThis.webkitAudioContext,
    fetchFile = (url) => fetch(url).then((answer) => (answer.ok ? answer.arrayBuffer() : Promise.reject(new Error(`${answer.status}`)))),
    files = SOUND_FILES } = {}) {
    let context = null;
    let main = null;
    let muted = false;
    const buffers = {};

    // decodeAudioData's callback form, which older Safari needs.
    const decode = (bytes) => new Promise((resolve, reject) => {
        const promise = context.decodeAudioData(bytes, resolve, reject);
        promise?.then?.(resolve, reject);
    });

    const ready = () => {
        if (!Context) {
            return false;
        }
        if (context === null) {
            context = new Context();
            main = context.createGain();
            main.gain.value = muted ? 0 : VOLUME;
            main.connect(context.destination);
            for (const [key, url] of Object.entries(files)) {
                fetchFile(url).then(decode).then((buffer) => {
                    buffers[key] = buffer;
                }, (error) => console.warn(`smash: the sound ${url.split('/').pop()} didn't load: ${error}`));
            }
        }
        if (context.state === 'suspended') {
            context.resume().catch(() => {});
        }
        return true;
    };

    const play = (name) => {
        if (muted || !ready()) {
            return;
        }
        const sound = SOUNDS[name];
        const buffer = buffers[sound.file];
        if (!buffer) {
            return;
        }
        const source = context.createBufferSource();
        source.buffer = buffer;
        source.playbackRate.value = sound.rate;
        const gain = context.createGain();
        gain.gain.value = sound.gain;
        source.connect(gain).connect(main);
        source.start();
    };

    return {
        get muted() {
            return muted;
        },
        setMuted(value) {
            muted = value;
            if (main !== null) {
                main.gain.setTargetAtTime(muted ? 0 : VOLUME, context.currentTime, 0.02);
            }
        },
        // Starts the audio context and loads the files, from a tap, a click or a key.
        wake() {
            ready();
        },
        throwSound: () => play('throw'),
        hopSound: () => play('hop'),
        smashSound: () => play('smash'),
        lanternSound: () => play('lantern'),
        caughtSound: () => play('caught'),
        collectSound: () => play('collect'),
        destroy() {
            context?.close().catch(() => {});
            context = null;
        },
    };
}
