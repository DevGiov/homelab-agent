// MapLibre finto: in jsdom non c'è WebGL. Registra le mappe create e lascia al test gli eventi che arriverebbero.
export class FakeMap {
  static made: FakeMap[] = [];
  /** Il browser senza WebGL: il costruttore fallisce. */
  static broken = false;

  handlers: Record<string, (() => void)[]> = {};
  sources: Record<string, any> = {};
  layers: any[] = [];
  markers: FakeMarker[] = [];
  removed = false;
  rotation = true;
  options: any;
  touchZoomRotate = { disableRotation: () => void (this.rotation = false) };

  constructor(options: any) {
    if (FakeMap.broken) throw new Error('WebGL2 non disponibile');
    this.options = options;
    FakeMap.made.push(this);
  }
  on(event: string, handler: () => void) {
    (this.handlers[event] ??= []).push(handler);
  }
  fire(event: string) {
    this.handlers[event]?.forEach((handler) => handler());
  }
  addSource(name: string, source: unknown) {
    this.sources[name] = source;
  }
  addLayer(layer: unknown) {
    this.layers.push(layer);
  }
  fitBounds() {}
  remove() {
    this.removed = true;
  }
}

export class FakeMarker {
  lngLat?: [number, number];
  element: HTMLElement;
  constructor({ element }: { element: HTMLElement }) {
    this.element = element;
  }
  setLngLat(lngLat: [number, number]) {
    this.lngLat = lngLat;
    return this;
  }
  addTo(map: FakeMap) {
    map.markers.push(this);
    return this;
  }
}

export class FakeBounds {
  points: [number, number][] = [];
  extend(point: [number, number]) {
    this.points.push(point);
    return this;
  }
}

export const fakeMaplibre = { Map: FakeMap, Marker: FakeMarker, LngLatBounds: FakeBounds, setWorkerUrl: () => {} };
