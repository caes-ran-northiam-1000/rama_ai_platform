import type { PreviewCategory, PreviewHandler } from "../types/handler";

const VALID_CATEGORIES: ReadonlySet<PreviewCategory> = new Set<PreviewCategory>([
  "document",
  "audio",
  "video",
  "image",
  "archive",
  "data",
  "model3d",
  "text",
]);

/**
 * Throws a descriptive error if a handler is malformed.
 * Runs once per handler when the registry is created, so mistakes surface
 * immediately instead of as confusing detection misses later.
 */
export function validatePlugin(plugin: PreviewHandler): void {
  const label = `Preview handler "${String(plugin.id ?? "(no id)")}"`;

  if (typeof plugin.id !== "string" || plugin.id.trim() === "") {
    throw new Error(`${label}: id must be a non-empty string`);
  }
  if (typeof plugin.label !== "string" || plugin.label.trim() === "") {
    throw new Error(`${label}: label must be a non-empty string`);
  }
  if (!VALID_CATEGORIES.has(plugin.category)) {
    throw new Error(
      `${label}: unknown category "${String(plugin.category)}". ` +
        `Expected one of: ${[...VALID_CATEGORIES].join(", ")}`,
    );
  }
  if (!Array.isArray(plugin.extensions)) {
    throw new Error(`${label}: extensions must be an array`);
  }
  for (const ext of plugin.extensions) {
    if (typeof ext !== "string" || ext !== ext.toLowerCase() || ext.startsWith(".")) {
      throw new Error(
        `${label}: extension "${String(ext)}" must be lowercase and without a leading dot`,
      );
    }
  }
  // A handler needs at least one way to be matched
  const canMatch =
    plugin.extensions.length > 0 ||
    typeof plugin.detect === "function" ||
    (plugin.mimeTypes?.length ?? 0) > 0;
  if (!canMatch) {
    throw new Error(`${label}: needs extensions, mimeTypes, or a detect() function to match files`);
  }
  if (plugin.detect !== undefined && typeof plugin.detect !== "function") {
    throw new Error(`${label}: detect must be a function`);
  }
  if (
    plugin.signatureBytes !== undefined &&
    (!Number.isInteger(plugin.signatureBytes) || plugin.signatureBytes < 1)
  ) {
    throw new Error(`${label}: signatureBytes must be a positive integer`);
  }
  if (plugin.priority !== undefined && !Number.isFinite(plugin.priority)) {
    throw new Error(`${label}: priority must be a finite number`);
  }
  if (typeof plugin.load !== "function") {
    throw new Error(`${label}: load must be a function returning a dynamic import`);
  }
}

/**
 * Combines built-in and plugin handlers into one list.
 *
 * - A plugin with the same `id` as a built-in replaces it. Format mapping in
 *   detect/index.ts is keyed by id, so a replacement keeps the same format links.
 * - Two plugins with the same `id` are a configuration error and throw.
 * - The result is sorted by priority, highest first.
 */
export function mergeHandlers(
  builtins: readonly PreviewHandler[],
  plugins: readonly PreviewHandler[],
): PreviewHandler[] {
  const byId = new Map<string, PreviewHandler>();
  for (const handler of builtins) {
    byId.set(handler.id, handler);
  }

  const seenPlugins = new Set<string>();
  for (const plugin of plugins) {
    validatePlugin(plugin);
    if (seenPlugins.has(plugin.id)) {
      throw new Error(`Duplicate preview plugin id "${plugin.id}"`);
    }
    seenPlugins.add(plugin.id);
    byId.set(plugin.id, plugin);
  }

  return [...byId.values()].sort((a, b) => (b.priority ?? 50) - (a.priority ?? 50));
}
