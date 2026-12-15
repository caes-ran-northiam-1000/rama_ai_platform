import DOMPurify from "dompurify";

export interface SanitizeOptions {
  /**
   * Keep <style> blocks. Only safe when the output renders inside a sandboxed
   * iframe with a Content Security Policy, as the HTML viewer does.
   */
  keepStyles?: boolean;
}

let hooksInstalled = false;

function installHooks(): void {
  if (hooksInstalled) return;
  hooksInstalled = true;

  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    // Links open in a new tab without access to the opener
    if (node instanceof HTMLAnchorElement) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    }
    // Remote images would send requests from the reader's browser. Only data URIs stay.
    if (node instanceof HTMLImageElement) {
      const src = node.getAttribute("src") ?? "";
      if (!src.startsWith("data:")) {
        node.removeAttribute("src");
        node.removeAttribute("srcset");
        node.setAttribute("alt", node.alt || "[image blocked]");
      }
    }
  });
}

/** Removes scripts, event handlers, forms, and remote resources. */
export function sanitizeHtml(html: string, options: SanitizeOptions = {}): string {
  installHooks();
  const forbidTags = ["script", "iframe", "frame", "frameset", "form", "object", "embed", "meta", "link", "base"];
  if (!options.keepStyles) forbidTags.push("style");

  return DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    // The html profile omits <style>, so it must be added back explicitly when kept
    ADD_TAGS: options.keepStyles ? ["style"] : [],
    // A <style> in <head> is outside <body>. Keep the whole document so it survives.
    WHOLE_DOCUMENT: Boolean(options.keepStyles),
    FORBID_TAGS: forbidTags,
  });
}
