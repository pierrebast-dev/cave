import { useEffect, useMemo, useRef, useState } from "react";
import { Loader2, MapPin, RefreshCcw, X } from "lucide-react";
import * as maplibregl from "maplibre-gl";
import type { Map as MapLibreMap } from "maplibre-gl";
import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import type { FeatureCollection } from "geojson";
import "maplibre-gl/dist/maplibre-gl.css";

import { api } from "../api/client";
import { basemapLayerId, baseStyleUrl, defaultBasemap, getBasemapOptions, type Basemap } from "../lib/basemaps";
import { useProjectStore } from "../stores/projectStore";
import { useGraphStore } from "../stores/graphStore";
import { APP_THEME } from "../lib/graphTheme";
import type { MapCluster, MapPoint, MapRoute } from "../types/map";

const POINT_SOURCE_ID = "ogi-points";
const CLUSTER_SOURCE_ID = "ogi-clusters";
const ROUTE_SOURCE_ID = "ogi-routes";
const ADD_LOCATION_CURSOR =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='60' height='60' viewBox='0 0 60 60'%3E%3Cpath fill='%23ff0000' d='M29.603361,0 V29.603361 H0 v0.793233 h29.603361 v29.603362 h0.793233 V30.396594 H59.999956 V29.603361 H30.396594 V0 Z'/%3E%3C/svg%3E\") 30 30, crosshair";

// maplibre-gl 6 can't find its worker inside a bundle, so Vite emits it and we pass the URL.
maplibregl.setWorkerUrl(maplibreWorkerUrl);

const BASEMAP_OPTIONS = getBasemapOptions();

/** Map palette (docs/STEP4-SPEC.md §3 › Map): white markers, grey clusters, colour only for selection. */
const MARKER = "#F5F5F7";
const MARKER_STROKE = "#0A0A0B";
const SELECTED = "#8AB4F8";
const CLUSTER_FILL = "#636366";
const ROUTE = "#8E8E93";

/** Raster basemaps sit on top of the vector style's layers but under the data layers. */
function addRasterBasemaps(map: MapLibreMap, visible: Basemap): void {
  for (const option of BASEMAP_OPTIONS) {
    if (option.kind !== "raster") continue;
    const id = basemapLayerId(option.id);
    if (!map.getSource(id)) map.addSource(id, option.source);
    if (!map.getLayer(id)) {
      // Added on load, before the data layers, so it always stays under them.
      map.addLayer({ id, type: "raster", source: id, layout: { visibility: option.id === visible ? "visible" : "none" } });
    }
  }
}

function showBasemap(map: MapLibreMap, basemap: Basemap): void {
  BASEMAP_OPTIONS.forEach((option) => {
    if (option.kind !== "raster") return;
    const layerId = basemapLayerId(option.id);
    if (map.getLayer(layerId)) {
      map.setLayoutProperty(layerId, "visibility", option.id === basemap ? "visible" : "none");
    }
  });
}

interface PendingLocationDraft {
  lat: number;
  lon: number;
}

interface CursorCoordinates {
  lat: number;
  lon: number;
}

