# FastPrint — In Tài Liệu Nhanh

![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%2064--bit-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-PySide6%20(Qt6)-41CD52)
![License](https://img.shields.io/badge/Visibility-Private-64748B)

Ứng dụng desktop Windows độc lập giúp **in hàng loạt tài liệu hỗn hợp** (`PDF`, `Excel`, `Word`, `Hình ảnh`) tốc độ cao trên máy in văn phòng A4/A5 (USB / mạng LAN), tích hợp **Watch Folder** chạy nền khay hệ thống, xem trước trực tiếp, ghi đè thông số riêng từng file, và hệ thống **log DEBUG + xuất gói chẩn đoán ZIP** hỗ trợ fix bug nhanh.

📖 **Hướng dẫn sử dụng chi tiết:** xem [HUONG_DAN_SU_DUNG.md](HUONG_DAN_SU_DUNG.md) hoặc file text đi kèm ứng dụng [HUONG_DAN_SU_DUNG.txt](HUONG_DAN_SU_DUNG.txt).

---

## Tính năng nổi bật

- **Đa định dạng, chuẩn hóa PDF có cache đĩa:**
  - `PDF` (`.pdf`): kiểm tra mật khẩu/lỗi/số trang bằng `pypdf`.
  - `Excel` (`.xlsx`, `.xls`): chuyển qua Microsoft Excel COM (1 phiên nền cho cả lô, copy tạm chống khóa file); **mặc định giữ nguyên Page Setup gốc**, tùy chọn bật **Tự căn vừa 1 trang ngang** & chọn sheet.
  - `Word` (`.docx`, `.doc`): chuyển qua Microsoft Word COM.
  - `Hình ảnh` (`.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.bmp`): `Pillow` tự xoay EXIF, hỗ trợ TIFF nhiều trang, làm phẳng nền trong suốt sang trắng, căn giữa A4/A5 ở 300 DPI.
- **Động cơ in kép (Dual Engine):**
  - Chính: `SumatraPDF.exe` (nhúng sẵn trong bản build portable Windows) — in vector siêu tốc, dữ liệu mạng LAN nhẹ.
  - Dự phòng: `PyPDFium2 + Win32 GDI (DEVMODE)`.
- **2 chế độ đẩy lệnh thông minh:**
  - **Gộp 1 lệnh siêu tốc (mặc định):** giữ chặt thứ tự, tự tách cụm liên tiếp khi có file ghi đè cấu hình phần cứng khác (vd `A4 → A4 → A5 → A4`), tự chèn **trang trắng** sau file/bản sao lẻ khi in 2 mặt để không bị dính mặt.
  - **In từng file riêng lẻ:** đẩy từng Print Job độc lập lên Windows Print Spooler.
- **Watch Folder + Khay hệ thống (System Tray):** chờ file ghi ổn định (`2.5s`), in ngầm tự động, phân loại `Da_In/` (chống ghi đè & không in trùng) và `Loi/` (kèm `.error.txt`).
- **Log chuyên sâu để fix bug:** Rotating UTF-8 DEBUG logs (`logs/fastprint_YYYY-MM-DD.log`), crash hooks (`logs/crash_*.log`), và nút 1 click **`[🐞 Xuất gói lỗi ZIP]`**.

---

## Tải & Sử dụng (Windows)

1. Mở trang **[Releases](https://github.com/bao1scada/fast-print/releases)** (hoặc Artifacts từ tab **Actions**).
2. Tải **`FastPrint_Portable.zip`** và giải nén toàn bộ ra thư mục riêng (ví dụ `D:\FastPrint\`).
3. Chạy **`FastPrint.exe`**.

---

## Dành cho lập trình viên (Development)

### Cài đặt & Chạy từ mã nguồn
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux:   source .venv/bin/activate
pip install -r requirements-dev.txt
python main.py
```

### Chạy kiểm thử tự động
```bash
# Linux headless
QT_QPA_PLATFORM=offscreen pytest -v

# Windows
pytest -v
```

### Đóng gói `FastPrint_Portable.zip` trên Windows
```powershell
.\build_windows.ps1
```
Hoặc để **GitHub Actions** (`.github/workflows/build-windows.yml`) tự động test + tải `SumatraPDF` portable + build PyInstaller `--onedir` + đóng gói `FastPrint_Portable.zip`. Khi push tag `v*` (ví dụ `v1.0.0`), workflow tự tạo GitHub Release đính kèm file ZIP và HDSD.

---

## Cấu trúc mã nguồn

```text
fast-print/
├── main.py                        # Điểm khởi chạy + chế độ --self-test
├── FastPrint.spec                 # Cấu hình PyInstaller --onedir
├── build_windows.ps1              # Script đóng gói portable trên Windows
├── HUONG_DAN_SU_DUNG.txt          # HDSD chi tiết đi kèm FastPrint.exe
├── HUONG_DAN_SU_DUNG.md           # HDSD định dạng Markdown
├── fastprint/
│   ├── paths.py                   # Đường dẫn app, _internal, SumatraPDF, HDSD
│   ├── logging_setup.py           # Log DEBUG xoay vòng, crash hooks, xuất ZIP lỗi
│   ├── models.py                  # Dataclasses, enums, cấu hình & ghi đè từng file
│   ├── settings.py                # Đọc/ghi settings.json nguyên tử
│   ├── page_ranges.py             # Phân tích & kiểm tra khoảng trang
│   ├── scanner.py                 # Quét file/thư mục, sắp xếp tự nhiên, bộ lọc
│   ├── converter.py               # PDF/Image/Excel/Word COM converter + cache đĩa
│   ├── batch_planner.py           # Gộp cụm đúng thứ tự, chèn trang trắng 2 mặt
│   ├── printer_discovery.py       # Liệt kê máy in Windows (win32print)
│   ├── print_engine.py            # Động cơ kép SumatraPDF & Win32 GDI
│   ├── watch_folder.py            # Giám sát Watch Folder + Da_In/Loi
│   ├── worker.py                  # QThread workers cho UI không giật
│   └── ui/                        # Giao diện PySide6 (3 vùng + System Tray)
├── scripts/generate_icon.py       # Tạo icon đa kích thước assets/app_icon.ico
└── tests/                         # Bộ kiểm thử pytest (49+ tests)
```
