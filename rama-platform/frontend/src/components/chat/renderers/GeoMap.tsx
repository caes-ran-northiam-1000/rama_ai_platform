import { useEffect, useRef } from 'react'
import * as maplibregl from 'maplibre-gl'
import { useWebglLease } from '../../../artifacts/runtime/useWebglLease'
import 'maplibre-gl/dist/maplibre-gl.css'

interface GeoSpec {
  center?: [number, number]
  zoom?: number
  geojson?: { type: string; features?: unknown[] } | unknown
  marker?: [number, number]
}

// Set VITE_MAP_STYLE_URL to a production tile provider. The demo style below
// is for development only.
const MAP_STYLE: string =
  (import.meta.env.VITE_MAP_STYLE_URL as string | undefined) || 'https://demotiles.maplibre.org/style.json'

export default function GeoMap({ spec }: { spec: GeoSpec }) {
  const ref = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const markerRef = useRef<maplibregl.Marker | null>(null)
  const lease = useWebglLease('geomap')

  // Create the map when the slot is held; rebuild after an eviction.
  useEffect(() => {
    if (lease.evicted || !ref.current) return
    const [lng, lat] = spec.center ?? [0, 20]
    const map = new maplibregl.Map({
      container: ref.current,
      style: MAP_STYLE,
      center: [lng, lat],
      zoom: spec.zoom ?? 3,
    })
    map.addControl(new maplibregl.NavigationControl())
    mapRef.current = map
    const unregister = lease.registerDestroy(() => {
      markerRef.current?.remove()
      markerRef.current = null
      map.remove()
      mapRef.current = null
    })
    return () => {
      unregister()
      markerRef.current?.remove()
      markerRef.current = null
      map.remove()
      mapRef.current = null
    }
    // Only the slot lifecycle recreates the map; data updates go through the effect below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lease.evicted])

  // Apply geojson and marker updates to the live map.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const apply = () => {
      if (spec.geojson) {
        const data = spec.geojson as GeoJSON.GeoJSON
        const source = map.getSource('artifact') as maplibregl.GeoJSONSource | undefined
        if (source) {
          source.setData(data)
        } else {
          map.addSource('artifact', { type: 'geojson', data })
          map.addLayer({ id: 'artifact-fill', type: 'fill', source: 'artifact', paint: { 'fill-color': '#6366f1', 'fill-opacity': 0.4 } })
          map.addLayer({ id: 'artifact-line', type: 'line', source: 'artifact', paint: { 'line-color': '#6366f1', 'line-width': 2 } })
        }
      }
      markerRef.current?.remove()
      markerRef.current = null
      if (spec.marker) {
        markerRef.current = new maplibregl.Marker().setLngLat(spec.marker).addTo(map)
      }
    }
    if (map.isStyleLoaded()) apply()
    else map.once('load', apply)
  }, [spec.geojson, spec.marker, lease.evicted])

  if (lease.evicted) {
    return <div data-webgl="geomap" style={{ width: '100%', height: 420, display: 'grid', placeItems: 'center', color: '#94a3b8', fontSize: 12 }}>Map paused — scroll into view to resume</div>
  }
  return <div ref={ref} data-webgl="geomap" style={{ width: '100%', height: 420, borderRadius: 8 }} />
}
