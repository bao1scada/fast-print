# Hướng Dẫn Sử Dụng FastPrint — In Tài Liệu Nhanh (v2.1.0 WebView2)

> Tài liệu hướng dẫn chi tiết kiểu "cầm tay chỉ việc" — bản plain-text đi kèm ngay cạnh `FastPrint.exe` nằm tại [`HUONG_DAN_SU_DUNG.txt`](HUONG_DAN_SU_DUNG.txt).

## 1. Giới thiệu & Yêu cầu hệ thống

**FastPrint v2.1.0** sử dụng giao diện 2 cột tối giản trên nền **Microsoft Edge WebView2**, giúp bạn in hàng chục đến hàng trăm tài liệu hỗn hợp (**PDF, Excel, Word, Hình ảnh**) chỉ với **1 lần bấm**, mặc định gửi **1 lệnh in duy nhất** để chống chen lệnh trên máy in dùng chung qua mạng, tự **chuyển sẵn ngầm song song** (PDF/Ảnh/Excel/Word ưu tiên thấp) để bấm là in nhanh, kèm xem trước tờ giấy sắc nét có phóng to/thu nhỏ, mở khóa PDF mật khẩu, in 2 mặt thủ công và **Watch Folder gom lô**.

| Hạng mục | Yêu cầu |
| :--- | :--- |
| Hệ điều hành | Windows 10 / Windows 11 (64-bit) — có sẵn Edge WebView2 Runtime |
| Định dạng hỗ trợ | `.pdf`, `.xlsx`, `.xls`, `.docx`, `.doc`, `.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.bmp` |
| File tự bỏ qua | File khóa tạm Office (`~$*`), file ẩn (`.`), `Thumbs.db`, `.DS_Store`, `desktop.ini` |
| Microsoft Office | Cần cài sẵn Excel / Word nếu in `.xlsx/.xls/.docx/.doc` |
| Trình đọc PDF | **Không cần cài thêm** — gói tải về đã nhúng sẵn `SumatraPDF.exe` & `PDFium` |

---

## 2. Cách giải nén & Mở phần mềm lần đầu

