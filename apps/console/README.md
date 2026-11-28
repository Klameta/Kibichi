# Console map tiles

The signal map reads vector tiles through MapLibre GL JS and the PMTiles protocol.
It makes no requests to a third-party tile or style service. By default it expects
an OpenMapTiles-compatible archive at `/maps/sofia.pmtiles`; place the archive at
`apps/console/public/maps/sofia.pmtiles` before building the console, or set
`VITE_PMTILES_URL` to another same-origin or self-hosted PMTiles URL.

The archive should expose the standard `landcover`, `water`, `building`,
`transportation`, and `place` vector layers. The OpenStreetMap attribution is
displayed by the map. A text list of the stated place, cell sector, device/AML
position, and available distances remains available if tiles cannot load.
