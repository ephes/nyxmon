/**
 * Keep the dashboard status line in step with the health check cards.
 *
 * The server renders the counts once. Cards are later replaced in place by
 * HTMX polling, the disable toggle, "Run now" and the fetch fallback, so the
 * counts are recomputed from the cards' `status` and `disabled` attributes
 * whenever one of them changes. Disabled checks count only as disabled.
 */

/**
 * Recount the cards in `doc` and write the numbers into the status line.
 * @param {Document} doc
 */
export function refreshStatusLine(doc = document) {
  const line = doc.querySelector('.status-line');
  if (!line) return;
  const counts = { disabled: 0 };
  for (const card of doc.querySelectorAll('health-check')) {
    const key = card.hasAttribute('disabled') ? 'disabled' : card.getAttribute('status');
    counts[key] = (counts[key] || 0) + 1;
  }
  for (const item of line.querySelectorAll('[data-status-count]')) {
    const count = item.querySelector('.status-line-count');
    if (count) count.textContent = String(counts[item.dataset.statusCount] || 0);
  }
}

/**
 * Recount whenever a card is added, removed or changes status or disabled.
 * @param {Document} doc
 * @returns {MutationObserver|null} the observer, or null without a status line
 */
export function watchStatusLine(doc = document) {
  if (!doc.querySelector('.status-line')) return null;
  const observer = new doc.defaultView.MutationObserver(() => refreshStatusLine(doc));
  observer.observe(doc.body, {
    subtree: true, childList: true, attributes: true, attributeFilter: ['status', 'disabled'],
  });
  return observer;
}
