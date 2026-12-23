# Hướng Dẫn Sử Dụng FastPrint — In Tài Liệu Nhanh (v1.0.0)

> Tài liệu hướng dẫn chi tiết kiểu "cầm tay chỉ việc" — bản plain-text đi kèm ngay cạnh `FastPrint.exe` nằm tại [`HUONG_DAN_SU_DUNG.txt`](HUONG_DAN_SU_DUNG.txt).

## 1. Giới thiệu & Yêu cầu hệ thống

FastPrint giúp bạn in hàng chục đến hàng trăm tài liệu hỗn hợp (**PDF, Excel, Word, Hình ảnh**) chỉ với **1 lần bấm**, tự động căn chỉnh, giữ đúng thứ tự và tối ưu tốc độ trên máy in văn phòng A4/A5 (USB hoặc mạng LAN).

| Hạng mục | Yêu cầu |
| :--- | :--- |
| Hệ điều hành | Windows 10 / Windows 11 (64-bit) |
| Định dạng hỗ trợ | `.pdf`, `.xlsx`, `.xls`, `.docx`, `.doc`, `.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.bmp` |
| File tự bỏ qua | File khóa tạm Office (`~$*`), `Thumbs.db`, `.DS_Store`, `desktop.ini`, file ẩn |
| Microsoft Office | Cần cài sẵn Excel / Word nếu in `.xlsx/.xls/.docx/.doc` |
| Trình đọc PDF | **Không cần cài thêm** — gói tải về đã nhúng sẵn `SumatraPDF.exe` |

---

## 2. Cách giải nén & Mở phần mềm lần đầu

