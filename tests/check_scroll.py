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
    def do_GET(self):
        if self.path == '/assets/share/scroll-check.svg':
            # Image fixture for the QR UI path; not a decodable QR code.
            content = b'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><rect width="256" height="256" fill="white"/></svg>'
            self.send_response(200)
            self.send_header('Content-Type', 'image/svg+xml')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        else:
            super().do_GET()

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
                        deviceScaleFactor=1, mobile=width < 1024)
        await self.call("Emulation.setTouchEmulationEnabled", enabled=width < 1024)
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
            expected = 'fixed' if width < 1024 else 'sticky'
            assert await browser.js(f"getComputedStyle(document.querySelector('.site-header')).position === '{expected}'")
        maximum = await browser.js("document.documentElement.scrollHeight-innerHeight")
        # Full downward traversal, then return upward through every reveal region.
        positions = list(range(0, maximum, 300)) + [maximum]
        drift = 0
        for y in positions + positions[::-1]:
            actual = await browser.scroll(y)
            settled = await browser.js("scrollY")
            drift = max(drift, abs(actual - settled), abs(actual - min(y, maximum)))
            if not BASELINE:
                assert await browser.js("Math.abs(document.querySelector('.site-header').getBoundingClientRect().top) < 1")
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
        summary = await browser.js("({...probe, hiddenRead: [...document.querySelectorAll('[data-reveal]')].filter(n => n.getClientRects().length && !n.classList.contains('is-visible')).length, hiddenInViewport: [...document.querySelectorAll('[data-reveal]')].filter(n => { const r=n.getBoundingClientRect(); return r.bottom > parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--header-height')) && r.top < innerHeight-144 && !n.classList.contains('is-visible') }).length})")
        summary.update(width=width, height=height, drift=drift)
        print(json.dumps(summary), flush=True)
        results.append(summary)
        if not BASELINE:
            assert summary["removed"] > 0, summary
            assert summary["hiddenInViewport"] == 0, summary
            assert summary["navResets"] == 0, summary
            assert summary["shifts"] < .001, summary
            assert drift <= 1, summary
            assert not summary["errors"], summary

    if BASELINE:
        return
    for width, height in [(375, 812), (390, 844), (844, 390), (1440, 900)]:
        await check_replay(browser, base, width, height)
    await check_header(browser, base)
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
    assert await browser.js("[...document.querySelectorAll('[data-reveal]')].filter(n => { const r=n.getBoundingClientRect(); return n.getClientRects().length && r.bottom>parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--header-height')) && r.top<innerHeight }).every(n => getComputedStyle(n).opacity === '1')")
    assert await browser.js("document.querySelector('#copy-url').disabled && document.querySelector('#toggle-qr').disabled")
    await check_share(browser, base)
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


async def check_replay(browser, base, width, height):
    await browser.size(width, height)
    await browser.load(base)
    if width < 1024:
        assert await browser.js("matchMedia('(pointer:coarse)').matches && !matchMedia('(hover:hover)').matches")
    top = await browser.js("window.replayTarget=document.querySelector('.experience'); replayTarget.getBoundingClientRect().top+scrollY")
    await browser.scroll(top - 200, 1.2)
    assert await browser.js("replayTarget.classList.contains('is-visible') && getComputedStyle(replayTarget).opacity === '1'")
    # Moving down past the element must not hide it: returning upward stays still.
    bottom = await browser.js("replayTarget.getBoundingClientRect().bottom+scrollY")
    await browser.scroll(bottom + 400)
    assert await browser.js("replayTarget.classList.contains('is-visible')")
    await browser.scroll(top - 200)
    assert await browser.js("getComputedStyle(replayTarget).opacity === '1' && getComputedStyle(replayTarget).transform === 'none'")
    # Only a trip well above the element re-arms it for the next downward pass.
    await browser.scroll(top - height - 500)
    assert await browser.js("!replayTarget.classList.contains('is-visible')")
    await browser.scroll(top - 200, .08)
    assert await browser.js("replayTarget.classList.contains('is-visible') && Number(getComputedStyle(replayTarget).opacity) < 1")
    await asyncio.sleep(1.1)
    # Cross the visible boundary without leaving the wider reset region.
    for _ in range(3):
        await browser.scroll(top - height - 100)
        assert await browser.js("replayTarget.classList.contains('is-visible')")
        await browser.scroll(top - height + 100)
        assert await browser.js("replayTarget.classList.contains('is-visible')")
    await browser.scroll(top - 200)
    await browser.js("replayTarget.querySelector('h3').tabIndex=-1; replayTarget.querySelector('h3').focus({preventScroll:true})")
    await browser.scroll(top - height - 500)
    assert await browser.js("replayTarget.classList.contains('is-visible')")
    # Language changes, anchors and preference changes must reveal readable content.
    await browser.js("document.querySelector('#jump-menu a[href=\"#vision\"]').click()")
    await asyncio.sleep(1)
    for lang in ['en', 'ja']:
        await browser.js(f"document.querySelector('[data-set-lang={lang}]').click()")
        assert await browser.js("[...document.querySelectorAll('.vision-copy > p')].filter(n=>!n.hidden).every(n=>n.classList.contains('is-visible'))")
    await browser.call("Emulation.setEmulatedMedia", features=[dict(name="prefers-reduced-motion", value="reduce")])
    await asyncio.sleep(.15)
    assert await browser.js("!document.documentElement.classList.contains('motion-ready')")
    await browser.call("Emulation.setEmulatedMedia", features=[dict(name="prefers-reduced-motion", value="no-preference")])
    await asyncio.sleep(.15)
    assert await browser.js("[...document.querySelectorAll('.vision-copy > p')].filter(n=>!n.hidden).every(n=>getComputedStyle(n).opacity==='1')")
    print(f"PASS: {width}x{height} replay, upward reading, hysteresis, focus and language protection", flush=True)


