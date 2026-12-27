(() => {
  const dz = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const stageUpload = document.getElementById("stage-upload");
  const stageEditor = document.getElementById("stage-editor");

  const imgBefore = document.getElementById("img-before");
  const imgAfter = document.getElementById("img-after");
  const compare = document.getElementById("compare");
  const compareFront = document.getElementById("compare-front");
  const handle = document.getElementById("compare-handle");
  const imgMeta = document.getElementById("img-meta");

  const modeBtns = document.querySelectorAll(".mode-btn");
  const swatches = document.querySelectorAll(".swatch");
  const colorPicker = document.getElementById("color-picker");
  const bgFileInput = document.getElementById("bg-file-input");
  const bgPreview = document.getElementById("bg-preview");
  const bgPreviewImg = document.getElementById("bg-preview-img");

  const btnApply = document.getElementById("btn-apply");
  const btnDownload = document.getElementById("btn-download");
  const btnNew = document.getElementById("btn-new");
  const dzError = document.getElementById("dz-error");
  const dzLoading = document.getElementById("dz-loading");
  const dzPreview = document.getElementById("dz-preview");
  const dzPreviewImg = document.getElementById("dz-preview-img");
  const dzProgress = document.getElementById("dz-progress");
  const dzProgressText = document.getElementById("dz-progress-text");
  const compareProcessing = document.getElementById("compare-processing");
  const processingText = document.getElementById("processing-text");
  const editorError = document.getElementById("editor-error");

  let state = {
    original: null,   // URL asli
    filename: null,   // nama file upload (orig_*.jpg)
    cutout: null,     // nama file hasil cutout (outputs)
    resultUrl: null,  // URL hasil aktif
    transparent: true,
    mode: "transparent",
    color: "#4F46E5",
    colorChanged: false,
    bgFile: null,
  };

  /* ---------- Helpers ---------- */
  function showError(el, msg) {
    el.textContent = msg;
    el.classList.remove("hidden");
  }
  function hideError(el) { el.classList.add("hidden"); }
  function enableDownload() { btnDownload.disabled = false; }
  function disableDownload() { btnDownload.disabled = true; }

  /* ---------- Upload ---------- */
  async function handleFile(file) {
    if (!file) return;
    if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
      return showError(dzError, "Format tidak didukung. Gunakan JPG, PNG, atau WEBP.");
    }
    if (file.size > 10 * 1024 * 1024) {
      return showError(dzError, "File terlalu besar. Maksimal 10 MB.");
    }
    hideError(dzError);
    hideError(editorError);
    disableDownload();
    showDzUploading();

    const fd = new FormData();
    fd.append("image", file);

    try {
      const res = await fetch("/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok || !data.success) throw new Error(data.error || "Gagal mengunggah.");

      state.original = data.original;
      state.filename = data.filename;
      state.cutout = null;
      state.resultUrl = null;
      state.transparent = false;
      state.mode = "transparent";

      showDzPreview(data.original);
      imgBefore.src = data.original;
      await removeBackground();
    } catch (err) {
      hideDzPreview();
      showError(dzError, err.message);
    }
  }

  function showDzUploading() {
    document.querySelector(".dz-empty").classList.add("hidden");
    hideError(dzError);
    dzLoading.classList.remove("hidden");
  }

  function showDzPreview(src) {
    dzLoading.classList.add("hidden");
    dzPreviewImg.src = src;
    dzPreview.classList.remove("hidden");
    setDzProgress(true, "Menghapus background...");
  }

  function setDzProgress(visible, text) {
    dzProgressText.textContent = text || "";
    dzProgress.classList.toggle("hidden", !visible);
  }

  function hideDzPreview() {
    dzPreview.classList.add("hidden");
    setDzProgress(false);
    document.querySelector(".dz-empty").classList.remove("hidden");
  }

  function showCompareProcessing(text) {
    processingText.textContent = text || "Memproses...";
    compareProcessing.classList.remove("hidden");
  }
  function hideCompareProcessing() { compareProcessing.classList.add("hidden"); }

  /* ---------- Remove background ---------- */
  async function removeBackground() {
    const fd = new FormData();
    fd.append("filename", state.filename);

    try {
      const res = await fetch("/remove", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok || !data.success) throw new Error(data.error || "Gagal memproses.");

      state.cutout = data.cutout;
      state.resultUrl = data.result;
      state.transparent = true;
      swapResult(data.result).then(() => {
        hideDzPreview();
        enterEditor();
      });
    } catch (err) {
      setDzProgress(false);
      hideDzPreview();
      showError(dzError, err.message);
    }
  }

  /* Ganti gambar hasil dengan animasi reveal; resolve setelah gambar termuat. */
  function swapResult(url) {
    return new Promise((resolve) => {
      const next = new Image();
      next.onload = () => {
        imgAfter.src = url;
        imgAfter.classList.remove("reveal");
        void imgAfter.offsetWidth; // restart animasi
        imgAfter.classList.add("reveal");
        enableDownload();
        resolve();
      };
      next.onerror = resolve;
      next.src = url;
    });
  }

  function enterEditor() {
    imgBefore.onload = () => {
      imgMeta.textContent = `${imgBefore.naturalWidth}×${imgBefore.naturalHeight}px`;
    };
    stageUpload.classList.add("hidden");
    stageEditor.classList.remove("hidden");
    setMode("transparent");
    resetSlider();
    document.querySelector(".controls-panel").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  /* ---------- Mode ---------- */
  function setMode(mode) {
    state.mode = mode;
    compare.classList.toggle("checker", mode === "transparent");
    compareFront.classList.toggle("checker", mode === "transparent");
    modeBtns.forEach((b) => {
      const active = b.dataset.mode === mode;
      b.classList.toggle("active", active);
    });
    ["transparent", "color", "image"].forEach((m) => {
      document.getElementById(`mode-${m}`).classList.toggle("hidden", m !== mode);
    });

    let dirty = false;
    if (mode === "transparent") {
      dirty = !state.transparent;
    } else if (mode === "color") {
      dirty = state.transparent || state.colorChanged;
    } else if (mode === "image") {
      dirty = !!state.bgFile;
    }
    btnApply.disabled = !dirty;
  }

  modeBtns.forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));

  swatches.forEach((s) => {
    s.addEventListener("click", () => {
      swatches.forEach((x) => x.classList.remove("selected"));
      s.classList.add("selected");
      state.color = s.dataset.color;
      state.colorChanged = true;
      btnApply.disabled = false;
    });
  });
  colorPicker.addEventListener("input", () => {
    const value = colorPicker.value;
    state.color = value;
    state.colorChanged = true;
    btnApply.disabled = false;

    // Representasikan warna custom sebagai swatch agar terpilih secara visual.
    const swatchesContainer = document.getElementById("swatches");
    const oldCustom = swatchesContainer.querySelector(".swatch.custom");
    if (oldCustom) oldCustom.remove();

    const swatch = document.createElement("button");
    swatch.type = "button";
    swatch.className = "swatch custom";
    swatch.dataset.color = value;
    swatch.style.background = value;
    swatch.title = value;

    swatches.forEach((x) => x.classList.remove("selected"));
    swatch.classList.add("selected");

    swatchesContainer.appendChild(swatch);

    swatch.addEventListener("click", () => {
      swatches.forEach((x) => x.classList.remove("selected"));
      swatch.classList.add("selected");
      state.color = value;
      state.colorChanged = true;
      btnApply.disabled = false;
    });
  });

  bgFileInput.addEventListener("change", () => {
    const file = bgFileInput.files[0];
    if (!file) return;
    state.bgFile = file;
    bgPreview.classList.remove("hidden");
    bgPreviewImg.src = URL.createObjectURL(file);
    btnApply.disabled = false;
  });

  /* ---------- Apply ---------- */
  btnApply.addEventListener("click", async () => {
    btnApply.disabled = true;
    btnApply.classList.add("loading");
    btnApply.textContent = "Memproses...";
    hideError(editorError);
    showCompareProcessing("Menerapkan background...");

    const mode = state.mode;
    const fd = new FormData();
    fd.append("filename", state.cutout);
    fd.append("mode", mode);
    fd.append("color", state.color);
    if (mode === "image" && state.bgFile) fd.append("background", state.bgFile);

    try {
      const res = await fetch("/apply-background", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok || !data.success) throw new Error(data.error || "Gagal menerapkan background.");

      state.resultUrl = data.result;
      state.transparent = mode === "transparent";
      state.colorChanged = false;
      await swapResult(data.result);
      hideCompareProcessing();
      setMode(mode);
    } catch (err) {
      hideCompareProcessing();
      showError(editorError, err.message);
    } finally {
      btnApply.classList.remove("loading");
      btnApply.textContent = "Terapkan";
    }
  });

  /* ---------- Download & new ---------- */
  btnDownload.addEventListener("click", () => {
    const a = document.createElement("a");
    a.href = state.resultUrl;
    a.download = "background-removed.png";
    a.click();
  });

  btnNew.addEventListener("click", () => {
    hideCompareProcessing();
    hideDzPreview();
    disableDownload();
    stageEditor.classList.add("hidden");
    stageUpload.classList.remove("hidden");
    fileInput.value = "";
    bgFileInput.value = "";
    bgPreview.classList.add("hidden");
    bgPreviewImg.src = "";
    state = {
      transparent: true,
      mode: "transparent",
      color: "#4F46E5",
      colorChanged: false,
      bgFile: null,
    };
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  /* ---------- Before/After slider ---------- */

  function resetSlider() {
    updateSlider(50);
  }
  function updateSlider(pct) {
    compareFront.style.clipPath = `inset(0 calc(${100 - pct}%) 0 0)`;
    handle.style.left = `${pct}%`;
  }
  let dragging = false;
  function dragMove(e) {
    if (!dragging) return;
    const rect = compare.getBoundingClientRect();
    const x = (e.touches ? e.touches[0].clientX : e.clientX) - rect.left;
    const pct = Math.min(100, Math.max(0, (x / rect.width) * 100));
    updateSlider(pct);
  }
  compare.addEventListener("mousedown", (e) => { dragging = true; dragMove(e); });
  compare.addEventListener("touchstart", (e) => { dragging = true; dragMove(e); }, { passive: true });
  window.addEventListener("mousemove", dragMove);
  window.addEventListener("touchmove", dragMove, { passive: true });
  window.addEventListener("mouseup", () => { dragging = false; });
  window.addEventListener("touchend", () => { dragging = false; });

  /* ---------- Dropzone events ---------- */
  dz.addEventListener("click", () => fileInput.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener("change", () => handleFile(fileInput.files[0]));

  ["dragenter", "dragover"].forEach((ev) =>
    dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("dragover"); })
  );
  ["dragleave", "drop"].forEach((ev) =>
    dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("dragover"); })
  );
  dz.addEventListener("drop", (e) => handleFile(e.dataTransfer.files[0]));
})();