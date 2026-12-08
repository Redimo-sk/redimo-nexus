// SPDX-License-Identifier: AGPL-3.0-only
// Chrome uses the production panel and real project HTTP handler with the isolated catalog from the HTTP tests.
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs/promises');
const path = require('node:path');
const { createInterface } = require('node:readline');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const backend = `
import pathlib, sys
sys.path.insert(0, str(pathlib.Path.cwd() / 'tools'))
from test_repository_http import RouteTest
import github_project_broker
assert not pathlib.Path(github_project_broker.SOCKET).exists(), "isolated installation required"
case = RouteTest("test_owner_catalog_denials_and_persistent_commit")
case.setUp()
try:
    print(case.server.server_port, flush=True)
    sys.stdin.buffer.read(1)
finally:
    case.doCleanups()
`;

const html = `<!doctype html><html lang="sk"><meta charset="utf-8">
<link href="/style.css" rel="stylesheet"><link href="/first-chat.css" rel="stylesheet">
<link href="/repository-panel.css" rel="stylesheet"><style>#nx-repo{inset:0;width:auto}</style>
<body class="nexus-console"><main class="nx-terminal-panel nx-repo-panel" id="nx-repo">
<h2>Repozitár projektu</h2><section id="workspace"></section></main>
<script src="/repository-panel.js"></script><script>
async function request(url, data) {
    const response = await fetch(url, data ? {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify(data)} : {});
    const body = await response.json();
    if (!response.ok) throw Object.assign(Error(body.error), {status:response.status});
    return body;
}
window.view = createRepositoryPanel(document.getElementById('workspace'), request, () => true, () => {});
view.open(9);
</script></body></html>`;

// Optional opt-in test. Each step reads a public repository and writes only the temporary local checkout.
async function publicRead(page, panel, button, browserVersion) {
    await button('GitHub').click();
    await panel.getByLabel('Vlastník a názov repozitára').fill('octocat/Hello-World');
    await button('Pripojiť GitHub').click();
    await panel.getByText('Verejný repozitár',{exact:true}).waitFor();
    assert.equal(await button('Odoslať vetvu na GitHub').count(),0);
    assert.equal(await button('Vytvoriť koncept na GitHube').count(),0);
    await button('Stiahnuť referencie').click();
    await panel.getByRole('status').getByText('Referencie boli načítané.',{exact:true}).waitFor();
    const fetched = await page.evaluate(() => request('/project-repository?project=7'));
    assert.equal(fetched.git.head,null);
    assert.equal(fetched.github.state,'public');
    assert.equal(fetched.github.capabilities.push,false);
    const visiblePulls = panel.locator('a[href^="https://github.com/octocat/Hello-World/pull/"]');
    assert.equal(await visiblePulls.count(),fetched.github.pull_requests.length);
    await button('Aktualizovať lokálnu vetvu').click();
    await button('Potvrdiť').click();
    await panel.getByRole('status').getByText('Lokálna vetva bola aktualizovaná.',{exact:true}).waitFor();
    await page.reload();
    await button('História').click();
    const after = await page.evaluate(() => request('/project-repository?project=7'));
    assert.match(after.git.head,/^[0-9a-f]{40}$/);
    assert.equal(after.git.changes.length,0);
    assert.equal(after.github.ahead,0);
    assert.equal(after.github.behind,0);
    await panel.locator('ol').getByText(after.git.commits[0].subject,{exact:true}).first().waitFor();
    console.log(JSON.stringify({result:'PASS',browser:browserVersion,source:after.github.repository,
        branch:after.github.default_branch,head:after.git.head,pull_requests:after.github.pull_requests.length,
        working_tree_changes:0,persisted_on_reload:true}));
}

