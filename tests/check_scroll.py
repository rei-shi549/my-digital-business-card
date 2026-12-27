"""Headless Chrome regression checks. Run: python tests/check_scroll.py

Requires Python 3.11+, `pip install websockets`, and Chrome (or set CHROME).
Uses a temporary browser profile and a localhost server; nothing is published.
"""

import asyncio
import functools
import http.server
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.request

import websockets


ROOT = Path(__file__).resolve().parents[1]
BASELINE = "--baseline" in sys.argv


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def handle(self):
        try:
            super().handle()
        except ConnectionResetError:
            pass  # Chrome can close speculative connections during teardown.


class Browser:
    def __init__(self, ws):
        self.ws = ws
        self.sequence = 0

    async def call(self, method, **params):
        self.sequence += 1
        await self.ws.send(json.dumps(dict(id=self.sequence, method=method, params=params)))
        while True:
            response = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=15))
            if response.get("id") == self.sequence:
                if "error" in response:
                    raise RuntimeError(response["error"])
                return response.get("result", {})

    async def js(self, expression):
        result = await self.call("Runtime.evaluate", expression=expression,
                                 returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise AssertionError(result["exceptionDetails"])
        return result.get("result", {}).get("value")

    async def load(self, url):
        await self.call("Page.navigate", url=url)
        await asyncio.sleep(.4)
        for _ in range(40):
            if await self.js("document.readyState === 'complete'"):
                break
            await asyncio.sleep(.1)
        assert await self.js("document.readyState === 'complete'")
        await asyncio.sleep(1.1)

    async def size(self, width, height):
        await self.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                        deviceScaleFactor=1, mobile=True)
        await asyncio.sleep(.15)

    async def scroll(self, y, wait=.12):
        # Explicit instant movement belongs only to the test driver.
        await self.js(f"window.scrollTo({{top:{y},behavior:'instant'}})")
        await asyncio.sleep(wait)
        return await self.js("scrollY")


PROBE = """(() => {
  window.probe = {removed: 0, navResets: 0, shifts: 0, errors: []};
  new MutationObserver(records => records.forEach(r => {
    if (r.target.matches('[data-reveal]') &&
        (r.oldValue || '').split(' ').includes('is-visible') &&
        !r.target.classList.contains('is-visible')) probe.removed++;
    if (r.target.matches('.site-header') &&
        !(r.oldValue || '').split(' ').includes('nav-compact')) probe.navResets++;
  })).observe(document.documentElement, {
    subtree: true, attributes: true, attributeOldValue: true, attributeFilter: ['class']
  });
  new PerformanceObserver(list => list.getEntries().forEach(e => {
    if (!e.hadRecentInput) probe.shifts += e.value;
  })).observe({type:'layout-shift', buffered:true});
  window.addEventListener('error', e => probe.errors.push(e.message));
})()"""


