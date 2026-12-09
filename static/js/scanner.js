/* Camera (html5-qrcode) + USB keyboard-wedge barcode scanning support */

window.PharmacyScanner = (() => {
  const QR_LIBRARY_URL = "/static/vendor/html5-qrcode.min.js";
  let activeScanner = null;
  let activeReaderId = null;
  let qrLibraryPromise = null;

  /**
   * Load the 375 KB html5-qrcode library on first camera use.
   * The initial page load never downloads it, so the app starts faster.
   * @returns {Promise<typeof window.Html5Qrcode>}
   */
  function loadQrLibrary() {
    if (window.Html5Qrcode) return Promise.resolve(window.Html5Qrcode);
    if (!qrLibraryPromise) {
      qrLibraryPromise = new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = QR_LIBRARY_URL;
        script.async = true;
        script.onload = () => {
          if (window.Html5Qrcode) resolve(window.Html5Qrcode);
          else reject(new Error("Camera library did not initialise."));
        };
        script.onerror = () => {
          qrLibraryPromise = null;
          reject(new Error("Camera library unavailable offline."));
        };
        document.head.append(script);
      });
    }
    return qrLibraryPromise;
  }

  async function stopCamera() {
    if (activeScanner) {
      try {
        await activeScanner.stop();
        await activeScanner.clear();
      } catch (_err) {
        // Ignore stop errors if stream already closed
      }
      activeScanner = null;
    }
    if (activeReaderId) {
      const el = document.getElementById(activeReaderId);
      if (el) el.classList.add("hidden");
      activeReaderId = null;
    }
  }

  async function toggleCamera(readerId, onDetected, onError) {
    if (activeScanner && activeReaderId === readerId) {
      await stopCamera();
      return false;
    }
    await stopCamera();

    try {
      await loadQrLibrary();
    } catch (err) {
      onError(
        `${err?.message || "Camera library unavailable offline."} Use a USB scanner or type/pick a barcode.`
      );
      return false;
    }

    const el = document.getElementById(readerId);
    if (!el) return false;
    el.classList.remove("hidden");
    activeReaderId = readerId;

    try {
      activeScanner = new window.Html5Qrcode(readerId);
      await activeScanner.start(
        { facingMode: "environment" },
        { fps: 10, qrbox: { width: 240, height: 140 } },
        async (decodedText) => {
          await stopCamera();
          onDetected(decodedText);
        },
        () => {}
      );
      return true;
    } catch (err) {
      await stopCamera();
      onError(`Camera unavailable (${err?.message || "permission denied"}). You can use USB scan or sample chips.`);
      return false;
    }
  }

  function bindBarcodeInput(inputEl, onScan) {
    let debounceTimer = null;
    inputEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        clearTimeout(debounceTimer);
        const val = inputEl.value.trim();
        if (val) onScan(val);
      }
    });
    inputEl.addEventListener("input", () => {
      clearTimeout(debounceTimer);
      const val = inputEl.value.trim();
      if (val.length >= 8) {
        debounceTimer = setTimeout(() => onScan(val), 320);
      }
    });
  }

  return {
    loadQrLibrary,
    stopCamera,
    toggleCamera,
    bindBarcodeInput,
  };
})();
