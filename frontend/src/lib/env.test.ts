import { beforeEach, describe, expect, it, vi } from "vitest";

describe("getEnv", () => {
  beforeEach(() => {
    vi.resetModules();
    delete (window as Window & { __OGI_RUNTIME_CONFIG__?: Record<string, string> }).__OGI_RUNTIME_CONFIG__;
  });

  it("uses runtime config when present", async () => {
    (window as Window & { __OGI_RUNTIME_CONFIG__?: Record<string, string> }).__OGI_RUNTIME_CONFIG__ = {
      VITE_CARTO_API_KEY: "runtime-carto-key",
    };
    const { getEnv } = await import("./env");
    expect(getEnv("VITE_CARTO_API_KEY")).toBe("runtime-carto-key");
  });

  it("returns undefined when key is missing", async () => {
    const { getEnv } = await import("./env");
    expect(getEnv("VITE_CARTO_API_KEY")).toBeUndefined();
  });
});