1. Tải file **`FastPrint_Portable.zip`** từ trang **Releases** trên GitHub.
2. Nhấp chuột phải → **Extract All…** ra một thư mục riêng (ví dụ `D:\FastPrint\`).
   - *Không chạy `FastPrint.exe` trực tiếp bên trong cửa sổ ZIP chưa giải nén.*
3. Nhấp đúp **`FastPrint.exe`** để mở ứng dụng.
4. Nếu Windows SmartScreen hiện bảng xanh **"Windows protected your PC"**:
   - Bấm **More info** → **Run anyway** (chỉ hỏi lần đầu tiên).
5. Mọi thiết lập của bạn được tự động lưu vào `settings.json` nằm cạnh `FastPrint.exe` (hoặc `%LOCALAPPDATA%\FastPrint\` nếu thư mục ứng dụng không cho phép ghi).

---

## 3. Làm quen giao diện 3 vùng

- **Thanh công cụ trên cùng:**
  - `[+ Thêm file]` · `[+ Chọn thư mục]` · `[👁 Watch Folder]`
  - `[📋 Mở thư mục Log]` · `[🐞 Xuất gói lỗi ZIP]` · `[❓ Hướng dẫn]`
- **Vùng trái — Hàng đợi in:** kéo-thả file/thư mục từ Windows Explorer, lọc tìm kiếm/loại file, sắp xếp tự động hoặc kéo đổi thứ tự dòng.
- **Vùng giữa — Xem trước & Ghi đè:** xem trước trang tài liệu (`PDF` tức thì, `Excel/Word/Ảnh` tự chuyển nền và lưu cache) + chỉnh ghi đè riêng từng file (số bản, khổ giấy, mặt in, màu, khoảng trang…).
- **Vùng phải — Cấu hình in chung:** chọn máy in, chế độ đẩy lệnh, thông số in, tùy chọn Excel & ngưỡng cảnh báo số trang.
- **Phía dưới:** khung **Nhật ký hoạt động (Log trực tiếp)**, thanh tiến trình, `[⏸ Tạm dừng]`, `[✖ Hủy]`, và **`[🖨 BẮT ĐẦU IN]`**.

---

## 4. Hướng dẫn in hàng loạt — 5 bước chuẩn

### Bước 1: Nạp file, Lọc & Sắp xếp
- Bấm `[+ Thêm file]`, `[+ Chọn thư mục]` (tùy chọn quét cả thư mục con), hoặc **kéo-thả** thẳng từ Explorer vào bảng.
- Lọc nhanh bằng ô **Tìm tên file…** hoặc bộ lọc loại file (`PDF / Excel / Word / Ảnh`).
- Sắp xếp: **Tên tự nhiên (`TK_2` trước `TK_10`)**, **Ngày sửa mới nhất**, **Theo thư mục**, hoặc **Thứ tự thủ công** (kéo-thả dòng hoặc dùng nút `↑` / `↓`).

### Bước 2: Xem trước & Ghi đè riêng từng file
- Nhấp vào 1 dòng để xem trước.
- Muốn riêng file đó in khác cấu hình chung (ví dụ cả lô 1 bản A4 đen trắng, riêng file này **3 bản, A5, in màu**): chỉnh trực tiếp ở khung **Ghi đè riêng cho file đang chọn**. Cột **Bản** sẽ hiện dấu `*` và cột **Ghi đè** hiển thị tóm tắt màu xanh.

### Bước 3: Chọn cấu hình in chung
- **Máy in:** chọn máy in đích (bấm `🔄` để làm mới danh sách).
- **Chế độ đẩy lệnh:**
  - **Gộp 1 lệnh in siêu tốc (mặc định — khuyên dùng):** giữ chặt thứ tự, không bị lệnh in khác trên mạng LAN chen ngang. Nếu các file xen kẽ cấu hình khác nhau (vd `A4 → A4 → A5 → A4`), app tự tách thành các cụm liên tiếp đúng thứ tự ban đầu.
  - **In từng file riêng lẻ:** gửi từng file thành từng Print Job riêng lên Windows Print Spooler.
- **Tự chèn trang trắng sau file lẻ (khi in 2 mặt gộp):** nên giữ bật để trang đầu của file sau (hoặc bản sao thứ 2) luôn bắt đầu ở mặt trước tờ giấy mới.

### Bước 4: Tùy chọn file Excel
- **Tự căn vừa 1 trang ngang (mặc định: TẮT):**
  - Tắt: giữ nguyên 100% căn lề, vùng in và Page Setup gốc của file Excel.
  - Bật: ép vừa toàn bộ cột vào 1 trang ngang, lề hẹp `0.25"`, tự xoay ngang nếu bảng rộng.
- **Sheet in:** mặc định in **Tất cả sheet hiển thị** (tự bỏ qua sheet ẩn và sheet trống); có thể đổi sang **Chỉ sheet đầu / đang mở**.

### Bước 5: Bấm `[🖨 BẮT ĐẦU IN]`
1. App chạy bước kiểm tra trước (**Pre-flight**), chuyển đổi và đếm trang toàn bộ file đã tick.
2. Nếu có file lỗi, app liệt kê rõ lý do và hỏi **In các file hợp lệ (bỏ qua file lỗi)** hay **Hủy để kiểm tra**.
3. Nếu tổng vượt ngưỡng an toàn (mặc định **100 trang**), app hiện hộp thoại xác nhận trước khi in.
4. Có thể **Tạm dừng / Tiếp tục** hoặc **Hủy** giữa chừng. Khi xong, bấm **`[↻ In lại file lỗi]`** nếu cần in lại riêng các file bị lỗi.

---

## 5. Chế độ Watch Folder & Khay hệ thống (System Tray)

1. Chọn sẵn **Máy in & Cấu hình in chung** ở cột phải.
2. Bấm **`[👁 Watch Folder: TẮT]`** → chọn thư mục theo dõi → chỉnh **Chờ file ổn định** (mặc định `2.5` giây) → bấm **`[▶ Bắt đầu theo dõi]`**.
3. Cơ chế tự phân loại:
   - In xong: chuyển file gốc sang **`Da_In/`** (tự thêm ngày giờ nếu trùng tên — không bao giờ in trùng).
   - Gặp lỗi: chuyển file gốc sang **`Loi/`** kèm file **`<tên_file>.error.txt`** ghi chi tiết lý do + traceback.
4. Khi Watch Folder đang **BẬT**, bấm nút `[X]` sẽ thu nhỏ app xuống **System Tray** chạy nền liên tục. Nhấn **`Ctrl+Q`** hoặc chuột phải biểu tượng khay hệ thống → **Thoát hẳn** để tắt hoàn toàn.

---

## 6. Xử lý lỗi thường gặp (Troubleshooting)

| Vấn đề | Nguyên nhân & Cách xử lý |
| :--- | :--- |
| PDF báo khóa mật khẩu | Gỡ mật khẩu PDF (hoặc in lại ra Microsoft Print to PDF không mật khẩu) rồi thêm lại. |
| File Excel đang mở bị khóa | App tự copy tạm trước khi mở Excel COM. Nếu vẫn lỗi, bấm `Ctrl+S` lưu file rồi thử lại. |
| Lỗi Excel / Word COM treo | Kiểm tra Microsoft Office đã cài đặt; mở Task Manager kết thúc các tiến trình `EXCEL.EXE`/`WINWORD.EXE` treo ngầm. |
| Không thấy máy in LAN | Kiểm tra máy in hoạt động trong Windows Settings → Printers & scanners, sau đó bấm `🔄` trên app. |
| In 2 mặt bị lộn ngược | Đổi giữa **2 mặt (lật cạnh dài)** và **2 mặt (lật cạnh ngắn)**. |
| Bảng Excel tràn ngang nhiều trang | Tích bật **Tự căn vừa 1 trang ngang** ở mục **Tùy chọn file Excel**. |
| Watch Folder không tự in | Kiểm tra đã chọn máy in chưa, trạng thái nút Watch Folder đang màu xanh `BẬT`, và xem thư mục `Loi/` có file `.error.txt` không. |

---

## 7. Xem File Log & Xuất gói chẩn đoán lỗi (Fix Bug)

Toàn bộ log chi tiết mức `DEBUG` được ghi xoay vòng UTF-8 tại `logs/fastprint_YYYY-MM-DD.log` (`5 MB × 10` file). Khi bị crash bất ngờ, báo cáo sự cố sẽ tự lưu vào `logs/crash_*.log`.

- Bấm **`[📋 Mở thư mục Log]`** để mở trực tiếp thư mục `logs/`.
- Hoặc bấm **`[🐞 Xuất gói lỗi ZIP]`** để tạo nhanh file **`FastPrint_Debug_YYYYMMDD_HHMMSS.zip`** chứa:
  - Các file `.log` gần nhất & báo cáo crash (nếu có).
  - `settings.json` (cấu hình hiện tại).
  - `environment_info.json` (thông tin Windows, Python, danh sách máy in, SumatraPDF…).
  - `recent_logs.txt` (500 dòng log mới nhất).

> **Bảo mật:** Gói ZIP chẩn đoán **không** chứa nội dung tài liệu của bạn — chỉ chứa log kỹ thuật để tìm và sửa lỗi nhanh chóng.
