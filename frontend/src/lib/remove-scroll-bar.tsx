import { useEffect } from "react";

// Replaces react-remove-scroll-bar (see the alias in vite.config.ts). The original hides the page scrollbar by adding a <style> element
// from script, which the page's CSP blocks (style-src falls back to 'self', no 'unsafe-inline'). This one only marks the body, in the
// same way, and src/styles/index.css does the hiding. The rest of react-remove-scroll (blocking wheel and touch scrolling outside the
// open dialog, menu or list) is untouched.
export { fullWidthClassName, noScrollbarsClassName, removedBarSizeVariable, zeroRightClassName } from "react-remove-scroll-bar/constants";

export const lockAttribute = "data-scroll-locked";

const openLocks = (): number => {
  const count = Number.parseInt(document.body.getAttribute(lockAttribute) ?? "0", 10);
  return Number.isFinite(count) ? count : 0;
};

/** Locks page scrolling while mounted. Several can be open at once (a list inside a dialog). */
export function RemoveScrollBar(): null {
  useEffect(() => {
    document.body.setAttribute(lockAttribute, String(openLocks() + 1));
    return () => {
      const left = openLocks() - 1;
      if (left <= 0) document.body.removeAttribute(lockAttribute);
      else document.body.setAttribute(lockAttribute, String(left));
    };
  }, []);
  return null;
}
