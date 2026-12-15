---
title: Craftsman — Engineering discipline for Claude Code
description: Make smaller diffs, investigate root causes and report actual test evidence with the open-source Craftsman plugin.
home: true
---
<section class="hero" aria-labelledby="hero-title">
  <div class="hero-copy">
    <p class="eyebrow"><span class="status-dot"></span> Open source · MIT license · Claude Code</p>
    <h1 id="hero-title">Make AI coding<br> <span>more disciplined.</span></h1>
    <p class="lead">Smaller diffs. Root-cause fixes. Evidence-backed completion. Craftsman helps your coding agent work like a careful engineer, not just a fast one.</p>
    <div class="actions"><a class="button primary" href="quickstart.html">Get started <span aria-hidden="true">→</span></a><a class="button" href="https://github.com/kartikjain-dev/craftsman">View on GitHub <span aria-hidden="true">↗</span></a></div>
    <p class="muted small">Native Claude Code plugin · Codex export documented · No measured performance claims</p>
  </div>
  <div class="terminal">
    <div class="terminal-top"><span class="dots" aria-hidden="true">● ● ●</span><span>Install in your terminal</span></div>
    <div class="terminal-body">
      <p class="terminal-note"># Add the marketplace and install</p>
      <pre id="install-code"><code>claude plugin marketplace add kartikjain-dev/craftsman
claude plugin install craftsman@craftsman</code></pre>
      <button type="button" class="copy" data-copy="install-code" hidden>Copy commands</button>
      <p class="terminal-note"># Restart Claude Code, then run</p>
      <pre><code>/craftsman:doctor
/craftsman:init</code></pre>
      <p class="terminal-note">Review proposed setup before approving changes.</p>
      <p class="copy-status" role="status" aria-live="polite"></p>
    </div>
  </div>
</section>
<section class="section" aria-labelledby="features-title">
  <p class="eyebrow">The problem</p>
  <h2 id="features-title">Fast code is not enough.</h2>
  <p class="section-intro">Craftsman adds structured guidance to the work you already do with Claude Code.</p>
  <div class="feature-grid">
    <div class="feature"><span class="feature-no">01 / SCOPE</span><h3>Keep diffs small</h3><p>Prefer the smallest correct change. Ask before widening scope or starting unrelated refactors.</p><a href="use-cases.html">See minimal-diff workflow →</a></div>
    <div class="feature"><span class="feature-no">02 / DEBUG</span><h3>Fix the cause</h3><p>Investigate before editing. Optional graphify integration helps surface previously resolved defects.</p><a href="use-cases.html">Explore debugging →</a></div>
    <div class="feature"><span class="feature-no">03 / VERIFY</span><h3>Show the evidence</h3><p>Separate verified outcomes, assumptions and behavior that was not covered. Review actual test output.</p><a href="results.html">Read available evidence →</a></div>
    <div class="feature"><span class="feature-no">04 / ORCHESTRATE</span><h3>Choose the right workflow</h3><p>Use a quick path for narrow tasks or a staged pipeline for investigation, implementation and testing.</p><a href="quickstart.html">Try a workflow →</a></div>
  </div>
</section>
<section class="section split" aria-labelledby="demo-title">
  <div><p class="eyebrow">Workflow preview</p><h2 id="demo-title">From a bug report to a reviewable patch.</h2><p class="section-intro">Explore an illustrative scenario. This is a walkthrough of intended behavior, not an actual recorded agent run or benchmark.</p><a href="use-cases.html">Read more examples →</a></div>
  <div class="workflow">
    <details open><summary>01 — Investigate the failure</summary><p>Reproduce the bug and identify the responsible condition before proposing a fix.</p></details>
    <details><summary>02 — Make the smallest correct change</summary><p>Review related code, avoid unrelated edits and request approval if scope must expand.</p></details>
    <details><summary>03 — Verify and report</summary><p>Run relevant checks, preserve output, identify untested behavior and review the diff before acceptance.</p></details>
  </div>
</section>
<section class="section split evidence" aria-labelledby="evidence-title">
  <div><p class="eyebrow">Proof, not promises</p><h2 id="evidence-title">Evaluate it yourself.</h2><p>Inspect real examples from the repository's history and the published protocol for controlled comparisons. No comparative performance gains are claimed yet.</p></div>
  <div class="actions"><a class="button primary" href="results.html">Existing evidence</a><a class="button" href="benchmark-protocol.html">Benchmark protocol</a></div>
</section>
<section class="section" aria-labelledby="docs-title">
  <h2 id="docs-title">Explore the toolkit.</h2>
  <div class="resource-grid">
    <a href="quickstart.html"><strong>Quickstart</strong><span>Install, test and remove safely.</span></a>
    <a href="skills-inventory.html"><strong>Capability inventory</strong><span>Available features and known gaps.</span></a>
    <a href="configuration-layers.html"><strong>Configuration layers</strong><span>Keep generic and private rules separate.</span></a>
    <a href="standalone-example.html"><strong>Standalone example</strong><span>Use Craftsman outside its original workspace.</span></a>
    <a href="safety.html"><strong>Safety and permissions</strong><span>Understand hooks and optional integrations.</span></a>
    <a href="https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/README.md"><strong>Full plugin reference ↗</strong><span>Commands, agents, installation and Codex export.</span></a>
  </div>
</section>
<section class="section closing"><h2>Help shape Craftsman.</h2><p>Try it on a disposable project. Share what worked and what didn't. If it's useful, a GitHub star helps other developers find it.</p><div class="actions"><a class="button primary" href="https://github.com/kartikjain-dev/craftsman">Star on GitHub ↗</a><a class="button" href="https://github.com/kartikjain-dev/craftsman/discussions">Join the discussion ↗</a></div></section>
