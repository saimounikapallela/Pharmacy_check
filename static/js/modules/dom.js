/**
 * Centralised DOM and formatting helpers.
 *
 * Safe rendering rules for every module:
 * - user- or API-supplied text is inserted with `escapeHtml` inside markup
 *   strings, or with `textContent` through `setText` / `createEl`;
 * - markup is written once through `setHtml` / `setPanelContent`;
 * - dropdowns are built as real `<option>` nodes with `buildOptions`, so a
 *   facility name can never become markup.
 */

import { state } from "./state.js";

/** User prefers reduced motion; skip count-up animations. */
export const REDUCE_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * Get one element by id.
 * @param {string} id
 * @returns {HTMLElement | null}
 */
export const $ = (id) => document.getElementById(id);

/**
 * Get all matching elements as an array.
 * @param {string} selector
 * @param {ParentNode} [root]
 * @returns {HTMLElement[]}
 */
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

/**
 * Escape a value for safe use inside an HTML string.
 * @param {unknown} value
 * @returns {string}
 */
export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Build an element with text, classes, attributes and children.
 * @param {string} tag
 * @param {{ className?: string, text?: unknown, attrs?: Record<string, unknown>, dataset?: Record<string, unknown> }} [options]
 * @param {Node[]} [children]
 * @returns {HTMLElement}
 */
export function createEl(tag, options = {}, children = []) {
  const node = document.createElement(tag);
  if (options.className) node.className = options.className;
  if (options.text !== undefined && options.text !== null) node.textContent = String(options.text);
  Object.entries(options.attrs || {}).forEach(([key, value]) => {
    if (value !== null && value !== undefined) node.setAttribute(key, String(value));
  });
  Object.entries(options.dataset || {}).forEach(([key, value]) => {
    if (value !== null && value !== undefined) node.dataset[key] = String(value);
  });
  children.forEach((child) => node.append(child));
  return node;
}

/**
 * Set text content (never parsed as markup).
 * @param {HTMLElement | null} target
 * @param {unknown} value
 */
export function setText(target, value) {
  if (target) target.textContent = String(value ?? "");
}

/**
 * Replace an element's children with trusted, pre-escaped markup.
 * @param {HTMLElement | null} target
 * @param {string} markup
 */
export function setHtml(target, markup) {
  if (target) target.innerHTML = markup;
}

/**
 * Replace a panel body and clear its empty-state styling.
 * @param {string} id
 * @param {string} markup
 */
export function setPanelContent(id, markup) {
  const element = $(id);
  if (!element) return;
  element.classList.remove("empty-state");
  element.innerHTML = markup;
}

/**
 * Replace a container's children from one trusted, pre-escaped markup string.
 * Parsing happens in a detached <template>, then a single DocumentFragment is
 * inserted, so tables never re-layout once per row.
 * @param {HTMLElement | null} target
 * @param {string} markup
 */
export function renderRows(target, markup) {
  if (!target) return;
  const template = document.createElement("template");
  template.innerHTML = markup;
  const fragment = document.createDocumentFragment();
  fragment.append(template.content);
  target.replaceChildren(fragment);
}

/**
 * Fill a select with option elements built from text, not markup.
 * @param {HTMLSelectElement | null} select
 * @param {Array<Record<string, unknown>>} items
 * @param {{ valueOf: (item: Record<string, unknown>) => unknown, labelOf: (item: Record<string, unknown>) => string, placeholder?: string }} config
 */
export function buildOptions(select, items, config) {
  if (!select) return;
  select.replaceChildren();
  if (config.placeholder) {
    select.append(createEl("option", { text: config.placeholder, attrs: { value: "" } }));
  }
  items.forEach((item) => {
    select.append(
      createEl("option", {
        text: config.labelOf(item),
        attrs: { value: String(config.valueOf(item)) },
      })
    );
  });
}

/**
 * Format a number with the configured currency symbol.
 * @param {unknown} value
 * @returns {string}
 */
