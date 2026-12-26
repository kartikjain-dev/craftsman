"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");
const {createRequire} = require("node:module");
const load = createRequire(path.join(process.env.PAGES_TEST_DEPS || __dirname, "package.json"));
const {chromium} = load("playwright");
const axe = load.resolve("axe-core/axe.min.js");
const root = path.resolve("_site");
const prefix = "/craftsman/";
const mime = {".html":"text/html; charset=utf-8",".css":"text/css",".js":"application/javascript",".svg":"image/svg+xml",".png":"image/png",".xml":"application/xml"};
const wcag = async () => (await window.axe.run({runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa"]}})).violations.map(v=>({id:v.id,nodes:v.nodes.map(n=>n.target)}));
const server = http.createServer((req,res) => {
  const url = new URL(req.url,"http://localhost");
  if (!url.pathname.startsWith(prefix)) {res.writeHead(404).end();return;}
  const rel = decodeURIComponent(url.pathname.slice(prefix.length)) || "index.html";
  const file = path.resolve(root,rel);
  if (!file.startsWith(root+path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {res.writeHead(404).end();return;}
  res.writeHead(200,{"Content-Type":mime[path.extname(file)] || "text/plain"}).end(fs.readFileSync(file));
});
(async () => {
  await new Promise(resolve => server.listen(0,"127.0.0.1",resolve));
  let browser;
  try {
    browser = await chromium.launch();
    const origin = "http://127.0.0.1:"+server.address().port;
    const context = await browser.newContext({permissions:["clipboard-read","clipboard-write"]});
    const page = await context.newPage();
    const pages = ["","quickstart.html","use-cases.html","results.html","benchmark-protocol.html","safety.html","skills-inventory.html","configuration-layers.html","standalone-example.html","compatibility.html"];
    for(const route of pages){
      const response = await page.goto(origin+prefix+route);
      assert.equal(response.status(),200,route);
      assert.equal(await page.locator("main h1").count(),1,route+" heading");
      assert.ok(await page.locator("meta[name=description]").getAttribute("content"),route+" description");
      const canonical = await page.locator("link[rel=canonical]").getAttribute("href");
      assert.ok(canonical.startsWith("https://kartikjain-dev.github.io/craftsman/"),route+" canonical: "+canonical);
      const image = await page.locator("meta[property='og:image']").getAttribute("content");
      const preview = await context.request.get(image.replace("https://kartikjain-dev.github.io",origin));
      assert.equal(preview.status(),200,route+" preview image: "+image);
      const png = await preview.body();
      assert.deepEqual([png.toString("latin1",1,4),png.readUInt32BE(16),png.readUInt32BE(20)],["PNG",1200,630],route+" preview image size");
      const urls = await page.locator("a[href], link[rel=stylesheet], script[src], img[src]").evaluateAll(nodes => nodes.map(n => n.href || n.src));
      for(const url of new Set(urls.filter(u => u.startsWith(origin+prefix)))){
        const res = await context.request.get(url.split("#")[0]);
        assert.equal(res.status(),200,"Broken local URL: "+url);
      }
      for(const width of [320,1440]){
        await page.setViewportSize({width,height:900});
        await page.goto(origin+prefix+route);
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),route+" horizontal overflow "+width);
        await page.addScriptTag({path:axe});
        assert.deepEqual(await page.evaluate(wcag),[],route+" accessibility "+width);
      }
    }
    const sitemap = await (await context.request.get(origin+prefix+"sitemap.xml")).text();
    for(const route of pages) assert.ok(sitemap.includes("https://kartikjain-dev.github.io/craftsman/"+route+"</loc>"),route+" sitemap");
    for(const colorScheme of ["light","dark"]){
      await page.emulateMedia({colorScheme});
      for(const width of [320,375,768,1440]){
        await page.setViewportSize({width,height:900});
        await page.goto(origin+prefix);
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),"Home horizontal overflow "+width+" "+colorScheme);
        assert.equal(await page.locator("h1").count(),1);
        await page.addScriptTag({path:axe});
        const violations = await page.evaluate(wcag);
        assert.deepEqual(violations,[],"Accessibility "+width+" "+colorScheme);
      }
    }
    await page.goto(origin+prefix);
    await page.getByRole("button",{name:"Copy commands"}).click();
    // Clipboard writes resolve asynchronously; wait for the real completion signal.
    await page.waitForFunction(() => document.querySelector("[role=status]").textContent === "Commands copied.");
    assert.match(await page.getByRole("status").innerText(),/Commands copied/);
    assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/claude plugin install craftsman@craftsman/);
    const step = page.locator("details").nth(1);
    await step.locator("summary").click();
    assert.equal(await step.getAttribute("open"),"");
    await page.goto(origin+prefix+"quickstart.html");
    await page.setViewportSize({width:320,height:900});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),"Quickstart horizontal overflow");
    await page.addScriptTag({path:axe});
    const quickstartViolations = await page.evaluate(async () =>
      (await window.axe.run({runOnly:["scrollable-region-focusable"]})).violations
        .map(violation => violation.nodes.map(node => node.target)));
    assert.deepEqual(quickstartViolations,[],"Keyboard access to Quickstart code blocks");
    console.log("Pages smoke passed: "+pages.length+" routes at 2 widths, local links, sitemap, metadata, 8 home page viewport/theme combinations, axe checks, copy and workflow interactions.");
  } finally {if(browser) await browser.close(); await new Promise(resolve=>server.close(resolve));}
})().catch(err=>{console.error(err);process.exitCode=1;});
