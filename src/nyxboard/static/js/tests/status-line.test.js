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
