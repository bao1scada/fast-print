// FastPrint Searchable Settings Modal (cross-tab instant filtering)
(function () {
  const TABS = [
    { id: "print", label: "In ấn chung" },
    { id: "excel", label: "Excel & Tài liệu" },
    { id: "batch", label: "Gộp lệnh & An toàn" },
    { id: "system", label: "Hệ thống & Nhật ký" },
  ];

  const FIELDS = [
    {
      key: "paper_size", tab: "print", label: "Khổ giấy mặc định",
      hint: "Áp dụng cho mọi file chưa ghi đè riêng", type: "select",
      options: [{ value: "A4", label: "A4 (210 × 297 mm)" }, { value: "A5", label: "A5 (148 × 210 mm)" }],
      keywords: "kho giay a4 a5 paper size",
    },
    {
      key: "copies", tab: "print", label: "Số bản in",
      hint: "Từ 1 đến 99 bản cho mỗi tài liệu", type: "number", min: 1, max: 99,
      keywords: "so ban copies ban sao",
    },
    {
      key: "duplex", tab: "print", label: "Mặt in (1 mặt / 2 mặt)",
      hint: "Lật cạnh dài như sách dọc; cạnh ngắn như lịch ngang", type: "select",
      options: [
        { value: "simplex", label: "1 mặt" },
        { value: "duplex_long", label: "2 mặt (lật cạnh dài)" },
        { value: "duplex_short", label: "2 mặt (lật cạnh ngắn)" },
      ],
      keywords: "duplex mat in 1 mat 2 mat lat canh",
    },
    {
      key: "manual_duplex", tab: "print", label: "In 2 mặt thủ công (Manual Duplex)",
      hint: "Tự in trang lẻ trước, dừng chờ bạn lật xấp giấy rồi in trang chẵn", type: "checkbox",
      keywords: "thu cong manual duplex lat giay 2 mat",
    },
    {
      key: "orientation", tab: "print", label: "Hướng giấy",
      hint: "Tự động theo nội dung từng trang hoặc ép cố định", type: "select",
      options: [
        { value: "auto", label: "Tự động theo nội dung" },
        { value: "portrait", label: "Khổ dọc (Portrait)" },
        { value: "landscape", label: "Khổ ngang (Landscape)" },
      ],
      keywords: "huong giay doc ngang orientation portrait landscape",
    },
    {
      key: "scale", tab: "print", label: "Tỷ lệ in",
      hint: "Fit to Page giúp tránh cắt mép khi in PDF lệch khổ", type: "select",
      options: [
        { value: "fit", label: "Vừa trang (Fit to Page)" },
        { value: "actual", label: "Giữ kích thước gốc (Actual Size)" },
      ],
      keywords: "ty le scale fit actual vua trang goc",
    },
    {
      key: "color", tab: "print", label: "Chế độ màu sắc",
      hint: "Đen trắng giúp in nhanh hơn và tiết kiệm mực", type: "select",
      options: [
        { value: "monochrome", label: "Đen trắng (Monochrome)" },
        { value: "color", label: "In màu (Color)" },
      ],
      keywords: "mau sac den trang color monochrome",
    },
    {
      key: "page_range_mode", tab: "print", label: "Khoảng trang mặc định",
      hint: "Chọn in tất cả, chỉ trang đầu hoặc tùy chỉnh", type: "select",
      options: [
        { value: "all", label: "Tất cả trang" },
        { value: "first", label: "Chỉ trang đầu" },
        { value: "custom", label: "Tùy chỉnh (vd: 1-3, 5)" },
      ],
      keywords: "khoang trang page range tat ca dau tuy chinh",
    },
    {
      key: "page_range_custom", tab: "print", label: "Trang tùy chỉnh",
      hint: "Ví dụ: 1-3, 5, 8- (dùng khi chọn Tùy chỉnh)", type: "text",
      placeholder: "vd: 1-3, 5",
      keywords: "trang tuy chinh custom range",
    },
    {
      key: "excel_auto_fit", tab: "excel", label: "Excel: Tự căn vừa 1 trang ngang",
      hint: "TẮT = giữ nguyên 100% căn lề và Print Area gốc trong file Excel", type: "checkbox",
      keywords: "excel auto fit can vua trang ngang le",
    },
    {
      key: "excel_sheet_mode", tab: "excel", label: "Excel: Sheet cần in",
      hint: "Tự bỏ qua sheet bị ẩn và sheet trống", type: "select",
      options: [
        { value: "all_visible", label: "Tất cả sheet hiển thị" },
        { value: "first_or_active", label: "Chỉ sheet đầu / đang mở" },
      ],
      keywords: "excel sheet tat ca dau active",
    },
    {
      key: "excel_fast_export", tab: "excel", label: "Excel: Xuất PDF chế độ nhanh (giảm thời gian Publishing...)",
      hint: "Dùng chất lượng tối ưu cho in văn phòng và bỏ metadata thừa để rút ngắn hộp thoại Publishing", type: "checkbox",
      keywords: "excel nhanh fast export publishing pdf toc do",
    },
    {
      key: "dispatch_mode", tab: "batch", label: "Chế độ đẩy lệnh in",
      hint: "Gộp 1 lệnh in siêu tốc giúp giữ chặt thứ tự, tránh chen lệnh LAN", type: "select",
      options: [
        { value: "merged", label: "Gộp 1 lệnh in siêu tốc (Khuyên dùng)" },
        { value: "per_file", label: "In từng file riêng lẻ" },
      ],
      keywords: "gop lenh rieng le dispatch mode merged per file",
    },
    {
      key: "pipeline_print", tab: "batch", label: "In gối đầu / cuốn chiếu (Chỉ dùng cho máy in cá nhân)",
      hint: "Cảnh báo: tính năng này tách lô lớn thành nhiều lệnh in rời để ra trang đầu sớm hơn — trên máy in dùng chung qua mạng có thể bị người khác chen lệnh làm lẫn giấy tờ. Mặc định TẮT để luôn gửi 1 lệnh duy nhất.", type: "checkbox",
      keywords: "goi dau cuon chieu pipeline song song toc do trang dau may in chung chen lenh",
    },
    {
      key: "print_engine", tab: "batch", label: "Động cơ đẩy lệnh in",
      hint: "PDF Direct gửi thẳng PDF gốc xuống máy in không qua render; tự quay về SumatraPDF với máy in ảo hoặc nếu driver từ chối RAW", type: "select",
      options: [
        { value: "auto", label: "SumatraPDF (Mặc định — tương thích mọi máy in)" },
        { value: "pdf_direct", label: "PDF Direct RAW + PJL (Siêu tốc cho máy in mạng hỗ trợ PDF Direct)" },
        { value: "gdi", label: "Win32 GDI (Dự phòng)" },
      ],
      keywords: "engine dong co sumatra pdf direct raw pjl 9100 gdi toc do",
    },
    {
      key: "duplex_blank_padding", tab: "batch", label: "Tự chèn trang trắng sau file lẻ (2 mặt gộp)",
      hint: "Giúp trang 1 của file tiếp theo luôn bắt đầu ở mặt trước tờ giấy mới", type: "checkbox",
      keywords: "trang trang blank padding 2 mat file le",
    },
    {
      key: "page_warn_threshold", tab: "batch", label: "Ngưỡng hỏi xác nhận trước khi in (trang)",
      hint: "Hiện hộp thoại kiểm tra nếu tổng số trang của lô vượt mức này", type: "number", min: 1, max: 99999,
      keywords: "canh bao nguong trang threshold warn",
    },
    {
      key: "sort_mode", tab: "system", label: "Kiểu sắp xếp mặc định",
      hint: "Tên tự nhiên giúp file TK_2.pdf đứng trước TK_10.pdf", type: "select",
      options: [
        { value: "natural_name", label: "Tên tự nhiên (1, 2, 10)" },
        { value: "modified_desc", label: "Ngày sửa mới nhất" },
        { value: "folder", label: "Theo thư mục" },
        { value: "manual", label: "Thứ tự thủ công" },
      ],
      keywords: "sap xep sort ten tu nhien ngay sua thu muc",
    },
    {
      key: "watch_debounce_seconds", tab: "system", label: "Watch Folder: Chờ file ổn định (giây)",
      hint: "Đợi file copy/tải xong hoàn toàn mới tự động in", type: "number", min: 0.5, max: 60, step: 0.5,
      keywords: "watch folder debounce cho file on dinh giay",
    },
    {
      key: "watch_recursive", tab: "system", label: "Watch Folder: Quét cả thư mục con",
      hint: "Tự động theo dõi các thư mục lồng nhau (trừ Da_In và Loi)", type: "checkbox",
      keywords: "watch folder recursive thu muc con",
    },
  ];

  let activeTab = "print";
  let draft = {};
  let onSaved = null;

  function renderTabs(searchQuery) {
    const nav = document.getElementById("settings-tabs");
    nav.innerHTML = "";
    const hasSearch = searchQuery.trim().length > 0;
    TABS.forEach((t) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "stab" + (!hasSearch && t.id === activeTab ? " active" : "");
      btn.textContent = t.label;
      btn.addEventListener("click", () => {
        activeTab = t.id;
        document.getElementById("settings-search").value = "";
        renderTabs("");
        renderBody("");
      });
      nav.appendChild(btn);
    });
  }

  function renderBody(searchQuery) {
    const body = document.getElementById("settings-body");
    body.innerHTML = "";
    const q = searchQuery.trim().toLowerCase();
    const list = FIELDS.filter((f) => {
      if (!q) return f.tab === activeTab;
      const hay = `${f.label} ${f.hint} ${f.keywords || ""}`.toLowerCase();
      return hay.includes(q);
    });

    if (list.length === 0) {
      const p = document.createElement("div");
      p.className = "settings-none";
      p.textContent = "Không tìm thấy cài đặt phù hợp.";
      body.appendChild(p);
      return;
    }

    const tabMap = Object.fromEntries(TABS.map((t) => [t.id, t.label]));
    list.forEach((f) => {
      const row = document.createElement("div");
      row.className = "sfield";

      const labelWrap = document.createElement("div");
      const label = document.createElement("div");
      label.className = "sfield-label";
      label.textContent = f.label;
      if (q) {
        const tag = document.createElement("span");
        tag.className = "sfield-tag";
        tag.textContent = tabMap[f.tab] || f.tab;
        label.appendChild(tag);
      }
      labelWrap.appendChild(label);
      if (f.hint) {
        const hint = document.createElement("span");
        hint.className = "sfield-hint";
        hint.textContent = f.hint;
        labelWrap.appendChild(hint);
      }

      const ctrlWrap = document.createElement("div");
      if (f.type === "select") {
        const sel = document.createElement("select");
        sel.className = "select";
        f.options.forEach((o) => {
          const opt = document.createElement("option");
          opt.value = o.value;
          opt.textContent = o.label;
          sel.appendChild(opt);
        });
        sel.value = draft[f.key] ?? f.options[0].value;
        sel.addEventListener("change", () => { draft[f.key] = sel.value; });
        ctrlWrap.appendChild(sel);
      } else if (f.type === "checkbox") {
        const lbl = document.createElement("label");
        lbl.className = "scheck";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = Boolean(draft[f.key]);
        chk.addEventListener("change", () => { draft[f.key] = chk.checked; });
        const span = document.createElement("span");
        span.textContent = chk.checked ? "Đang bật" : "Đang tắt";
        chk.addEventListener("change", () => { span.textContent = chk.checked ? "Đang bật" : "Đang tắt"; });
        lbl.appendChild(chk);
        lbl.appendChild(span);
        ctrlWrap.appendChild(lbl);
      } else if (f.type === "number") {
        const inp = document.createElement("input");
        inp.type = "number";
        inp.className = "input";
        inp.style.width = "140px";
        if (f.min !== undefined) inp.min = String(f.min);
        if (f.max !== undefined) inp.max = String(f.max);
        if (f.step !== undefined) inp.step = String(f.step);
        inp.value = String(draft[f.key] ?? f.min ?? 1);
        inp.addEventListener("input", () => {
          const n = parseFloat(inp.value);
          if (!Number.isNaN(n)) draft[f.key] = f.step ? n : Math.round(n);
        });
        ctrlWrap.appendChild(inp);
      } else {
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "input";
        if (f.placeholder) inp.placeholder = f.placeholder;
        inp.value = String(draft[f.key] ?? "");
        inp.addEventListener("input", () => { draft[f.key] = inp.value; });
        ctrlWrap.appendChild(inp);
      }

      row.appendChild(labelWrap);
      row.appendChild(ctrlWrap);
      body.appendChild(row);
    });
  }

  function open(currentSettings, savedCallback) {
    draft = { ...currentSettings };
    onSaved = savedCallback;
    const modal = document.getElementById("settings-modal");
    const search = document.getElementById("settings-search");
    search.value = "";
    renderTabs("");
    renderBody("");
    modal.hidden = false;
    setTimeout(() => search.focus(), 40);
  }

  function close() {
    document.getElementById("settings-modal").hidden = true;
  }

  function init() {
    document.getElementById("settings-search").addEventListener("input", (e) => {
      renderTabs(e.target.value);
      renderBody(e.target.value);
    });
    document.getElementById("settings-close").addEventListener("click", close);
    document.getElementById("settings-done").addEventListener("click", async () => {
      try {
        const updated = await window.FPBridge.call("update_settings", draft);
        if (onSaved) onSaved(updated);
        close();
      } catch (err) {
        window.FPApp?.showError(err.message || String(err));
      }
    });
    document.getElementById("btn-export-settings").addEventListener("click", async () => {
      try {
        await window.FPBridge.call("export_settings_dialog");
      } catch (err) {
        window.FPApp?.showError(err.message || String(err));
      }
    });
    document.getElementById("btn-import-settings").addEventListener("click", async () => {
      try {
        const res = await window.FPBridge.call("import_settings_dialog");
        if (res && res.settings) {
          draft = { ...res.settings };
          renderBody(document.getElementById("settings-search").value);
          if (onSaved) onSaved(res.settings);
        }
      } catch (err) {
        window.FPApp?.showError(err.message || String(err));
      }
    });
    document.getElementById("btn-reset-settings").addEventListener("click", async () => {
      const ok = await window.FPApp.confirm("Đặt lại mặc định", "Khôi phục toàn bộ cài đặt về mặc định ban đầu?");
      if (!ok) return;
      try {
        const res = await window.FPBridge.call("reset_settings");
        draft = { ...res };
        renderBody(document.getElementById("settings-search").value);
        if (onSaved) onSaved(res);
      } catch (err) {
        window.FPApp?.showError(err.message || String(err));
      }
    });
  }

  window.FPSettingsModal = { init, open, close };
})();
