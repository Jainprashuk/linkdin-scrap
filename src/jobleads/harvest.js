// Injected into the already-rendered LinkedIn content-search page via
// page.evaluate(). Deliberately dumb: it reads what the page has already drawn
// and returns raw objects. No clicking, no expanding, no fetching, no
// filtering, no scoring -- that all happens in Python, where it is testable.
//
// What LinkedIn actually serves as of 2026-09 (verified live, see
// tests/harvest_js_test.mjs for the shapes):
//
//   * Content search is SDUI now: [data-sdui-screen], hashed class names only,
//     and NO data-urn / data-id / activity id anywhere in the DOM. There is no
//     stable post identifier to read, so Python synthesises one from the author
//     plus the body text.
//   * Results are direct children of [data-testid="lazy-column"], interleaved
//     with empty spacer divs and a feedback prompt.
//   * Each result's innerText starts with the marker line "Feed post".
//   * The full post body is present without clicking "…see more".
//   * Hyperlinked addresses appear as mailto: hrefs -- better than any regex.
//   * Outbound links are wrapped in /safety/go/?url=<encoded>; Python unwraps.
//
// Never select by class name: LinkedIn's classes are build-hashed and rotate
// without notice. Anchor on data-testid / data-* / text shape only.

() => {
  const out = [];

  // --- find the result blocks -------------------------------------------- //

  const columns = document.querySelectorAll(
    '[data-testid="lazy-column"], [data-component-type="LazyColumn"]'
  );

  let blocks = [];
  for (const column of columns) {
    for (const child of column.children) blocks.push(child);
  }

  // Fallback for the older markup, in case of an A/B or a rollback.
  if (!blocks.length) {
    blocks = [
      ...document.querySelectorAll(
        '[data-urn*="activity"], [data-id*="activity"], [data-chameleon-result-urn*="activity"]'
      ),
    ];
  }

  const isPost = (el) => {
    const text = el.innerText || '';
    if (text.length < 80) return false;
    // "Feed post" is the marker, but it is English-locale text, so fall back to
    // shape: a long block that links to a person or a company page.
    if (/^\s*(Feed post|Promoted)/.test(text)) return true;
    return !!el.querySelector('a[href*="/in/"], a[href*="/company/"]');
  };

  for (const el of blocks) {
    if (!isPost(el)) continue;

    const text = (el.innerText || '').trim();

    // --- author -- profile link first, company page second ---------------- //
    let authorUrl = null;
    const profile =
      el.querySelector('a[href*="/in/"]') || el.querySelector('a[href*="/company/"]');
    if (profile) {
      authorUrl = profile.href.split('?')[0].replace(/\/(posts|recent-activity)\/?$/, '');
      authorUrl = authorUrl.replace(/\/$/, '');
    }

    // --- links and mailtos ------------------------------------------------ //
    const links = [];
    const mailtos = [];
    for (const a of el.querySelectorAll('a[href]')) {
      const href = a.href;
      if (!href || href.startsWith('javascript:')) continue;
      if (href.toLowerCase().startsWith('mailto:')) {
        const addr = href.slice(7).split('?')[0];
        if (addr && !mailtos.includes(addr)) mailtos.push(addr);
        continue;
      }
      if (!links.includes(href)) links.push(href);
    }

    // Present only in the older markup; Python falls back to a synthetic id.
    const urnAttr =
      el.getAttribute('data-urn') ||
      el.getAttribute('data-id') ||
      el.getAttribute('data-chameleon-result-urn') ||
      '';
    const urnMatch = /activity[:\-](\d+)/.exec(urnAttr);

    out.push({
      urn: urnMatch ? 'urn:li:activity:' + urnMatch[1] : null,
      text,
      authorUrl,
      links,
      mailtos,
    });
  }

  // Dedupe: the same post can appear twice in a virtualised column.
  const seen = new Set();
  return out.filter((row) => {
    const key = (row.urn || '') + '|' + (row.authorUrl || '') + '|' + row.text.slice(0, 200);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
