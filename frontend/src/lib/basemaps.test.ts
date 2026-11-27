import { describe, expect, it } from "vitest";

import { baseStyleUrl, DARK_MATTER_STYLE_URL, defaultBasemap, getBasemapOptions } from "./basemaps";

describe("getBasemapOptions", () => {
  it("opens on the keyless CARTO Dark Matter vector style", () => {
    const options = getBasemapOptions();

    expect(options[0]).toMatchObject({ id: "darkMatter", kind: "style", styleUrl: DARK_MATTER_STYLE_URL });
    expect(DARK_MATTER_STYLE_URL).toBe("https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json");
    expect(baseStyleUrl(options)).toBe(DARK_MATTER_STYLE_URL);
  });

  it("never sends an API key to any provider", () => {
    const tiles = getBasemapOptions().flatMap((option) => (option.kind === "raster" ? (option.source.tiles ?? []) : []));

    expect(tiles.length).toBeGreaterThan(0);
    tiles.forEach((url) => expect(url).not.toMatch(/[?&]key=/));
  });

  it("keeps an attribution on every raster basemap", () => {
    for (const option of getBasemapOptions()) {
      if (option.kind === "raster") expect(option.source.attribution).toBeTruthy();
    }
  });

  it("opens on a basemap that matches the theme", () => {
    const options = getBasemapOptions();

    expect(defaultBasemap(options, "dark")).toBe("darkMatter");
    expect(defaultBasemap(options, "light")).toBe("light");
  });
});
