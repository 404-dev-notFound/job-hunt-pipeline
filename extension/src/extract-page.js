// Runs INSIDE the page the user is looking at, once, after the user clicked the toolbar button
// (chrome.scripting.executeScript with `func: extractPage`, granted by activeTab). It only READS the DOM:
// no clicks, no scrolling, no network, no storage, no cookies. The function is serialised by Chrome, so it must stay
// self-contained (no imports, no closure variables); everything it needs arrives in `config`.

export function extractPage(config) {
  const cap = (text, max) => String(text == null ? "" : text).replace(/\s+/g, " ").trim().slice(0, max);
  const visibleText = (element) => {
    // innerText is what the user can see (hidden elements are excluded); textContent is the fallback for non-layout DOMs.
    const raw = element.innerText !== undefined ? element.innerText : element.textContent;
    return String(raw == null ? "" : raw).replace(/\r/g, "").replace(/[ \t]+/g, " ").replace(/\n{3,}/g, "\n\n").trim();
  };
  const doc = document;
  const out = {
    url: String(location.href),
    title: cap(doc.title, 300),
    jsonld: [],
    og: {},
    fields: {},
    matched: {},
    bodyHead: "",
    hasPasswordField: false,
    resourceHosts: [],
  };

  for (const script of doc.querySelectorAll('script[type="application/ld+json"]')) {
    if (out.jsonld.length >= config.maxJsonLdBlocks) break;
    const text = script.textContent || "";
    if (text.length <= config.maxJsonLdChars) out.jsonld.push(text);
  }

  for (const meta of doc.querySelectorAll("meta[property^='og:'], meta[name='description']")) {
    const key = meta.getAttribute("property") || meta.getAttribute("name");
    if (key && out.og[key] === undefined) out.og[key] = cap(meta.getAttribute("content"), 1000);
  }

  for (const [field, selectors] of Object.entries(config.selectors || {})) {
    for (const selector of selectors) {
      let element = null;
      try {
        element = doc.querySelector(selector);
      } catch (error) {
        element = null; // an invalid selector in the data file must not break the page read
      }
      if (!element) continue;
      const max = field === "description" ? config.maxDescriptionChars : 300;
      const text = field === "description" ? visibleText(element).slice(0, max) : cap(visibleText(element), max);
      if (text) {
        out.fields[field] = text;
        out.matched[field] = selector;
        break;
      }
    }
  }

  const body = doc.body;
  out.bodyHead = body ? cap(visibleText(body).slice(0, 4000), 2000) : "";
  // Only a password field the user can see counts: logged-out job pages often carry a hidden sign-in modal.
  const isVisible = (element) => {
    if (typeof element.checkVisibility === "function") return element.checkVisibility();
    for (let node = element; node && node.nodeType === 1; node = node.parentElement) {
      const style = String(node.getAttribute("style") || "");
      if (node.hasAttribute("hidden") || node.getAttribute("aria-hidden") === "true" || /display\s*:\s*none|visibility\s*:\s*hidden/i.test(style)) return false;
    }
    return true;
  };
  out.hasPasswordField = [...doc.querySelectorAll("input[type='password']")].some(isVisible);
  const hosts = new Set();
  for (const node of doc.querySelectorAll("iframe[src], script[src]")) {
    try {
      const parsed = new URL(node.getAttribute("src"), location.href);
      hosts.add(parsed.hostname + parsed.pathname.slice(0, 40));
    } catch (error) {
      // ignore unparsable resource URLs
    }
  }
  out.resourceHosts = [...hosts].slice(0, 40);
  return out;
}
