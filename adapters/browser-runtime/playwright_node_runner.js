#!/usr/bin/env node
/* Real Chromium scenario runner using the host-provided Playwright package. */
'use strict';

const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

function now() {
  return new Date().toISOString();
}

function loadRequest() {
  const raw = fs.readFileSync(0, 'utf8');
  const value = JSON.parse(raw);
  if (!value || typeof value !== 'object') throw new Error('request must be a JSON object');
  if (!value.prototypePath) throw new Error('prototypePath is required');
  return value;
}

function withQuery(filePath, query) {
  const url = pathToFileURL(path.resolve(filePath));
  for (const [key, value] of Object.entries(query || {})) {
    if (value !== undefined && value !== null) url.searchParams.set(key, String(value));
  }
  return url.href;
}

async function runScenario(browser, request, scenario, evidenceDir, context) {
  const scenarioId = String(scenario.scenarioId || 'unknown');
  const checks = [];
  const consoleErrors = [];
  const pageErrors = [];
  const requestFailures = [];
  const evidenceRefs = [];
  const page = await context.newPage();
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push({ scenarioId, type: message.type(), text: message.text() });
  });
  page.on('pageerror', (error) => pageErrors.push({ scenarioId, message: String(error && error.message || error) }));
  page.on('requestfailed', (failure) => requestFailures.push({ scenarioId, url: failure.url(), failure: String(failure.failure() || 'request failed') }));

  const add = (name, passed, observed, expected) => {
    checks.push({ checkId: name, status: passed ? 'passed' : 'failed', observed, expected });
  };

  try {
    const url = withQuery(request.prototypePath, scenario.query);
    await page.goto(url, { waitUntil: 'load', timeout: Number(scenario.timeoutMs || request.timeoutMs || 30000) });
    await page.waitForTimeout(50);
    add(scenarioId, true, 'browser scenario executed', 'real browser assertions');

    for (const action of scenario.actions || []) {
      const type = String(action.type || '').toLowerCase();
      const selector = String(action.selector || '');
      if (type === 'assert-visible') {
        const locator = page.locator(selector).first();
        await locator.waitFor({ state: 'visible', timeout: Number(action.timeoutMs || 5000) });
        add(`${scenarioId}.VISIBLE`, true, selector, 'visible');
      } else if (type === 'assert-hidden') {
        const locator = page.locator(selector).first();
        await locator.waitFor({ state: 'hidden', timeout: Number(action.timeoutMs || 5000) });
        add(`${scenarioId}.HIDDEN`, true, selector, 'hidden');
      } else if (type === 'assert-disabled') {
        const locator = page.locator(selector).first();
        const disabled = await locator.isDisabled({ timeout: Number(action.timeoutMs || 5000) });
        add(`${scenarioId}.DISABLED`, disabled, disabled ? 'disabled' : 'enabled', 'disabled');
      } else if (type === 'assert-text') {
        const expected = String(action.expected || action.value || '');
        const locator = selector ? page.locator(selector).first() : page.locator('body');
        const text = await locator.innerText({ timeout: Number(action.timeoutMs || 5000) });
        const ok = text.includes(expected);
        add(`${scenarioId}.TEXT`, ok, ok ? 'matched' : text.slice(0, 500), expected);
      } else if (type === 'click') {
        await page.locator(selector).first().click({ timeout: Number(action.timeoutMs || 5000) });
        add(`${scenarioId}.CLICK`, true, selector, 'clicked');
      } else if (type === 'wait') {
        await page.waitForTimeout(Number(action.timeoutMs || 100));
        add(`${scenarioId}.WAIT`, true, action.timeoutMs || 100, 'waited');
      } else {
        add(`${scenarioId}.ACTION`, false, `unsupported action: ${type}`, 'supported browser action');
      }
    }

    const domPath = path.join(evidenceDir, `${scenarioId}.dom.html`);
    const screenshotPath = path.join(evidenceDir, `${scenarioId}.png`);
    fs.writeFileSync(domPath, await page.content(), 'utf8');
    await page.screenshot({ path: screenshotPath, fullPage: true });
    evidenceRefs.push(domPath, screenshotPath);
  } catch (error) {
    add(`${scenarioId}.EXECUTION`, false, String(error && error.stack || error), 'scenario executes');
  } finally {
    await page.close();
  }

  const failedCheckIds = checks.filter((item) => item.status === 'failed').map((item) => item.checkId);
  if (consoleErrors.length) failedCheckIds.push(`${scenarioId}.CONSOLE_ERRORS`);
  if (pageErrors.length) failedCheckIds.push(`${scenarioId}.PAGE_ERRORS`);
  if (requestFailures.length) failedCheckIds.push(`${scenarioId}.REQUEST_FAILURES`);
  return {
    scenarioId,
    status: failedCheckIds.length ? 'FAIL' : 'PASS',
    role: scenario.role || 'anonymous',
    checks,
    consoleErrors,
    pageErrors,
    requestFailures,
    evidenceRefs,
    failedCheckIds,
  };
}

