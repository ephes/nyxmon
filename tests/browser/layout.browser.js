import { test, expect } from '@playwright/test';
import { serve, fixtures } from './fixture-server.js';
let server;
test.beforeAll(async () => { server = await serve(); });
test.afterAll(async () => { await server.close(); });

const PHONE = { width: 390, height: 844 };

/** Lowest WCAG contrast of the visible text in the matched elements. */
function contrast(locator) {
  return locator.evaluateAll(elements => {
    const context = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
    const rgba = color => {
      context.clearRect(0, 0, 1, 1); context.fillStyle = color; context.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = context.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const over = (top, below) => [0, 1, 2].map(i => top[i] * top[3] + below[i] * (1 - top[3]));
    const luminance = color => {
      const [r, g, b] = color.map(v => v / 255).map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    return Math.min(...elements.map(element => {
      const layers = [];
      for (let node = element; node; node = node.parentElement ?? node.getRootNode().host) layers.push(rgba(getComputedStyle(node).backgroundColor));
      const background = layers.reduceRight((below, layer) => over(layer, below), [255, 255, 255]);
      const [light, dark] = [luminance(over(rgba(getComputedStyle(element).color), background)), luminance(background)].sort((a, b) => b - a);
      return (light + 0.05) / (dark + 0.05);
    }));
  });
}

test('a card shows its next check and refreshes itself when the check is due', async ({ page }) => {
  let gets = 0;
  await page.route('**/healthchecks/1/status/', route => {
    gets++;
    return route.fulfill({ contentType: 'text/html', body: fixtures.fragments['1-True'] });
  });
  await page.clock.install({ time: (4102444800 - 150) * 1000 });
  await page.goto(server.url);
  await expect(page.locator('#check-1 check-timer .next-check-countdown')).toHaveText(/^2m \d+s$/);
  await expect(page.locator('#check-1 progress-ring .progress-percentage')).toHaveText(/^5\d%$/);
  expect(gets).toBe(0);
  await page.clock.runFor(153_000);
  await expect(page.locator('#check-1 .toggle-label')).toHaveText('Disabled');
  expect(gets).toBe(1);
});

test('a disabled card shows no schedule, even when its deadline has passed', async ({ page }) => {
  await page.route('**/healthchecks/1/toggle-disabled/', route => route.fulfill({ contentType: 'text/html', body: fixtures.fragments['1-disabled-overdue'] }));
  await page.goto(server.url);
  await page.getByRole('checkbox', { name: 'Disable check Alpha', exact: true }).click();
  await expect(page.locator('#check-1 .toggle-label')).toHaveText('Disabled');
  await expect(page.locator('#check-1 check-timer .next-check-countdown')).toHaveText('');
  await expect(page.locator('#check-1 progress-ring .progress-percentage')).toHaveText('0%');
});

test('the add-check menu stays inside a phone screen and shows keyboard focus', async ({ page }) => {
  await page.setViewportSize(PHONE);
  await page.goto(server.url);
  await page.locator('.service-checks-header summary').click();
  const item = page.locator('.service-checks-header .dropdown-menu a').first();
  const box = await page.locator('.service-checks-header .dropdown-menu').boundingBox();
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(PHONE.width);
  const background = () => item.evaluate(link => getComputedStyle(link).backgroundColor);
  await page.mouse.move(0, 0);
  const idle = await background();
  await page.keyboard.press('Tab');
  await expect(item).toBeFocused();
  await expect.poll(background).not.toBe(idle);
});

test('long service names neither widen the page nor hide the check count', async ({ page }) => {
  await page.setViewportSize(PHONE);
  await page.goto(server.url);
  const badge = page.locator('.service-checks-title .service-status');
  const { height } = await badge.boundingBox();
  await page.evaluate(() => document.querySelectorAll('.service-link, .service-checks-link').forEach(link => {
    link.textContent = `Backup-${'Donaudampfschifffahrt'.repeat(5)}`;
  }));
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(PHONE.width);
  expect((await badge.boundingBox()).height).toBe(height);
  const card = await page.locator('.services-grid .service-card').boundingBox();
  const count = await page.locator('.services-grid .service-checks-count').boundingBox();
  expect(count.y + count.height).toBeLessThanOrEqual(card.y + card.height);
});

test('the next-check box fits into the card on a phone', async ({ page }) => {
  await page.goto(server.url);
  for (const width of [360, PHONE.width]) {
    await page.setViewportSize({ ...PHONE, width });
    const card = await page.locator('#check-1').boundingBox();
    const timer = await page.locator('#check-1 check-timer').boundingBox();
    expect(timer.x + timer.width, `${width} px`).toBeLessThanOrEqual(card.x + card.width - 8);
  }
});

test('the check list shows type and URL on a phone', async ({ page }) => {
  await page.setViewportSize(PHONE);
  await page.goto(`${server.url}/healthchecks/`);
  const url = page.locator('.health-check-url').first();
  expect((await url.boundingBox()).width).toBeGreaterThan(250);
  expect(await url.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
});

test('a checkbox is followed by its label, then its help text', async ({ page }) => {
  await page.goto(`${server.url}/healthchecks/create/`);
  const field = page.locator('.checkbox-field').first();
  const [box, label, help] = await Promise.all(['input', 'label', '.help-text'].map(part => field.locator(part).boundingBox()));
  expect(label.x - (box.x + box.width)).toBeLessThan(30);
  expect(help.y).toBeGreaterThanOrEqual(label.y + label.height);
});

for (const scheme of ['light', 'dark']) {
  test(`status labels and links are readable in the ${scheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto(server.url);
    const badge = page.locator('#check-1 .health-check-badge');
    for (const status of ['passed', 'failed', 'warning', 'recovering', 'unknown']) {
      await badge.evaluate((element, status) => { element.className = `health-check-badge badge-${status}`; }, status);
      expect(await contrast(badge), status).toBeGreaterThanOrEqual(4.5);
    }
    expect(await contrast(page.locator('.health-check-url'))).toBeGreaterThanOrEqual(4.5);
    expect(await contrast(page.locator('check-timer .next-check-countdown'))).toBeGreaterThanOrEqual(4.5);
    await page.goto(`${server.url}/healthchecks/`);
    expect(await contrast(page.locator('.list-content a'))).toBeGreaterThanOrEqual(4.5);
  });
}