export function MapView() {
  const { currentProject } = useProjectStore();
  const { selectedNodeId, selectedEdgeId, selectNode, selectEdge, addEntity } = useGraphStore();
  const [points, setPoints] = useState<MapPoint[]>([]);
  const [clusters, setClusters] = useState<MapCluster[]>([]);
  const [routes, setRoutes] = useState<MapRoute[]>([]);
  const [zoom, setZoom] = useState(2);
  const [cluster, setCluster] = useState(true);
  // The basemap follows the theme until the user picks one.
  const resolvedTheme = APP_THEME;
  const [chosenBasemap, setChosenBasemap] = useState<Basemap | null>(null);
  const basemap = chosenBasemap ?? defaultBasemap(BASEMAP_OPTIONS, resolvedTheme);
  const [showPoints, setShowPoints] = useState(true);
  const [showRoutes, setShowRoutes] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [addLocationMode, setAddLocationMode] = useState(false);
  const [mapReady, setMapReady] = useState(false);
  const [pendingLocation, setPendingLocation] = useState<PendingLocationDraft | null>(null);
  const [draftLabel, setDraftLabel] = useState("");
  const [draftNotes, setDraftNotes] = useState("");
  const [savingLocation, setSavingLocation] = useState(false);
  const [cursorCoordinates, setCursorCoordinates] = useState<CursorCoordinates | null>(null);

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const basemapRef = useRef(basemap);
  const fitKeyRef = useRef<string>("");
  const addLocationModeRef = useRef(addLocationMode);

  const projectId = currentProject?.id ?? null;

  const center = useMemo(() => {
    if (points.length === 0) return { lon: 8.5417, lat: 47.3769 };
    const lon = points.reduce((sum, p) => sum + p.lon, 0) / points.length;
    const lat = points.reduce((sum, p) => sum + p.lat, 0) / points.length;
    return { lon, lat };
  }, [points]);

  const syncCursor = () => {
    const map = mapRef.current;
    if (!map) return;
    map.getCanvas().style.cursor = addLocationModeRef.current ? ADD_LOCATION_CURSOR : "";
  };

  const refresh = async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const [pointsResp, routesResp] = await Promise.all([
        api.map.points(projectId, zoom, true),
        api.map.routes(projectId),
      ]);
      setPoints(pointsResp.points ?? []);
      setClusters(pointsResp.clusters ?? []);
      setRoutes(routesResp.routes ?? []);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, zoom]);

  useEffect(() => {
    setAddLocationMode(false);
    setPendingLocation(null);
    setDraftLabel("");
    setDraftNotes("");
  }, [projectId]);

  useEffect(() => {
    addLocationModeRef.current = addLocationMode;
    syncCursor();
  }, [addLocationMode]);

  useEffect(() => {
    if (!mapContainerRef.current || mapRef.current) return;

    const map = new maplibregl.Map({
      container: mapContainerRef.current,
      style: baseStyleUrl(BASEMAP_OPTIONS),
      center: [8.5417, 47.3769],
      zoom: 2,
      attributionControl: { compact: true },
    });

    map.addControl(new maplibregl.NavigationControl({ showCompass: true }), "top-right");

    map.on("load", () => {
      addRasterBasemaps(map, basemapRef.current);
      map.addSource(ROUTE_SOURCE_ID, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "ogi-routes-layer",
        type: "line",
        source: ROUTE_SOURCE_ID,
        paint: {
          "line-color": ["case", ["boolean", ["get", "selected"], false], SELECTED, ROUTE],
          "line-width": ["case", ["boolean", ["get", "selected"], false], 3, 1.5],
          "line-opacity": 0.8,
        },
      });

      map.addSource(POINT_SOURCE_ID, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "ogi-points-layer",
        type: "circle",
        source: POINT_SOURCE_ID,
        paint: {
          "circle-color": MARKER,
          "circle-radius": ["case", ["boolean", ["get", "selected"], false], 7, 5],
          "circle-stroke-color": ["case", ["boolean", ["get", "selected"], false], SELECTED, MARKER_STROKE],
          "circle-stroke-width": ["case", ["boolean", ["get", "selected"], false], 3, 1.5],
        },
      });

      map.addSource(CLUSTER_SOURCE_ID, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "ogi-clusters-layer",
        type: "circle",
        source: CLUSTER_SOURCE_ID,
        paint: {
          "circle-color": CLUSTER_FILL,
          "circle-radius": ["interpolate", ["linear"], ["get", "count"], 2, 12, 20, 22],
          "circle-opacity": 0.92,
          "circle-stroke-color": "rgba(245, 245, 247, 0.35)",
          "circle-stroke-width": 1,
        },
      });
      map.addLayer({
        id: "ogi-clusters-count",
        type: "symbol",
        source: CLUSTER_SOURCE_ID,
        layout: {
          "text-field": ["to-string", ["get", "count"]],
          "text-size": 11,
          "text-font": ["Open Sans Bold"],
          "text-allow-overlap": true,
        },
        paint: { "text-color": MARKER },
      });

      map.on("click", "ogi-points-layer", (event) => {
        const feature = event.features?.[0];
        const id = feature?.properties?.entity_id as string | undefined;
        if (id) selectNode(id);
      });

      map.on("click", "ogi-routes-layer", (event) => {
        const feature = event.features?.[0];
        const id = feature?.properties?.edge_id as string | undefined;
        if (id) selectEdge(id);
      });

      map.on("click", "ogi-clusters-layer", (event) => {
        const feature = event.features?.[0];
        const coordinates = feature?.geometry && "coordinates" in feature.geometry ? feature.geometry.coordinates : null;
        if (Array.isArray(coordinates) && coordinates.length >= 2) {
          const nextZoom = Math.max(1, Math.min(20, Math.round(map.getZoom()) + 1));
          map.easeTo({
            center: [Number(coordinates[0]), Number(coordinates[1])],
            zoom: nextZoom,
            duration: 300,
          });
          setZoom(nextZoom);
          return;
        }

        const firstId = feature?.properties?.first_entity_id as string | undefined;
        if (firstId) selectNode(firstId);
      });

      map.on("click", (event) => {
        if (!addLocationModeRef.current) return;
        const hitFeatures = map.queryRenderedFeatures(event.point, {
          layers: ["ogi-points-layer", "ogi-routes-layer", "ogi-clusters-layer"],
        });
        if (hitFeatures.length > 0) return;
        setPendingLocation({
          lat: Number(event.lngLat.lat.toFixed(6)),
          lon: Number(event.lngLat.lng.toFixed(6)),
        });
        setDraftLabel("");
        setDraftNotes("");
        setAddLocationMode(false);
      });

      map.on("mousemove", (event) => {
        setCursorCoordinates({
          lat: Number(event.lngLat.lat.toFixed(6)),
          lon: Number(event.lngLat.lng.toFixed(6)),
        });
      });

      map.on("mouseout", () => {
        setCursorCoordinates(null);
      });

      map.on("mouseenter", "ogi-points-layer", () => {
        if (!addLocationModeRef.current) {
          map.getCanvas().style.cursor = "pointer";
        }
      });
      map.on("mouseleave", "ogi-points-layer", () => {
        syncCursor();
      });
      map.on("mouseenter", "ogi-routes-layer", () => {
        if (!addLocationModeRef.current) {
          map.getCanvas().style.cursor = "pointer";
        }
      });
      map.on("mouseleave", "ogi-routes-layer", () => {
        syncCursor();
      });
      map.on("mouseenter", "ogi-clusters-layer", () => {
        if (!addLocationModeRef.current) {
          map.getCanvas().style.cursor = "pointer";
        }
      });
      map.on("mouseleave", "ogi-clusters-layer", () => {
        syncCursor();
      });

      // The project's points can arrive before the style has loaded; this re-runs the
      // effects that fill the sources and set layer visibility.
      setMapReady(true);
    });

    map.on("zoomend", () => {
      setZoom(Math.max(1, Math.min(20, Math.round(map.getZoom()))));
    });

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
      setMapReady(false);
    };
  }, [selectEdge, selectNode]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    const pointFeatures = points.map((point) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [point.lon, point.lat] },
      properties: {
        entity_id: point.entity_id,
        label: point.label,
        selected: selectedNodeId === point.entity_id,
      },
    }));

    const clusterFeatures = clusters.map((item) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [item.lon, item.lat] },
      properties: {
        cluster_id: item.cluster_id,
        count: item.count,
        first_entity_id: item.entity_ids[0] ?? null,
      },
    }));

    const routeFeatures = routes.map((route) => ({
      type: "Feature",
      geometry: {
        type: "LineString",
        coordinates: [
          [route.source_lon, route.source_lat],
          [route.target_lon, route.target_lat],
        ],
      },
      properties: {
        edge_id: route.edge_id,
        selected: selectedEdgeId === route.edge_id,
      },
    }));

    const pointSource = map.getSource(POINT_SOURCE_ID) as maplibregl.GeoJSONSource | undefined;
    const clusterSource = map.getSource(CLUSTER_SOURCE_ID) as maplibregl.GeoJSONSource | undefined;
    const routeSource = map.getSource(ROUTE_SOURCE_ID) as maplibregl.GeoJSONSource | undefined;

    pointSource?.setData({ type: "FeatureCollection", features: pointFeatures } as FeatureCollection);
    clusterSource?.setData({ type: "FeatureCollection", features: cluster ? clusterFeatures : [] } as FeatureCollection);
    routeSource?.setData({ type: "FeatureCollection", features: routeFeatures } as FeatureCollection);
  }, [points, clusters, routes, selectedNodeId, selectedEdgeId, cluster, mapReady]);

  useEffect(() => {
    basemapRef.current = basemap;
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const setVis = (layerId: string, visible: boolean) => {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, "visibility", visible ? "visible" : "none");
      }
    };

    showBasemap(map, basemap);
    setVis("ogi-points-layer", showPoints);
    setVis("ogi-routes-layer", showRoutes);
    setVis("ogi-clusters-layer", cluster);
    setVis("ogi-clusters-count", cluster);
  }, [basemap, showPoints, showRoutes, cluster, mapReady]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    const key = JSON.stringify(points.map((p) => [p.entity_id, p.lat, p.lon]));
    if (key === fitKeyRef.current) return;
    fitKeyRef.current = key;

    if (points.length > 0) {
      const bounds = new maplibregl.LngLatBounds();
      for (const p of points) bounds.extend([p.lon, p.lat]);
      map.fitBounds(bounds, { padding: 50, duration: 400, maxZoom: 8 });
    } else {
      map.flyTo({ center: [center.lon, center.lat], zoom: 2, duration: 300 });
    }
  }, [points, center, mapReady]);

  if (!projectId) {
    return <div className="h-full p-3 text-xs text-text-muted">Select a project to view map.</div>;
  }

  const closeLocationDraft = () => {
    setPendingLocation(null);
    setDraftLabel("");
    setDraftNotes("");
  };

  const handleCreateLocation = async () => {
    if (!projectId || !pendingLocation) return;
    const fallbackLabel = `Pinned location (${pendingLocation.lat.toFixed(4)}, ${pendingLocation.lon.toFixed(4)})`;
    setSavingLocation(true);
    try {
      const created = await api.entities.create(projectId, {
        type: "Location",
        value: draftLabel.trim() || fallbackLabel,
        notes: draftNotes.trim(),
        properties: {
          lat: pendingLocation.lat,
          lon: pendingLocation.lon,
          location_label: draftLabel.trim() || fallbackLabel,
          geo_confidence: 1.0,
        },
      });
      addEntity(projectId, created);
      selectNode(created.id);
      closeLocationDraft();
      await refresh();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSavingLocation(false);
    }
  };

  const dockButton =
    "inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-xs text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-50";
  const dockCheck = "flex h-7 items-center gap-1.5 rounded-md px-2 text-xs text-muted-foreground hover:text-foreground";

  return (
    <div className="relative h-full w-full bg-background">
      {error && (
        <div className="absolute left-1/2 top-3 z-20 -translate-x-1/2 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-1 text-[11px] text-destructive">
          {error}
        </div>
      )}

      {loading && (
        <div className="surface-float absolute bottom-20 left-1/2 z-10 flex -translate-x-1/2 items-center rounded-md px-2 py-1 text-xs text-muted-foreground">
          <Loader2 size={13} className="mr-2 animate-spin" />
          Loading map data…
        </div>
      )}

      {/* Floating map dock (former top toolbar). */}
      <div
        role="toolbar"
        aria-label="Map tools"
        className="surface-float absolute bottom-4 left-1/2 z-20 flex -translate-x-1/2 items-center gap-1 rounded-xl px-2 py-1.5"
      >
        <span className="whitespace-nowrap px-1.5 font-mono text-[11px] tabular-nums text-muted-foreground" title="Points · routes · clusters">
          {points.length} pts · {routes.length} routes · {clusters.length} clusters
        </span>
        <div className="mx-1 h-4 w-px bg-border" />
        <select
          value={basemap}
          onChange={(e) => setChosenBasemap(e.target.value as Basemap)}
          className="h-7 rounded-md border border-border bg-transparent px-1.5 text-xs text-foreground focus:outline-none"
          aria-label="Basemap"
          title="Basemap"
        >
          {BASEMAP_OPTIONS.map((option) => (
            <option key={option.id} value={option.id} className="bg-popover text-foreground">
              {option.label}
            </option>
          ))}
        </select>
        <div className="mx-1 h-4 w-px bg-border" />
        <label className={dockCheck}>
          <input type="checkbox" checked={cluster} onChange={(e) => setCluster(e.target.checked)} className="accent-foreground" />
          Clusters
        </label>
        <input
          type="range"
          min={1}
          max={20}
          value={zoom}
          onChange={(e) => {
            const nextZoom = Number(e.target.value);
            setZoom(nextZoom);
            mapRef.current?.easeTo({ zoom: nextZoom, duration: 250 });
          }}
          disabled={!cluster}
          title="Cluster detail level"
          aria-label="Cluster detail level"
          className="w-20 accent-foreground"
        />
        <span className="w-5 text-right font-mono text-[11px] tabular-nums text-muted-foreground">{zoom}</span>
        <label className={dockCheck}>
          <input type="checkbox" checked={showPoints} onChange={(e) => setShowPoints(e.target.checked)} className="accent-foreground" />
          Points
        </label>
        <label className={dockCheck}>
          <input type="checkbox" checked={showRoutes} onChange={(e) => setShowRoutes(e.target.checked)} className="accent-foreground" />
          Routes
        </label>
        <div className="mx-1 h-4 w-px bg-border" />
        <button
          onClick={() => {
            setAddLocationMode((current) => !current);
            closeLocationDraft();
          }}
          aria-pressed={addLocationMode}
          className={`${dockButton} ${addLocationMode ? "bg-accent text-foreground" : ""}`}
          title={addLocationMode ? "Cancel add location mode" : "Add location from map"}
        >
          <MapPin size={13} />
          {addLocationMode ? "Click map…" : "Add"}
        </button>
        <button onClick={refresh} disabled={loading} className={dockButton} title="Refresh map data" aria-label="Refresh map data">
          <RefreshCcw size={13} className={loading ? "animate-spin" : ""} />
        </button>
      </div>

      <div className="relative h-full w-full">
          {pendingLocation && (
            <div className="surface-float absolute bottom-20 left-3 z-30 w-80 rounded-lg p-3">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <MapPin size={14} className="text-muted-foreground" />
                  <h3 className="text-sm font-semibold text-text">Create Location</h3>
                </div>
                <button onClick={closeLocationDraft} className="text-text-muted hover:text-text">
                  <X size={14} />
                </button>
              </div>
              <p className="mb-3 text-xs text-text-muted">
                Lat {pendingLocation.lat.toFixed(6)}, Lon {pendingLocation.lon.toFixed(6)}
              </p>
              <div className="space-y-3">
                <div>
                  <label className="mb-1 block text-xs text-text-muted">Label</label>
                  <input
                    type="text"
                    value={draftLabel}
                    onChange={(event) => setDraftLabel(event.target.value)}
                    placeholder="Pinned location"
                    className="w-full rounded border border-border bg-bg px-3 py-2 text-sm text-text focus:outline-none focus:border-action"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-text-muted">Notes</label>
                  <textarea
                    value={draftNotes}
                    onChange={(event) => setDraftNotes(event.target.value)}
                    rows={3}
                    placeholder="Optional notes"
                    className="w-full rounded border border-border bg-bg px-3 py-2 text-sm text-text focus:outline-none focus:border-action"
                  />
                </div>
                <div className="flex items-center justify-end gap-2">
                  <button
                    onClick={closeLocationDraft}
                    className="rounded border border-border px-3 py-1.5 text-sm text-text-muted hover:bg-surface-hover hover:text-text"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={handleCreateLocation}
                    disabled={savingLocation}
                    className="rounded bg-action px-3 py-1.5 text-sm text-bg hover:bg-action-hover disabled:opacity-60"
                  >
                    {savingLocation ? "Creating..." : "Create"}
                  </button>
                </div>
              </div>
            </div>
          )}

          {cursorCoordinates && (
            <div className="surface-float pointer-events-none absolute left-3 top-3 z-[9] rounded-md px-2 py-1 font-mono text-[11px] text-muted-foreground">
              Lat {cursorCoordinates.lat.toFixed(6)}, Lon {cursorCoordinates.lon.toFixed(6)}
            </div>
          )}

          <div ref={mapContainerRef} className="cave-map h-full w-full" />
      </div>
    </div>
  );
}
