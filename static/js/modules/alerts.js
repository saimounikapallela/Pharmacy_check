/** Toast messages, the assertive dispensing banner and the view announcer. */

import { $ } from "./dom.js";

/**
 * Show a transient toast. Text is set with `textContent`.
 * @param {string} message
 * @param {"info" | "success" | "warn" | "error"} [type]
 */
export function showToast(message, type = "info") {
  const container = $("toast-container");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast toast-${type}`;
  toast.textContent = String(message ?? "");
  container.appendChild(toast);
  setTimeout(() => toast.remove(), 5200);
}

/**
 * Show or clear the global stock alert banner for screen-reader users.
 * @param {{ status?: string, title?: string, message?: string } | null} alert
 */
export function showDispensingAlert(alert) {
  const banner = $("dispensing-alert");
  if (!banner) return;
  if (!alert || !alert.message) {
    banner.hidden = true;
    banner.textContent = "";
    banner.classList.remove("is-warning");
    return;
  }
  banner.hidden = false;
  banner.classList.toggle("is-warning", alert.status !== "out_of_stock");
  banner.textContent = `${alert.title}: ${alert.message}`;
}

/**
 * Announce the new view and move focus to its heading.
 * @param {string} viewName
 */
export function announceView(viewName) {
  const section = document.getElementById(`view-${viewName}`);
  const heading = section?.querySelector("h1");
  const announcer = $("view-announcer");
  if (announcer && heading) {
    announcer.textContent = `${heading.textContent.trim()} view loaded.`;
  }
  if (heading && !heading.contains(document.activeElement)) {
    heading.setAttribute("tabindex", "-1");
    // The section is only just display:block, so focus after the next paint.
    window.requestAnimationFrame(() => heading.focus({ preventScroll: true }));
  }
}