async function main() {
  let playwright;
  try {
    playwright = require('playwright');
  } catch (error) {
    process.stdout.write(JSON.stringify({
      schemaVersion: 2,
      status: 'ENVIRONMENT_BLOCKED',
      executionMode: 'real-browser',
      runtimeEvidenceLevel: 'REAL_BROWSER',
      error: `playwright unavailable: ${error.message}`,
      scenarioResults: [],
      consoleErrors: [],
      pageErrors: [],
      requestFailures: [],
      checks: [],
    }));
    return 2;
  }

  const request = loadRequest();
  const prototypePath = path.resolve(request.prototypePath);
  const evidenceDir = path.resolve(request.evidenceDir || path.join(path.dirname(prototypePath), 'runtime-evidence'));
  fs.mkdirSync(evidenceDir, { recursive: true });

  let browser;
  let browserVersion = null;
  const scenarioResults = [];
  const allChecks = [];
  const allConsole = [];
  const allPage = [];
  const allRequests = [];
  try {
    const launch = { headless: true, args: ['--single-process', '--no-sandbox', '--disable-gpu'] };
    if (request.browserExecutablePath) launch.executablePath = path.resolve(request.browserExecutablePath);
    browser = await playwright.chromium.launch(launch);
    browserVersion = browser.version();
    const context = await browser.newContext({ viewport: request.viewport || { width: 1440, height: 900 } });
    for (const scenario of request.scenarios || []) {
      const result = await runScenario(browser, request, scenario, evidenceDir, context);
      scenarioResults.push(result);
      allChecks.push(...result.checks);
      allConsole.push(...result.consoleErrors);
      allPage.push(...result.pageErrors);
      allRequests.push(...result.requestFailures);
    }
    if (!scenarioResults.length) {
      allChecks.push({ checkId: 'RUNTIME.SCENARIOS', status: 'failed', observed: 0, expected: '>=1' });
    }
    await context.close();
  } catch (error) {
    allChecks.push({ checkId: 'BROWSER.LAUNCH', status: 'failed', observed: String(error && error.stack || error), expected: 'Chromium launches' });
  } finally {
    if (browser) await browser.close();
  }

  const failed = allChecks.filter((item) => item.status === 'failed');
  const status = failed.length || allConsole.length || allPage.length || allRequests.length ? 'FAIL' : 'PASS';
  const payload = {
    schemaVersion: 2,
    status,
    executionMode: 'real-browser',
    runtimeEvidenceLevel: 'REAL_BROWSER',
    browserVersion,
    prototypePath,
    prototypeHash: require('crypto').createHash('sha256').update(fs.readFileSync(prototypePath)).digest('hex'),
    workflowId: request.workflowId || null,
    prototypeRevision: request.prototypeRevision || null,
    runRoot: request.runRoot || null,
    consoleErrors: allConsole,
    pageErrors: allPage,
    requestFailures: allRequests,
    scenarioResults,
    scenarioMetrics: {
      total: scenarioResults.length,
      passed: scenarioResults.filter((item) => item.status === 'PASS').length,
      failed: scenarioResults.filter((item) => item.status !== 'PASS').length,
      skipped: 0,
    },
    checks: allChecks,
    checkedAt: now(),
  };
  process.stdout.write(JSON.stringify(payload));
  return status === 'PASS' ? 0 : 1;
}

main().then((code) => process.exit(code)).catch((error) => {
  process.stdout.write(JSON.stringify({ status: 'FAIL', error: String(error && error.stack || error), scenarioResults: [], checks: [] }));
  process.exit(1);
});
