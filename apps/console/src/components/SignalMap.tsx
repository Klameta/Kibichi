import * as maplibregl from "maplibre-gl";
import { Protocol } from "pmtiles";
import { useEffect, useRef, useState } from "react";
import type { Feature, Polygon } from "geojson";

export interface MapPosition {
  latitude: number;
  longitude: number;
}

export interface SignalMapPin {
  label: string;
  position?: MapPosition;
}

export interface CellSector {
  cellId: string;
  position?: MapPosition;
  azimuth?: number;
  beamwidth?: number;
  radiusMeters?: number;
}

export interface SignalCluster {
  cluster_id: string;
  incident_type: string;
  count: number;
  low_trust_count: number;
  centroid: MapPosition;
}

interface SignalMapProps {
  labels: {
    mapUnavailable: string;
  };
  statedPlace: SignalMapPin;
  cellSector: CellSector;
  devicePosition: SignalMapPin;
}

interface ClusterMapProps {
  clusters: SignalCluster[];
  labels: {
    map: string;
    mapUnavailable: string;
  };
}

const EARTH_RADIUS_METERS = 6_371_008.8;
const pmtilesProtocol = new Protocol();
let protocolRegistered = false;

function installProtocol() {
  if (protocolRegistered) return;
  maplibregl.addProtocol("pmtiles", pmtilesProtocol.tile);
  protocolRegistered = true;
}

function destination(origin: MapPosition, bearing: number, distance: number): MapPosition {
  const angularDistance = distance / EARTH_RADIUS_METERS;
  const bearingRadians = (bearing * Math.PI) / 180;
  const latitude = (origin.latitude * Math.PI) / 180;
  const longitude = (origin.longitude * Math.PI) / 180;
  const targetLatitude = Math.asin(
    Math.sin(latitude) * Math.cos(angularDistance) +
      Math.cos(latitude) * Math.sin(angularDistance) * Math.cos(bearingRadians),
  );
  const targetLongitude =
    longitude +
    Math.atan2(
      Math.sin(bearingRadians) * Math.sin(angularDistance) * Math.cos(latitude),
      Math.cos(angularDistance) - Math.sin(latitude) * Math.sin(targetLatitude),
    );
  return {
    latitude: (targetLatitude * 180) / Math.PI,
    longitude: (((targetLongitude * 180) / Math.PI + 540) % 360) - 180,
  };
}

function sectorPolygon(sector: CellSector): Feature<Polygon> | undefined {
  const { position, azimuth, beamwidth, radiusMeters } = sector;
  if (
    !position ||
    azimuth === undefined ||
    beamwidth === undefined ||
    radiusMeters === undefined ||
    !Number.isFinite(azimuth) ||
    !Number.isFinite(beamwidth) ||
    !Number.isFinite(radiusMeters) ||
    beamwidth <= 0 ||
    radiusMeters <= 0
  ) {
    return undefined;
  }
  const points: [number, number][] = [[position.longitude, position.latitude]];
  const segments = 24;
  for (let index = 0; index <= segments; index += 1) {
    const bearing = azimuth - beamwidth / 2 + (beamwidth * index) / segments;
    const edge = destination(position, bearing, radiusMeters);
    points.push([edge.longitude, edge.latitude]);
  }
  points.push([position.longitude, position.latitude]);
  return {
    type: "Feature",
    properties: {},
    geometry: { type: "Polygon", coordinates: [points] },
  };
}

function pinElement(label: string, type: "place" | "cell" | "device"): HTMLDivElement {
  const element = document.createElement("div");
  element.className = `signal-map__pin signal-map__pin--${type}`;
  element.textContent = label;
  element.setAttribute("aria-hidden", "true");
  return element;
}

function basemapStyle(tileUrl: string): maplibregl.StyleSpecification {
  return {
    version: 8,
    sources: {
      local: {
        type: "vector",
        url: `pmtiles://${tileUrl}`,
        attribution: "© OpenStreetMap contributors",
      },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": "#0c1929" } },
      {
        id: "landcover",
        type: "fill",
        source: "local",
        "source-layer": "landcover",
        paint: { "fill-color": "#152638", "fill-opacity": 0.7 },
      },
      {
        id: "water",
        type: "fill",
        source: "local",
        "source-layer": "water",
        paint: { "fill-color": "#102d43" },
      },
      {
        id: "buildings",
        type: "fill",
        source: "local",
        "source-layer": "building",
        paint: { "fill-color": "#223448", "fill-opacity": 0.72 },
      },
      {
        id: "roads",
        type: "line",
        source: "local",
        "source-layer": "transportation",
        paint: { "line-color": "#40536a", "line-width": ["interpolate", ["linear"], ["zoom"], 10, 0.4, 16, 3] },
      },
      {
        id: "place-labels",
        type: "symbol",
        source: "local",
        "source-layer": "place",
        layout: {
          "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]],
          "text-size": 11,
        },
        paint: { "text-color": "#b6c8dc", "text-halo-color": "#0c1929", "text-halo-width": 1 },
      },
    ],
  };
}

