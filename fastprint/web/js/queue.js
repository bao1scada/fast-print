// FastPrint Virtualized Queue Table (60 FPS for 10,000+ rows), O(1) Selection & Patching,
// Column Picker, Drag-Reorder, Keyboard Nav, Context Menu & Per-File Modal
(function () {
  const ROW_H = 38;
  const OVERSCAN = 12;

  const COLUMNS = [
    { id: "check", label: "", className: "qcol-check", always: true },
    { id: "name", label: "Tên tài liệu", className: "qcol-name", always: true },
    { id: "type", label: "Loại", className: "qcol-type", defaultVisible: true },
    { id: "pages", label: "Trang", className: "qcol-pages", defaultVisible: true },
    { id: "copies", label: "Bản", className: "qcol-copies", defaultVisible: true },
    { id: "override", label: "Ghi đè riêng", className: "qcol-override", defaultVisible: true },
    { id: "folder", label: "Thư mục", className: "qcol-folder", defaultVisible: false },
    { id: "status", label: "Trạng thái", className: "qcol-status", always: true },
  ];

  const TYPE_LABELS = { pdf: "PDF", excel: "Excel", word: "Word", image: "Ảnh" };
  const STATUS_LABELS = {
    pending: ["Chờ", "st-pending"],
    converting: ["Đang chuyển…", "st-converting"],
    ready: ["Sẵn sàng", "st-ready"],
    printing: ["Đang in…", "st-printing"],
    done: ["Hoàn tất", "st-done"],
    error: ["Lỗi", "st-error"],
  };

  let visibleCols = {};
  COLUMNS.forEach((c) => { visibleCols[c.id] = c.always || Boolean(c.defaultVisible); });

  let dragItemId = null;
  let ctxItemId = null;
  let modalItemId = null;
  let allItems = [];
  let itemById = new Map();
  let rowById = new Map();
  let selectedId = null;
  let callbacks = {};

  let vSpacer = null;
  let vContent = null;
  let lastRangeStart = -1;
  let lastRangeEnd = -1;
  let scrollRaf = 0;

  function loadColPrefs() {
    try {
      const saved = localStorage.getItem("fp_cols_v1");
      if (saved) {
        const parsed = JSON.parse(saved);
        COLUMNS.forEach((c) => {
          if (!c.always && typeof parsed[c.id] === "boolean") visibleCols[c.id] = parsed[c.id];
        });
      }
    } catch {}
  }

  function saveColPrefs() {
    try { localStorage.setItem("fp_cols_v1", JSON.stringify(visibleCols)); } catch {}
  }

  function ensureVirtualContainers() {
    const rowsEl = document.getElementById("queue-rows");
    if (!vSpacer || !rowsEl.contains(vSpacer)) {
      rowsEl.innerHTML = "";
      vSpacer = document.createElement("div");
      vSpacer.className = "queue-vspacer";
      vContent = document.createElement("div");
      vContent.className = "queue-vcontent";
      vSpacer.appendChild(vContent);
      rowsEl.appendChild(vSpacer);
    }
  }

  function renderHeader() {
    const head = document.getElementById("queue-head");
    head.innerHTML = "";
    COLUMNS.forEach((c) => {
      if (!visibleCols[c.id]) return;
      const cell = document.createElement("div");
      cell.className = "qcol " + c.className;
      if (c.id === "check") {
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.title = "Chọn / bỏ chọn tất cả";
        const allChecked = allItems.length > 0 && allItems.every((it) => it.checked);
        chk.checked = allChecked;
        chk.addEventListener("change", () => callbacks.onToggleAll?.(chk.checked));
        cell.appendChild(chk);
      } else {
        cell.textContent = c.label;
      }
      head.appendChild(cell);
    });
  }

  function applyStatusCell(cell, it) {
    cell.className = "qcol qcol-status";
    cell.removeAttribute("title");
    if (it.password_required) {
      cell.textContent = "Cần mật khẩu";
      cell.classList.add("st-lock");
    } else {
      const [txt, cls] = STATUS_LABELS[it.status] || [it.status, "st-pending"];
      cell.textContent = txt;
      cell.classList.add(cls);
      if (it.error_message) cell.title = it.error_message;
    }
  }

  function createRowEl(it) {
    const row = document.createElement("div");
    row.className = "qrow" + (it.id === selectedId ? " selected" : "");
    row.dataset.id = it.id;
    row.draggable = true;

    COLUMNS.forEach((c) => {
      if (!visibleCols[c.id]) return;
      const cell = document.createElement("div");
      cell.className = "qcol " + c.className;

      if (c.id === "check") {
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = Boolean(it.checked);
        cell.appendChild(chk);
      } else if (c.id === "name") {
        cell.textContent = it.name;
        cell.title = it.error_message ? `${it.path}\nLỗi: ${it.error_message}` : it.path;
      } else if (c.id === "type") {
        const badge = document.createElement("span");
        badge.className = "badge badge-" + it.file_type;
        badge.textContent = TYPE_LABELS[it.file_type] || it.file_type;
        cell.appendChild(badge);
      } else if (c.id === "pages") {
        cell.textContent = it.source_page_count ? String(it.source_page_count) : "—";
      } else if (c.id === "copies") {
        cell.textContent = it.effective_copies + (it.has_override ? "*" : "");
      } else if (c.id === "override") {
        cell.textContent = it.override_summary || "";
        cell.title = it.override_summary || "";
      } else if (c.id === "folder") {
        cell.textContent = it.folder || "";
        cell.title = it.folder || "";
      } else if (c.id === "status") {
        applyStatusCell(cell, it);
      }
      row.appendChild(cell);
    });
    return row;
  }

  function renderVisibleSlice(force) {
    const scrollEl = document.getElementById("queue-scroll");
    if (!scrollEl) return;
    ensureVirtualContainers();

    const total = allItems.length;
    vSpacer.style.height = (total * ROW_H) + "px";

    if (total === 0) {
      vContent.innerHTML = "";
      rowById.clear();
      lastRangeStart = -1;
      lastRangeEnd = -1;
      return;
    }

    const scrollTop = scrollEl.scrollTop || 0;
    const viewH = scrollEl.clientHeight || 600;
    const start = Math.max(0, Math.floor(scrollTop / ROW_H) - OVERSCAN);
    const end = Math.min(total, Math.ceil((scrollTop + viewH) / ROW_H) + OVERSCAN);

    if (!force && start === lastRangeStart && end === lastRangeEnd) return;
    lastRangeStart = start;
    lastRangeEnd = end;

    vContent.style.transform = `translate3d(0, ${start * ROW_H}px, 0)`;
    const frag = document.createDocumentFragment();
    rowById = new Map();
    for (let i = start; i < end; i++) {
      const it = allItems[i];
      const row = createRowEl(it);
      rowById.set(it.id, row);
      frag.appendChild(row);
    }
    vContent.innerHTML = "";
    vContent.appendChild(frag);
  }

  function render(items, currentSelectedId) {
    allItems = items || [];
    selectedId = currentSelectedId;
    itemById = new Map(allItems.map((it) => [it.id, it]));
    renderHeader();

    const emptyEl = document.getElementById("queue-empty");
    if (allItems.length === 0) {
      emptyEl.hidden = false;
      renderVisibleSlice(true);
      return;
    }
    emptyEl.hidden = true;
    renderVisibleSlice(true);
  }

  function setSelected(nextSelectedId) {
    if (nextSelectedId === selectedId) return;
    const prevRow = selectedId ? rowById.get(selectedId) : null;
    if (prevRow) prevRow.classList.remove("selected");
    selectedId = nextSelectedId;
    const nextRow = selectedId ? rowById.get(selectedId) : null;
    if (nextRow) nextRow.classList.add("selected");
  }

  function scrollIntoViewById(id) {
    const idx = allItems.findIndex((it) => it.id === id);
    if (idx < 0) return;
    const scrollEl = document.getElementById("queue-scroll");
    if (!scrollEl) return;
    const top = idx * ROW_H;
    const bottom = top + ROW_H;
    const viewTop = scrollEl.scrollTop;
    const viewBottom = viewTop + (scrollEl.clientHeight || 400);
    if (top < viewTop) scrollEl.scrollTop = top;
    else if (bottom > viewBottom) scrollEl.scrollTop = bottom - (scrollEl.clientHeight || 400);
  }

  function patchItems(updates) {
    if (!Array.isArray(updates) || updates.length === 0) return;
    updates.forEach((u) => {
      if (!u || !u.id) return;
      const it = itemById.get(u.id);
      if (it) {
        if (u.source_page_count !== undefined) it.source_page_count = u.source_page_count;
        if (u.password_required !== undefined) it.password_required = u.password_required;
        if (u.status !== undefined) it.status = u.status;
        if (u.error_message !== undefined) it.error_message = u.error_message;
      }
      const row = rowById.get(u.id);
      if (!row) return;
      const merged = it || u;
      const pagesCell = row.querySelector(".qcol-pages");
      if (pagesCell) {
        pagesCell.textContent = merged.source_page_count ? String(merged.source_page_count) : "—";
      }
      const statusCell = row.querySelector(".qcol-status");
      if (statusCell) {
        applyStatusCell(statusCell, merged);
      }
      const nameCell = row.querySelector(".qcol-name");
      if (nameCell) {
        const path = merged.path || "";
        nameCell.title = merged.error_message ? `${path}\nLỗi: ${merged.error_message}` : path;
      }
    });
  }

  function openCtxMenu(x, y, itemId) {
    ctxItemId = itemId;
    const menu = document.getElementById("ctx-menu");
    menu.hidden = false;
    const maxX = window.innerWidth - 225;
    const maxY = window.innerHeight - 310;
    menu.style.left = Math.max(8, Math.min(x, maxX)) + "px";
    menu.style.top = Math.max(8, Math.min(y, maxY)) + "px";
  }

  function closeMenus() {
    document.getElementById("ctx-menu").hidden = true;
    document.getElementById("col-menu").hidden = true;
  }

  function openColMenu(anchorEl) {
    const menu = document.getElementById("col-menu");
    const list = document.getElementById("col-menu-list");
    list.innerHTML = "";
    COLUMNS.filter((c) => !c.always).forEach((c) => {
      const lbl = document.createElement("label");
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = Boolean(visibleCols[c.id]);
      chk.addEventListener("change", () => {
        visibleCols[c.id] = chk.checked;
        saveColPrefs();
        render(allItems, selectedId);
      });
      const span = document.createElement("span");
      span.textContent = c.label;
      lbl.appendChild(chk);
      lbl.appendChild(span);
      list.appendChild(lbl);
    });
    const rect = anchorEl.getBoundingClientRect();
    menu.hidden = false;
    menu.style.left = Math.max(8, Math.min(rect.left - 120, window.innerWidth - 220)) + "px";
    menu.style.top = rect.bottom + 4 + "px";
  }

  function buildItemModalFields(item) {
    const grid = document.getElementById("item-modal-grid");
    grid.innerHTML = "";
    const ov = item.override || {};

    const specs = [
      { key: "copies", label: "Số bản in", type: "number", placeholder: "Theo chung" },
      {
        key: "paper_size", label: "Khổ giấy", type: "select",
        options: [["", "Theo chung"], ["A4", "A4"], ["A5", "A5"], ["A3", "A3"], ["Letter", "Letter"]],
      },
      {
        key: "duplex", label: "Mặt in", type: "select",
        options: [["", "Theo chung"], ["simplex", "1 mặt"], ["duplex_long", "2 mặt cạnh dài"], ["duplex_short", "2 mặt cạnh ngắn"]],
      },
      {
        key: "orientation", label: "Hướng giấy", type: "select",
        options: [["", "Theo chung"], ["auto", "Tự động"], ["portrait", "Khổ dọc"], ["landscape", "Khổ ngang"]],
      },
      {
        key: "scale", label: "Tỷ lệ", type: "select",
        options: [["", "Theo chung"], ["fit", "Vừa trang"], ["shrink", "Chỉ thu nhỏ trang quá khổ"], ["actual", "Kích thước gốc"]],
      },
      {
        key: "color", label: "Màu sắc", type: "select",
        options: [["", "Theo chung"], ["monochrome", "Đen trắng"], ["color", "In màu"]],
      },
      {
        key: "page_range_mode", label: "Khoảng trang", type: "select",
        options: [["", "Theo chung"], ["all", "Tất cả"], ["first", "Chỉ trang đầu"], ["odd", "Trang lẻ"], ["even", "Trang chẵn"], ["custom", "Tùy chỉnh"]],
      },
      { key: "page_range_custom", label: "Trang tùy chỉnh", type: "text", placeholder: "vd: 1-3, 5" },
    ];

    specs.forEach((sp) => {
      const grp = document.createElement("div");
      grp.className = "form-group";
      const lbl = document.createElement("label");
      lbl.textContent = sp.label;
      grp.appendChild(lbl);

      let el;
      if (sp.type === "select") {
        el = document.createElement("select");
        el.className = "select";
        sp.options.forEach(([v, t]) => {
          const o = document.createElement("option");
          o.value = v;
          o.textContent = t;
          el.appendChild(o);
        });
        el.value = ov[sp.key] ?? "";
      } else if (sp.type === "number") {
        el = document.createElement("input");
        el.type = "number";
        el.min = "1";
        el.max = "99";
        el.className = "input";
        el.placeholder = sp.placeholder || "";
        el.value = ov[sp.key] ?? "";
      } else {
        el = document.createElement("input");
        el.type = "text";
        el.className = "input";
        el.placeholder = sp.placeholder || "";
        el.value = ov[sp.key] ?? "";
      }
      el.dataset.key = sp.key;
      grp.appendChild(el);
      grid.appendChild(grp);
    });
  }

  function readItemModalValues() {
    const out = {};
    document.querySelectorAll("#item-modal-grid [data-key]").forEach((el) => {
      const k = el.dataset.key;
      const v = el.value.trim();
      if (v === "") out[k] = null;
      else if (k === "copies") out[k] = Math.max(1, Math.min(99, parseInt(v, 10) || 1));
      else out[k] = v;
    });
    return out;
  }

  function openItemModal(itemId) {
    const idx = allItems.findIndex((it) => it.id === itemId);
    if (idx < 0) return;
    modalItemId = itemId;
    const item = allItems[idx];
    document.getElementById("item-modal-name").textContent = item.name;
    document.getElementById("item-modal-pos").textContent = `File ${idx + 1} / ${allItems.length}`;
    document.getElementById("item-btn-prev").disabled = idx <= 0;
    document.getElementById("item-btn-next").disabled = idx >= allItems.length - 1;
    buildItemModalFields(item);
    document.getElementById("item-modal").hidden = false;
  }

  function closeItemModal() {
    document.getElementById("item-modal").hidden = true;
    modalItemId = null;
  }

  function init(cbs) {
    callbacks = cbs || {};
    loadColPrefs();

    const scrollEl = document.getElementById("queue-scroll");
    if (scrollEl) {
      scrollEl.addEventListener("scroll", () => {
        if (!scrollRaf) {
          scrollRaf = requestAnimationFrame(() => {
            scrollRaf = 0;
            renderVisibleSlice(false);
          });
        }
      }, { passive: true });
    }

    window.addEventListener("resize", () => renderVisibleSlice(false));

    const rowsEl = document.getElementById("queue-rows");
    rowsEl.addEventListener("click", (e) => {
      if (e.target.tagName === "INPUT") return;
      const row = e.target.closest(".qrow");
      if (!row) return;
      callbacks.onSelect?.(row.dataset.id);
    });
    rowsEl.addEventListener("dblclick", (e) => {
      const row = e.target.closest(".qrow");
      if (!row) return;
      callbacks.onOpenPreview?.(row.dataset.id);
    });
    rowsEl.addEventListener("contextmenu", (e) => {
      const row = e.target.closest(".qrow");
      if (!row) return;
      e.preventDefault();
      const id = row.dataset.id;
      callbacks.onSelect?.(id);
      openCtxMenu(e.clientX, e.clientY, id);
    });
    rowsEl.addEventListener("change", (e) => {
      const input = e.target;
      if (input.tagName !== "INPUT" || input.type !== "checkbox") return;
      const row = input.closest(".qrow");
      if (!row) return;
      const it = itemById.get(row.dataset.id);
      if (it) it.checked = input.checked;
      callbacks.onToggleItem?.(row.dataset.id, input.checked);
    });
    rowsEl.addEventListener("dragstart", (e) => {
      const row = e.target.closest(".qrow");
      if (!row) return;
      dragItemId = row.dataset.id;
      row.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", dragItemId); } catch {}
    });
    rowsEl.addEventListener("dragend", (e) => {
      const row = e.target.closest(".qrow");
      if (row) row.classList.remove("dragging");
      dragItemId = null;
      rowsEl.querySelectorAll(".drop-above, .drop-below").forEach((el) => {
        el.classList.remove("drop-above", "drop-below");
      });
    });
    rowsEl.addEventListener("dragover", (e) => {
      const row = e.target.closest(".qrow");
      if (!row) return;
      const id = row.dataset.id;
      if (!dragItemId || dragItemId === id) return;
      e.preventDefault();
      const rect = row.getBoundingClientRect();
      const above = e.clientY < rect.top + rect.height / 2;
      row.classList.toggle("drop-above", above);
      row.classList.toggle("drop-below", !above);
    });
    rowsEl.addEventListener("dragleave", (e) => {
      const row = e.target.closest(".qrow");
      if (!row) return;
      if (!e.relatedTarget || !row.contains(e.relatedTarget)) {
        row.classList.remove("drop-above", "drop-below");
      }
    });
    rowsEl.addEventListener("drop", (e) => {
      const row = e.target.closest(".qrow");
      if (!row) return;
      const id = row.dataset.id;
      if (!dragItemId || dragItemId === id) return;
      e.preventDefault();
      const rect = row.getBoundingClientRect();
      const above = e.clientY < rect.top + rect.height / 2;
      const srcId = dragItemId;
      dragItemId = null;
      row.classList.remove("drop-above", "drop-below");
      callbacks.onReorder?.(srcId, id, above);
    });

    // Keyboard navigation when not typing in an input or modal
    window.addEventListener("keydown", (e) => {
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (document.querySelector(".modal-backdrop:not([hidden])")) return;
      if (!allItems.length) return;

      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const curIdx = allItems.findIndex((it) => it.id === selectedId);
        const delta = e.key === "ArrowDown" ? 1 : -1;
        const nextIdx = curIdx < 0 ? 0 : Math.max(0, Math.min(allItems.length - 1, curIdx + delta));
        const nextItem = allItems[nextIdx];
        if (nextItem && nextItem.id !== selectedId) {
          scrollIntoViewById(nextItem.id);
          callbacks.onSelect?.(nextItem.id);
        }
      } else if (e.key === " " && selectedId) {
        const it = itemById.get(selectedId);
        if (it) {
          e.preventDefault();
          it.checked = !it.checked;
          const row = rowById.get(selectedId);
          const chk = row ? row.querySelector('input[type="checkbox"]') : null;
          if (chk) chk.checked = it.checked;
          callbacks.onToggleItem?.(it.id, it.checked);
        }
      } else if (e.key === "Delete" && selectedId) {
        e.preventDefault();
        callbacks.onRemoveItem?.(selectedId);
      } else if (e.key === "Enter" && selectedId) {
        e.preventDefault();
        callbacks.onOpenPreview?.(selectedId);
      }
    });

    document.addEventListener("click", (e) => {
      if (!e.target.closest("#ctx-menu") && !e.target.closest("#col-menu") && !e.target.closest("#btn-columns")) {
        closeMenus();
      }
    });
    document.getElementById("btn-columns").addEventListener("click", (e) => {
      e.stopPropagation();
      const colMenu = document.getElementById("col-menu");
      if (!colMenu.hidden) closeMenus();
      else openColMenu(e.currentTarget);
    });

    const bindCtx = (id, fn) => {
      document.getElementById(id).addEventListener("click", () => {
        const targetId = ctxItemId;
        closeMenus();
        if (targetId || id === "ctx-remove-done") fn(targetId);
      });
    };
    bindCtx("ctx-preview", (id) => callbacks.onOpenPreview?.(id));
    bindCtx("ctx-item-settings", (id) => openItemModal(id));
    bindCtx("ctx-open", (id) => callbacks.onOpenFile?.(id));
    bindCtx("ctx-reveal", (id) => callbacks.onRevealFile?.(id));
    bindCtx("ctx-move-up", (id) => callbacks.onMoveItem?.(id, -1));
    bindCtx("ctx-move-down", (id) => callbacks.onMoveItem?.(id, 1));
    bindCtx("ctx-reset-status", (id) => callbacks.onResetStatus?.(id));
    bindCtx("ctx-system-queue", () => callbacks.onSystemQueue?.());
    bindCtx("ctx-remove-done", () => callbacks.onRemoveDone?.());
    bindCtx("ctx-remove", (id) => callbacks.onRemoveItem?.(id));

    document.getElementById("item-btn-save").addEventListener("click", async () => {
      if (!modalItemId) return;
      await callbacks.onSaveOverride?.(modalItemId, readItemModalValues());
      closeItemModal();
    });
    document.getElementById("item-btn-reset").addEventListener("click", async () => {
      if (!modalItemId) return;
      await callbacks.onResetOverride?.(modalItemId);
      closeItemModal();
    });
    document.getElementById("item-btn-prev").addEventListener("click", async () => {
      const idx = allItems.findIndex((it) => it.id === modalItemId);
      if (idx > 0) {
        await callbacks.onSaveOverride?.(modalItemId, readItemModalValues());
        openItemModal(allItems[idx - 1].id);
      }
    });
    document.getElementById("item-btn-next").addEventListener("click", async () => {
      const idx = allItems.findIndex((it) => it.id === modalItemId);
      if (idx >= 0 && idx < allItems.length - 1) {
        await callbacks.onSaveOverride?.(modalItemId, readItemModalValues());
        openItemModal(allItems[idx + 1].id);
      }
    });
    document.getElementById("item-modal").addEventListener("click", (e) => {
      if (e.target.id === "item-modal") closeItemModal();
    });
  }

  window.FPQueue = { init, render, setSelected, patchItems, openItemModal, closeMenus };
})();