export function money(value) {
  const amount = Number(value) || 0;
  return `${state.currency}${amount.toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

/**
 * Format a whole number with thousands separators.
 * @param {unknown} value
 * @returns {string}
 */
export function integer(value) {
  return Math.round(Number(value) || 0).toLocaleString();
}

/**
 * Format an ISO date as a short local date.
 * @param {unknown} iso
 * @returns {string}
 */
export function fmtDate(iso) {
  if (!iso) return "—";
  const [year, month, day] = String(iso).split("T")[0].split("-").map(Number);
  if (!year || !month || !day) return String(iso);
  return new Date(year, month - 1, day).toLocaleDateString(undefined, {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

/**
 * Human label for a days-of-cover value.
 * @param {number | null | undefined} days
 * @returns {string}
 */
export function coverLabel(days) {
  if (days === null || days === undefined) return "—";
  if (days >= 999) return "No demand";
  if (days < 0) return `${Math.abs(days)} days ago`;
  return `${days} days`;
}

/**
 * Count a number up to its target value.
 * @param {HTMLElement | null} element
 * @param {unknown} target
 * @param {(value: unknown) => string} [formatter]
 */
export function animateValue(element, target, formatter = integer) {
  if (!element) return;
  const to = Number(target) || 0;
  if (REDUCE_MOTION) {
    element.textContent = formatter(to);
    return;
  }
  const from = Number(element.dataset.animValue || 0);
  element.dataset.animValue = String(to);
  cancelAnimationFrame(Number(element.dataset.animFrame || 0));
  const start = performance.now();
  const duration = 620;
  const step = (now) => {
    const progress = Math.min(1, (now - start) / duration);
    const eased = 1 - Math.pow(1 - progress, 3);
    element.textContent = formatter(from + (to - from) * eased);
    if (progress < 1) {
      const frame = requestAnimationFrame(step);
      element.dataset.animFrame = String(frame);
    }
  };
  const frame = requestAnimationFrame(step);
  element.dataset.animFrame = String(frame);
}

/**
 * Delay calls until input settles.
 * @template {(...args: any[]) => any} F
 * @param {F} fn
 * @param {number} [wait]
 * @returns {(...args: Parameters<F>) => void}
 */
export function debounce(fn, wait = 200) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

/**
 * Status pill markup.
 * @param {string} status
 * @returns {string}
 */
export function statusBadge(status) {
  const map = {
    healthy: ["Healthy", "badge-safe"],
    safe: ["Safe", "badge-safe"],
    warning: ["Near expiry", "badge-warning"],
    expiring_soon: ["Expiring soon", "badge-warning"],
    critical: ["Critical", "badge-danger"],
    expired: ["Expired", "badge-danger"],
    low_stock: ["Low stock", "badge-warning"],
    out_of_stock: ["Out of stock", "badge-danger"],
    watch: ["Watch", "badge-info"],
  };
  const [label, className] = map[status] || [status, "badge-neutral"];
  return `<span class="badge ${className}">${escapeHtml(label)}</span>`;
}

/**
 * Circular days-to-expiry ring markup.
 * @param {number | null | undefined} days
 * @param {string} status
 * @returns {string}
 */
export function daysRing(days, status) {
  if (days === null || days === undefined) {
    return `<div class="days-ring" style="--pct:0"><span>–<small>no batch</small></span></div>`;
  }
  const isExpired = status === "expired" || (typeof days === "number" && days < 0);
  const numeric = typeof days === "number" ? days : 0;
  const pct = isExpired
    ? 100
    : Math.max(4, Math.min(100, Math.round((Math.max(0, numeric) / 180) * 100)));
  const color =
    status === "expired"
      ? "#d84548"
      : status === "critical"
      ? "#d98f24"
      : status === "warning"
      ? "#e0b04b"
      : "#12b3a4";
  const main = isExpired ? Math.abs(numeric) : Math.min(numeric, 999);
  const sub = isExpired ? "ago" : "days";
  return `<div class="days-ring" style="--pct:${pct};--ring:${color}" title="${escapeHtml(
    coverLabel(numeric)
  )}"><span>${main}<small>${sub}</small></span></div>`;
}