async def check(browser, base):
    results = []
    for width, height in [(375, 812), (390, 844), (844, 390), (1440, 900)]:
        print(f"Checking {width}x{height}", flush=True)
        await browser.size(width, height)
        await browser.load(base)
        await browser.js(PROBE)
        assert await browser.js("document.documentElement.classList.contains('motion-ready')")
        assert await browser.js("[...document.querySelectorAll('img[src]')].every(i => i.width > 0 && i.height > 0)")
        if not BASELINE:
            assert await browser.js(f"innerWidth === {width} && document.documentElement.scrollWidth <= document.documentElement.clientWidth")
        maximum = await browser.js("document.documentElement.scrollHeight-innerHeight")
        # Full downward traversal, then return upward through every reveal region.
        positions = list(range(0, maximum, 300)) + [maximum]
        drift = 0
        for y in positions + positions[::-1]:
            actual = await browser.scroll(y)
            settled = await browser.js("scrollY")
            drift = max(drift, abs(actual - settled), abs(actual - min(y, maximum)))
        # Cross section boundaries repeatedly, then flick between distant positions.
        boundaries = await browser.js("[...document.querySelectorAll('main > section')].map(s => s.offsetTop)")
        for y in boundaries[1:]:
            for delta in [80, -80, 60, -60]:
                await browser.scroll(y + delta, .04)
        for y in [maximum, 0, maximum, maximum / 2, 0]:
            await browser.scroll(y, .04)
        await browser.scroll(maximum, 1)
        # Height-only resize simulates viewport geometry changes, not mobile browser UI.
        await browser.js("probe.navResets = 0")
        for h in [height - 70, height, height - 40, height]:
            await browser.size(width, h)
        await asyncio.sleep(.2)
        summary = await browser.js("({...probe, hiddenRead: [...document.querySelectorAll('[data-reveal]')].filter(n => n.getClientRects().length && !n.classList.contains('is-visible')).length})")
        summary.update(width=width, height=height, drift=drift)
        print(json.dumps(summary), flush=True)
        results.append(summary)
        if not BASELINE:
            assert summary["removed"] == 0, summary
            assert summary["hiddenRead"] == 0, summary
            assert summary["navResets"] == 0, summary
            assert summary["shifts"] < .001, summary
            assert drift <= 1, summary
            assert not summary["errors"], summary

    if BASELINE:
        return
    await browser.size(390, 844)
    await browser.load(base)
    # Language preference survives a reload.
    await browser.js("document.querySelector('[data-set-lang=en]').click()")
    await browser.load(base)
    assert await browser.js("document.documentElement.lang === 'en'")
    await browser.js("document.querySelector('[data-set-lang=ja]').click()")
    assert await browser.js("document.documentElement.lang === 'ja'")
    # Menu, keyboard Escape, native anchor focus/history and direct hash entry.
    await browser.js("document.querySelector('.menu-toggle').click()")
    assert await browser.js("!document.querySelector('#jump-menu').hidden")
    await browser.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    assert await browser.js("document.querySelector('#jump-menu').hidden && document.activeElement.matches('.menu-toggle')")
    await browser.js("document.querySelector('.menu-toggle').click(); document.querySelector('#jump-menu a[href=\"#skills\"]').click()")
    await asyncio.sleep(1.3)
    assert await browser.js("location.hash === '#skills' && document.activeElement.matches('#skills h2') && document.querySelector('#jump-menu').hidden")
    assert await browser.js("document.querySelector('#jump-menu [aria-current]').hash === '#skills'")
    await browser.js("history.back()")
    await asyncio.sleep(1)
    assert await browser.js("!location.hash")
    await browser.load(base + "#achievements")
    assert await browser.js("Math.abs(document.querySelector('#achievements').getBoundingClientRect().top - parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop)) < 2")
    assert await browser.js("[...document.querySelectorAll('#achievements [data-reveal]')].every(n => n.classList.contains('is-visible'))")
    # No newly hidden content when the motion preference changes at runtime.
    await browser.call("Emulation.setEmulatedMedia", features=[dict(name="prefers-reduced-motion", value="reduce")])
    await asyncio.sleep(.2)
    assert await browser.js("!document.documentElement.classList.contains('motion-ready') && getComputedStyle(document.documentElement).scrollBehavior === 'auto'")
    await browser.call("Emulation.setEmulatedMedia", features=[dict(name="prefers-reduced-motion", value="no-preference")])
    await asyncio.sleep(.2)
    assert await browser.js("[...document.querySelectorAll('[data-reveal]')].filter(n => n.getClientRects().length).every(n => getComputedStyle(n).opacity === '1')")
    assert await browser.js("document.querySelector('#copy-url').disabled && document.querySelector('#toggle-qr').disabled")
    # Syntax compilation and nested reveal guard.
    assert await browser.js("Promise.all(['app.js','site-config.js'].map(p => fetch('./assets/js/'+p).then(r=>r.text()).then(t => {new Function(t); return true}))).then(a=>a.every(Boolean))")
    assert await browser.js("!document.querySelector('[data-reveal] [data-reveal]')")
    await browser.call("Emulation.setScriptExecutionDisabled", value=True)
    await browser.load(base)
    assert await browser.js("!document.documentElement.classList.contains('motion-ready') && [...document.querySelectorAll('[data-reveal]')].filter(n=>n.getClientRects().length).every(n=>getComputedStyle(n).opacity==='1')")
    await browser.call("Emulation.setScriptExecutionDisabled", value=False)
    await browser.load((ROOT / 'site/index.html').as_uri())
    assert await browser.js("document.querySelector('.site-header').classList.contains('nav-ready')")
    print("PASS: scroll, viewport resize, navigation/history, language storage, focus, reduced motion, no JS, file URL, syntax", flush=True)


async def main():
    chrome = os.environ.get("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    handler = functools.partial(QuietHandler, directory=str(ROOT / "site"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="card-scroll-") as profile:
        process = subprocess.Popen([chrome, "--headless=new", "--disable-gpu", "--no-first-run",
                                    f"--user-data-dir={profile}", f"--remote-debugging-port={port}", "about:blank"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(30):
                if process.poll() is not None:
                    raise RuntimeError(f"Chrome exited with code {process.returncode}")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
                        tabs = json.load(response)
                    break
                except OSError:
                    await asyncio.sleep(.1)
            else:
                raise RuntimeError("Chrome debugging endpoint did not start")
            tab = next(t for t in tabs if t["type"] == "page")
            print("Chrome connected", flush=True)
            async with websockets.connect(tab["webSocketDebuggerUrl"], max_size=8_000_000) as ws:
                await check(Browser(ws), f"http://127.0.0.1:{server.server_port}/")
        finally:
            process.terminate()
            process.wait(timeout=10)
            server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