async def check_header(browser, base):
    await browser.size(390, 844)
    await browser.load(base)
    main_top = await browser.js("document.querySelector('main').getBoundingClientRect().top+scrollY")
    assert await browser.js(f"Math.abs({main_top} - document.querySelector('.site-header').getBoundingClientRect().bottom) < 1")
    await browser.scroll(1200)
    for width, height in [(390, 774), (844, 390), (375, 812), (390, 844)]:
        await browser.size(width, height)
        assert await browser.js("Math.abs(document.querySelector('.site-header').getBoundingClientRect().top)<1")
        before = await browser.js("({y:scrollY,main:document.querySelector('main').getBoundingClientRect().top+scrollY,offset:getComputedStyle(document.documentElement).getPropertyValue('--header-height')})")
        await browser.js("document.querySelector('.menu-toggle').click()")
        await asyncio.sleep(.15)
        assert await browser.js(f"scrollY === {before['y']} && Math.abs(document.querySelector('main').getBoundingClientRect().top+scrollY-{before['main']}) < 1 && getComputedStyle(document.documentElement).getPropertyValue('--header-height') === '{before['offset']}'")
        assert await browser.js("document.querySelector('#jump-menu').getBoundingClientRect().bottom <= innerHeight && document.querySelector('.menu-toggle').getBoundingClientRect().bottom <= innerHeight")
        await browser.js("document.querySelector('.menu-toggle').click()")
    # Emulate CSS safe-area values; this is not a physical notched device.
    await browser.call("Emulation.setSafeAreaInsetsOverride", insets=dict(top=30, left=0, right=0, bottom=20))
    await asyncio.sleep(.2)
    assert await browser.js("getComputedStyle(document.querySelector('.site-header')).paddingTop === '30px'")
    assert await browser.js("Math.abs(parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--header-height')) - document.querySelector('.site-header').getBoundingClientRect().height) < 1")
    await browser.size(844, 390)
    await browser.call("Emulation.setSafeAreaInsetsOverride", insets=dict(top=0, left=44, right=44, bottom=20))
    await asyncio.sleep(.2)
    assert await browser.js("document.querySelector('.header-bar').getBoundingClientRect().left >= 44 && document.querySelector('.header-bar').getBoundingClientRect().right <= innerWidth-44")
    await browser.call("Emulation.setSafeAreaInsetsOverride", insets=dict(top=0, left=0, right=0, bottom=0))
    await browser.size(1440, 900)
    assert await browser.js("getComputedStyle(document.querySelector('.site-header')).position === 'sticky' && getComputedStyle(document.body).paddingTop === '0px'")
    print("PASS: fixed header, menu without content/scroll movement, rotation, safe area, desktop layout", flush=True)


async def check_share(browser, base):
    # Test only: supply a confirmed-looking config and a clipboard stub before app.js.
    # The real site-config.js and the operating system clipboard remain untouched.
    fixture = """Object.defineProperty(window, 'SITE_CONFIG', {
      configurable: true,
      get: () => ({publicUrl:'https://example.com/card', qrEncodedUrl:'https://example.com/card',
                    qrPath:'./assets/share/scroll-check.svg', qrVerified:true}),
      set: () => {}
    });
    Object.defineProperty(navigator, 'clipboard', {configurable:true, value:{
      writeText: async value => { window.testCopied = value; }
    }});"""
    script = await browser.call('Page.addScriptToEvaluateOnNewDocument', source=fixture)
    try:
        await browser.load(base)
        assert await browser.js("!document.querySelector('#copy-url').disabled && !document.querySelector('#toggle-qr').disabled")
        await browser.js("document.querySelector('#copy-url').click()")
        assert await browser.js("testCopied === 'https://example.com/card'")
        await browser.js("document.querySelector('#toggle-qr').click()")
        assert await browser.js("!document.querySelector('#qr-panel').hidden && document.querySelector('#toggle-qr').getAttribute('aria-expanded') === 'true' && document.querySelector('#qr-image').naturalWidth === 256")
        await browser.js("document.querySelector('[data-set-lang=en]').click()")
        assert await browser.js("document.querySelector('[data-qr-label]').textContent === 'Hide QR'")
        await browser.js("document.querySelector('#toggle-qr').click()")
        assert await browser.js("document.querySelector('#qr-panel').hidden && document.querySelector('#toggle-qr').getAttribute('aria-expanded') === 'false'")
        await browser.js("navigator.clipboard.writeText = async () => {throw new Error('test denial')}; document.querySelector('#copy-url').click()")
        assert await browser.js("!document.querySelector('#manual-copy').hidden && document.activeElement.id === 'manual-url' && document.activeElement.value === 'https://example.com/card'")
    finally:
        await browser.call('Page.removeScriptToEvaluateOnNewDocument', identifier=script['identifier'])
        await browser.load(base)
    print('PASS: copy and QR controls with test fixtures, clipboard denial fallback', flush=True)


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
                browser = Browser(ws)
                await browser.call('Page.enable')
                await check(browser, f"http://127.0.0.1:{server.server_port}/")
        finally:
            process.terminate()
            process.wait(timeout=10)
            server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