async function main() {
    const distro = process.env.NEXUS_REPO_TEST_WSL;
    const cmd = distro ? 'wsl.exe' : (process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3'));
    const args = distro ? ['-d', distro, '--exec', 'python3', '-u', '-B', '-c', backend] : ['-u', '-B', '-c', backend];
    const server = spawn(cmd, args, {cwd:root, stdio:['pipe','pipe','inherit'], windowsHide:true});
    const finished = once(server, 'close');
    let browser, timeout;
    try {
        const out = createInterface({input:server.stdout});
        const port = await Promise.race([
            once(out, 'line').then(([line]) => Number(line)),
            finished.then(() => { throw Error('HTTP test server exited before startup'); }),
            new Promise((_, reject) => {timeout=setTimeout(() => reject(Error('HTTP test server did not start')), 20000);}),
        ]);
        clearTimeout(timeout);
        assert(Number.isInteger(port) && port > 0 && port < 65536);
        const origin = 'http://127.0.0.1:' + port;
        browser = await chromium.launch(process.env.NEXUS_CHROME ? {executablePath:process.env.NEXUS_CHROME} : {channel:'chrome'});
        const page = await browser.newPage({viewport:{width:1070,height:800}});
        const errors = [];
        page.on('pageerror', err => errors.push(err.message));
        const assets = new Set(['/style.css','/first-chat.css','/repository-panel.css','/repository-panel.js']);
        await page.route('**/*', async route => {
            const u = new URL(route.request().url());
            if (u.origin !== origin) return route.abort();
            if (u.pathname === '/project-repository') return route.continue();
            if (u.pathname === '/') return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
            if (!assets.has(u.pathname)) return route.fulfill({status:404,body:''});
            const body = await fs.readFile(path.join(root, 'foundation', u.pathname.slice(1)));
            return route.fulfill({contentType:u.pathname.endsWith('.js') ? 'text/javascript' : 'text/css', body});
        });
        await page.goto(origin);
        const panel = page.locator('#nx-repo');
        const button = name => panel.getByRole('button',{name,exact:true});
        await button('Vytvoriť lokálny repozitár').click();
        if (process.argv.includes('--public-read')) {
            await publicRead(page,panel,button,browser.version());
            assert.deepEqual(errors,[]);
            return;
        }
        await panel.locator('input[type=file]').setInputFiles({
            name:'readme.txt', mimeType:'text/plain', buffer:Buffer.from('Skuska prehliadaca\n'),
        });
        await button('Uložiť súbor').click();
        const row = panel.locator('li').filter({hasText:'readme.txt'}).first();
        await row.getByRole('button',{name:'Rozdiel',exact:true}).click();
        await panel.locator('pre').filter({hasText:'+Skuska prehliadaca'}).waitFor();
        await row.getByRole('button',{name:'Pripraviť',exact:true}).click();
        await panel.getByLabel('Správa commitu').fill('Verzia z Chrome');
        await button('Vytvoriť commit').click();
        // Waiting for the HTTP result avoids treating a button click as a successful commit.
        await panel.locator('.repo-summary code').first().waitFor();
        await button('História').click();
        await panel.locator('ol').getByText('Verzia z Chrome',{exact:true}).waitFor();
        await button('Zobraziť zmeny').first().click();
        await panel.locator('pre').filter({hasText:'+Skuska prehliadaca'}).waitFor();
        const before = await page.evaluate(async () => (await request('/project-repository?project=7')).git);
        assert.match(before.head,/^[0-9a-f]{40}$/);
        assert.equal(before.changes.length,0);
        assert.equal(before.commits[0].subject,'Verzia z Chrome');
        await page.reload();
        await button('História').click();
        await panel.locator('ol').getByText('Verzia z Chrome',{exact:true}).waitFor();
        const after = await page.evaluate(async () => (await request('/project-repository?project=7')).git);
        assert.equal(before.head,after.head);
        assert.equal(after.commits.length,1);
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({result:'PASS',browser:browser.version(),head:after.head,
            commits:after.commits.length,working_tree_changes:after.changes.length,persisted_on_reload:true}));
    } finally {
        clearTimeout(timeout);
        try { if (browser) await browser.close(); } finally { server.stdin.end(); await finished; }
    }
}

main().catch(err => {console.error(err); process.exitCode=1;});
