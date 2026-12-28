// FastPrint Main App Controller
(function () {
  let state = {
    version: "1.0.0",
    settings: {},
    printers: [],
    items: [],
    total_items: 0,
    checked_count: 0,
    known_pages: 0,
    locked_count: 0,
    office_available: true,
    watch_active: false,
    printing: false,
    paused: false,
    estimated_subjobs: 0,
    preconverting_count: 0,
  };
  let selectedId = null;
  let searchText = "";
  let filterType = "";
  let lastFailedIds = [];
  let confirmResolver = null;
  let lastPrinterSig = "";
  let logScrollRaf = 0;
  let searchDebounce = 0;

  function showError(msg) {
    document.getElementById("error-text").textContent = msg;
    document.getElementById("error-bar").hidden = false;
  }

  function showWarn(msg) {
    document.getElementById("warn-text").textContent = msg;
    document.getElementById("warn-bar").hidden = false;
  }

  function scheduleLogScroll() {
    const dr = document.getElementById("log-drawer");
    if (dr && dr.classList.contains("collapsed")) return;
    if (logScrollRaf) return;
    logScrollRaf = requestAnimationFrame(() => {
      logScrollRaf = 0;
      const body = document.getElementById("log-body");
      if (body) body.scrollTop = body.scrollHeight;
    });
  }

  function makeLogNode(level, message) {
    const line = document.createElement("div");
    const lvl = (level || "INFO").toUpperCase();
    line.className = lvl === "ERROR" || lvl === "CRITICAL"
      ? "log-line-error"
      : lvl === "WARNING" ? "log-line-warn" : "log-line-info";
    line.textContent = message;
    return line;
  }

  function appendLog(level, message) {
    const body = document.getElementById("log-body");
    body.appendChild(makeLogNode(level, message));
    while (body.childNodes.length > 300) body.removeChild(body.firstChild);
    scheduleLogScroll();
  }

  function appendLogBatch(entries) {
    if (!Array.isArray(entries) || entries.length === 0) return;
    const body = document.getElementById("log-body");
    const frag = document.createDocumentFragment();
    entries.forEach((e) => frag.appendChild(makeLogNode(e.level, e.message)));
    body.appendChild(frag);
    while (body.childNodes.length > 300) body.removeChild(body.firstChild);
    scheduleLogScroll();
  }

  function confirmDialog(title, text, okLabel) {
    return new Promise((resolve) => {
      confirmResolver = resolve;
      document.getElementById("confirm-title").textContent = title;
      document.getElementById("confirm-text").textContent = text;
      document.getElementById("confirm-ok").textContent = okLabel || "Đồng ý";
      document.getElementById("confirm-modal").hidden = false;
    });
  }

  function updatePrinterUI() {
    const sel = document.getElementById("printer-select");
    const current = state.settings.printer_name || "";
    const sig = (state.printers || []).map((p) => `${p.name}|${p.is_default ? 1 : 0}`).join("\n");
    if (!state.printers || state.printers.length === 0) {
      if (lastPrinterSig !== "__EMPTY__") {
        lastPrinterSig = "__EMPTY__";
        sel.innerHTML = "";
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "(Không tìm thấy máy in)";
        sel.appendChild(opt);
      }
      document.getElementById("printer-status-text").textContent = "Chưa có máy in";
      document.getElementById("printer-status-dot").className = "status-dot error";
      return;
    }

    if (sig !== lastPrinterSig) {
      lastPrinterSig = sig;
      sel.innerHTML = "";
      state.printers.forEach((p) => {
        const opt = document.createElement("option");
        opt.value = p.name;
        opt.textContent = p.is_default ? `${p.name} (Mặc định)` : p.name;
        sel.appendChild(opt);
      });
    }
    if (state.printers.some((p) => p.name === current)) sel.value = current;
    else sel.value = state.printers[0].name;

    const info = state.printers.find((p) => p.name === sel.value);
    const baseText = info ? info.status_text : "Sẵn sàng";
    const jobs = info && info.jobs_count ? info.jobs_count : 0;
    const stText = jobs > 0 ? `${baseText} • ${jobs} lệnh chờ` : baseText;
    document.getElementById("printer-status-text").textContent = stText;
    const dot = document.getElementById("printer-status-dot");
    if (/lỗi|hết|kẹt|ngoại tuyến/i.test(baseText)) dot.className = "status-dot error";
    else if (/tạm dừng|kiểm tra/i.test(baseText)) dot.className = "status-dot warn";
    else if (/đang in/i.test(baseText) || jobs > 0) dot.className = "status-dot busy";
    else dot.className = "status-dot";
  }

  function updateCountersAndButtons() {
    document.getElementById("app-version").textContent = "v" + (state.version || "1.0.0");
    document.getElementById("queue-count").textContent =
      state.items.length === state.total_items
        ? `${state.total_items} tệp`
        : `${state.items.length} / ${state.total_items} tệp`;

    const checked = state.checked_count || 0;
    const known = state.known_pages || 0;
    const isDuplex = state.settings.duplex && state.settings.duplex !== "simplex";
    const copies = Math.max(1, state.settings.copies || 1);
    const estSheets = isDuplex ? Math.ceil(known / 2) : known;

    document.getElementById("counter-main").textContent = `${checked} tệp • ${known > 0 ? known : "—"} trang`;
    document.getElementById("counter-sub").textContent =
      checked === 0
        ? "Chưa chọn tài liệu"
        : known > 0
          ? `~${estSheets} tờ giấy • ${state.settings.paper_size || "A4"} • ${isDuplex ? "2 mặt" : "1 mặt"} • ${copies} bản`
          : `${state.settings.paper_size || "A4"} • ${isDuplex ? "2 mặt" : "1 mặt"} • Bấm In để đếm chính xác`;

    const counterHint = document.getElementById("counter-hint");
    if (counterHint) {
      const preCount = Number(state.preconverting_count || 0);
      const estJobs = Number(state.estimated_subjobs || 0);
      const isMerged = (state.settings.dispatch_mode || "merged") === "merged";
      const isPipeline = Boolean(state.settings.pipeline_print);
      const hasCover = Boolean(state.settings.cover_sheet);
      const waitIdle = Boolean(state.settings.wait_printer_idle);
      if (preCount > 0 && !state.printing) {
        counterHint.textContent = `Đang chuẩn bị sẵn (${preCount} tệp)...`;
        counterHint.className = "counter-hint";
        counterHint.hidden = false;
      } else if (!isMerged || isPipeline) {
        counterHint.textContent = "⚠ Đang tách nhiều lệnh — máy in dùng chung có thể bị lẫn giấy";
        counterHint.className = "counter-hint warn";
        counterHint.hidden = false;
      } else if (isMerged && estJobs > 1) {
        counterHint.textContent = `⚠ Sẽ tách thành ${estJobs} lệnh in (có file ghi đè khác cài đặt)`;
        counterHint.className = "counter-hint warn";
        counterHint.hidden = false;
      } else if (hasCover || waitIdle) {
        const guards = [];
        if (hasCover) guards.push("tờ bìa");
        if (waitIdle) guards.push("chờ spooler trống");
        counterHint.textContent = `Gộp 1 lệnh an toàn • ${guards.join(" + ")}`;
        counterHint.className = "counter-hint";
        counterHint.hidden = false;
      } else {
        counterHint.hidden = true;
      }
    }

    const btnPrint = document.getElementById("btn-print");
    const titleEl = document.getElementById("print-btn-title");
    const pauseBtn = document.getElementById("btn-pause");
    if (state.printing) {
      btnPrint.disabled = false;
      btnPrint.classList.add("is-stopping");
      titleEl.textContent = "DỪNG IN";
      pauseBtn.hidden = false;
      pauseBtn.textContent = state.paused ? "Tiếp tục" : "Tạm dừng";
    } else {
      btnPrint.classList.remove("is-stopping");
      titleEl.textContent = "BẮT ĐẦU IN";
      btnPrint.disabled = checked === 0 || !document.getElementById("printer-select").value;
      pauseBtn.hidden = true;
    }

    // Watch folder indicator
    const wBtn = document.getElementById("btn-watch");
    const wPill = document.getElementById("watch-pill");
    wBtn.classList.toggle("active", Boolean(state.watch_active));
    wPill.textContent = state.watch_active ? "BẬT" : "TẮT";

    // Locked PDF banner
    const pwBar = document.getElementById("password-bar");
    if (state.locked_count > 0) {
      document.getElementById("password-bar-text").textContent =
        `Có ${state.locked_count} file PDF được bảo vệ bằng mật khẩu — nhập mật khẩu để xem trước và in.`;
      pwBar.hidden = false;
    } else {
      pwBar.hidden = true;
    }

    // Office warning banner
    const officeBar = document.getElementById("office-bar");
    if (!state.office_available && state.items.some((it) => it.file_type === "excel" || it.file_type === "word")) {
      officeBar.hidden = false;
    } else {
      officeBar.hidden = true;
    }

    document.getElementById("sort-mode").value = state.settings.sort_mode || "manual";
  }

  function applyState(nextState) {
    if (!nextState) return;
    state = nextState;
    updatePrinterUI();
    updateCountersAndButtons();
    window.FPQueue.render(state.items, selectedId);

    if (selectedId && !state.items.some((it) => it.id === selectedId)) {
      selectedId = state.items.length > 0 ? state.items[0].id : null;
      window.FPPreview.load(selectedId, 1, false);
    }
  }

  async function refreshState() {
    try {
      const next = await window.FPBridge.call("get_state", searchText, filterType);
      applyState(next);
    } catch (err) {
      showError(err.message || String(err));
    }
  }

  async function handlePrintOrStop() {
    if (state.printing) {
      await window.FPBridge.call("cancel_print");
      return;
    }
    const printer = document.getElementById("printer-select").value;
    if (!printer) {
      showWarn("Vui lòng chọn máy in trước khi bắt đầu.");
      return;
    }
    document.getElementById("report-panel").hidden = true;
    document.getElementById("progress-box").hidden = false;
    document.getElementById("progress-stage").textContent = "Đang kiểm tra trước (pre-flight)...";
    document.getElementById("progress-fill").style.width = "0%";
    try {
      await window.FPBridge.call("start_print");
    } catch (err) {
      showError(err.message || String(err));
    }
  }

  function openWatchModal() {
    document.getElementById("watch-dir-input").value = state.settings.watch_folder_path || "";
    document.getElementById("watch-recursive").checked = Boolean(state.settings.watch_recursive);
    document.getElementById("watch-debounce").value = String(state.settings.watch_debounce_seconds || 2.5);
    const btn = document.getElementById("watch-toggle-btn");
    btn.textContent = state.watch_active ? "Dừng theo dõi" : "Bắt đầu theo dõi";
    btn.className = state.watch_active ? "btn btn-danger" : "btn btn-primary";
    document.getElementById("watch-modal").hidden = false;
  }

  function bindEvents() {
    // Notices
    document.getElementById("error-close").addEventListener("click", () => {
      document.getElementById("error-bar").hidden = true;
    });
    document.getElementById("warn-close").addEventListener("click", () => {
      document.getElementById("warn-bar").hidden = true;
    });
    document.getElementById("office-close").addEventListener("click", () => {
      document.getElementById("office-bar").hidden = true;
    });

    // Rail buttons
    document.getElementById("btn-add-files").addEventListener("click", async () => {
      const next = await window.FPBridge.call("pick_files");
      applyState(next);
      if (!selectedId && state.items.length > 0) {
        selectedId = state.items[0].id;
        window.FPPreview.load(selectedId, 1, false);
      }
    });
    document.getElementById("btn-add-folder").addEventListener("click", async () => {
      const next = await window.FPBridge.call("pick_folder");
      applyState(next);
    });
    document.getElementById("printer-select").addEventListener("change", async (e) => {
      const updated = await window.FPBridge.call("update_settings", { printer_name: e.target.value });
      state.settings = updated;
      updatePrinterUI();
      updateCountersAndButtons();
      if (selectedId) window.FPPreview.load(selectedId, 1, false);
    });
    document.getElementById("btn-refresh-printers").addEventListener("click", async () => {
      const printers = await window.FPBridge.call("refresh_printers");
      state.printers = printers;
      updatePrinterUI();
    });
    document.getElementById("btn-printer-props").addEventListener("click", () => {
      window.FPBridge.call("open_printer_properties", document.getElementById("printer-select").value);
    });
    document.getElementById("btn-test-page").addEventListener("click", () => {
      window.FPBridge.call("print_test_page", document.getElementById("printer-select").value);
    });

    document.getElementById("btn-print").addEventListener("click", handlePrintOrStop);
    document.getElementById("btn-pause").addEventListener("click", async () => {
      const paused = await window.FPBridge.call("toggle_pause");
      state.paused = paused;
      updateCountersAndButtons();
    });

    document.getElementById("btn-settings").addEventListener("click", () => {
      window.FPSettingsModal.open(state.settings, (updated) => {
        state.settings = updated;
        refreshState();
        if (selectedId) window.FPPreview.load(selectedId, 1, false);
      });
    });

    // Toolbar (instant client filter + debounced Python sync)
    document.getElementById("search-input").addEventListener("input", (e) => {
      searchText = e.target.value;
      const needle = searchText.trim().toLowerCase();
      const filtered = (state.items || []).filter((it) => {
        if (filterType && it.file_type !== filterType) return false;
        if (!needle) return true;
        return (it.name || "").toLowerCase().includes(needle) || (it.path || "").toLowerCase().includes(needle);
      });
      window.FPQueue.render(filtered, selectedId);
      clearTimeout(searchDebounce);
      searchDebounce = setTimeout(refreshState, 150);
    });
    document.getElementById("filter-type").addEventListener("change", (e) => {
      filterType = e.target.value;
      refreshState();
    });
    document.getElementById("sort-mode").addEventListener("change", async (e) => {
      applyState(await window.FPBridge.call("set_sort_mode", e.target.value));
    });
    document.getElementById("btn-open-queue").addEventListener("click", async () => {
      if (state.total_items > 0) {
        const ok = await confirmDialog("Mở danh sách hàng đợi", "Mở danh sách mới sẽ thay thế hàng đợi hiện tại. Tiếp tục?");
        if (!ok) return;
      }
      applyState(await window.FPBridge.call("load_queue_dialog"));
    });
    document.getElementById("btn-save-queue").addEventListener("click", () => {
      window.FPBridge.call("save_queue_dialog");
    });
    document.getElementById("btn-clear-queue").addEventListener("click", async () => {
      if (state.total_items === 0) return;
      const ok = await confirmDialog("Xóa hàng đợi", `Xóa toàn bộ ${state.total_items} file trong hàng đợi?`);
      if (!ok) return;
      selectedId = null;
      applyState(await window.FPBridge.call("clear_queue"));
      window.FPPreview.load(null, 1, false);
    });
    document.getElementById("btn-open-logs").addEventListener("click", () => window.FPBridge.call("open_logs_dir"));
    document.getElementById("btn-export-diag").addEventListener("click", () => window.FPBridge.call("export_diagnostic_zip"));
    document.getElementById("btn-guide").addEventListener("click", () => window.FPBridge.call("open_user_guide"));

    // Log drawer
    document.getElementById("log-toggle").addEventListener("click", () => {
      const dr = document.getElementById("log-drawer");
      const collapsed = dr.classList.toggle("collapsed");
      document.getElementById("log-toggle-hint").textContent = collapsed ? "Bấm để mở ▴" : "Bấm để thu gọn ▾";
    });

    // Report panel
    document.getElementById("report-close").addEventListener("click", () => {
      document.getElementById("report-panel").hidden = true;
    });
    document.getElementById("btn-retry-failed").addEventListener("click", async () => {
      if (lastFailedIds.length === 0) return;
      applyState(await window.FPBridge.call("select_only_items", lastFailedIds));
      document.getElementById("report-panel").hidden = true;
      handlePrintOrStop();
    });

    // Watch Folder modal
    document.getElementById("btn-watch").addEventListener("click", openWatchModal);
    document.getElementById("watch-close").addEventListener("click", () => {
      document.getElementById("watch-modal").hidden = true;
    });
    document.getElementById("watch-pick-dir").addEventListener("click", async () => {
      const picked = await window.FPBridge.call("pick_watch_folder");
      if (picked) document.getElementById("watch-dir-input").value = picked;
    });
    document.getElementById("watch-open-done").addEventListener("click", () => {
      window.FPBridge.call("open_watch_subdir", document.getElementById("watch-dir-input").value, "Da_In");
    });
    document.getElementById("watch-open-err").addEventListener("click", () => {
      window.FPBridge.call("open_watch_subdir", document.getElementById("watch-dir-input").value, "Loi");
    });
    document.getElementById("watch-toggle-btn").addEventListener("click", async () => {
      try {
        if (state.watch_active) {
          applyState(await window.FPBridge.call("stop_watch_folder"));
        } else {
          const dir = document.getElementById("watch-dir-input").value.trim();
          const rec = document.getElementById("watch-recursive").checked;
          const deb = parseFloat(document.getElementById("watch-debounce").value) || 2.5;
          if (!dir) { showWarn("Vui lòng chọn thư mục cần theo dõi."); return; }
          applyState(await window.FPBridge.call("start_watch_folder", dir, rec, deb));
        }
        document.getElementById("watch-modal").hidden = true;
      } catch (err) {
        showError(err.message || String(err));
      }
    });

    // Password modal
    document.getElementById("btn-password-enter").addEventListener("click", () => {
      document.getElementById("password-input").value = "";
      document.getElementById("password-error").hidden = true;
      document.getElementById("password-modal").hidden = false;
      setTimeout(() => document.getElementById("password-input").focus(), 40);
    });
    document.getElementById("password-cancel").addEventListener("click", () => {
      document.getElementById("password-modal").hidden = true;
    });
    document.getElementById("password-ok").addEventListener("click", async () => {
      const pwd = document.getElementById("password-input").value;
      const all = document.getElementById("password-apply-all").checked;
      const res = await window.FPBridge.call("submit_pdf_password", pwd, all);
      if (res && res.unlocked > 0) {
        document.getElementById("password-modal").hidden = true;
        refreshState();
        if (selectedId) window.FPPreview.load(selectedId, 1, false);
      } else {
        const err = document.getElementById("password-error");
        err.textContent = "Mật khẩu chưa mở khóa được file nào. Vui lòng kiểm tra lại.";
        err.hidden = false;
      }
    });

    // Manual Duplex modal
    document.getElementById("duplex-continue").addEventListener("click", () => {
      document.getElementById("duplex-modal").hidden = true;
      window.FPBridge.call("respond_manual_duplex", true);
    });
    document.getElementById("duplex-cancel").addEventListener("click", () => {
      document.getElementById("duplex-modal").hidden = true;
      window.FPBridge.call("respond_manual_duplex", false);
    });

    // Confirm modal
    document.getElementById("confirm-ok").addEventListener("click", () => {
      document.getElementById("confirm-modal").hidden = true;
      const r = confirmResolver; confirmResolver = null;
      if (r) r(true);
    });
    document.getElementById("confirm-cancel").addEventListener("click", () => {
      document.getElementById("confirm-modal").hidden = true;
      const r = confirmResolver; confirmResolver = null;
      if (r) r(false);
    });

    // Drag overlay visual cue
    let dragDepth = 0;
    window.addEventListener("dragenter", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
        dragDepth++;
        document.getElementById("dropzone").hidden = false;
      }
    });
    window.addEventListener("dragover", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
      }
    });
    window.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) document.getElementById("dropzone").hidden = true;
    });
    window.addEventListener("drop", () => {
      dragDepth = 0;
      document.getElementById("dropzone").hidden = true;
    });

    // Global keyboard shortcuts
    window.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === "p") {
        e.preventDefault();
        if (!document.getElementById("btn-print").disabled) handlePrintOrStop();
      } else if (e.ctrlKey && e.key.toLowerCase() === "o") {
        e.preventDefault();
        document.getElementById("btn-add-files").click();
      } else if (e.ctrlKey && e.key.toLowerCase() === "f") {
        e.preventDefault();
        const s = document.getElementById("search-input");
        s.focus();
        s.select();
      } else if (e.key === "Escape") {
        window.FPQueue.closeMenus();
        const modals = ["settings-modal", "item-modal", "watch-modal", "password-modal"];
        for (const mid of modals) {
          const el = document.getElementById(mid);
          if (el && !el.hidden) { el.hidden = true; break; }
        }
      }
    });

    // Python push events
    window.FPBridge.on("state", applyState);
    window.FPBridge.on("statusPatched", (patch) => {
      if (!patch) return;
      if (Array.isArray(patch.items) && patch.items.length > 0) {
        const map = new Map(patch.items.map((x) => [x.id, x]));
        state.items.forEach((it) => {
          const u = map.get(it.id);
          if (u) {
            if (u.source_page_count !== undefined) it.source_page_count = u.source_page_count;
            if (u.password_required !== undefined) it.password_required = u.password_required;
            if (u.status !== undefined) it.status = u.status;
            if (u.error_message !== undefined) it.error_message = u.error_message;
          }
        });
        window.FPQueue.patchItems(patch.items);
      }
      if (typeof patch.known_pages === "number") state.known_pages = patch.known_pages;
      if (typeof patch.locked_count === "number") state.locked_count = patch.locked_count;
      if (typeof patch.estimated_subjobs === "number") state.estimated_subjobs = patch.estimated_subjobs;
      if (typeof patch.preconverting_count === "number") state.preconverting_count = patch.preconverting_count;
      updateCountersAndButtons();
    });
    window.FPBridge.on("logBatch", appendLogBatch);
    window.FPBridge.on("itemsPatched", (patch) => {
      if (!patch || !Array.isArray(patch.items)) return;
      const map = new Map(patch.items.map((x) => [x.id, x]));
      state.items.forEach((it) => {
        const u = map.get(it.id);
        if (u) {
          it.source_page_count = u.source_page_count;
          it.password_required = u.password_required;
          it.status = u.status;
          it.error_message = u.error_message;
        }
      });
      if (typeof patch.known_pages === "number") state.known_pages = patch.known_pages;
      if (typeof patch.locked_count === "number") state.locked_count = patch.locked_count;
      window.FPQueue.patchItems(patch.items);
      updateCountersAndButtons();
    });
    window.FPBridge.on("logLine", (d) => appendLog(d.level, d.message));
    window.FPBridge.on("warnNotice", (d) => {
      if (d && d.message) showWarn(d.message);
    });
    window.FPBridge.on("progress", (p) => {
      document.getElementById("progress-box").hidden = false;
      document.getElementById("progress-stage").textContent = p.stage || "";
      const total = Math.max(1, p.total || 1);
      const done = Math.min(total, p.done || 0);
      const pct = Math.round((done / total) * 100);
      document.getElementById("progress-fill").style.width = pct + "%";
      document.getElementById("progress-count").textContent = `${p.done || 0} / ${p.total || 0}`;
      document.getElementById("progress-pct").textContent = pct + "%";
    });
    window.FPBridge.on("manualDuplexPrompt", (d) => {
      document.getElementById("duplex-text").textContent =
        `Đã in xong mặt 1 (trang lẻ) của "${d.label || "tài liệu"}". Vui lòng lấy xấp giấy ra, lật mặt và đặt lại vào khay giấy, sau đó bấm Tiếp tục để in mặt 2.`;
      document.getElementById("duplex-modal").hidden = false;
    });
    window.FPBridge.on("confirmPrompt", async (d) => {
      const ok = await confirmDialog(d.title || "Xác nhận", d.message || "", d.ok_label);
      window.FPBridge.call("respond_confirm", d.id, ok);
    });
    window.FPBridge.on("batchComplete", (rep) => {
      document.getElementById("progress-fill").style.width = "100%";
      document.getElementById("progress-pct").textContent = "100%";
      const panel = document.getElementById("report-panel");
      document.getElementById("report-title").textContent = rep.cancelled
        ? "Đã hủy lô in"
        : rep.failed_count > 0 ? "Hoàn tất (có file lỗi)" : "In hoàn tất thành công!";
      document.getElementById("report-stats").textContent =
        `Thành công: ${rep.success_count || 0} • Lỗi: ${rep.failed_count || 0} • Tổng trang: ${rep.total_pages || 0}`;
      const list = document.getElementById("report-list");
      list.innerHTML = "";
      lastFailedIds = (rep.failed_items || []).map((x) => x.id);
      (rep.failed_items || []).forEach((x) => {
        const div = document.createElement("div");
        div.textContent = `• ${x.name}: ${x.error}`;
        list.appendChild(div);
      });
      document.getElementById("btn-retry-failed").hidden = lastFailedIds.length === 0;
      panel.hidden = false;
      refreshState();
    });
    window.FPBridge.on("scanProgress", (s) => {
      const ov = document.getElementById("scan-overlay");
      if (s.active) {
        ov.hidden = false;
        document.getElementById("scan-text").textContent = s.text || "Đang quét...";
      } else {
        ov.hidden = true;
      }
    });
  }

  window.FPApp = { showError, showWarn, confirm: confirmDialog, refreshState };

  window.FPBridge.ready(async () => {
    window.FPSettingsModal.init();
    window.FPPreview.init();
    window.FPQueue.init({
      onSelect: (id) => {
        selectedId = id;
        window.FPQueue.setSelected(id);
        window.FPPreview.load(id, 1, false);
      },
      onOpenPreview: (id) => window.FPPreview.openModal(id),
      onToggleItem: async (id, checked) => applyState(await window.FPBridge.call("set_item_checked", id, checked)),
      onToggleAll: async (checked) => applyState(await window.FPBridge.call("set_all_checked", checked)),
      onReorder: async (srcId, targetId, above) => {
        applyState(await window.FPBridge.call("reorder_item", srcId, targetId, above));
      },
      onMoveItem: async (id, delta) => applyState(await window.FPBridge.call("move_item", id, delta)),
      onRemoveItem: async (id) => applyState(await window.FPBridge.call("remove_item", id)),
      onRemoveDone: async () => applyState(await window.FPBridge.call("remove_done_items")),
      onResetStatus: async (id) => applyState(await window.FPBridge.call("reset_item_status", id)),
      onSaveOverride: async (id, ov) => {
        applyState(await window.FPBridge.call("update_item_override", id, ov));
        if (selectedId === id) window.FPPreview.load(id, 1, false);
      },
      onResetOverride: async (id) => {
        applyState(await window.FPBridge.call("reset_item_override", id));
        if (selectedId === id) window.FPPreview.load(id, 1, false);
      },
      onOpenFile: (id) => window.FPBridge.call("open_item_file", id),
      onRevealFile: (id) => window.FPBridge.call("reveal_item_file", id),
      onSystemQueue: () => window.FPBridge.call("open_system_print_queue", document.getElementById("printer-select").value),
    });
    bindEvents();
    await refreshState();
    const recent = await window.FPBridge.call("get_recent_logs");
    if (Array.isArray(recent)) recent.slice(-80).forEach((line) => appendLog("INFO", line));
  });
})();