1. Tải **`FastPrint_Portable.zip`** từ trang **[Releases](https://github.com/bao1scada/fast-print/releases)** trên GitHub.
2. Nhấp chuột phải → **Extract All…** ra một thư mục riêng (ví dụ `D:\FastPrint\`).
   - *Không chạy `FastPrint.exe` trực tiếp bên trong cửa sổ ZIP chưa giải nén.*
3. Nhấp đúp **`FastPrint.exe`** để mở ứng dụng.
4. Nếu Windows SmartScreen hiện bảng xanh **"Windows protected your PC"**:
   - Bấm **More info** → **Run anyway** (chỉ hỏi lần đầu).
5. Mọi thiết lập tự động lưu vào `settings.json` nằm cạnh `FastPrint.exe` (hoặc `%LOCALAPPDATA%\FastPrint\` nếu thư mục app chỉ có quyền đọc).

---

## 3. Làm quen giao diện 2 cột tối giản

- **Thanh thông báo phía trên (chỉ hiện khi cần):** lỗi/cảnh báo, thanh **Nhập mật khẩu** cho PDF bị khóa, hoặc thông báo nếu máy chưa cài Microsoft Office khi thêm file Excel/Word.
- **Cột trái — Bảng điều khiển nhanh:**
  - Hai nút lớn **`+ Thêm file`** và **`+ Thêm thư mục`**.
  - Thẻ **Máy in đích:** chọn máy in, nút làm mới, nút mở **Thuộc tính máy in gốc Windows** (Printing Preferences), trạng thái máy in trực tiếp (`Sẵn sàng`, `Đang in`, `Tạm dừng`, `Hết giấy`, `Kẹt giấy`, `Ngoại tuyến`, `Lỗi`), và liên kết **In trang thử**.
  - Nút lớn **`BẮT ĐẦU IN`** (tự chuyển thành nút đỏ **`DỪNG IN`** khi đang in) + nút **`Tạm dừng` / `Tiếp tục`**.
  - **Bộ đếm nhanh** (`X tệp • Y trang • ~Z tờ giấy`).
  - **Khung Xem trước nguyên tờ giấy** (có lề vật lý máy in & khung nét đứt vùng in, nút lật trang, nút phóng to).
  - Đáy cột trái: nút **`Watch Folder: TẮT / BẬT`** và nút **`Cài đặt`**.
- **Cột phải — Hàng đợi in:**
  - Thanh công cụ: bộ đếm tệp, ô **Tìm tên file…**, bộ lọc loại file (`PDF / Excel / Word / Ảnh`), sắp xếp (`Tên tự nhiên / Ngày sửa mới / Theo thư mục / Thủ công`), các nút icon **Mở/Lưu hàng đợi (`.fpqueue.json`)**, **Xóa hàng đợi**, **Ẩn/hiện cột**, **Mở thư mục Log**, **Xuất gói lỗi ZIP**, **Hướng dẫn sử dụng**.
  - Bảng hàng đợi hỗ trợ kéo-thả file/thư mục trực tiếp từ Windows Explorer, kéo-thả đổi thứ tự dòng, **nhấp đúp** mở xem trước phóng to, và **menu chuột phải** đầy đủ (Xem trước phóng to, Cấu hình riêng cho file, Mở file gốc, Mở thư mục chứa file, Di chuyển lên/xuống, Đặt lại trạng thái, Mở hàng đợi Windows, Xóa file đã in xong, Xóa file).
  - **Báo cáo sau khi in** (thống kê thành công/lỗi + nút **`In lại file lỗi`**).
  - **Ngăn Nhật ký hoạt động (Live Log)** thu gọn/mở rộng ở đáy.

---

## 4. Hướng dẫn in hàng loạt — 5 bước chuẩn

### Bước 1: Nạp file, Lọc, Sắp xếp & Lưu danh sách
- Bấm **`+ Thêm file`**, **`+ Thêm thư mục`**, hoặc **kéo-thả** thẳng từ Explorer vào cửa sổ.
- Lọc nhanh bằng ô **Tìm tên file…** hoặc bộ lọc loại file.
- Sắp xếp: **Tên tự nhiên (`TK_2` trước `TK_10`)**, **Ngày sửa mới**, **Theo thư mục**, hoặc **Thủ công**.
- Bấm icon **Lưu / Mở** để tái sử dụng danh sách hàng đợi **`.fpqueue.json`** (không lưu mật khẩu PDF).

### Bước 2: Xem trước phóng to, Zoom/Pan & Căn chỉnh ảnh
- Nhấp vào 1 dòng để xem trước ở cột trái (`PDF` tức thì; `Excel/Word/Ảnh` tự chuyển nền và lưu cache).
- Nhấp vào khung xem trước (hoặc nhấp đúp dòng) để mở cửa sổ **Xem trước độ phân giải cao**:
  - Thanh Zoom: **`−`**, mức zoom (`Vừa khung` / `50%`–`400%`), **`+`**, **`Vừa khung`**, **`100%`**.
  - **`Ctrl` + Con lăn chuột**: zoom tại vị trí con trỏ.
  - **Nhấp đúp** lên trang giấy: chuyển nhanh giữa `Vừa khung` và `200%`.
  - **Kéo chuột (drag-to-pan)** khi đang phóng to để soi từng dòng/cột (cuộn mượt 4 hướng, không cắt mép).
  - **Phím tắt:** `+` / `-` (zoom), `0` (Vừa khung), `←` / `→` (lật trang, giữ nguyên mức zoom), `Esc` (đóng).
- **Riêng file Ảnh:** ở chế độ `Vừa khung`, có thể bấm **`Xoay 90°`**, **kéo trực tiếp ảnh trên tờ giấy** để căn vị trí, hoặc **`Đặt lại ảnh`**.

### Bước 3: Mở khóa PDF có mật khẩu (chỉ giữ trên RAM)
- Khi phát hiện PDF khóa mật khẩu, thanh thông báo màu xanh xuất hiện ở trên cùng → bấm **`Nhập mật khẩu`** (có tùy chọn áp dụng cho tất cả file đang khóa).
- Mật khẩu **chỉ lưu trong RAM**, không bao giờ ghi ra `settings.json`, `.fpqueue.json` hay file log.

### Bước 4: Cài đặt chung & Ghi đè riêng từng file
- **Cài đặt chung (`[Cài đặt]` ở đáy cột trái):** gồm 4 tab (**In ấn chung**, **Excel & Tài liệu**, **Gộp lệnh & An toàn**, **Hệ thống & Nhật ký**), có **ô tìm kiếm lọc tức thì xuyên suốt mọi tab**, kèm **Xuất cấu hình / Nhập cấu hình / Đặt lại mặc định**.
  - **Gộp 1 lệnh in siêu tốc (mặc định — chống chen lệnh máy in dùng chung):** tự chuyển sẵn ngầm song song (Ảnh/PDF + Excel + Word), mặc định **TẮT** *In gối đầu / cuốn chiếu* để luôn đẩy đúng 1 lệnh in duy nhất, giữ chặt thứ tự, tự tách cụm liên tiếp khi có file ghi đè cấu hình phần cứng khác (có cảnh báo trên giao diện), tự chèn **trang trắng** sau file lẻ khi in 2 mặt gộp.
  - **Excel:** mặc định **TẮT** *Tự căn vừa 1 trang ngang* (giữ nguyên 100% Page Setup gốc); tùy chọn *Tất cả sheet hiển thị* hoặc *Chỉ sheet đầu / đang mở*.
  - **In 2 mặt thủ công (Manual Duplex):** bật trong `In ấn chung` nếu máy in không có bộ đảo mặt tự động.
- **Ghi đè riêng từng file:** chuột phải → **Cấu hình riêng cho file** → chỉnh số bản, khổ giấy, mặt in, hướng, tỷ lệ, màu sắc, khoảng trang; có nút **`Trước` / `Sau`** để chỉnh liên tiếp nhiều file và **`Dùng cấu hình chung`** để xóa ghi đè.

### Bước 5: Bấm `[BẮT ĐẦU IN]`
1. App chạy kiểm tra trước (**Pre-flight**) và đếm trang toàn bộ file đã tick.
2. Nếu có file lỗi, app liệt kê rõ lý do và hỏi **In các file hợp lệ** hay **Hủy để kiểm tra**.
3. Nếu tổng số trang vượt ngưỡng an toàn (mặc định **100 trang**), app hiện hộp thoại xác nhận.
4. Nếu bật **In 2 mặt thủ công**: app in mặt 1 (trang lẻ) → tạm dừng hướng dẫn lật xấp giấy → bấm **`Tiếp tục in mặt 2`** để in trang chẵn theo thứ tự đảo ngược.
5. Trong lúc in có thể **`Tạm dừng` / `Tiếp tục`** hoặc bấm nút đỏ **`DỪNG IN`**. Khi xong, bấm **`In lại file lỗi`** nếu cần.

---

## 5. Chế độ Watch Folder & Khay hệ thống (System Tray)

1. Chọn sẵn **Máy in đích** và cấu hình in chung.
2. Bấm **`Watch Folder: TẮT`** ở đáy cột trái → chọn thư mục → tùy chọn *Quét cả các thư mục con* → chỉnh *Chờ file ổn định* (mặc định `2.5s`) → bấm **`Bắt đầu theo dõi`**. Watch Folder tự đợi hết đợt thả file rồi **gom toàn bộ thành 1 lệnh in duy nhất** để tránh lẫn giấy trên máy in dùng chung.
3. Tự động phân loại:
   - Thành công → **`Da_In/`** (tự thêm ngày giờ nếu trùng tên — không in trùng).
   - Lỗi → **`Loi/`** kèm **`<tên_file>.error.txt`**.
   - Có nút **`Mở Da_In`** và **`Mở Loi`** ngay trong cửa sổ Watch Folder.
4. Khi Watch Folder đang **BẬT**, bấm nút đóng `[X]` sẽ thu nhỏ app xuống **Khay hệ thống (System Tray)** để tiếp tục chạy ngầm. Chuột phải icon khay hệ thống để **Mở FastPrint**, **Bật/Tắt Watch Folder**, hoặc **Thoát hẳn**.

---

## 6. Xử lý lỗi thường gặp & Xuất gói chẩn đoán ZIP

| Sự cố | Cách xử lý |
| :--- | :--- |
| PDF hiện `Cần mật khẩu` | Bấm **`Nhập mật khẩu`** trên thanh thông báo màu xanh ở trên cùng |
| Excel/Word lỗi COM hoặc treo nền | Kiểm tra đã cài Microsoft Office; End Task Excel/Word treo trong Task Manager rồi thử lại |
| Không thấy máy in / báo `Ngoại tuyến` | Kiểm tra Windows *Printers & scanners*, sau đó bấm nút làm mới máy in trong FastPrint |
| Bảng Excel bị cắt ngang cột | `Cài đặt` → `Excel & Tài liệu` → bật **Tự căn vừa 1 trang ngang** |
| In 2 mặt bị ngược đầu | Đổi *lật cạnh dài* ↔ *lật cạnh ngắn* |
| Xem trước nhỏ khó đọc | Mở Xem trước phóng to, dùng `Ctrl + Con lăn chuột` hoặc nhấp đúp (200%) và kéo di chuyển |
| File ảnh xoay sai / lệch lề | Mở Xem trước phóng to → bấm **`Xoay 90°`** hoặc kéo ảnh trực tiếp trên tờ giấy |

- **Xem log:** bấm icon **Mở thư mục nhật ký (`logs/`)** trên thanh công cụ hàng đợi (`logs/fastprint_YYYY-MM-DD.log`, xoay vòng `5 MB × 10`, kèm `logs/crash_*.log` nếu xảy ra lỗi đột ngột).
- **Xuất gói lỗi 1 click:** bấm icon **Xuất gói chẩn đoán lỗi (ZIP)** để đóng gói logs, `settings.json`, `environment_info.json` và 500 dòng log mới nhất (không chứa nội dung tài liệu và không chứa mật khẩu PDF).
