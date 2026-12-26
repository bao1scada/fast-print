# FastPrint — In Tài Liệu Nhanh (v2.1.0)

![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%2064--bit-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-Edge%20WebView2-0078D7)
![Release](https://img.shields.io/badge/Release-v2.1.0-16A34A)

Ứng dụng desktop Windows độc lập giúp **in hàng loạt tài liệu hỗn hợp** (`PDF`, `Excel`, `Word`, `Hình ảnh`) tốc độ cao trên máy in văn phòng A4/A5 (USB / mạng LAN), với giao diện 2 cột tối giản trên **Edge WebView2**, xem trước tờ giấy độ phân giải cao có **zoom/pan**, **mở khóa PDF mật khẩu (RAM)**, **in 2 mặt thủ công**, **Watch Folder** chạy nền khay hệ thống, và hệ thống **log DEBUG + xuất gói chẩn đoán ZIP**.

📖 **Hướng dẫn sử dụng chi tiết:** xem [HUONG_DAN_SU_DUNG.md](HUONG_DAN_SU_DUNG.md) hoặc file text đi kèm ứng dụng [HUONG_DAN_SU_DUNG.txt](HUONG_DAN_SU_DUNG.txt).

---

## Tính năng nổi bật (v2.1.0)

- **Chống chen lệnh trên máy in dùng chung (Mặc định 1 lệnh duy nhất):**
  - Mặc định tắt chế độ *In gối đầu / cuốn chiếu* (tự động di chuyển cấu hình khi nâng cấp từ v2.0.x) để không cắt nhỏ lô in giữa chừng; giữ công tắc tùy chọn kèm cảnh báo cho máy in cá nhân.
  - **Chuyển sẵn ngầm (Background Pre-conversion):** ngay khi thả file vào hàng đợi, app âm thầm chuyển sẵn PDF/Ảnh/Excel/Word ở mức ưu tiên thấp (`BELOW_NORMAL_PRIORITY_CLASS`) và chạy **song song 3 luồng riêng** (Ảnh/PDF + Excel COM + Word COM) để bấm In là gộp và bắn 1 lệnh siêu tốc, không giật lag.
  - **Cảnh báo tách lệnh:** hiện lưu ý ngay dưới bộ đếm và trong nhật ký nếu có file ghi đè cài đặt khác nhau làm tách lô in thành nhiều lệnh.
  - **Watch Folder gom lô nguyên khối:** đợi hết khoảng ổn định của cả đợt thả file rồi gộp toàn bộ thành **1 lệnh in duy nhất** trước khi đẩy ra máy in.

- **Giao diện 2 cột tối giản (Edge WebView2):**
  - Cột trái: `+ Thêm file` / `+ Thêm thư mục`, thẻ chọn máy in + **Thuộc tính máy in gốc Windows** + trạng thái trực tiếp + **In trang thử**, nút **`BẮT ĐẦU IN` / `DỪNG IN`**, bộ đếm trang/tờ giấy, **xem trước nguyên tờ giấy** (có lề vật lý máy in & khung nét đứt vùng in), nút `Watch Folder` và `Cài đặt`.
  - Cột phải: hàng đợi in kéo-thả file/thư mục & kéo-thả đổi thứ tự, tìm kiếm/lọc/sắp xếp, **ẩn/hiện cột**, **lưu/mở `.fpqueue.json`**, menu chuột phải đầy đủ, báo cáo sau khi in + **`In lại file lỗi`**, và ngăn **Live Log** thu gọn được.
- **Xem trước phóng to, Zoom/Pan & Căn chỉnh ảnh:**
  - Zoom `50%`–`400%` (`Ctrl + Con lăn chuột`, nhấp đúp `200%`, phím tắt `+`/`-`/`0`/`←`/`→`/`Esc`), kéo chuột 4 hướng không cắt mép; hỗ trợ **xoay 90° & kéo đặt vị trí ảnh trực tiếp trên tờ giấy**.
- **Cài đặt tìm kiếm xuyên tab & Ghi đè từng file:**
  - Modal Cài đặt 4 tab có ô tìm kiếm lọc tức thì trên **tất cả các tab**, kèm Xuất/Nhập/Đặt lại mặc định.
  - Cấu hình riêng từng file với nút **`Trước` / `Sau`**.
- **Mở khóa PDF mật khẩu (RAM-only):** thanh thông báo nhập mật khẩu áp dụng cho từng file hoặc cả lô; mật khẩu không bao giờ ghi ra đĩa hay log.
- **Động cơ in kép & In 2 mặt thủ công:**
  - Chính: `SumatraPDF.exe` (nhúng sẵn trong bản build portable Windows). Dự phòng: `PyPDFium2 + Win32 GDI (DEVMODE)`.
  - **Gộp 1 lệnh siêu tốc** (giữ chặt thứ tự, tự tách cụm khi ghi đè phần cứng, tự chèn trang trắng sau file lẻ khi in 2 mặt gộp) hoặc **In từng file riêng lẻ**.
  - **In 2 mặt thủ công (Manual Duplex):** in trang lẻ → dừng hướng dẫn lật giấy → in trang chẵn đảo ngược.
- **Watch Folder + Khay hệ thống (`pystray`):** chờ file ghi ổn định (`2.5s`), in ngầm tự động, phân loại `Da_In/` và `Loi/` (kèm `.error.txt`).
- **Log chuyên sâu:** Rotating UTF-8 DEBUG logs (`logs/fastprint_YYYY-MM-DD.log`), crash hooks (`logs/crash_*.log`), và nút 1 click **Xuất gói chẩn đoán lỗi (ZIP)**.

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
pytest -v
```

### Đóng gói `FastPrint_Portable.zip` trên Windows
```powershell
.\build_windows.ps1
```
Hoặc để **GitHub Actions** (`.github/workflows/build-windows.yml`) tự động test + tải `SumatraPDF` portable + build PyInstaller `--onedir` + verify `--self-test` + đóng gói `FastPrint_Portable.zip`. Khi push tag `v*` (ví dụ `v2.0.0`), workflow tự tạo GitHub Release đính kèm file ZIP và HDSD.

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
│   ├── password_store.py          # Kho lưu mật khẩu PDF tạm trên RAM
│   ├── sheet_preview.py           # Render xem trước tờ giấy có lề máy in
│   ├── converter.py               # Chuẩn hóa PDF/Excel/Word/Ảnh có cache đĩa
│   ├── batch_planner.py           # Gộp lệnh in, chèn trang trắng 2 mặt
│   ├── print_engine.py            # SumatraPDF, Win32 GDI & Manual Duplex
│   ├── printer_discovery.py       # Dò máy in, trạng thái, lề in, hộp thoại gốc
│   ├── watch_folder.py            # Watch Folder debounce & phân loại Da_In/Loi
│   ├── web/                       # Giao diện HTML/CSS/JS thuần (WebView2)
│   └── webui/                     # Cầu nối RPC Python <-> WebView2 & System Tray
└── tests/                         # Bộ kiểm thử tự động pytest (53 tests)
```
