// FastPrint Paper Sheet Preview (rail thumbnail + high-res zoom/pan modal + image rotate/drag placement)
(function () {
  const ZOOM_STEPS = [50, 75, 100, 125, 150, 200, 250, 300, 400];
  const MIN_ZOOM = 50;
  const MAX_ZOOM = 400;
  const MODAL_MAX_PX = 1900;

  let currentItemId = null;
  let currentPage = 1;
  let totalPages = 0;
  let isImage = false;
  let placement = { rotation: 0, offset_x: 0, offset_y: 0, scale: 1 };
  let requestSeq = 0;
  let dragState = null;
  let panState = null;

  // Zoom state (preserved across page navigation within the same document)
  let zoomMode = "fit"; // "fit" | "custom"
  let zoomPct = 100;

  function computeFitWidth(img, stage) {
    const natW = img.naturalWidth || 800;
    const natH = img.naturalHeight || 1100;
    const availW = Math.max(200, (stage.clientWidth || 880) - 36);
    const availH = Math.max(200, (stage.clientHeight || 600) - 36);
    const ratio = Math.min(availW / natW, availH / natH);
    return Math.max(100, Math.round(natW * ratio));
  }

  function computeBase100Width(img, stage) {
    const natW = img.naturalWidth || 800;
    const fitW = computeFitWidth(img, stage);
    // Make 100% comfortably readable even on portrait A4/Excel sheets inside the modal
    return Math.max(fitW, Math.min(Math.round(natW * 0.72), Math.round((stage.clientWidth || 880) * 1.05)));
  }

  function updateNav() {
    document.getElementById("preview-of").textContent = totalPages ? `${currentPage} / ${totalPages}` : "0 / 0";
    document.getElementById("preview-prev").disabled = currentPage <= 1;
    document.getElementById("preview-next").disabled = currentPage >= totalPages;

    document.getElementById("preview-big-of").textContent = totalPages ? `${currentPage} / ${totalPages}` : "0 / 0";
    document.getElementById("preview-big-prev").disabled = currentPage <= 1;
    document.getElementById("preview-big-next").disabled = currentPage >= totalPages;

    const readout = document.getElementById("place-readout");
    const rotBtn = document.getElementById("place-rotate");
    const rstBtn = document.getElementById("place-reset");
    const bigImg = document.getElementById("preview-big");

    if (isImage) {
      readout.hidden = false;
      rotBtn.hidden = false;
      rstBtn.hidden = false;
      bigImg.classList.toggle("draggable", zoomMode === "fit");
      readout.textContent = `Xoay ${placement.rotation % 360}° | X:${placement.offset_x.toFixed(2)} Y:${placement.offset_y.toFixed(2)}`;
    } else {
      readout.hidden = true;
      rotBtn.hidden = true;
      rstBtn.hidden = true;
      bigImg.classList.remove("draggable");
    }
  }

  function applyZoom(anchorClientX, anchorClientY) {
    const stage = document.getElementById("preview-stage");
    const bigImg = document.getElementById("preview-big");
    const pctEl = document.getElementById("preview-zoom-pct");
    const btnOut = document.getElementById("preview-zoom-out");
    const btnIn = document.getElementById("preview-zoom-in");
    const btnFit = document.getElementById("preview-zoom-fit");

    if (!stage || !bigImg) return;

    // Remember focal point fraction before resize so Ctrl+Wheel zooms around cursor
    let fracX = 0.5;
    let fracY = 0.5;
    if (anchorClientX !== undefined && anchorClientY !== undefined && stage.scrollWidth > 0 && stage.scrollHeight > 0) {
      const rect = stage.getBoundingClientRect();
      fracX = (stage.scrollLeft + (anchorClientX - rect.left)) / Math.max(1, stage.scrollWidth);
      fracY = (stage.scrollTop + (anchorClientY - rect.top)) / Math.max(1, stage.scrollHeight);
    }

    if (zoomMode === "fit") {
      bigImg.classList.remove("zoomed");
      stage.classList.remove("zoomed");
      bigImg.style.width = "";
      bigImg.style.height = "";
      pctEl.textContent = "Vừa khung";
      btnOut.disabled = false;
      btnIn.disabled = false;
      btnFit.classList.add("btn-primary");
    } else {
      const clamped = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round(zoomPct)));
      zoomPct = clamped;
      const baseW = computeBase100Width(bigImg, stage);
      const targetW = Math.max(120, Math.round(baseW * (clamped / 100)));

      bigImg.classList.add("zoomed");
      stage.classList.add("zoomed");
      bigImg.style.width = targetW + "px";
      bigImg.style.height = "auto";
      pctEl.textContent = clamped + "%";
      btnOut.disabled = clamped <= MIN_ZOOM;
      btnIn.disabled = clamped >= MAX_ZOOM;
      btnFit.classList.remove("btn-primary");

      if (anchorClientX !== undefined && anchorClientY !== undefined) {
        const rect = stage.getBoundingClientRect();
        stage.scrollLeft = Math.max(0, Math.round(fracX * stage.scrollWidth - (anchorClientX - rect.left)));
        stage.scrollTop = Math.max(0, Math.round(fracY * stage.scrollHeight - (anchorClientY - rect.top)));
      }
    }
    updateNav();
  }

  function stepZoom(direction, anchorX, anchorY) {
    if (zoomMode === "fit") {
      const stage = document.getElementById("preview-stage");
      const bigImg = document.getElementById("preview-big");
      const fitW = computeFitWidth(bigImg, stage);
      const baseW = computeBase100Width(bigImg, stage);
      const currentApprox = Math.round((fitW / Math.max(1, baseW)) * 100);
      zoomMode = "custom";
      if (direction > 0) {
        zoomPct = ZOOM_STEPS.find((s) => s > currentApprox + 5) || Math.min(MAX_ZOOM, currentApprox + 25);
      } else {
        const lower = [...ZOOM_STEPS].reverse().find((s) => s < currentApprox - 5);
        zoomPct = lower || Math.max(MIN_ZOOM, currentApprox - 25);
      }
    } else if (direction > 0) {
      zoomPct = ZOOM_STEPS.find((s) => s > zoomPct) || Math.min(MAX_ZOOM, zoomPct + 25);
    } else {
      const lower = [...ZOOM_STEPS].reverse().find((s) => s < zoomPct);
      zoomPct = lower || Math.max(MIN_ZOOM, zoomPct - 25);
    }
    applyZoom(anchorX, anchorY);
  }

  function setZoomFit() {
    zoomMode = "fit";
    zoomPct = 100;
    const stage = document.getElementById("preview-stage");
    if (stage) {
      stage.scrollLeft = 0;
      stage.scrollTop = 0;
    }
    applyZoom();
  }

  function setZoomPercent(pct) {
    zoomMode = "custom";
    zoomPct = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, pct));
    applyZoom();
  }

  async function load(itemId, pageIndex, modalMode) {
    if (!itemId) {
      currentItemId = null;
      document.getElementById("preview-box").hidden = true;
      return;
    }
    const seq = ++requestSeq;
    currentItemId = itemId;
    currentPage = Math.max(1, pageIndex || 1);

    const box = document.getElementById("preview-box");
    const spin = document.getElementById("preview-spin");
    const note = document.getElementById("preview-note");
    const img = document.getElementById("preview-img");
    box.hidden = false;
    spin.hidden = false;
    note.hidden = true;

    // Progressive modal preview: show already-loaded thumbnail immediately (zero white flash)
    if (modalMode && img && img.src && !img.hidden) {
      const bigImg = document.getElementById("preview-big");
      if (bigImg && !bigImg.src) {
        bigImg.src = img.src;
      }
    }

    try {
      const res = await window.FPBridge.call(
        "get_sheet_preview",
        itemId,
        currentPage,
        modalMode ? MODAL_MAX_PX : 420
      );
      if (seq !== requestSeq) return;
      spin.hidden = true;
      if (res && res.password_required) {
        img.hidden = true;
        note.hidden = false;
        note.textContent = "File PDF được khóa mật khẩu. Bấm 'Nhập mật khẩu' phía trên để xem trước.";
        totalPages = 0;
        updateNav();
        return;
      }
      if (res && res.error) {
        img.hidden = true;
        note.hidden = false;
        note.textContent = res.error;
        totalPages = 0;
        updateNav();
        return;
      }
      if (!res || !res.data_url) {
        img.hidden = true;
        note.hidden = false;
        note.textContent = "Không tạo được ảnh xem trước.";
        return;
      }

      totalPages = res.page_count || 1;
      currentPage = res.page_index || 1;
      isImage = Boolean(res.is_image);
      if (res.placement) placement = { ...res.placement };

      img.src = res.data_url;
      img.hidden = false;

      if (!document.getElementById("preview-modal").hidden || modalMode) {
        const bigImg = document.getElementById("preview-big");
        bigImg.style.transform = "";
        bigImg.onload = () => applyZoom();
        bigImg.src = res.data_url;
        document.getElementById("preview-modal-title").textContent = res.file_name || "Xem trước tờ giấy";
        const m = res.margins_mm || { left: 4.2, right: 4.2, top: 4.2, bottom: 4.2 };
        document.getElementById("preview-modal-sub").textContent =
          `Khổ ${res.width_mm}×${res.height_mm} mm • Lề máy in: ${m.left}/${m.right}/${m.top}/${m.bottom} mm`;
        if (bigImg.complete) applyZoom();
      }
      updateNav();
    } catch (err) {
      if (seq !== requestSeq) return;
      spin.hidden = true;
      img.hidden = true;
      note.hidden = false;
      note.textContent = err.message || String(err);
    }
  }

  async function openModal(itemId) {
    const id = itemId || currentItemId;
    if (!id) return;
    if (id !== currentItemId || document.getElementById("preview-modal").hidden) {
      zoomMode = "fit";
      zoomPct = 100;
    }
    document.getElementById("preview-modal").hidden = false;
    await load(id, id === currentItemId ? currentPage : 1, true);
  }

  function closeModal() {
    document.getElementById("preview-modal").hidden = true;
  }

  async function savePlacement() {
    if (!currentItemId || !isImage) return;
    await window.FPBridge.call("update_image_placement", currentItemId, placement);
    await load(currentItemId, currentPage, true);
    window.FPApp?.refreshState();
  }

  function init() {
    document.getElementById("preview-prev").addEventListener("click", () => {
      if (currentPage > 1) load(currentItemId, currentPage - 1, false);
    });
    document.getElementById("preview-next").addEventListener("click", () => {
      if (currentPage < totalPages) load(currentItemId, currentPage + 1, false);
    });
    document.getElementById("preview-paper").addEventListener("click", () => openModal(currentItemId));
    document.getElementById("preview-zoom").addEventListener("click", () => openModal(currentItemId));

    document.getElementById("preview-big-prev").addEventListener("click", () => {
      if (currentPage > 1) load(currentItemId, currentPage - 1, true);
    });
    document.getElementById("preview-big-next").addEventListener("click", () => {
      if (currentPage < totalPages) load(currentItemId, currentPage + 1, true);
    });

    // Zoom toolbar buttons
    document.getElementById("preview-zoom-in").addEventListener("click", () => stepZoom(1));
    document.getElementById("preview-zoom-out").addEventListener("click", () => stepZoom(-1));
    document.getElementById("preview-zoom-fit").addEventListener("click", setZoomFit);
    document.getElementById("preview-zoom-100").addEventListener("click", () => setZoomPercent(100));

    document.getElementById("preview-modal-close").addEventListener("click", closeModal);
    document.getElementById("preview-modal-done").addEventListener("click", closeModal);
    document.getElementById("preview-modal").addEventListener("click", (e) => {
      if (e.target.id === "preview-modal") closeModal();
    });

    document.getElementById("place-rotate").addEventListener("click", async () => {
      placement.rotation = (placement.rotation + 90) % 360;
      await savePlacement();
    });
    document.getElementById("place-reset").addEventListener("click", async () => {
      placement = { rotation: 0, offset_x: 0, offset_y: 0, scale: 1 };
      await savePlacement();
    });

    const stage = document.getElementById("preview-stage");
    const bigImg = document.getElementById("preview-big");

    // Ctrl + Mouse Wheel zoom around cursor (rAF-coalesced)
    let wheelRaf = 0;
    let wheelDeltaAccum = 0;
    let wheelLastX = 0;
    let wheelLastY = 0;
    stage.addEventListener("wheel", (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      wheelDeltaAccum += e.deltaY < 0 ? 1 : -1;
      wheelLastX = e.clientX;
      wheelLastY = e.clientY;
      if (!wheelRaf) {
        wheelRaf = requestAnimationFrame(() => {
          const dir = wheelDeltaAccum >= 0 ? 1 : -1;
          wheelDeltaAccum = 0;
          wheelRaf = 0;
          stepZoom(dir, wheelLastX, wheelLastY);
        });
      }
    }, { passive: false });

    // Double-click toggles between Fit and 200%
    bigImg.addEventListener("dblclick", (e) => {
      if (zoomMode === "fit") {
        zoomMode = "custom";
        zoomPct = 200;
        applyZoom(e.clientX, e.clientY);
      } else {
        setZoomFit();
      }
    });

    // Drag-to-pan when zoomed in (rAF-coalesced for 60 FPS)
    let panRaf = 0;
    let panLastX = 0;
    let panLastY = 0;
    stage.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || zoomMode !== "custom") return;
      panState = { x: e.clientX, y: e.clientY, left: stage.scrollLeft, top: stage.scrollTop };
      panLastX = e.clientX;
      panLastY = e.clientY;
      stage.classList.add("panning");
      try { stage.setPointerCapture(e.pointerId); } catch {}
    });
    stage.addEventListener("pointermove", (e) => {
      if (!panState) return;
      panLastX = e.clientX;
      panLastY = e.clientY;
      if (!panRaf) {
        panRaf = requestAnimationFrame(() => {
          panRaf = 0;
          if (!panState) return;
          stage.scrollLeft = panState.left - (panLastX - panState.x);
          stage.scrollTop = panState.top - (panLastY - panState.y);
        });
      }
    });
    const endPan = () => {
      if (!panState) return;
      panState = null;
      stage.classList.remove("panning");
    };
    stage.addEventListener("pointerup", endPan);
    stage.addEventListener("pointercancel", endPan);

    // Drag image directly on sheet inside full-size modal ONLY in Fit mode (GPU live transform)
    bigImg.addEventListener("pointerdown", (e) => {
      if (!isImage || zoomMode !== "fit") return;
      e.stopPropagation();
      dragState = { x: e.clientX, y: e.clientY, ox: placement.offset_x, oy: placement.offset_y };
      bigImg.setPointerCapture(e.pointerId);
    });
    bigImg.addEventListener("pointermove", (e) => {
      if (!dragState) return;
      const moveX = e.clientX - dragState.x;
      const moveY = e.clientY - dragState.y;
      bigImg.style.transform = `translate3d(${moveX}px, ${moveY}px, 0)`;
      const rect = bigImg.getBoundingClientRect();
      const dx = moveX / Math.max(100, rect.width * 0.5);
      const dy = moveY / Math.max(100, rect.height * 0.5);
      placement.offset_x = Math.max(-0.85, Math.min(0.85, dragState.ox + dx));
      placement.offset_y = Math.max(-0.85, Math.min(0.85, dragState.oy + dy));
      updateNav();
    });
    bigImg.addEventListener("pointerup", async () => {
      if (!dragState) return;
      dragState = null;
      bigImg.style.transform = "";
      await savePlacement();
    });

    // Keyboard shortcuts while preview modal is open
    window.addEventListener("keydown", (e) => {
      const modal = document.getElementById("preview-modal");
      if (!modal || modal.hidden) return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;

      if (e.key === "+" || e.key === "=") {
        e.preventDefault();
        stepZoom(1);
      } else if (e.key === "-" || e.key === "_") {
        e.preventDefault();
        stepZoom(-1);
      } else if (e.key === "0") {
        e.preventDefault();
        setZoomFit();
      } else if (e.key === "ArrowLeft" && currentPage > 1) {
        e.preventDefault();
        load(currentItemId, currentPage - 1, true);
      } else if (e.key === "ArrowRight" && currentPage < totalPages) {
        e.preventDefault();
        load(currentItemId, currentPage + 1, true);
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeModal();
      }
    });
  }

  window.FPPreview = { init, load, openModal, closeModal };
})();
