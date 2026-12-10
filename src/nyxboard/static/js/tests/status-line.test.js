import { afterEach, it, expect } from 'vitest';
import { refreshStatusLine, watchStatusLine } from '../status-line.js';

const BUCKETS = ['failed', 'warning', 'recovering', 'passed', 'unknown', 'disabled'];

function render(cards) {
  const items = BUCKETS.map(key =>
    `<a data-status-count="${key}"><span class="status-line-count">9</span> ${key}</a>`).join('');
  const markup = cards.map(([id, status, disabled]) =>
    `<health-check id="check-${id}" status="${status}"${disabled ? ' disabled' : ''}></health-check>`).join('');
  document.body.innerHTML = `<nav class="status-line">${items}</nav><ul>${markup}</ul>`;
}

function counts() {
  return Object.fromEntries([...document.querySelectorAll('[data-status-count]')]
    .map(item => [item.dataset.statusCount, item.querySelector('.status-line-count').textContent]));
}

afterEach(() => document.body.replaceChildren());

it('counts enabled cards by status and disabled cards separately', () => {
  render([[1, 'failed'], [2, 'failed', true], [3, 'passed'], [4, 'recovering']]);
  refreshStatusLine(document);
  expect(counts()).toEqual({
    failed: '1', warning: '0', recovering: '1', passed: '1', unknown: '0', disabled: '1',
  });
});

it('follows cards that are replaced or toggled in place', async () => {
  render([[1, 'failed'], [2, 'passed']]);
  const observer = watchStatusLine(document);
  try {
    const replacement = document.createElement('health-check');
    replacement.id = 'check-1';
    replacement.setAttribute('status', 'failed');
    replacement.setAttribute('disabled', '');
    document.getElementById('check-1').replaceWith(replacement);
    await Promise.resolve();
    expect(counts()).toMatchObject({ failed: '0', passed: '1', disabled: '1' });

    document.getElementById('check-2').setAttribute('status', 'warning');
    await Promise.resolve();
    expect(counts()).toMatchObject({ warning: '1', passed: '0' });
  } finally {
    observer.disconnect();
  }
});

it('does nothing without a status line', () => {
  document.body.innerHTML = '<health-check status="failed"></health-check>';
  expect(watchStatusLine(document)).toBeNull();
  expect(() => refreshStatusLine(document)).not.toThrow();
});

it('does not react to its own count updates', async () => {
  render([[1, 'failed']]);
  const { MutationObserver: Native } = window;
  let callbacks = 0;
  window.MutationObserver = class extends Native {
    constructor(callback) {
      // Stop forwarding after a few rounds so a feedback loop fails instead of hanging.
      super(records => { callbacks += 1; if (callbacks <= 10) callback(records); });
    }
  };
  let observer;
  try {
    observer = watchStatusLine(document);
    document.getElementById('check-1').setAttribute('status', 'passed');
    for (let tick = 0; tick < 5; tick++) await new Promise(resolve => setTimeout(resolve, 0));
    expect(counts()).toMatchObject({ failed: '0', passed: '1' });
    // One callback for the card, at most one for the count writes, then quiet.
    expect(callbacks).toBeLessThanOrEqual(2);
  } finally {
    observer?.disconnect();
    window.MutationObserver = Native;
  }
});
