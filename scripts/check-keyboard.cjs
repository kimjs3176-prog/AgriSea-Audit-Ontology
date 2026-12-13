// Run on a local AgriSea server seeded with public National Assembly minutes.
// Requires Playwright and Chromium (set CHROMIUM_PATH to use a system browser).
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const base = new URL(process.env.AGRISEA_TEST_URL || 'http://127.0.0.1:8000');
assert.ok(['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname), 'Use a disposable localhost server only.');
const meeting = '57830'; // 2026-11-24, 제439회 농림축산식품법안심사소위원회, 8 agenda sections
const route = new URL('/#/meetings/' + meeting, base).href;
const focusedId = page => page.evaluate(() => document.activeElement.id);
const activeTurn = (page, id) => page.waitForFunction(id => document.activeElement.id === 'u' + id, id);
const focusKey = page => page.evaluate(() => document.activeElement.dataset.id || document.activeElement.dataset.flowId);
const nextButton = (page, id) => page.waitForFunction(id => document.activeElement.dataset.i === id, id);

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    const page = await browser.newPage({ viewport: { width: 1450, height: 980 }, reducedMotion: 'reduce' });
    page.setDefaultTimeout(8000);
    await page.route(url => url.origin !== base.origin, request => request.abort());
    await page.goto(base.href, { waitUntil: 'domcontentloaded' });
    const graph = page.locator('#netFlow');
    const svg = graph.locator('svg');
    const nodes = svg.locator('.fnode');
    await nodes.first().waitFor({ timeout: 20000 });
    const graphNode = nodes.first();
    const key = await graphNode.getAttribute('data-id');
    const redraw = async width => {
      const before = await svg.getAttribute('viewBox');
      await page.setViewportSize({ width, height: 980 });
      await page.waitForFunction(prev => document.querySelector('#netFlow svg')?.getAttribute('viewBox') !== prev, before);
    };
    await graphNode.focus();
    await redraw(1200);
    assert.equal(await focusKey(page), key);
    assert.equal(await page.evaluate(() => document.activeElement.namespaceURI), 'http://www.w3.org/2000/svg');
    assert.equal(await page.evaluate(() => document.activeElement.classList.contains('on')), true);
    const fallback = page.locator('#netFlow + details');
    await fallback.locator('summary').click();
    const fallbackBtn = fallback.locator('button').first();
    await fallbackBtn.focus();
    const fallbackKey = await focusKey(page);
    await redraw(1420);
    assert.equal(await focusKey(page), fallbackKey);
    assert.equal(await fallback.getAttribute('open'), '');
    await page.locator('#gq').focus();
    await redraw(1180);
    assert.equal(await focusedId(page), 'gq');
    await graphNode.focus();
    const graphTarget = await graphNode.getAttribute('data-id');
    await page.evaluate(() => {
      window.testNodeClicks = 0;
      document.querySelector('#netFlow').addEventListener('click', e => {
        if(e.target.closest('.fnode')) window.testNodeClicks++;
      }, {capture:true});
    });
    assert.ok(graphTarget);
    await page.keyboard.press('Enter');
    assert.equal(await page.evaluate(() => window.testNodeClicks), 1);

    let releaseTargets;
    const waitForRelease = new Promise(resolve => { releaseTargets = resolve; });
    const targetsUrl = '**/api/meetings/' + meeting + '/targets';
    await page.route(targetsUrl, async r => {
      await waitForRelease;
      await r.continue();
    });
    await page.goto(route, { waitUntil: 'domcontentloaded' });
    const citation = page.locator('a.summary-source').first();
    await citation.waitFor({ timeout: 20000 });
    const evidence = (await citation.getAttribute('href')).match(/u=(\d+)/)[1];
    await citation.focus();
    await page.keyboard.press('Enter');
    await activeTurn(page, evidence);

    const bar = page.getByRole('toolbar', { name: '발언 흐름' });
    const all = bar.locator('button');
    const tabStop = bar.locator('button[tabindex="0"]');
    assert.ok(await all.count() > 300);
    assert.equal(await tabStop.count(), 1);
    await tabStop.focus();
    const second = await all.nth(1).getAttribute('data-i');
    await page.keyboard.press('ArrowRight');
    await nextButton(page, second);
    await page.keyboard.press('ArrowLeft');
    await nextButton(page, await all.first().getAttribute('data-i'));

    const search = page.locator('#tFind');
    await search.fill('결과가_존재하지_않는_테스트');
    await tabStop.focus();
    await page.keyboard.press('End');
    const last = await all.last().getAttribute('data-i');
    await nextButton(page, last);
    assert.equal(await all.last().evaluate(el => el.classList.contains('dim')), true);
    await page.keyboard.press('Space');
    await activeTurn(page, last);
    assert.equal(await search.inputValue(), '');
    assert.equal(await tabStop.count(), 1);
    assert.equal(await tabStop.getAttribute('data-i'), last);
    await page.waitForFunction(() => {
      const body = document.querySelector('#tBody').getBoundingClientRect();
      const card = document.activeElement.getBoundingClientRect();
      return card.bottom > body.top && card.top < body.bottom;
    });

    const focused = await page.locator('#u' + last).elementHandle();
    const targets = page.waitForResponse(res => res.url().endsWith('/' + meeting + '/targets') && res.ok());
    releaseTargets();
    await targets;
    await page.waitForFunction(previous => !previous.isConnected, focused);
    await activeTurn(page, last);

    await tabStop.focus();
    await page.keyboard.press('Home');
    const first = await all.first().getAttribute('data-i');
    await nextButton(page, first);
    await page.keyboard.press('Enter');
    await activeTurn(page, first);
    const wider = await all.evaluateAll(buttons =>
      buttons.reduce((a, b) => a.clientWidth >= b.clientWidth ? a : b).dataset.i);
    await bar.locator('button[data-i="' + wider + '"]').click();
    await activeTurn(page, wider);
    console.log('AgriSea keyboard and pointer regressions passed (public meeting 57830).');
  } finally {
    await browser.close();
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
