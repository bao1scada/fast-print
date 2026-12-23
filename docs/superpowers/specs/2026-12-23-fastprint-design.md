# Thiết Kế Hệ Thống: FastPrint — In Tài Liệu Nhanh (v1.0.0)

## 1. Mục tiêu & Lý do
Ứng dụng desktop Windows độc lập (`FastPrint.exe` đóng gói dạng `--onedir` trong `FastPrint_Portable.zip`) giúp in hàng loạt tài liệu văn phòng hỗn hợp (PDF, Excel, Word, Hình ảnh) trên máy in A4/A5 (USB hoặc mạng LAN) một cách nhanh chóng, đúng thứ tự, không phải mở từng phần mềm rồi bấm `Ctrl+P` thủ công.

## 2. Phạm vi & Ràng buộc
- **Repo độc lập:** `bao1scada/fast-print` (Private), tách rời hoàn toàn khỏi `emiu-logistics-suite`.
- **Ngôn ngữ giao diện & tài liệu:** 100% Tiếng Việt.
- **Định dạng hỗ trợ:** `.pdf`, `.xlsx`, `.xls`, `.docx`, `.doc`, `.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.bmp`.
- **Bỏ qua file tạm/hệ thống:** `~$*`, `Thumbs.db`, `.DS_Store`, `desktop.ini` và file ẩn bắt đầu bằng dấu chấm.
- **Công nghệ:** Python 3.11+ & PySide6 (Qt6) chuẩn Windows 11, `pypdf`, `pypdfium2`, `Pillow`, `pywin32` (Windows).

## 3. Luồng chuẩn hóa PDF & Bộ nhớ đệm (Cache)
Mọi tài liệu được chuyển về PDF tạm trước khi in, lưu cache theo SHA-256 của `(đường dẫn, mtime_ns, size, tùy chọn liên quan)`:
- **PDF (`.pdf`):** Kiểm tra mật khẩu/lỗi/số trang bằng `pypdf`. Báo lỗi Tiếng Việt rõ ràng nếu PDF khóa mật khẩu hoặc hỏng.
- **Excel (`.xlsx`, `.xls`):** Chuyển qua **Microsoft Excel COM** (dùng chung 1 phiên nền cho cả lô), copy file sang thư mục tạm trước khi mở để không bị khóa khi đang mở trong Excel, truyền mật khẩu giả để lỗi ngay thay vì treo.
  - Mặc định **giữ nguyên căn lề & Page Setup gốc**; chỉ tự căn vừa 1 trang ngang (`FitToPagesWide = 1`, lề hẹp `0.25"`, tự xoay ngang/dọc) khi người dùng bật tùy chọn.
  - Mặc định **in tất cả sheet hiển thị không trống**, có tùy chọn chỉ in sheet đầu / sheet đang mở.
- **Word (`.docx`, `.doc`):** Chuyển qua **Microsoft Word COM** (dùng chung 1 phiên nền), copy tạm chống khóa file, truyền mật khẩu giả chống treo.
- **Hình ảnh (`.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.bmp`):** Chuyển qua `Pillow`, tự xoay theo EXIF, hỗ trợ TIFF nhiều trang, làm phẳng nền trong suốt sang trắng, căn giữa trong lề 6mm trên khổ A4/A5 (300 DPI).

## 4. Động cơ in kép & Chế độ đẩy lệnh
- **Chính:** `SumatraPDF.exe` (nhúng sẵn trong gói portable khi build Windows) — in vector siêu tốc, dữ liệu mạng LAN nhẹ.
- **Dự phòng:** `PyPDFium2 + Win32 GDI (win32print/DEVMODE)` — dùng khi chạy từ source Python chưa có `SumatraPDF.exe`.
- **2 chế độ đẩy lệnh:**
  1. **Gộp 1 lệnh in siêu tốc (mặc định):** Gom các file liên tiếp cùng cấu hình phần cứng (`PaperSize`, `Duplex`, `Orientation`, `Scale`, `Color`) thành 1 lệnh in duy nhất giữ chặt thứ tự; nếu xen kẽ cấu hình khác nhau (vd `[A4, A4, A5, A4]`) sẽ tách thành các cụm liên tiếp đúng thứ tự (`[0..1 A4], [2 A5], [3 A4]`).
     - Khi bật **In 2 mặt + Gộp**, tự động chèn 1 trang trắng sau mỗi file/bản sao có số trang lẻ (trừ bản cuối cùng của cụm) để tránh in dính 2 file lên 1 tờ giấy.
     - Số bản sao (`copies`) được nhân sẵn trong PDF gộp nên truyền `engine_copies = 1` xuống máy in.
  2. **In từng file riêng:** Đẩy từng file thành 1 Print Job độc lập lên Windows Spooler.

## 5. Watch Folder & Khay hệ thống (System Tray)
- Dùng chung cấu hình in chính.
- Chờ file ghi ổn định (size + mtime không đổi trong `debounce_seconds`, mặc định `2.5s`) và mở đọc được.
- Luôn bỏ qua thư mục con `Da_In/` và `Loi/` kể cả khi bật quét thư mục con.
- In thành công: chuyển file gốc sang `Da_In/` (tự thêm hậu tố thời gian nếu trùng tên).
- In lỗi: chuyển file gốc sang `Loi/` kèm file `.error.txt` ghi thời gian, lý do Tiếng Việt và traceback.
- Thu nhỏ xuống khay hệ thống (System Tray) khi đóng cửa sổ trong lúc Watch Folder đang bật.

## 6. Ghi Log chuyên sâu & Gói chẩn đoán lỗi (Fix Bug)
- Rotating UTF-8 DEBUG log lưu tại `logs/fastprint_YYYY-MM-DD.log` (`5 MB x 10` bản).
- Global crash hooks (`sys.excepthook`, `threading.excepthook`, Qt message handler) ghi `logs/crash_<timestamp>.log`.
- Ghi snapshot môi trường lúc khởi động (OS, Python, frozen, danh sách máy in, SumatraPDF, pywin32).
- Trên giao diện có nút `[📋 Mở thư mục Log]` và `[🐞 Xuất gói lỗi ZIP]` (đóng gói logs + `settings.json` + `environment_info.json` + `recent_logs.txt`).

## 7. Giao diện & Tài liệu hướng dẫn
- Giao diện PySide6 3 vùng: Hàng đợi (kéo-thả file/thư mục + đổi thứ tự + lọc/sắp xếp) | Xem trước PDF & Ghi đè từng file | Cấu hình in & Tùy chọn Excel/An toàn.
- Kèm tài liệu hướng dẫn chi tiết kiểu "cầm tay chỉ việc" (`HUONG_DAN_SU_DUNG.txt` nhúng ngay cạnh `FastPrint.exe` và `HUONG_DAN_SU_DUNG.md`).
- CI/CD GitHub Actions (`ubuntu-latest` chạy pytest + `windows-latest` tải SumatraPDF portable, build PyInstaller `--onedir` và đóng gói `FastPrint_Portable.zip`).
