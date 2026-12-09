/* Typed fetch wrappers for the Pharmacy_check FastAPI endpoints. */

window.PharmacyAPI = (() => {
  /**
   * Build request headers. Writes carry no secret: the browser sends the
   * HttpOnly admin session cookie, which JavaScript cannot read or copy.
   */
  function buildHeaders(options) {
    return { "Content-Type": "application/json", ...(options.headers || {}) };
  }

  async function request(url, options = {}) {
    const headers = buildHeaders(options);
    let response;
    try {
      response = await fetch(url, { credentials: "same-origin", ...options, headers });
    } catch (_error) {
      throw new Error("Cannot reach the inventory service. Check that the server is running.");
    }

    const payload = await response.json().catch(() => ({}));
    if (response.ok && options.method && options.method !== "GET") {
      // Tell the UI that cached dropdown data is stale after a successful write.
      document.dispatchEvent(new CustomEvent("pharmacy:write"));
    }
    if (!response.ok) {
      const detail = payload.detail;
      const message = Array.isArray(detail)
        ? detail.map((item) => item.msg || item).join(", ")
        : detail || `Request failed (${response.status})`;
      throw new Error(message);
    }
    return payload;
  }

  const query = (params) =>
    Object.entries(params)
      .filter(([, value]) => value !== undefined && value !== null)
      .map(([key, value]) => `${key}=${encodeURIComponent(value)}`)
      .join("&");

  return {
    /**
     * Exchange the admin token for an HttpOnly, SameSite=Strict session cookie.
     * The token is sent once and is never stored by the page.
     * @param {string} token
     */
    createSession: (token) =>
      request("/api/auth/session", { method: "POST", body: JSON.stringify({ token: token || "" }) }),
    getHealth: () => request("/api/health"),
    getFacilities: () => request("/api/facilities"),
    createFacility: (payload) => request("/api/facilities", { method: "POST", body: JSON.stringify(payload) }),
    getDashboard: (facilityId) => request(`/api/dashboard?${query({ facility_id: facilityId })}`),
    getInventory: (facilityId, search = "", status = "all") =>
      request(`/api/inventory?${query({ facility_id: facilityId, search, status })}`),
    lookupBarcode: (barcode, facilityId) =>
      request(`/api/barcode/${encodeURIComponent(barcode)}?${query({ facility_id: facilityId })}`),
    stockIn: (payload) => request("/api/stock-in", { method: "POST", body: JSON.stringify(payload) }),
    stockOut: (payload) => request("/api/stock-out", { method: "POST", body: JSON.stringify(payload) }),
    searchNetwork: (searchText, facilityId, onlyAvailable = false) =>
      request(
        `/api/network/search?${query({
          query: searchText,
          facility_id: facilityId,
          only_available: onlyAvailable,
        })}`
      ),
    searchNetworkMap: () => request("/api/network/map"),
    executeRedistribution: (payload) =>
      request("/api/redistribution/execute", { method: "POST", body: JSON.stringify(payload) }),
    getTransferHistory: () => request("/api/redistribution/history"),
    getStockoutPredictions: (facilityId) =>
      request(`/api/intelligence/stockout?${query({ facility_id: facilityId })}`),
    getExpiryIntelligence: (facilityId) =>
      request(`/api/intelligence/expiry?${query({ facility_id: facilityId })}`),
    getRedistributionRecommendations: () => request("/api/intelligence/redistribution"),
    getDecisionIntelligence: (facilityId) =>
      request(`/api/intelligence/decisions?${query({ facility_id: facilityId })}`),
    getIntelligenceSummary: (facilityId) =>
      request(`/api/intelligence/summary?${query({ facility_id: facilityId })}`),
    createProcurement: (payload) =>
      request("/api/procurement/create", { method: "POST", body: JSON.stringify(payload) }),
    resetDemo: () => request("/api/demo/reset", { method: "POST" }),
  };
})();
