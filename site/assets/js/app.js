(() => {
  'use strict';

  const root = document.documentElement;
  const $ = (selector) => document.querySelector(selector);
  const all = (selector) => [...document.querySelectorAll(selector)];
  const messages = {
    ja: {
      saved: '日本語に切り替えました。',
      unsaved: '言語を切り替えました。このブラウザでは設定を保存できません。',
      pending: '公開URLは準備中です。URL確定後にコピー・QRコードをご利用いただけます。',
      ready: 'この名刺の公開URLです。',
      copied: 'URLをコピーしました。',
      manual: 'URLを選択して Ctrl+C / Cmd+C、または長押しでコピーしてください。',
      qrPending: 'QRコードは準備中です。',
      qrFailed: 'QRコードを利用できません。公開URLをご利用ください。',
      qrAlt: 'デジタル名刺の公開URLのQRコード',
      showQr: 'QRを表示',
      hideQr: 'QRを閉じる'
    },
    en: {
      saved: 'Switched to English.',
      unsaved: 'Language changed. This browser could not save your preference.',
      pending: 'The public URL is not yet available. Copy and QR sharing will be available once it is confirmed.',
      ready: 'The public URL for this card.',
      copied: 'URL copied.',
      manual: 'Select the URL and press Ctrl+C / Cmd+C, or press and hold to copy.',
      qrPending: 'The QR code is not yet available.',
      qrFailed: 'The QR code is unavailable. Please use the public URL.',
      qrAlt: 'QR code for the public digital business card URL',
      showQr: 'Show QR',
      hideQr: 'Hide QR'
    }
  };
  let language = 'ja';
  let updateNavigation = () => {};
  let markVisible = () => {};
  let renderShare = () => {};
  let statusKey = '';
  const say = (key) => {
    statusKey = key;
    $('#status').textContent = messages[language][key] || '';
  };
  const storageKey = `digital-card:language:${location.pathname}`;

  function setLanguage(next, manual = false) {
    language = next === 'en' ? 'en' : 'ja';
    root.lang = language;
    all('[data-lang]').forEach((node) => { node.hidden = node.dataset.lang !== language; });
    all('[data-set-lang]').forEach((button) => { button.setAttribute('aria-pressed', String(button.dataset.setLang === language)); });
    all('[data-alt-ja]').forEach((image) => { image.alt = image.getAttribute(`data-alt-${language}`); });
    all('[data-aria-ja]').forEach((node) => { node.setAttribute('aria-label', node.getAttribute(`data-aria-${language}`)); });
    all('[data-ui]').forEach((node) => { node.textContent = messages[language][node.dataset.ui]; });
    document.title = $(`meta[name="profile-title-${language}"]`).content;
    const description = $('meta[name="description"]');
    description.content = description.getAttribute(`data-description-${language}`);
    renderShare();
    updateNavigation();
    markVisible();
    if (manual) {
      try {
        localStorage.setItem(storageKey, language);
        say('saved');
      } catch (_) { say('unsaved'); }
    } else if (statusKey) { say(statusKey); }
  }

  function initLanguage() {
    let initial;
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved === 'ja' || saved === 'en') initial = saved;
    } catch (_) { /* A blocked storage API does not prevent reading. */ }
    if (!initial) {
      const preferences = navigator.languages || [navigator.language || 'ja'];
      initial = preferences.map((lang) => lang.toLowerCase().split('-')[0]).find((lang) => lang === 'ja' || lang === 'en') || 'ja';
    }
    setLanguage(initial);
    all('[data-set-lang]').forEach((button) => button.addEventListener('click', () => setLanguage(button.dataset.setLang, true)));
    $('.language-switch').hidden = false;
  }

  function initNavigation() {
    const header = $('.site-header');
    const bar = $('.header-bar');
    const menu = $('#jump-menu');
    const toggle = $('.menu-toggle');
    const links = all('#jump-menu a');
    let compact = false;
    let open = false;
    function measure() {
      const style = getComputedStyle(header);
      // Reserve the closed header, including its safe area and border. The menu overlays it.
      const height = compact
        ? bar.getBoundingClientRect().height + parseFloat(style.paddingTop) + parseFloat(style.paddingBottom)
          + parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth)
        : header.getBoundingClientRect().height;
      const value = `${Math.ceil(height)}px`;
      if (root.style.getPropertyValue('--header-height') !== value) root.style.setProperty('--header-height', value);
    }
    function close(restoreFocus = false) {
      open = false;
      toggle.setAttribute('aria-expanded', 'false');
      menu.hidden = compact;
      measure();
      if (restoreFocus) toggle.focus();
    }
    function update() {
      // Measure the natural desktop menu so larger text can use the compact layout too.
      header.classList.remove('nav-compact');
      menu.hidden = false;
      const available = menu.clientWidth;
      const needed = links.reduce((sum, link) => sum + link.scrollWidth, 0) + (links.length - 1) * 8;
      compact = window.innerWidth < 1024 || needed > available || bar.scrollWidth > bar.clientWidth;
      header.classList.toggle('nav-compact', compact);
      root.classList.toggle('nav-fixed', compact);
      toggle.hidden = !compact;
      menu.hidden = compact && !open;
      if (!compact) { open = false; toggle.setAttribute('aria-expanded', 'false'); }
      measure();
    }
    toggle.addEventListener('click', () => {
      open = !open;
      menu.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
      measure();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && open) { close(true); event.preventDefault(); }
    });
    all('a[href^="#"]').forEach((link) => link.addEventListener('click', (event) => {
      const target = document.getElementById(link.hash.slice(1));
      if (!target || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      close();
      markVisible(target);
      const heading = target.matches('h1,h2,main') ? target : target.querySelector('h1,h2');
      if (heading) requestAnimationFrame(() => heading.focus({ preventScroll: true }));
      // The native anchor handles history, deep links, and reduced-motion scrolling.
    }));
    header.classList.add('nav-ready');
    update();
    updateNavigation = update;
    let viewportWidth = window.innerWidth;
    window.addEventListener('resize', () => {
      // Mobile browser chrome changes height without changing the nav layout.
      if (window.innerWidth === viewportWidth) return;
      viewportWidth = window.innerWidth;
      update();
    }, { passive: true });
    if ('ResizeObserver' in window) {
      new ResizeObserver(measure).observe(header, { box: 'border-box' });
    }
    // Deferred scripts have measured the header before restoring a direct fragment.
    if (location.hash) requestAnimationFrame(() => {
      const target = document.getElementById(location.hash.slice(1));
      if (target) target.scrollIntoView({ behavior: 'instant' });
    });
  }

  function initCurrentSection() {
    if (!('IntersectionObserver' in window)) return;
    const sections = all('main > section');
    let scheduled = false;
    function update() {
      scheduled = false;
      const headerHeight = parseFloat(getComputedStyle(root).getPropertyValue('--header-height')) || 0;
      const readingLine = Math.max(headerHeight + 16, innerHeight * .25);
      let current = sections[0];
      sections.forEach((section) => { if (section.getBoundingClientRect().top <= readingLine) current = section; });
      if (scrollY + innerHeight >= document.documentElement.scrollHeight - 3) current = sections[sections.length - 1];
      all('#jump-menu a').forEach((link) => {
        if (link.hash === `#${current.id}`) link.setAttribute('aria-current', 'location');
        else link.removeAttribute('aria-current');
      });
    }
    const schedule = () => { if (!scheduled) { scheduled = true; requestAnimationFrame(update); } };
    const observer = new IntersectionObserver(schedule, { threshold: [0, .25, .5, 1] });
    sections.forEach((section) => observer.observe(section));
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule, { passive: true });
    update();
  }

  function initMotion() {
    if (typeof window.IntersectionObserver !== 'function' || typeof window.matchMedia !== 'function') return;
    const preference = matchMedia('(prefers-reduced-motion: reduce)');
    const replay = matchMedia('(min-width: 1024px) and (hover: hover) and (pointer: fine)');
    const targets = all('[data-reveal]');
    let enterObserver;
    let resetObserver;
    let updateEntryRegion = () => {};
    const show = (node) => {
      node.classList.add('is-visible');
      enterObserver?.unobserve(node);
    };
    const visible = (node) => {
      const rect = node.getBoundingClientRect();
      const offset = parseFloat(getComputedStyle(root).getPropertyValue('--header-height')) || 0;
      return rect.bottom > offset && rect.top < innerHeight;
    };
    // Language changes and anchor navigation keep the destination readable immediately.
    markVisible = (scope) => targets.forEach((node) => {
      if (visible(node) || (scope instanceof Element && (scope.contains(node) || node.contains(scope)))) show(node);
    });
    const stop = () => {
      root.classList.remove('motion-ready');
      enterObserver?.disconnect();
      resetObserver?.disconnect();
      updateEntryRegion = () => {};
      targets.forEach((node) => {
        node.style.removeProperty('--reveal-delay');
      });
    };
    const start = () => {
      stop();
      // Changing the motion preference never hides content in the viewport.
      if (preference.matches) { targets.forEach(show); return; }
      try {
        const onEnter = (entries) => {
          const groups = new Map();
          entries.forEach(({ target, isIntersecting }) => {
            if (!isIntersecting || !target.getClientRects().length || target.classList.contains('is-visible')) return;
            // Stagger only items entering together, so later items never wait for the whole list.
            if (target.matches('.interests-grid > article')) {
              // All six interests share one timing, including the dog and music column.
              target.style.setProperty('--reveal-delay', '80ms');
            } else if (target.matches('.journey > li, .experience')) {
              const group = target.parentElement;
              const index = groups.get(group) || 0;
              const delay = `${Math.min(index, 2) * 100}ms`;
              target.style.setProperty('--reveal-delay', delay);
              groups.set(group, index + 1);
            }
            show(target);
          });
        };
        let entryMargin = '';
        updateEntryRegion = () => {
          // Wait until content clears the header and enters past the lower edge.
          // Pixel insets also work for articles taller than the viewport.
          const headerHeight = parseFloat(getComputedStyle(root).getPropertyValue('--header-height')) || 0;
          const bottomInset = Math.round(Math.min(144, Math.max(72, innerHeight * .15)));
          const topInset = Math.min(Math.ceil(headerHeight) + 16, Math.max(0, innerHeight - bottomInset - 48));
          const margin = `-${topInset}px 0px -${bottomInset}px 0px`;
          if (margin === entryMargin) return;
          enterObserver?.disconnect();
          enterObserver = new IntersectionObserver(onEnter, { rootMargin: margin, threshold: 0 });
          targets.forEach((node) => {
            if (!node.classList.contains('is-visible')) enterObserver.observe(node);
          });
          entryMargin = margin;
        };
        updateEntryRegion();
        if (replay.matches) {
          // Re-arm only below the viewport, after scrolling back up past the content.
          // The 320px gap exceeds the 28px transform: neither animation nor small
          // boundary crossings can toggle visibility. Upward reading stays still.
          resetObserver = new IntersectionObserver((entries) => entries.forEach((entry) => {
            const node = entry.target;
            if (!entry.isIntersecting && entry.rootBounds && entry.boundingClientRect.top > entry.rootBounds.bottom
                && node.getClientRects().length && !node.contains(document.activeElement)
                && node.classList.contains('is-visible')) {
              node.classList.remove('is-visible');
              enterObserver.observe(node);
            }
          }), { rootMargin: '320px 0px 320px 0px', threshold: 0 });
          targets.forEach((node) => resetObserver.observe(node));
        }
        root.classList.add('motion-ready');
        if (location.hash) markVisible(document.getElementById(location.hash.slice(1)));
      } catch (error) {
        stop();
        console.error('Could not enable scroll motion', error);
      }
    };
    if (preference.addEventListener) preference.addEventListener('change', start);
    else if (preference.addListener) preference.addListener(start);
    if (replay.addEventListener) replay.addEventListener('change', start);
    else if (replay.addListener) replay.addListener(start);
    window.addEventListener('hashchange', () => markVisible(document.getElementById(location.hash.slice(1))));
    window.addEventListener('resize', () => updateEntryRegion(), { passive: true });
    if (typeof window.ResizeObserver === 'function') {
      new ResizeObserver(() => updateEntryRegion()).observe($('.site-header'), { box: 'border-box' });
    }
    document.addEventListener('focusin', (event) => {
      targets.forEach((node) => { if (node.contains(event.target)) show(node); });
    });
    start();
  }

  function initShare() {
    const config = window.SITE_CONFIG || {};
    const copy = $('#copy-url');
    const toggle = $('#toggle-qr');
    const qr = $('#qr-image');
    let publicUrl = '';
    let qrReady = false;
    let qrBroken = false;
    try {
      const value = typeof config.publicUrl === 'string' ? config.publicUrl : '';
      const url = new URL(value);
      if (value === value.trim() && url.protocol === 'https:' && url.hostname && !url.username && !url.password && !url.hash && !/^(localhost|127(?:\.\d+){3}|\[::1\])$/i.test(url.hostname)) publicUrl = value;
    } catch (_) { /* Leave sharing disabled until the canonical URL is confirmed. */ }
    renderShare = () => {
      $('#share-state').textContent = messages[language][publicUrl ? 'ready' : 'pending'];
      $('#public-url').hidden = !publicUrl;
      $('#public-url').textContent = publicUrl;
      copy.disabled = !publicUrl;
      toggle.disabled = !qrReady;
      $('[data-qr-label]').textContent = messages[language][$('#qr-panel').hidden ? 'showQr' : 'hideQr'];
      qr.alt = messages[language].qrAlt;
      $('#qr-state').hidden = !publicUrl || qrReady;
      $('#qr-state').textContent = messages[language][qrBroken ? 'qrFailed' : 'qrPending'];
      if (statusKey) say(statusKey);
    };
    copy.addEventListener('click', async () => {
      if (!publicUrl) return;
      try {
        if (location.protocol === 'file:' || !window.isSecureContext || !navigator.clipboard?.writeText) throw new Error('Manual copy required');
        await navigator.clipboard.writeText(publicUrl);
        $('#manual-copy').hidden = true;
        say('copied');
      } catch (_) {
        const input = $('#manual-url');
        input.value = publicUrl;
        $('#manual-copy').hidden = false;
        input.focus();
        input.select();
        say('manual');
      }
    });
    toggle.addEventListener('click', () => {
      if (!qrReady) return;
      const panel = $('#qr-panel');
      panel.hidden = !panel.hidden;
      toggle.setAttribute('aria-expanded', String(!panel.hidden));
      renderShare();
    });
    // A local, previously decoded QR is loaded only when both URL records match.
    if (publicUrl && config.qrVerified === true && config.qrEncodedUrl === publicUrl && /^\.\/assets\/share\/[a-zA-Z0-9_-]+\.(svg|png)$/.test(config.qrPath || '')) {
      qr.addEventListener('load', () => { qrReady = true; renderShare(); }, { once: true });
      qr.addEventListener('error', () => {
        qrReady = false;
        qrBroken = true;
        $('#qr-panel').hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
        renderShare();
      }, { once: true });
      $('#qr-url').textContent = publicUrl;
      qr.src = config.qrPath;
    } else if (publicUrl && (config.qrEncodedUrl || config.qrPath)) { qrBroken = true; }
    renderShare();
  }

  // Independent initialization keeps the static content readable if an optional API fails.
  [initLanguage, initNavigation, initShare, initCurrentSection, initMotion].forEach((initialize) => {
    try { initialize(); } catch (error) { console.error(`Could not initialize ${initialize.name}`, error); }
  });
})();
