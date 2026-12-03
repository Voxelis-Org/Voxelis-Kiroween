// Copy and Share buttons, on the listing pages, signed in or not. Plain JavaScript, no build step,
// no inline handlers or styles, and no request to the website.
//   data-copy="<input id>"    copies that input's value and says so on the button
//   data-share="<input id>"   opens the phone's share sheet with that input's value
//   data-share="here"         the same, with this page's address
// A Share button starts hidden and shows only where the browser has a share sheet.
'use strict';

(function () {
  const COPIED_MS = 2000;

  function valueOf(target) {
    if (target === 'here') return location.href.split('#')[0].split('?')[0];
    const input = document.getElementById(target);
    return input ? input.value : '';
  }

  function say(button, text) {
    const before = button.dataset.label || button.textContent;
    button.dataset.label = before;
    button.textContent = text;
    setTimeout(() => { button.textContent = before; }, COPIED_MS);
  }

  for (const button of document.querySelectorAll('[data-copy]')) {
    const input = document.getElementById(button.dataset.copy);
    if (input) input.addEventListener('focus', () => input.select());
    button.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(valueOf(button.dataset.copy));
        say(button, 'Copied');
      } catch {
        if (input) {
          input.focus();
          input.select();
        }
        say(button, 'Selected');
      }
    });
  }

  for (const button of document.querySelectorAll('[data-share]')) {
    if (typeof navigator.share !== 'function') continue;
    button.hidden = false;
    button.addEventListener('click', async () => {
      try {
        await navigator.share({ title: button.dataset.shareTitle || document.title,
                                url: valueOf(button.dataset.share) });
      } catch {
        // Closing the share sheet is fine.
      }
    });
  }
}());
