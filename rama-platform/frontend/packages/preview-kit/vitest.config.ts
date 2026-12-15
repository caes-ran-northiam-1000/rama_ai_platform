import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["src/**/*.test.{ts,tsx}", "tests/**/*.test.{ts,tsx}"],
    environment: "jsdom",
    globals: false,
    css: { modules: { classNameStrategy: "non-scoped" } },
  },
});
