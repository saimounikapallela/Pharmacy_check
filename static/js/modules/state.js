/**
 * Shared UI state and navigation hooks.
 *
 * Modules must never import `app.js` (that would create a cycle), so the
 * controller registers its view switcher in `nav` during start-up.
 */

/**
 * @typedef {Object} Facility
 * @property {number} id
 * @property {string} name
 * @property {number} usable_units
 * @property {number} active_skus
 * @property {number} alert_batches
 * @property {string} status
 * @property {number} distance_km
 * @property {boolean} is_primary
 */

/**
 * @typedef {Object} AppState
 * @property {number} facilityId
 * @property {string} facilityName
 * @property {Facility[]} facilities
 * @property {Array<Record<string, unknown>>} expiryCache
 * @property {Record<string, unknown> | null} networkMapData
 * @property {{ ts: number, items: Array<Record<string, unknown>> } | null} catalogue
 * @property {string} today
 * @property {string} activeView
 * @property {string} currency
 */

/** @type {AppState} */
export const state = {
  facilityId: 1,
  facilityName: "",
  facilities: [],
  expiryCache: [],
  networkMapData: null,
  catalogue: null, // { ts, items } — shared dropdown source, invalidated on writes
  today: "",
  activeView: "dashboard",
  currency: "₹",
};

/**
 * Controller callbacks that view modules may use.
 * @type {{
 *   switchView: (view: string, options?: { barcode?: string }) => Promise<void>,
 *   loadFacilities: () => Promise<void>
 * }}
 */
export const nav = {
  switchView: async () => {},
  loadFacilities: async () => {},
};

/**
 * Register the controller callbacks once the app shell is ready.
 * @param {Partial<typeof nav>} handlers
 */
export function setNavigator(handlers) {
  Object.assign(nav, handlers);
}