function mapCenter(positions: Array<MapPosition | undefined>): [number, number] {
  const valid = positions.filter((position): position is MapPosition => Boolean(position));
  if (!valid.length) return [23.3219, 42.6977];
  return [
    valid.reduce((sum, position) => sum + position.longitude, 0) / valid.length,
    valid.reduce((sum, position) => sum + position.latitude, 0) / valid.length,
  ];
}

export function SignalMap({
  labels,
  statedPlace,
  cellSector,
  devicePosition,
}: SignalMapProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    let map: maplibregl.Map;
    const markers: maplibregl.Marker[] = [];
    try {
      installProtocol();
      const tileUrl = new URL(
        import.meta.env.VITE_PMTILES_URL ?? "/tiles/sofia.pmtiles",
        window.location.origin,
      ).toString();
      map = new maplibregl.Map({
        container,
        style: basemapStyle(tileUrl),
        center: mapCenter([
          statedPlace.position,
          cellSector.position,
          devicePosition.position,
        ]),
        zoom: 12,
        attributionControl: { compact: true },
        cooperativeGestures: true,
      });
    } catch {
      setUnavailable(true);
      return;
    }

    setUnavailable(false);
    map.on("error", () => setUnavailable(true));
    const locations = [
      { pin: statedPlace, type: "place" as const },
      { pin: { label: cellSector.cellId, position: cellSector.position }, type: "cell" as const },
      { pin: devicePosition, type: "device" as const },
    ];
    const bounds = new maplibregl.LngLatBounds();
    for (const { pin, type } of locations) {
      if (!pin.position) continue;
      const marker = new maplibregl.Marker({ element: pinElement(pin.label, type) })
        .setLngLat([pin.position.longitude, pin.position.latitude])
        .addTo(map);
      markers.push(marker);
      bounds.extend([pin.position.longitude, pin.position.latitude]);
    }

    map.on("load", () => {
      const polygon = sectorPolygon(cellSector);
      if (polygon) {
        map.addSource("cell-sector-wedge", { type: "geojson", data: polygon });
        map.addLayer({
          id: "cell-sector-wedge-fill",
          type: "fill",
          source: "cell-sector-wedge",
          paint: { "fill-color": "#ad5b12", "fill-opacity": 0.2 },
        });
        map.addLayer({
          id: "cell-sector-wedge-outline",
          type: "line",
          source: "cell-sector-wedge",
          paint: { "line-color": "#ad5b12", "line-width": 2 },
        });
      }
      if (!bounds.isEmpty()) {
        map.fitBounds(bounds, { padding: 48, maxZoom: 15, duration: 0 });
      }
    });

    return () => {
      for (const marker of markers) marker.remove();
      map.remove();
    };
  }, [cellSector, devicePosition, statedPlace]);

  return (
    <div className="signal-map">
      <div aria-hidden="true" className="signal-map__canvas" ref={containerRef} />
      {unavailable && <p className="signal-map__fallback">{labels.mapUnavailable}</p>}
    </div>
  );
}

export function ClusterMap({ clusters, labels }: ClusterMapProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    let map: maplibregl.Map;
    const markers: maplibregl.Marker[] = [];
    try {
      installProtocol();
      const tileUrl = new URL(
        import.meta.env.VITE_PMTILES_URL ?? "/tiles/sofia.pmtiles",
        window.location.origin,
      ).toString();
      map = new maplibregl.Map({
        container,
        style: basemapStyle(tileUrl),
        center: mapCenter(clusters.map((cluster) => cluster.centroid)),
        zoom: 10,
        attributionControl: { compact: true },
        cooperativeGestures: true,
      });
    } catch {
      setUnavailable(true);
      return;
    }

    setUnavailable(false);
    map.on("error", () => setUnavailable(true));
    const bounds = new maplibregl.LngLatBounds();
    for (const cluster of clusters) {
      const label = `${cluster.incident_type} · ${cluster.count} · ${cluster.low_trust_count} low-trust`;
      const marker = new maplibregl.Marker({
        element: pinElement(label, "cell"),
        color: cluster.low_trust_count ? "#9b3d27" : "#255b42",
      })
        .setLngLat([cluster.centroid.longitude, cluster.centroid.latitude])
        .addTo(map);
      markers.push(marker);
      bounds.extend([cluster.centroid.longitude, cluster.centroid.latitude]);
    }
    map.on("load", () => {
      if (!bounds.isEmpty()) map.fitBounds(bounds, { padding: 48, maxZoom: 14, duration: 0 });
    });

    return () => {
      for (const marker of markers) marker.remove();
      map.remove();
    };
  }, [clusters]);

  return (
    <div aria-label={labels.map} className="signal-map" role="img">
      <div aria-hidden="true" className="signal-map__canvas" ref={containerRef} />
      {unavailable && <p className="signal-map__fallback">{labels.mapUnavailable}</p>}
    </div>
  );
}
