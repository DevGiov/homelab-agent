// La mappa di un viaggio. MapLibre pesa: questo modulo si carica solo quando una scheda la mostra (TripCards, `lazy`).
import React, { useEffect, useRef } from 'react';
import { LngLatBounds, Map as MapLibre, Marker, setWorkerUrl } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
// MapLibre 6 ha il worker in un file a parte: Vite lo impacchetta e ne dà l'indirizzo (un `.js`, che nginx serve come tale)
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import type { Trip } from '../../api/trips';
import { stopLabel } from '../../utils/tripCards';

setWorkerUrl(workerUrl);

/** Un colore per tratto, gli stessi della pagina di Horizon. */
const LEG_COLORS = ['#166534', '#1d4ed8', '#b45309', '#7e22ce', '#be123c', '#0e7490'];
/** Oltre questo tempo senza lo sfondo restano le tappe. */
const STYLE_TIMEOUT_MS = 15_000;

const LOCALE = {
  'Map.Title': 'Mappa del viaggio',
  'Marker.Title': 'Tappa sulla mappa',
  'AttributionControl.ToggleAttribution': 'Mostra i crediti della mappa',
  'AttributionControl.MapFeedback': 'Segnala un errore nella mappa',
  'CooperativeGesturesHandler.WindowsHelpText': 'Per ingrandire la mappa tieni premuto Ctrl e usa la rotellina',
  'CooperativeGesturesHandler.MacHelpText': 'Per ingrandire la mappa tieni premuto ⌘ e scorri',
  'CooperativeGesturesHandler.MobileHelpText': 'Usa due dita per muovere la mappa',
};

const PIN = 'flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-slate-900 text-[11px] font-bold text-white shadow-md';

interface TripMapProps {
  trip: Trip;
  /** Il browser non disegna (niente WebGL) o lo sfondo non arriva. */
  onFail: () => void;
}

const TripMap: React.FC<TripMapProps> = ({ trip, onFail }) => {
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const bounds = new LngLatBounds();
    trip.stops.forEach((s) => {
      bounds.extend([s.lon, s.lat]);
      s.line?.forEach((point) => bounds.extend(point));
    });
    // In basso ci sono i crediti dello sfondo, anche su due righe: non devono coprire l'arrivo
    const fit = { padding: { top: 32, left: 32, right: 32, bottom: 60 }, maxZoom: 15 };
    let map: MapLibre;
    try {
      map = new MapLibre({
        container: container.current!,
        style: trip.map_style,
        bounds,
        fitBoundsOptions: fit,
        // Con un dito si scorre la chat
        cooperativeGestures: true,
        locale: LOCALE,
        // I crediti dello sfondo; quelli del viaggio sono nella scheda, e restano anche senza mappa
        attributionControl: { compact: false },
        // Senza bussola non si torna al nord: la mappa non si ruota
        dragRotate: false,
        pitchWithRotate: false,
        touchPitch: false,
      });
    } catch {
      onFail();
      return;
    }
    map.touchZoomRotate.disableRotation();

    let styled = false;
    const late = setTimeout(onFail, STYLE_TIMEOUT_MS);
    // Con lo stile arrivato, un riquadro di sfondo mancante non toglie il percorso
    map.on('error', () => {
      if (!styled) onFail();
    });
    map.on('style.load', () => {
      styled = true;
      clearTimeout(late);
      map.addSource('trip', {
        type: 'geojson',
        data: {
          type: 'FeatureCollection',
          features: trip.stops.slice(1).flatMap((stop, i) =>
            stop.line && stop.line.length > 1
              ? [{ type: 'Feature' as const, properties: { color: LEG_COLORS[i % LEG_COLORS.length] }, geometry: { type: 'LineString' as const, coordinates: stop.line } }]
              : [],
          ),
        },
      });
      const layout = { 'line-join': 'round', 'line-cap': 'round' } as const;
      map.addLayer({ id: 'trip-edge', type: 'line', source: 'trip', layout, paint: { 'line-color': '#ffffff', 'line-width': 8 } });
      map.addLayer({ id: 'trip', type: 'line', source: 'trip', layout, paint: { 'line-color': ['get', 'color'], 'line-width': 4 } });
    });
    // Girando il telefono il viaggio resta tutto in vista
    map.on('resize', () => map.fitBounds(bounds, { ...fit, duration: 0 }));

    trip.stops.forEach((stop, i) => {
      const element = document.createElement('div');
      element.className = PIN;
      // Il nome arriva da fuori: solo testo
      element.textContent = stopLabel(i, trip.stops.length);
      element.title = stop.name;
      element.setAttribute('aria-label', `${element.textContent}: ${stop.name}`);
      element.setAttribute('role', 'img');
      new Marker({ element }).setLngLat([stop.lon, stop.lat]).addTo(map);
    });

    return () => {
      clearTimeout(late);
      map.remove();
    };
  }, [trip, onFail]);

  // `text-slate-900`: i riquadri di MapLibre sono chiari con ogni tema, e il testo erediterebbe quello della bolla
  return <div ref={container} className="h-60 w-full overflow-hidden rounded-lg text-slate-900" />;
};

export default TripMap;
