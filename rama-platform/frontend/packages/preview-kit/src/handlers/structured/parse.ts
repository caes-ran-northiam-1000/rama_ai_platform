import { parse as parseYaml } from "yaml";
import { parse as parseToml } from "smol-toml";

export type StructuredFormat = "json" | "yaml" | "toml";

const FORMAT_BY_EXT: Record<string, StructuredFormat> = {
  json: "json",
  yaml: "yaml",
  yml: "yaml",
  toml: "toml",
};

export function formatFor(ext: string): StructuredFormat | null {
  return FORMAT_BY_EXT[ext] ?? null;
}

export function parseStructured(text: string, format: StructuredFormat): unknown {
  if (format === "json") return JSON.parse(text);
  if (format === "yaml") return parseYaml(text);
  return parseToml(text);
}
