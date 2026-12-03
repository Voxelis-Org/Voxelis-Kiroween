// A public showcase entry's page: the full-window stage. The page's <main id="stage"> carries the
// entry's addresses and words in data attributes (app/pages.py's stage_page); its settings and
// game layout come from settings.json.
import { ViewerError, viewerSources } from './params.js';
import { openStage } from './stage.js';

const root = document.getElementById('stage');
const data = root.dataset;

async function readSettings(url) {
    if (!url) {
        return null;
    }
    try {
        const answer = await fetch(url, { credentials: 'same-origin' });
        return answer.ok ? await answer.json() : null;
    } catch {
        return null;
    }
}

try {
    const sources = viewerSources(data.splatUrl, data.camerasUrl, location.href);
    const settings = await readSettings(data.settingsUrl);
    openStage(root, {
        sources,
        settings,
        title: data.title,
        credit: data.credit,
        note: data.note,
        home: data.home,
        logo: data.logo,
        intent: new URLSearchParams(location.search).get('play') !== null ? 'play' : 'explore',
    });
} catch (error) {
    const message = document.createElement('p');
    message.className = 'splat-viewer-status';
    message.textContent = error instanceof ViewerError ? error.message : "The 3D viewer didn't start. Try reloading the page.";
    root.replaceChildren(message);
}
