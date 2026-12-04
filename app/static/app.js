// The Page_Script: the Start_Precheck, the part upload straight to storage or a job from our
// sample video, and the status refresh on a Result_Page that's still starting or running, plus the
// small things that make the pages nicer to use: the start page's two choices, the video drop
// zone, the upload percentage, the job page's Share button and the share link's Copy button.
// On a phone the header's links scroll sideways, with no menu to open. Plain JavaScript, no build step, no inline handlers or styles. Every request
// to the website carries the CSRF_Token in X-CSRF-Token.
'use strict';

(function () {
  const main = document.querySelector('main');
  const tokenTag = document.querySelector('meta[name="csrf-token"]');
  const csrf = tokenTag ? tokenTag.content : '';

  // A refusal from the website: its words, and its kind, like 'busy' when no GPU machine is free.
  class Refusal extends Error {
    constructor(message, kind) {
      super(message);
      this.kind = kind || '';
    }
  }
  async function api(method, path, body) {
    const options = { method, headers: { 'X-CSRF-Token': csrf }, credentials: 'same-origin' };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    if (response.status === 401) {
      location.assign('/signin');
      throw new Refusal('You were signed out. Sign in again.');
    }
    let data = {};
    try {
      data = await response.json();
    } catch (error) {
      data = {};
    }
    if (!response.ok) {
      throw new Refusal(data.message || 'Something went wrong. Try again in a minute.', data.error);
    }
    return data;
  }

  // One part's PUT with XMLHttpRequest, which reports progress within the part. It sets no
  // header of its own, so the preflight asks for none. Gives the status and the ETag.
  function putPart(url, blob, onProgress) {
    return new Promise((resolve) => {
      const request = new XMLHttpRequest();
      request.open('PUT', url);
      request.upload.addEventListener('progress', (event) => onProgress(event.loaded));
      request.addEventListener('load', () => resolve({
        status: request.status, etag: request.getResponseHeader('ETag'),
      }));
      request.addEventListener('error', () => resolve({ status: 0, etag: null }));
      request.send(blob);
    });
  }

  function showMessage(text, kind) {
    const box = document.getElementById('message');
    if (box) {
      box.textContent = text;
      box.className = kind || '';
    }
  }

  // A refused start: the finished upload bar goes, the refusal shows above the Start button, and
  // the page scrolls just enough that the button is on screen to press again.
  function showRefusal(button, text) {
    const box = document.getElementById('upload-progress');
    if (box) box.hidden = true;
    showMessage(text, 'error');
    button.disabled = false;
    button.scrollIntoView({ block: 'nearest' });
  }
  // The bar and the percentage beside it, from a fraction between 0 and 1.
  function setProgress(progress, fraction) {
    const value = Math.max(0, Math.min(1, fraction || 0));
    progress.value = value;
    const percent = document.getElementById('progress-percent');
    if (percent) percent.textContent = `${Math.floor(value * 100)}%`;
  }

  async function uploadParts(file, upload, retries, progress) {
    const parts = [];
    let sent = 0;
    for (let n = 1; n <= upload.parts; n += 1) {
      const blob = file.slice((n - 1) * upload.part_bytes, Math.min(n * upload.part_bytes, file.size));
      let result = null;
      for (let attempt = 0; attempt <= retries; attempt += 1) {
        const link = await api('POST', `/api/uploads/${upload.upload}/parts/${n}`, {});
        result = await putPart(link.url, blob, (loaded) => { setProgress(progress, (sent + loaded) / file.size); });
        if (result.status !== 403) break;
      }
      if (!result || result.status < 200 || result.status >= 300 || !result.etag) {
        await api('POST', `/api/uploads/${upload.upload}/abort`, {}).catch(() => {});
        throw new Refusal('The upload stopped. Check your connection and start again.');
      }
      sent += blob.size;
      setProgress(progress, sent / file.size);
      parts.push([n, result.etag]);
    }
    return parts;
  }

  // The video the Start button uses: 'sample' for our sample, else an upload.
  function chosenSource(form) {
    const source = form.querySelector('input[name="source"]:checked');
    return source ? source.value : 'upload';
  }

  // A finished upload that hasn't started a job, kept while this page is open. After a refusal
  // that says to try again, like no free GPU machine, the next press starts the job from it
  // instead of uploading the same video again. Picking another file uploads that one.
  let kept = null;
  // The refusals after which the same upload can still start a job: no free GPU machine, another
  // job at the same moment, and a copy inside storage that failed. Any other refusal drops it, so
  // an upload the website can't use any more is uploaded again on the next press.
  const KEEP_AFTER = new Set(['busy', 'conflict', 'copy_failed']);

  function isKept(file) {
    return kept !== null && Boolean(file) && file.name === kept.name && file.size === kept.size
      && file.lastModified === kept.lastModified;
  }

  // The Start button's words: our sample, a start from the video already uploaded, or Start.
  function label(form) {
    const button = document.getElementById('start');
    const video = document.getElementById('video');
    if (!button) return;
    if (chosenSource(form) === 'sample') {
      button.textContent = 'Start with our sample video';
    } else {
      button.textContent = isKept(video && video.files[0]) ? 'Start again (already uploaded)' : 'Start';
    }
  }

  async function startJob(upload, preset) {
    const job = await api('POST', '/api/jobs', { upload, preset });
    location.assign(`/jobs/${job.job}`);
  }

  async function start(form) {
    const button = document.getElementById('start');
    if (chosenSource(form) === 'sample') {
      await startSample(button);
      return;
    }
    const progress = document.getElementById('progress');
    const file = form.querySelector('#video').files[0];
    const chosen = form.querySelector('input[name="preset"]:checked');
    if (!file || !chosen) {
      showMessage('Pick a video and a preset first.', 'error');
      return;
    }
    button.disabled = true;
    try {
      showMessage('Checking that a job can start…');
      await api('POST', '/api/precheck', { preset: chosen.value });
      if (isKept(file)) {
        showMessage('Starting the job from the video you already uploaded…');
        await startJob(kept.upload, chosen.value);
        return;
      }
      kept = null;
      const upload = await api('POST', '/api/uploads', { name: file.name, size: file.size });
      setProgress(progress, 0);
      const box = document.getElementById('upload-progress');
      if (box) box.hidden = false;
      showMessage('Uploading…');
      const retries = Number(main.dataset.partRetries || '0');
      const parts = await uploadParts(file, upload, retries, progress);
      await api('POST', `/api/uploads/${upload.upload}/complete`, { parts });
      kept = { upload: upload.upload, name: file.name, size: file.size, lastModified: file.lastModified };
      showMessage('Starting the job…');
      await startJob(upload.upload, chosen.value);
    } catch (error) {
      if (error instanceof Refusal && !KEEP_AFTER.has(error.kind)) kept = null;
      let text = error instanceof Refusal ? error.message : 'Something went wrong. Try again.';
      if (isKept(file)) text += ' Your video is uploaded, so pressing Start again won\'t upload it again.';
      label(form);
      showRefusal(button, text);
    }
  }

  // Our sample video: the website copies it into the new job inside storage, so nothing uploads.
  async function startSample(button) {
    const chosen = document.querySelector('input[name="preset"]:checked');
    if (!chosen) {
      showMessage('Pick a preset first.', 'error');
      return;
    }
    button.disabled = true;
    try {
      showMessage('Starting a job with our sample video…');
      const job = await api('POST', '/api/jobs/sample', { preset: chosen.value });
      location.assign(`/jobs/${job.job}`);
    } catch (error) {
      showRefusal(button, error instanceof Refusal ? error.message : 'Something went wrong. Try again.');
    }
  }

  // The two choices at the top of the start page. A click anywhere on the sample's card picks it,
  // choosing a file picks the upload, and the file is needed only while the upload is picked. The
  // one Start button says which it will use.
  function sources(form) {
    const picks = form.querySelectorAll('input[name="source"]');
    const video = document.getElementById('video');
    const button = document.getElementById('start');
    if (picks.length === 0 || !video || !button) return;
    const pick = (value) => {
      for (const input of picks) input.checked = input.value === value;
      show();
    };
    const show = () => {
      const sample = chosenSource(form) === 'sample';
      video.required = !sample;
      label(form);
      for (const input of picks) {
        const card = input.closest('.source');
        if (card) card.classList.toggle('is-picked', input.checked);
      }
    };
    for (const input of picks) input.addEventListener('change', show);
    const card = form.querySelector('.source-sample');
    if (card) {
      card.addEventListener('click', (event) => {
        if (!event.target.closest('a, input, label')) pick('sample');
      });
    }
    video.addEventListener('change', () => {
      if (video.files[0]) pick('upload');
    });
    show();
  }

  function refresh() {
    const jobId = main && main.dataset.jobId;
    const seconds = Number(main && main.dataset.pollSeconds);
    if (!jobId || !seconds) return;
    const timer = setInterval(async () => {
      try {
        const status = await api('GET', `/api/jobs/${jobId}/status`);
        const text = document.getElementById('status');
        if (text) {
          text.textContent = status.text;
          text.className = `pill status-${status.status}`;
        }
        if (status.final) {
          clearInterval(timer);
          location.reload();
        }
      } catch (error) {
        clearInterval(timer);
      }
    }, seconds * 1000);
  }

  // Copies a text that's still on its way. Handing the clipboard the promise keeps the copy
  // inside the click that asked for it, which Safari insists on; elsewhere it's copied once it
  // arrives. Gives whether it was copied.
  function copyWhenReady(text) {
    const plain = () => text.then((value) => navigator.clipboard.writeText(value)).then(() => true, () => false);
    try {
      if (navigator.clipboard && window.ClipboardItem && navigator.clipboard.write) {
        const item = new ClipboardItem({
          'text/plain': text.then((value) => new Blob([value], { type: 'text/plain' })),
        });
        return navigator.clipboard.write([item]).then(() => true, plain);
      }
      return plain();
    } catch (error) {
      return text.then(() => false, () => false);
    }
  }

  // The job page's Share button. With no share link yet, one click makes the link, shows it in
  // the panel and copies it. After that the button shows and hides the panel.
  function shareButton() {
    const form = document.getElementById('share-form');
    const panel = document.getElementById('share');
    const field = document.getElementById('share-link');
    const status = document.getElementById('share-status');
    const copyStatus = document.getElementById('share-copy-status');
    if (!form || !panel || !field) return;
    const button = form.querySelector('button');
    let made = false;
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (made) {
        panel.hidden = !panel.hidden;
        return;
      }
      button.disabled = true;
      if (status) status.textContent = 'Making the link…';
      const link = api('POST', `/api/jobs/${form.dataset.job}/share`, {}).then((data) => data.link);
      const copied = copyWhenReady(link);
      link.then((value) => {
        made = true;
        field.value = value;
        panel.hidden = false;
        if (status) status.textContent = '';
        return copied;
      }).then((ok) => {
        if (copyStatus) copyStatus.textContent = ok ? 'Link copied.' : 'Copy the link from the field.';
        if (!ok) {
          field.focus();
          field.select();
        }
      }).catch((error) => {
        if (status) {
          status.textContent = error instanceof Refusal ? error.message : 'The link couldn\'t be made. Try again.';
        }
      }).finally(() => {
        button.disabled = false;
      });
    });
  }

  function megabytes(bytes) {
    return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
  }

  // The drop zone is the file input itself, stretched over the box, so a dropped file lands in it
  // natively. This only shows which file was picked and lights the box while a file is over it.
  function dropZone() {
    const zone = document.getElementById('dropzone');
    const input = document.getElementById('video');
    const name = document.getElementById('video-name');
    if (!zone || !input) return;
    const show = () => {
      const file = input.files[0];
      zone.classList.toggle('has-file', Boolean(file));
      if (name) name.textContent = file ? `${file.name}, ${megabytes(file.size)}` : '';
    };
    input.addEventListener('change', show);
    input.addEventListener('dragenter', () => zone.classList.add('is-over'));
    for (const type of ['dragleave', 'drop']) {
      input.addEventListener(type, () => zone.classList.remove('is-over'));
    }
    show();
  }

  dropZone();
  const form = document.getElementById('start-form');
  if (form) {
    sources(form);
    const video = document.getElementById('video');
    if (video) video.addEventListener('change', () => label(form));
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      start(form);
    });
  }
  shareButton();
  const shareLink = document.getElementById('share-link');
  const copyShareLink = document.getElementById('copy-share-link');
  if (shareLink && copyShareLink) {
    const status = document.getElementById('share-copy-status');
    shareLink.addEventListener('focus', () => shareLink.select());
    copyShareLink.addEventListener('click', async () => {
      status.textContent = '';
      try {
        await navigator.clipboard.writeText(shareLink.value);
        status.textContent = 'Link copied.';
      } catch {
        shareLink.focus();
        shareLink.select();
        status.textContent = 'Link selected. Copy it from the field.';
      }
    });
  }
  refresh();
}());
